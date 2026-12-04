"""Quiet, cross-platform subprocess launch helpers.

Windows console programs launched from a GUI/service process otherwise receive a
new console window, which can steal focus from the operator.  Use
:func:`windows_no_window_kwargs` on every child process that must run silently;
it is a no-op outside Windows.
"""

from __future__ import annotations

import os
import subprocess
from typing import Any

__all__ = [
    "CREATE_NEW_PROCESS_GROUP",
    "CREATE_NO_WINDOW",
    "windows_no_window_kwargs",
]

# Canonical Win32 values. They are duplicated here because the constants are
# absent from the ``subprocess`` module on POSIX test runners.
CREATE_NO_WINDOW = 0x08000000
CREATE_NEW_PROCESS_GROUP = 0x00000200


def windows_no_window_kwargs(*, new_process_group: bool = False) -> dict[str, Any]:
    """Return ``Popen`` kwargs that keep a Windows child process invisible.

    ``CREATE_NO_WINDOW`` suppresses the transient console window while still
    allowing redirected stdout/stderr.  ``new_process_group`` is added for
    detached workers so an operator can terminate the whole group.
    """

    if os.name != "nt":
        return {}
    flags = getattr(subprocess, "CREATE_NO_WINDOW", CREATE_NO_WINDOW)
    if new_process_group:
        flags |= getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", CREATE_NEW_PROCESS_GROUP)
    return {"creationflags": flags}
