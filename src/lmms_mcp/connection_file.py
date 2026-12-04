"""Find and read the connection file that LMMS writes when its control socket listens.

The file is `<runtime folder>/<name>.json`. It holds the socket address and the token.
The runtime folder follows the same rules as `ControlServer::defaultRuntimeFolder()`
in LMMS.
"""

from __future__ import annotations

import json
import os
import re
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from .errors import BadConfiguration, NotRunning

DEFAULT_NAME = "control"
NAME_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,32}")


@dataclass(frozen=True)
class ConnectionInfo:
    socket: str
    token: str
    pid: int
    protocol: int
    lmms: str


def control_name(env: Mapping[str, str] | None = None) -> str:
    """The name from `LMMS_CONTROL`, or the default name."""
    env = os.environ if env is None else env
    name = env.get("LMMS_CONTROL") or DEFAULT_NAME
    if not NAME_PATTERN.fullmatch(name):
        raise BadConfiguration(
            f"LMMS_CONTROL is '{name}', which is not a valid name. "
            "Use 1 to 32 letters, digits, '_' or '-', the same name as in --control-socket=<name>."
        )
    return name


def runtime_folder(env: Mapping[str, str] | None = None, platform: str | None = None) -> Path:
    """The per-user folder where LMMS keeps its control files."""
    env = os.environ if env is None else env
    platform = sys.platform if platform is None else platform
    if platform == "win32":
        app_data = env.get("LOCALAPPDATA")
        if not app_data:
            raise BadConfiguration("LOCALAPPDATA is not set, so the LMMS runtime folder is not known.")
        return Path(app_data) / "LMMS" / "run"
    if platform == "darwin":
        return Path(_temp_path(env)) / "lmms"
    runtime = env.get("XDG_RUNTIME_DIR")
    if runtime:
        return Path(runtime) / "lmms"
    return Path(_temp_path(env)) / f"lmms-{os.getuid()}"


def _temp_path(env: Mapping[str, str]) -> str:
    # The same rule as QDir::tempPath() on Unix
    return os.path.normpath(env.get("TMPDIR") or "/tmp")


def read_connection_file(path: Path) -> ConnectionInfo:
    """Read the connection file. No file means that LMMS is not running."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise NotRunning() from None
    except OSError as exc:
        raise BadConfiguration(f"Cannot read the LMMS connection file {path}: {exc}") from exc
    try:
        data = json.loads(text)
        return ConnectionInfo(
            socket=_field(data, "socket", str),
            token=_field(data, "token", str),
            pid=_field(data, "pid", int),
            protocol=_field(data, "protocol", int),
            lmms=_field(data, "lmms", str),
        )
    except (ValueError, TypeError, KeyError) as exc:
        raise BadConfiguration(
            f"The LMMS connection file {path} is damaged ({exc}). Ask the user to restart LMMS."
        ) from exc


def _field(data: dict, key: str, kind: type):
    value = data[key]
    if not isinstance(value, kind) or isinstance(value, bool):
        raise TypeError(f"'{key}' is not a {kind.__name__}")
    return value


def process_is_alive(pid: int) -> bool:
    """True if a process with this id runs. Never sends a signal."""
    if pid <= 0:
        return False
    if sys.platform == "win32":
        return _windows_process_is_alive(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # It exists, but belongs to another user
    return True


def _windows_process_is_alive(pid: int) -> bool:
    # os.kill() on Windows ends the process, so ask the kernel instead
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel32.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)

    process_query_limited_information = 0x1000
    error_access_denied = 5
    still_active = 259

    handle = kernel32.OpenProcess(process_query_limited_information, False, pid)
    if not handle:
        return ctypes.get_last_error() == error_access_denied
    try:
        code = wintypes.DWORD()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return True
        return code.value == still_active
    finally:
        kernel32.CloseHandle(handle)
