# SPDX-License-Identifier: GPL-3.0-or-later
"""Keep the tests away from a ryuoctl service that is running on this machine."""
import atexit
import os
import tempfile

_runtime = tempfile.TemporaryDirectory(prefix="ryuoctl-tests-")
atexit.register(_runtime.cleanup)
os.environ["XDG_RUNTIME_DIR"] = _runtime.name
