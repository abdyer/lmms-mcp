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

    def __init__(
        self, code: int, message: str, data: dict[str, Any] | None = None, method: str | None = None
    ) -> None:
        self.code = code
        self.message = message
        self.data = data or {}
        self.method = method
        super().__init__(describe(code, message, self.data, method))

    @property
    def reason(self) -> str | None:
        reason = self.data.get("reason")
        return reason if isinstance(reason, str) else None


def describe(code: int, message: str, data: dict[str, Any], method: str | None = None) -> str:
    """Make the text for an error reply from LMMS. The socket's message is always in it.

    `method` is the socket method of the request. Some reasons need a different next step
    for each method.
    """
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
    if code == NOT_FOUND and reason == "wrong_kind":
        return (
            f"{message} Use a handle of the kind that this argument takes "
            f"(a track, clip, knob, effect, mixer channel or rack controller).{_extras(data)}"
        )
    if code == NOT_FOUND and reason == "not_found":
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
        matches = data.get("matches")
        if _knob_matches(matches):
            return (
                f"{message} Use the path with #<n> from this list, as list_params gives it. "
                f"Matches: {_matches(matches)}"
            )
        return f"{message} Use a handle or an index. Matches: {_matches(matches)}"
    if code == INVALID_PARAMS and reason in _NOTE_TEXTS:
        return _note_text(reason, message, data)
    if code == INVALID_PARAMS and reason in _POINT_TEXTS:
        return _point_text(reason, message, data)
    if code == INVALID_PARAMS and reason == "empty_loop":
        return (
            f"The loop end (beat {_beats(data.get('end'))}) must be after the loop begin "
            f"(beat {_beats(data.get('begin'))}). Nothing changed. (LMMS said: {message})"
        )
    if code == INVALID_PARAMS and reason == "unsupported_file_type":
        return (
            f"{message} Nothing changed. The plugin never changes: add a track with one of the "
            f"plugins that load this file, then load it there. This track's plugin loads: "
            f"{_names(data.get('valid'))}. Plugins that load this file: {_names(data.get('plugins'))}"
        )
    if code == INVALID_PARAMS and reason == "unknown_effect":
        return (
            f"{message} Nothing changed. Use a name from find_effects; a LADSPA effect takes only "
            f"ladspa:<file>/<label>. Close names: {_names(data.get('matches'))}"
        )
    if code == INVALID_PARAMS and reason == "unknown_knob":
        return f"{message} Nothing was added. Use one of these knob names: {_names(data.get('names'))}"
    if code == INVALID_PARAMS and reason == "send_exists":
        send = data.get("send", "its path")
        return (
            f"{message} Nothing changed. To change the amount, use set_param on {send}. To make this send "
            f"the only output of the channel, set replace to true.{_extras(data)}"
        )
    if code == INVALID_PARAMS and reason == "out_of_range" and "min_beats" in data:
        return (
            f"{message} Nothing changed. Use a sync length from {data.get('min_beats')} to "
            f"{data.get('max_beats')} beats, or change the tempo first. (param: sync)"
        )
    if code == INVALID_PARAMS and reason == "out_of_range" and _is_range_end(data):
        return (
            f"{message} Nothing changed. Give each end of the link range from {data.get('min')} to "
            f"{data.get('max')} (the knob's limits), or null for the limit.{_extras(data)}"
        )
    if code in (INVALID_PARAMS, NOT_ALLOWED) and (method, reason) in _METHOD_HINTS:
        return f"{message} {_METHOD_HINTS[method, reason]}{_extras(data)}"
    if code in (INVALID_PARAMS, NOT_ALLOWED) and reason in _HINTS:
        return f"{message} {_HINTS[reason]}{_extras(data)}"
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


# Notes errors: the socket gives ticks and MIDI numbers, the model uses beats and note names
_NOTE_TEXTS = {
    "note_not_found": "{entry}: this clip has no note at beat {start} with pitch {pitch}. "
    "Nothing changed. Call get_notes to see the notes.",
    "duplicate_note": "{entry}: another note is at beat {start} with pitch {pitch}. Nothing changed. "
    "Remove that note in the same call, or use another start or pitch.",
}

# Automation point errors: the socket gives ticks, the model uses beats
_POINT_TEXTS = {
    "point_not_found": "{entry}: this clip has no point at beat {start}. Nothing changed. "
    "Call get_automation to see the points.",
    "duplicate_point": "{entry}: another point is at beat {start}. Nothing changed. "
    "Remove that point in the same call, or use another start.",
    "points_out_of_range": "The point at beat {start} is not in the range of the new knob ({min} to {max}). "
    "Nothing changed. Move the point into that range with set_automation first, or link a knob "
    "with the range of the clip.",
}

