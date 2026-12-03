# SPDX-License-Identifier: GPL-3.0-or-later
"""Game mode: notice when a game (or other heavy GPU work) runs, so the service eases off.

The signal is the GPU's own busy figure, which the service reads every tick
anyway (amdgpu's gpu_busy_percent, i915/xe and nvidia-smi alike), so detection
costs nothing. It needs no permission either: the Flatpak can't see the host's
processes, so "is Steam running a game" can't be asked directly, and a game
that keeps the GPU busy is the case worth easing off for.

Hysteresis keeps it from flapping: the GPU has to stay busy for a few seconds
to enter game mode, and quiet for longer to leave it, so a loading screen or a
menu doesn't switch it back and forth.
"""

from __future__ import annotations

import time

ENTER_LOAD = 40         # % GPU busy that counts as gaming...
ENTER_AFTER = 5.0       # ...once it has lasted this many seconds
LEAVE_LOAD = 15         # % below which the GPU counts as quiet...
LEAVE_AFTER = 20.0      # ...and game mode ends once that has lasted this long


class GameDetector:
    def __init__(self, enter_load: float = ENTER_LOAD, enter_after: float = ENTER_AFTER,
                 leave_load: float = LEAVE_LOAD, leave_after: float = LEAVE_AFTER):
        self.enter_load, self.enter_after = enter_load, enter_after
        self.leave_load, self.leave_after = leave_load, leave_after
        self.active = False
        self._since: float | None = None      # when the current busy (or quiet) run began

    def update(self, gpu_load: float, now: float | None = None) -> bool:
        """Feed one GPU busy reading (0-100); returns whether game mode is on."""
        now = time.monotonic() if now is None else now
        if not self.active:
            if gpu_load >= self.enter_load:
                self._since = now if self._since is None else self._since
                if now - self._since >= self.enter_after:
                    self.active, self._since = True, None
            else:
                self._since = None
        else:
            if gpu_load < self.leave_load:
                self._since = now if self._since is None else self._since
                if now - self._since >= self.leave_after:
                    self.active, self._since = False, None
            else:
                self._since = None
        return self.active

    def reset(self) -> None:
        self.active, self._since = False, None
