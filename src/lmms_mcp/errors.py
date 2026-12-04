"""Errors that the bridge gives to the model.

Each error has a `text` that says what happened, then what to do, then the details.
The server sends `text` to the model as a `ToolError`.
"""

from __future__ import annotations

from typing import Any

# JSON-RPC and control socket error codes (LMMS control protocol 1)
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603
TOO_MANY_CONNECTIONS = -32001
NOT_AUTHENTICATED = -32002
INVALID_TOKEN = -32003
UNSUPPORTED_PROTOCOL = -32004
NOT_FOUND = -32010
BUSY = -32011
NOT_ALLOWED = -32012

# The largest number of names that a path error shows
MAX_NAMES = 50


class BridgeError(Exception):
    """An error that the model can act on. `text` is the full message."""

    def __init__(self, text: str) -> None:
        super().__init__(text)
        self.text = text


class NotRunning(BridgeError):
    def __init__(self) -> None:
        super().__init__(
            "LMMS is not running, or its control socket is off. "
            "Ask the user to start LMMS with --control-socket or turn it on in Settings."
        )


class StoppedUncleanly(BridgeError):
    def __init__(self, pid: int) -> None:
        super().__init__(
            "LMMS stopped without a clean exit. Ask the user to start it again. "
            f"(The connection file names process {pid}, which is not running.)"
        )


class CannotConnect(BridgeError):
    def __init__(self, address: str, reason: str) -> None:
        super().__init__(
            "LMMS is running, but its control socket does not accept a connection. "
            f"Ask the user to restart LMMS. (Socket {address}: {reason})"
        )


class ConnectionDropped(BridgeError):
    def __init__(self, reason: str) -> None:
        super().__init__(
            "The connection to LMMS dropped during this call. "
            "The change may or may not have happened. "
            f"Read the current state before you try again. ({reason})"
        )


class CannotSignIn(BridgeError):
    def __init__(self, message: str) -> None:
        super().__init__(
            "Cannot sign in to LMMS: it does not accept the token in its connection file. "
            f"Ask the user to restart LMMS. (LMMS said: {message})"
        )


class BadConfiguration(BridgeError):
    pass


class LmmsReplyError(BridgeError):
    """LMMS answered a request with an error object."""

    def __init__(self, code: int, message: str, data: dict[str, Any] | None = None) -> None:
        self.code = code
        self.message = message
        self.data = data or {}
        super().__init__(describe(code, message, self.data))

    @property
    def reason(self) -> str | None:
        reason = self.data.get("reason")
        return reason if isinstance(reason, str) else None


def describe(code: int, message: str, data: dict[str, Any]) -> str:
    """Make the text for an error reply from LMMS. The socket's message is always in it."""
    reason = data.get("reason")

    if code == BUSY:
        return (
            "LMMS is busy: a project is loading or a dialog is open. "
            f"Ask the user to close any open dialog in LMMS. (LMMS said: {message})"
        )
    if code == NOT_FOUND and reason == "project_replaced":
        return (
            "The project in LMMS was replaced (New or Open). All handles are invalid. "
            f"Call get_project_summary again. (LMMS said: {message})"
        )
    if code == NOT_FOUND and reason in ("not_found", "wrong_kind"):
        handle = _detail("handle", data.get("handle"))
        return (
            "This object no longer exists (deleted or undone). "
            f"List again to get current handles. (LMMS said: {message}{handle})"
        )
    if code == NOT_FOUND and reason == "path_not_found":
        return (
            f"{message} Use one of the names that exist at this level, or list again. "
            f"Names: {_names(data.get('names'))}"
        )
    if code == INVALID_PARAMS and reason == "ambiguous_path":
        return f"{message} Use a handle or an index. Matches: {_matches(data.get('matches'))}"
    if code in (INVALID_PARAMS, NOT_ALLOWED, NOT_FOUND):
        return message + _extras(data)
    if code == UNSUPPORTED_PROTOCOL:
        supported = data.get("supported")
        return (
            "This bridge needs LMMS control protocol 1; "
            f"LMMS supports {supported if supported is not None else 'another version'}. "
            f"Ask the user to update LMMS or the bridge. (LMMS said: {message})"
        )
    if code == TOO_MANY_CONNECTIONS:
        return (
            "LMMS has too many control connections. "
            f"Ask the user to close other control clients. (LMMS said: {message})"
        )
    return (
        f"LMMS reported an internal error: {message} "
        f"This is probably a bug. (code {code}{_extras(data, sep=', ')})"
    )


def _detail(key: str, value: Any) -> str:
    return f"; {key}: {value}" if value is not None else ""


def _extras(data: dict[str, Any], sep: str = " ") -> str:
    """Show the useful keys of `data` after the message."""
    parts = []
    for key in ("param", "reason", "valid", "options", "min", "max"):
        if key in data:
            parts.append(f"{key}: {_short(data[key])}")
    if not parts:
        return ""
    return f"{sep}({'; '.join(parts)})" if sep == " " else sep + ", ".join(parts)


def _short(value: Any) -> str:
    if isinstance(value, list):
        return _names(value)
    return str(value)


def _names(names: Any) -> str:
    if not isinstance(names, list) or not names:
        return "(none)"
    shown = ", ".join(str(n) for n in names[:MAX_NAMES])
    more = len(names) - MAX_NAMES
    return shown + (f", and {more} more" if more > 0 else "")


def _matches(matches: Any) -> str:
    if not isinstance(matches, list) or not matches:
        return "(none)"
    items = []
    for m in matches:
        if isinstance(m, dict):
            items.append(f"index {m.get('index')} (handle {m.get('handle')})")
        else:
            items.append(str(m))
    return ", ".join(items)