# A next step for reasons whose socket message says what is wrong, but not what to do
_HINTS = {
    "bad_note": "Nothing changed.",
    "conflicting_params": "Nothing changed. Use two calls.",
    "out_of_range": "Nothing changed. Use a value from min to max.",
    "not_whole": "Nothing changed. Use a whole number.",
    "off_step": "Nothing changed. Give an end that is on the knob's step (min + n x step, see list_params), "
    "or null for the limit.",
    "empty_range": "Nothing changed. min and max of a link must differ. To turn the link upside down, "
    "give min above max.",
    "unknown_kind": 'Nothing was added. Use kind "lfo" or "macro", or omit kind for an LFO.',
    "no_range_on_macro_input": "Nothing changed. The MIDI input of a Macro has no range: omit min and max. "
    'To give a target a range, use set_controller_targets with add {"knob", "min", "max"} on the Macro.',
    "unknown_field": 'Nothing changed. An add entry is a knob, or an object with only "knob", "min" and "max".',
    "not_tempo_sync": "Nothing changed. Only a knob with sync in list_params can sync. Use value.",
    "not_a_note_length": "Nothing changed. Use a length in beats that is a fraction n/d (n and d from 1 to 32), "
    "for example 0.5, 0.75 or 0.3333.",
    "unknown_option": "Nothing changed. Use an option label or its index.",
    "bad_value": "Nothing changed.",
    "wrong_object": "Use an address of the correct kind.",
    "bad_address": "Use a handle or a path from a list tool.",
    "wrong_track_type": "Use a track of the type that the tool names (see list_tracks).",
    "wrong_clip_kind": "Use a clip of the kind that the tool names (see list_clips or list_patterns).",
    "fixed_clip": "Nothing changed. The Pattern Editor has one clip for each pattern on each row.",
    "bad_step": "Nothing changed. Call list_patterns to see the step count.",
    "bad_point": "Nothing changed. Call get_automation to see the range and the points.",
    "target_not_found": "Nothing changed. Call get_automation (for a clip), list_effects (for a Peak "
    "Controller) or list_controllers (for a rack LFO) to see the linked knobs (targets).",
    "range_mismatch": "Nothing changed. One clip controls only knobs with the same range and scale: "
    "use another automation clip for this knob.",
    "unknown_plugin": "Call list_plugins and use a name from it.",
    "no_params": "Nothing changed. Give at least one argument.",
    "not_absolute": "Nothing changed. Give an absolute path.",
    "bad_extension": "Nothing changed. Use a path that ends in .mmp or .mmpz.",
    "folder_not_found": "Nothing changed. Use a folder that exists.",
    "not_a_file": "Nothing changed. Give a path to a file, not a folder.",
    "file_exists": "Ask the user before you replace it.",
    "symlink": "Nothing changed. Give the path of the real file.",
    "write_failed": "The file may not be saved. Ask the user to check the folder and the disk.",
    "no_file": "Ask the user where to save, then give an absolute path.",
    "unsaved_changes": "Nothing changed. Save the song first with save_project. Or ask the user, then give "
    "discard true: the changes are lost.",
    "not_readable": "Nothing changed. Ask the user to check the permissions of the file.",
    "not_a_project": "Nothing changed. The file is damaged, or it is not an LMMS file. Use another file.",
    "not_a_song": "Nothing changed. The file is an LMMS file of another type, for example a preset. "
    "Use a song file (.mmp or .mmpz).",
    "local_plugins": "Nothing changed. Do not try this file again. Tell the user that LMMS refuses it.",
    "plugin_load_failed": "No track was added. Try another plugin.",
    "no_file_support": "Nothing changed. Use a track whose plugin has file_types in list_plugins, "
    "or add one with add_instrument_track.",
    "file_not_found": "Nothing changed. Call find_files to get a path that exists.",
    "bad_file": "Nothing changed. The file is damaged, or its content is not the type its extension says. "
    "Try another file.",
    "load_failed": "The track may have changed: call undo to restore it, then try another file.",
    "nothing_to_undo": "The undo history is empty.",
    "nothing_to_redo": "There is nothing undone to redo.",
    "unsupported_effect": "Nothing changed. Only built-in and LADSPA effects can be added: call find_effects.",
    "effect_load_failed": "Nothing changed, and there is no undo step. Try another effect.",
    "master_channel": "Nothing changed. The master (mixer/0) cannot move, cannot be removed and has no sends.",
    "send_loop": "Nothing changed. Send to a channel that does not send back, for example the master mixer/0.",
    "send_not_found": "Nothing changed. Call list_mixer_channels to see the sends of each channel.",
    "controlled": "Nothing changed. To unlink the knob, use set_controller_targets with remove for a Peak "
    "Controller or a rack LFO, or set_midi_controller with cc null for a MIDI link.",
    "not_midi_controlled": "Nothing changed. Call list_params: \"controller\" says what controls the knob.",
    "not_a_controller": "Nothing changed. Use a Peak Controller effect from list_effects or an LFO from "
    "list_controllers.",
    "already_controlled": "Nothing changed. Ask the user before you set replace to true: the old link is lost "
    "and cannot come back with undo.",
    "already_automated": "Nothing changed.",
    "unsupported_knob": "Nothing changed. A Peak Controller links only number knobs (type float or int), and "
    "no controller links \"Mixer channel\".",
    "no_device_list": "Nothing changed.",
    "unknown_midi_device": "Nothing changed. Use a full name from list_midi_devices, with the same case.",
    "controller_loop": "Nothing changed. Link a knob that is not on this controller, and not on a controller "
    "that controls this one.",
}


