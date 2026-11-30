# SPDX-License-Identifier: GPL-3.0-or-later
"""Where the running service keeps its state, lock and log.

Everything lives in one directory, $XDG_RUNTIME_DIR/ryuoctl/, so the command
line tool, the desktop app and the background service all see the same files
whether they run on the host or inside the Flatpak (which is granted
xdg-run/ryuoctl). The service holds an exclusive flock on `service.lock` for as
long as it runs. That lock is how everyone else tells that a service is up:
process ids are useless here, because every Flatpak instance has its own PID
namespace. It also keeps two services (say the CLI's systemd unit and the
app's) from driving the screen at once: the second one waits.
"""

from __future__ import annotations

import fcntl
import json
import os
import time
from pathlib import Path

LOG_MAX = 128 * 1024           # bytes; the log is trimmed to half of this when it grows past it


def in_flatpak() -> bool:
    return bool(os.environ.get("FLATPAK_ID")) or Path("/.flatpak-info").exists()


def runtime_dir() -> Path:
    base = os.environ.get("XDG_RUNTIME_DIR") or f"/tmp/ryuoctl-{os.getuid()}"
    return Path(base) / "ryuoctl"


def state_path() -> Path:
    return runtime_dir() / "state.json"


def lock_path() -> Path:
    return runtime_dir() / "service.lock"


def log_path() -> Path:
    return runtime_dir() / "service.log"


def home_fs_probe() -> str:
    """A path on the filesystem that holds the user's home directory.

    Inside the Flatpak the home directory itself is not mounted, but the app's
    own data directory (~/.var/app/<id>) is a bind mount from the same
    filesystem, so statvfs() and st_dev on it describe the home disk.
    """
    if in_flatpak():
        for cand in (os.environ.get("XDG_DATA_HOME"), os.environ.get("XDG_CONFIG_HOME")):
            if cand and os.path.isdir(cand):
                return cand
    return str(Path.home())


# ------------------------------------------------------------ the lock
class ServiceLock:
    """The exclusive lock a running service holds."""

    def __init__(self):
        self.fd: int | None = None

    def acquire(self, blocking: bool = False) -> bool:
        d = runtime_dir()
        d.mkdir(parents=True, exist_ok=True)
        fd = os.open(lock_path(), os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        except BlockingIOError:
            os.close(fd)
            return False
        self.fd = fd
        return True

    def release(self) -> None:
        if self.fd is not None:
            try:
                fcntl.flock(self.fd, fcntl.LOCK_UN)
            finally:
                os.close(self.fd)
                self.fd = None


def service_running() -> bool:
    """True while some ryuoctl service (host or Flatpak) holds the lock."""
    try:
        fd = os.open(lock_path(), os.O_RDONLY | os.O_CLOEXEC)
    except OSError:
        return False
    try:
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    except OSError:
        return False
    else:
        fcntl.flock(fd, fcntl.LOCK_UN)
        return False
    finally:
        os.close(fd)


def read_state() -> dict | None:
    """The running service's last published state, or None if no service runs."""
    if not service_running():
        return None
    try:
        st = json.loads(state_path().read_text())
    except (OSError, ValueError):
        st = {}
    return st if isinstance(st, dict) else {}


def write_state(state: dict) -> None:
    p = state_path()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(state))
        os.replace(tmp, p)
    except OSError:
        pass


def clear_state() -> None:
    try:
        state_path().unlink()
    except OSError:
        pass


# ------------------------------------------------------------ stopping
# Inside the Flatpak, `systemctl stop` can't reach the service: flatpak moves
# the sandbox into its own cgroup scope, and systemd's SIGTERM only reaches the
# outer bwrap. So the app's unit stops the service with `ryuoctl stop`
# (ExecStop=), which leaves a request here that the service checks a few times
# a second. The request names which install it is for, so stopping the
# Flatpak's unit never stops a command-line service that holds the lock.
def _kind() -> str:
    return "flatpak" if in_flatpak() else "host"


def stop_request_path() -> Path:
    return runtime_dir() / "stop-request"


def request_stop() -> None:
    p = stop_request_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(_kind())


def stop_requested() -> bool:
    p = stop_request_path()
    try:
        return p.exists() and p.read_text().strip() == _kind()
    except OSError:
        return False


def clear_stop_request() -> None:
    if stop_requested():
        try:
            stop_request_path().unlink()
        except OSError:
            pass


def holder_is_this_install(state: dict | None) -> bool | None:
    """Whether the service holding the lock is this install (None: can't tell yet)."""
    if state is None or "flatpak" not in state:
        return None
    return bool(state["flatpak"]) == in_flatpak()


def stop_service(timeout: float = 15.0) -> str:
    """Ask this install's running service to stop and wait for it.

    Returns 'stopped', 'not-running' (nothing of ours holds the lock), or
    'timeout'.
    """
    state = read_state()
    if state is None or holder_is_this_install(state) is False:
        return "not-running"
    request_stop()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        time.sleep(0.2)
        state = read_state()
        if state is None or holder_is_this_install(state) is False:
            clear_stop_request()
            return "stopped"
    clear_stop_request()
    return "timeout"


# ------------------------------------------------------------ the log
def append_log(msg: str) -> None:
    """Add a line to the service log that the app shows. Never raises."""
    p = log_path()
    line = time.strftime("%Y-%m-%d %H:%M:%S ") + msg.rstrip("\n") + "\n"
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a", encoding="utf-8") as fh:
            fh.write(line)
            size = fh.tell()
        if size > LOG_MAX:
            data = p.read_bytes()[-LOG_MAX // 2:]
            cut = data.find(b"\n")
            tmp = p.with_suffix(".tmp")
            tmp.write_bytes(data[cut + 1:] if cut >= 0 else data)
            os.replace(tmp, p)
    except OSError:
        pass


def tail_log(lines: int = 200) -> list[str]:
    try:
        text = log_path().read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    return text.splitlines()[-lines:]