# A next step for a reason in one method, where the _HINTS text is wrong for that method
_METHOD_HINTS = {
    ("open_project", "file_not_found"): "Nothing changed. Ask the user for the path of the song file.",
    ("open_project", "load_failed"): "The current song is still open. Ask the user to open the file with "
    "File > Open in LMMS to see the problem.",
}


def _note_text(reason: str, message: str, data: dict[str, Any]) -> str:
    param = data.get("param", "note")
    index = data.get("index")
    entry = f"{param}[{index}]" if index is not None else str(param)
    key = data.get("key")
    pitch = f"{key} ({_note_name(key)})" if isinstance(key, int) else str(key)
    text = _NOTE_TEXTS[reason].format(entry=entry, start=_beats(data.get("start")), pitch=pitch)
    return f"{text} (LMMS said: {message})"


def _point_text(reason: str, message: str, data: dict[str, Any]) -> str:
    param = data.get("param", "point")
    index = data.get("index")
    entry = f"{param}[{index}]" if index is not None else str(param)
    text = _POINT_TEXTS[reason].format(
        entry=entry, start=_beats(data.get("start")), min=data.get("min"), max=data.get("max")
    )
    return f"{text} (LMMS said: {message})"


def _beats(ticks: Any) -> str:
    from .units import to_beats

    return f"{to_beats(ticks):g}" if isinstance(ticks, int | float) else str(ticks)


def _note_name(key: int) -> str:
    from .units import note_name

    return note_name(key) if 0 <= key <= 127 else "?"


def _detail(key: str, value: Any) -> str:
    return f"; {key}: {value}" if value is not None else ""


def _extras(data: dict[str, Any], sep: str = " ") -> str:
    """Show the useful keys of `data` after the message."""
    parts = []
    for key in ("param", "reason", "index", "field", "type", "kind", "kinds", "plugin", "file", "valid", "options",
                "min", "max", "step", "modified", "recovered"):
        if key in data:
            parts.append(f"{key}: {_short(data[key])}")
    if isinstance(data.get("controller"), dict):
        parts.append(f"Controller: {_controller(data['controller'])}")
    if isinstance(data.get("clips"), list):
        parts.append(f"Clips: {_names([c.get('path') if isinstance(c, dict) else c for c in data['clips']])}")
    if not parts:
        return ""
    return f"{sep}({'; '.join(parts)})" if sep == " " else sep + ", ".join(parts)


def _is_range_end(data: dict[str, Any]) -> bool:
    """True for an error on an end of a link range: param min or max, or a field of an add entry."""
    return data.get("param") in ("min", "max") or data.get("field") in ("min", "max")


def _controller(controller: dict[str, Any]) -> str:
    """A Peak Controller shows its path; other controllers show their kind."""
    detail = controller.get("path") or controller.get("kind")
    return f"{controller.get('name')} ({detail})"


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


def _knob_matches(matches: Any) -> bool:
    """Knob matches have a path; track matches have an index."""
    return isinstance(matches, list) and any(isinstance(m, dict) and "path" in m for m in matches)


def _matches(matches: Any) -> str:
    if not isinstance(matches, list) or not matches:
        return "(none)"
    items = []
    for m in matches:
        if isinstance(m, dict) and "path" in m:
            kind = f"knob, handle {m['handle']}" if m.get("handle") else f"group of {m.get('count')} knobs"
            items.append(f"{m['path']} ({kind})")
        elif isinstance(m, dict):
            items.append(f"index {m.get('index')} (handle {m.get('handle')})")
        else:
            items.append(str(m))
    return ", ".join(items)
