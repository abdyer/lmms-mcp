"""The MCP server: stdio to the model's client, the control socket to LMMS.

There is one tool for each control socket method, with the same name. A tool only
changes units (beats and note names to ticks and MIDI numbers, and back), makes the
error text, and gives the descriptions. All other logic is in LMMS.

Never write to stdout here: stdout carries the MCP messages. Logs go to stderr.
"""

from __future__ import annotations

import logging
import sys
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from typing import Annotated, Any, Literal

from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel, ConfigDict, Field

from . import models
from .errors import BridgeError
from .link import LmmsLink
from .units import TICKS_PER_BEAT, to_key, to_ticks

INSTRUCTIONS = """\
Controls a running LMMS (a music program) through its local control socket. \
The user hears every change live, so make small edits and say what you changed.

Units: positions and lengths are in beats. One beat is one quarter note (in 4/4 a bar \
is 4 beats; get_project_summary gives beats_per_bar). A position goes to the nearest \
1/48 beat, for example 0.25 (a sixteenth note) or 0.3333 (a triplet eighth note). \
A pitch is a MIDI number or a note name: C4 = 60, F#3, Bb2. Note volume is 0 to 200 \
(100 is normal) and pan is -100 (left) to 100 (right). There is no MIDI velocity.

Objects: tracks, clips, effects, mixer channels, rack controllers and knobs have a handle \
and a path (for example tracks/"Bass", \
tracks/"Bass"/knobs/"Volume"). Tools accept either. A handle is \
valid until the project is replaced (New, Open or open_project) or the object is \
deleted or undone; then list again. Index paths change when objects are added or removed. \
Pattern Editor rows are pattern_editor/"Kick"; clip n of a row is pattern n; edit \
its steps with set_steps. \
When names repeat at one level of a knob path, each one has #<n> after the name, \
from 0: "Cutoff frequency"#1.

Effects and mixer: an effect is tracks/"Bass"/effects/"Delay"; a mixer channel is \
mixer/"Drums", and the master is always mixer/0. A send is the knob \
mixer/"Drums"/sends/"Reverb", named "Send to Reverb". Channel knobs are "Volume", \
"Mute", "Solo" and "Effects enabled"; an effect has "Effect enabled" and "Wet/Dry mix". \
Put a track on a channel with set_param on its "Mixer channel" knob and the channel's \
path. Some switches have socket names: "Filter enabled", "Arpeggio enabled", \
"Osc 1 wavetable enabled".

Knobs: do not change a knob with unused: true; it does nothing.

Ducking (sidechain): add_effect "Peak Controller" to the kick track or its mixer \
channel, then set_controller_targets with add: the bass "Volume" or a channel "Volume". \
The knob follows "Base value" + "Modulation amount" x kick level, where 0 to 1 is its \
link range (default: full range; track "Volume" 100 = 0.5). Use a negative "Modulation amount"; "Attack" sets \
how fast the bass comes back. LMMS gives "Base value" while the effect does not measure. \
set_param on a controlled knob is an error.

Controller Rack: an LFO controller is controllers/"Master LFO" (controllers/<n> when names \
repeat), and its knobs are controllers/"Master LFO"/knobs/"Oscillator speed". Use \
list_controllers, add_controller, rename_controller and remove_controller. Link knobs to an \
LFO with set_controller_targets. "Oscillator speed" is the period in \
seconds, not a frequency.

Macro: add_controller kind "macro" gives one knob, "Value" (0 to 1). Link targets \
with set_controller_targets and link ranges. set_midi_controller on "Value" sets its \
own MIDI input (no range), so the APC, set_param and automation move it; the APC must \
pass the value first (pickup), and a clip blocks it. A link on "Value" stops all three. A Macro keeps a saved device that \
is not connected (missing) and connects it when it comes back: ask the user to \
connect it. set_midi_controller on "Value" drops it.

Link range: min and max are the knob values at controller 0 and 1, in the knob's \
units (option names on a knob with options). min above max inverts the link. Set them \
with set_controller_targets (add {"knob", "min", "max"}) or set_midi_controller. \
A second call on a linked knob changes only the range. null puts an end back to the \
knob's limit. replace resets the range.

Tempo sync: a knob with "sync" in list_params can follow the tempo. The sync length \
is in beats (4 = 1 bar, 0.75 = 3/16): set it with set_param sync. Custom n/d in LMMS is \
n/d beats. sync null stops sync, and so does a value. While the song plays, an \
automation clip on the knob wins over sync. A controller link keeps sync, but sync does \
nothing until the link is removed. off_beat_syncs and sync_off_beat show synced knobs \
off the beat.

Automation: a clip with knob links but no points loses its links when the \
project is saved and opened again. A clip holds its last value after its end. \
An automation track with hold false (edit_track) gives its knobs back to the APC in a gap.

MIDI devices: a track plays from a MIDI keyboard or pad controller when \
set_midi_devices gives it an input from list_midi_devices. Each list \
replaces all devices of its direction, so read the track (list_tracks, midi) first. \
Link a hardware knob (a MIDI CC) to an LMMS knob with set_midi_controller. \
driver_error not null: ask the user to restart LMMS.

Files: to play a sample, call find_files, then add_instrument_track with a plugin \
whose needs_file is true, then load_file. \
load_file never changes the plugin: the file type must be in its file_types. \
open_project opens a song: save_project first, or ask the user before discard.

To repeat a loop, use duplicate_clip, not one add call for each copy.

Normal order: get_project_summary, then list_tracks, list_clips, get_notes or \
list_params, then edit. Call list_plugins before add_instrument_track, find_effects \
before add_effect, and list_params before set_param. One edit call is one undo step. \
undo can also undo the user's own edits. \
The add_*_track tools, remove_track, the mixer channel and send tools, \
set_automation_targets, set_controller_targets, set_midi_controller, set_loop, open_project and \
the rack controller tools cannot be undone; ask the user before you remove a track, a mixer \
channel or a rack controller.
"""


@asynccontextmanager
async def lifespan(_server: MCPServer) -> AsyncIterator[LmmsLink]:
    link = LmmsLink()
    try:
        yield link
    finally:
        await link.aclose()


mcp = MCPServer("lmms", instructions=INSTRUCTIONS, lifespan=lifespan)


async def call_lmms(ctx: Context[LmmsLink], method: str, params: Mapping[str, Any] | None = None) -> Any:
    """Call one control socket method. Errors become a `ToolError` that the model can act on."""
    link = ctx.request_context.lifespan_context
    try:
        return await link.call(method, params)
    except BridgeError as exc:
        raise ToolError(exc.text) from exc


def ticks(beats: float, param: str) -> int:
    try:
        return to_ticks(beats, param)
    except BridgeError as exc:
        raise ToolError(exc.text) from exc


def key(pitch: int | str, param: str) -> int:
    try:
        return to_key(pitch, param)
    except BridgeError as exc:
        raise ToolError(exc.text) from exc


# ---------------------------------------------------------------------------
# Annotations and argument types
# ---------------------------------------------------------------------------

READ = ToolAnnotations(read_only_hint=True, open_world_hint=False)
EDIT = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)
IDEMPOTENT_EDIT = ToolAnnotations(
    read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=False
)
DESTRUCTIVE = ToolAnnotations(read_only_hint=False, destructive_hint=True, open_world_hint=False)

TrackArg = Annotated[
    str,
    Field(description='A track handle or path, for example tracks/"Bass", tracks/0 or pattern_editor/"Kick".'),
]
ClipArg = Annotated[
    str,
    Field(
        description='A MIDI clip handle or path, for example tracks/"Bass"/clips/0 (clips in timeline order) '
        'or pattern_editor/"Kick"/clips/0 (clip n is pattern n).'
    ),
]
AutomationClipArg = Annotated[
    str,
    Field(description='An automation clip handle or path, for example tracks/"Filter sweep"/clips/0.'),
]
AnyClipArg = Annotated[
    str,
    Field(description='A clip handle or path of any kind, for example tracks/"Beat"/clips/1 (clips in timeline order).'),
]
Pitch = Annotated[
    int | str,
    Field(description="MIDI number 0-127 or note name, for example 60, C4, F#3 or Bb2 (C4 = 60)."),
]


class NoteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start: Annotated[float, Field(ge=0, description="Beats from the clip start, for example 0 or 1.5.")]
    length: Annotated[float, Field(gt=0, description="Length in beats, for example 0.25 for a sixteenth note.")]
    pitch: Pitch
    volume: Annotated[int, Field(ge=0, le=200, description="0-200, 100 is normal. Default 100.")] = 100
    pan: Annotated[int, Field(ge=-100, le=100, description="-100 left to 100 right. Default 0.")] = 0
    step: Annotated[
        bool, Field(description="true for a Pattern Editor step note, as get_notes gives it. Default false.")
    ] = False


class StepIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    step: Annotated[int, Field(ge=0, description="Step number from 0. In 4/4 one step is a sixteenth note.")]
    pitch: Annotated[
        int | str | None,
        Field(description="Optional MIDI number or note name, for example 60 or C4. Default: the step's pitch now."),
    ] = None
    volume: Annotated[int | None, Field(ge=0, le=200, description="0-200, 100 is normal.")] = None
    pan: Annotated[int | None, Field(ge=-100, le=100, description="-100 left to 100 right.")] = None


class NoteSpot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start: Annotated[float, Field(ge=0, description="Beats from the clip start of the note to remove, for example 2.")]
    pitch: Pitch


# One end of a link range: a value in the knob's own units, an option index or name, or
# true or false on a switch. null puts the end back to the knob's limit.
RangeEnd = bool | int | float | str | None


class LinkEntry(BaseModel):
    # Other fields go to LMMS, which gives the error unknown_field
    model_config = ConfigDict(extra="allow")

    knob: Annotated[str, Field(description='A number knob handle or path, for example tracks/"Bass"/knobs/"Volume".')]
    min: Annotated[
        RangeEnd,
        # No default in the schema: an omitted end and a null end differ (exclude_unset)
        Field(
            default_factory=lambda: None,
            description="Optional. The knob value at controller 0, in the knob's units (an option name or index "
            "on a knob with options). null: the knob's min. Omit to keep it (a new link: the knob's min).",
        ),
    ]
    max: Annotated[
        RangeEnd,
        Field(
            default_factory=lambda: None,
            description="Optional. The knob value at controller 1. null: the knob's max. Omit to keep it "
            "(a new link: the knob's max). min above max turns the link upside down.",
        ),
    ]


class PointIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start: Annotated[float, Field(ge=0, description="Beats from the clip start, for example 0 or 2.5.")]
    value: Annotated[
        float, Field(description="The value in the knob's own units, from min to max of get_automation.")
    ]
    out_value: Annotated[
        float | None,
        Field(description="Optional value just after the point, for a jump. Default: value."),
    ] = None
    in_tan: Annotated[
        float | None,
        Field(description="Optional slope into the point, in stored units per beat. Needs out_tan and cubic."),
    ] = None
    out_tan: Annotated[
        float | None,
        Field(description="Optional slope out of the point, in stored units per beat. Needs in_tan and cubic."),
    ] = None


def points_to_socket(points: list[PointIn], param: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for i, p in enumerate(points):
        point: dict[str, Any] = {"start": ticks(p.start, f"{param}[{i}].start"), "value": p.value}
        if p.out_value is not None:
            point["out_value"] = p.out_value
        # The socket checks that both are there; send what the model gave
        if p.in_tan is not None:
            point["in_tan"] = p.in_tan / TICKS_PER_BEAT
        if p.out_tan is not None:
            point["out_tan"] = p.out_tan / TICKS_PER_BEAT
        out.append(point)
    return out


def notes_to_socket(notes: list[NoteIn], param: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for i, n in enumerate(notes):
        note: dict[str, Any] = {
            "start": ticks(n.start, f"{param}[{i}].start"),
            "length": ticks(n.length, f"{param}[{i}].length"),
            "key": key(n.pitch, f"{param}[{i}].pitch"),
            "volume": n.volume,
            "pan": n.pan,
        }
        if n.step:
            note["step"] = True
        out.append(note)
    return out


def steps_to_socket(steps: list[int | StepIn]) -> list[int | dict[str, int]]:
    out: list[int | dict[str, int]] = []
    for i, s in enumerate(steps):
        if isinstance(s, int):
            out.append(s)
            continue
        step: dict[str, int] = {"step": s.step}
        if s.pitch is not None:
            step["key"] = key(s.pitch, f"on[{i}].pitch")
        if s.volume is not None:
            step["volume"] = s.volume
        if s.pan is not None:
            step["pan"] = s.pan
        out.append(step)
    return out


# ---------------------------------------------------------------------------
# Read tools
# ---------------------------------------------------------------------------


@mcp.tool(annotations=READ)
async def get_project_summary(ctx: Context[LmmsLink]) -> models.ProjectSummary:
    """Get the project: file, tempo, time signature, beats per bar, length, transport, loop, tracks and rack LFOs.

    Call this first. Positions and lengths are in beats (one beat = one quarter note).
    """
    return models.ProjectSummary.from_socket(await call_lmms(ctx, "get_project_summary"))


@mcp.tool(annotations=READ)
async def list_tracks(
    ctx: Context[LmmsLink],
    track: Annotated[
        str | None, Field(description='Optional track handle or path, for example tracks/"Bass". Omit for all.')
    ] = None,
) -> models.TrackList:
    """List the tracks in Song Editor order: type, mute, solo and clip count.

    Instrument tracks also give instrument, volume, pan, mixer channel and effect count;
    sample tracks give volume, pan, mixer channel and effect count.
    Instrument tracks and Pattern Editor rows also give midi: the "Receive MIDI-events"
    and "Send MIDI-events" switches (receive, send), the chosen input and output devices,
    and automatic_input, the device that the track has automatically now (see
    list_midi_devices). A device can be in inputs and in automatic_input.

    To change mute, solo, volume or pan, use list_params and set_param on the track.
    """
    params = {"track": track} if track is not None else {}
    return models.TrackList.model_validate(await call_lmms(ctx, "list_tracks", params))


@mcp.tool(annotations=READ)
async def list_clips(ctx: Context[LmmsLink], track: TrackArg) -> models.ClipList:
    """List the clips of a track in timeline order. Start and length are in beats from the song start."""
    return models.ClipList.from_socket(await call_lmms(ctx, "list_clips", {"track": track}))


@mcp.tool(annotations=READ)
async def get_notes(ctx: Context[LmmsLink], clip: ClipArg) -> models.Notes:
    """Get the notes of a MIDI clip, sorted by start, then pitch. Call this before set_notes.

    Note start is in beats from the clip start; length is in beats.
    """
    return models.Notes.from_socket(await call_lmms(ctx, "get_notes", {"clip": clip}))


@mcp.tool(annotations=READ)
async def get_automation(ctx: Context[LmmsLink], clip: AutomationClipArg) -> models.Automation:
    """Get an automation clip: its progression, tension, value range, linked knobs and points.

    Call this before set_automation. Point start is in beats from the clip start. Values are
    in the units of the first linked knob, from min to max. Tangents (in_tan, out_tan) are
    in stored units per beat. A knob with a log scale stores linear values, so its tangents
    are not in the knob's units. A target with no path is a knob outside the tracks (the tempo).
    """
    return models.Automation.from_socket(await call_lmms(ctx, "get_automation", {"clip": clip}))


@mcp.tool(annotations=READ)
async def list_patterns(
    ctx: Context[LmmsLink],
    pattern: Annotated[
        int | str | None,
        Field(description='Optional pattern number from 0, or a pattern track path such as tracks/"Beat". Omit for all.'),
    ] = None,
) -> models.PatternList:
    """List the patterns and the Pattern Editor rows, with the clip of each row for each pattern.

    A pattern is a pattern track in the Song Editor. Each Pattern Editor row has one clip for
    each pattern: pattern_editor/"Kick"/clips/<pattern>. A clip gives its steps (the step
    count), on (the steps that play) and beat (false if it also has regular notes).
    """
    params = {"pattern": pattern} if pattern is not None else {}
    return models.PatternList.from_socket(await call_lmms(ctx, "list_patterns", params))


@mcp.tool(annotations=READ)
async def list_plugins(ctx: Context[LmmsLink]) -> models.PluginList:
    """List the instrument plugins that can load. Give a plugin `name` to add_instrument_track.

    A plugin with needs_file=true makes no sound until a file is loaded with load_file.
    file_types lists the extensions that load_file accepts for the plugin.
    """
    return models.PluginList.model_validate(await call_lmms(ctx, "list_plugins"))


@mcp.tool(annotations=READ)
async def list_params(
    ctx: Context[LmmsLink],
    target: Annotated[
        str,
        Field(
            description='A track, effect or mixer channel (for example tracks/"Bass", '
            'tracks/"Bass"/effects/"Delay" or mixer/"Drums") gives its own knobs and the groups below it. '
            'A group path (for example tracks/"Bass"/knobs/"Envelopes") gives every knob in it.'
        ),
    ],
) -> models.ParamList:
    """List knobs (parameters) with range, value and display value. Call this before set_param.

    Start with a track, an effect or a mixer channel. For a large plugin, then list one group
    path from `groups`. A knob can also give unit, time_ms (the real time at this value),
    options (names for the values), description and controller. Do not change a knob with
    unused: true. A knob that can sync to the tempo gives sync: the length in beats, or null
    when sync is off. A controlled knob gives link_range: the knob values at controller 0
    (min) and 1 (max), with min_option and max_option on a knob with options. A group
    description says which switch turns the group on.
    """
    return models.ParamList.model_validate(await call_lmms(ctx, "list_params", {"target": target}))


@mcp.tool(annotations=READ)
async def find_files(
    ctx: Context[LmmsLink],
    query: Annotated[
        str | None,
        Field(description="Optional words, for example \"kick 808\". Every word must be in the path; case is ignored."),
    ] = None,
    plugin: Annotated[
        str | None,
        Field(description="Optional plugin name, for example sf2player: only the files it loads. Not with extensions."),
    ] = None,
    extensions: Annotated[
        list[str] | None,
        Field(description='Optional extensions, for example ["wav", "ogg"]. Not with plugin.'),
    ] = None,
    limit: Annotated[int | None, Field(ge=1, le=500, description="Most files to give, 1-500. Default 50.")] = None,
) -> models.FoundFiles:
    """Search the LMMS sample, SoundFont, GIG and preset folders for files that load_file can load.

    Gives paths such as factorysample:drums/kick01.ogg, sorted, ready for load_file.
    It does not list other folders: for a file elsewhere, give its absolute path to load_file.
    """
    params: dict[str, Any] = {}
    if query is not None:
        params["query"] = query
    if plugin is not None:
        params["plugin"] = plugin
    if extensions is not None:
        params["extensions"] = extensions
    if limit is not None:
        params["limit"] = limit
    return models.FoundFiles.model_validate(await call_lmms(ctx, "find_files", params))


# ---------------------------------------------------------------------------
# Edit tools
# ---------------------------------------------------------------------------


@mcp.tool(annotations=EDIT)
async def add_instrument_track(
    ctx: Context[LmmsLink],
    plugin: Annotated[
        str, Field(description="A plugin name or display name from list_plugins, for example tripleoscillator.")
    ],
    name: Annotated[str | None, Field(description="Optional track name. Default: the plugin's display name.")] = None,
    container: Annotated[
        Literal["song", "pattern_editor"],
        Field(description='"song" (default) for the Song Editor, or "pattern_editor" for a Pattern Editor row.'),
    ] = "song",
) -> models.Track:
    """Add an instrument track at the end of the Song Editor or the Pattern Editor. Call list_plugins first.

    A Pattern Editor row gets one clip for each pattern; if there is no pattern, LMMS also
    adds a pattern track. This cannot be undone with undo.
    """
    params = {"plugin": plugin}
    if name is not None:
        params["name"] = name
    if container != "song":
        params["container"] = container
    return models.Track.model_validate(await call_lmms(ctx, "add_instrument_track", params))


@mcp.tool(annotations=IDEMPOTENT_EDIT)
async def rename_track(
    ctx: Context[LmmsLink],
    track: TrackArg,
    name: Annotated[
        str,
        Field(description="The new name, stored as given. It must contain a character that is not a space."),
    ],
) -> models.Track:
    """Rename a track of any kind. One undo step. The handle stays the same; the name path changes.

    Another track can have the same name. Then tracks/"Name" is ambiguous: use the handle or the index.
    """
    return models.Track.model_validate(await call_lmms(ctx, "rename_track", {"track": track, "name": name}))


@mcp.tool(annotations=IDEMPOTENT_EDIT)
async def edit_track(
    ctx: Context[LmmsLink],
    track: TrackArg,
    hold: Annotated[
        bool,
        Field(
            description='"Hold after clip end" of a Song Editor automation track. true: a clip holds its '
            "last value after its end. false: only the clip under the playhead moves its knobs."
        ),
    ],
) -> models.Track:
    """Change the switch "Hold after clip end" of an automation track. One undo step.

    With hold false, in a gap between clips (and after the last clip) the knobs go back to
    their controllers and to their live input, for example a Macro to the APC. A knob keeps
    its last value until something else moves it. Clips in the Pattern Editor always hold:
    a Pattern Editor row gives an error.
    """
    return models.Track.model_validate(await call_lmms(ctx, "edit_track", {"track": track, "hold": hold}))


@mcp.tool(annotations=EDIT)
async def load_file(
    ctx: Context[LmmsLink],
    track: Annotated[
        str,
        Field(description='An instrument track handle or path, for example tracks/"Kick". Its plugin loads the file.'),
    ],
    path: Annotated[
        str,
        Field(
            description="A path from find_files, for example factorysample:drums/kick01.ogg, or an absolute path."
        ),
    ],
) -> models.LoadedFile:
    """Load a sample, SoundFont or other file into the plugin of an instrument track. One undo step.

    Plugins: audiofileprocessor, slicert, sf2player, gigplayer, patman, opulenz, zynaddsubfx.
    The plugin never changes: if it does not take the file type, add a track with a plugin
    that does. Sf2 Player and GIG Player stop all audio while the file loads. After a
    SoundFont, set the "Bank" and "Patch" knobs with set_param (General MIDI numbers for a GM
    font). After undo of a load, the plugin's knob handles are invalid: use paths or list again.
    The load can rename the track to the file name (the result gives the name), and then a
    path with the old name fails: use the track handle after a load.
    """
    return models.LoadedFile.model_validate(await call_lmms(ctx, "load_file", {"track": track, "path": path}))


@mcp.tool(annotations=DESTRUCTIVE)
async def remove_track(ctx: Context[LmmsLink], track: TrackArg) -> models.Removed:
    """Remove a track of any kind (instrument, sample, pattern or automation) and all its clips.

    A pattern_editor/ path removes a Pattern Editor row.
    Ask the user to confirm first. This cannot be undone. Removing a pattern track also
    deletes that pattern's clips in the Pattern Editor. The index paths of later tracks
    move down by one. The result gives the type of the removed track.
    """
    return models.Removed.model_validate(await call_lmms(ctx, "remove_track", {"track": track}))


@mcp.tool(annotations=EDIT)
async def add_midi_clip(
    ctx: Context[LmmsLink],
    track: TrackArg,
    start: Annotated[float, Field(ge=0, description="Beats from the song start, for example 16 for bar 5 in 4/4.")],
    length: Annotated[
        float | None,
        Field(gt=0, description="Optional length in beats, for example 8. Omit to grow by whole bars to fit."),
    ] = None,
) -> models.Clip:
    """Add an empty MIDI clip to an instrument track, then add notes with set_notes. One undo step."""
    params: dict[str, Any] = {"track": track, "start": ticks(start, "start")}
    if length is not None:
        params["length"] = ticks(length, "length")
    return models.Clip.from_socket(await call_lmms(ctx, "add_midi_clip", params))


@mcp.tool(annotations=EDIT)
async def add_pattern_track(
    ctx: Context[LmmsLink],
    name: Annotated[str | None, Field(description='Optional name. Default: "Pattern <n>".')] = None,
) -> models.Track:
    """Add a pattern: a pattern track at the end of the Song Editor. This cannot be undone with undo.

    Each Pattern Editor row gets one empty clip for the new pattern. Edit its steps with
    set_steps, then place it in the song with add_pattern_clip.
    """
    params = {"name": name} if name is not None else {}
    return models.Track.model_validate(await call_lmms(ctx, "add_pattern_track", params))


@mcp.tool(annotations=EDIT)
async def add_pattern_clip(
    ctx: Context[LmmsLink],
    track: Annotated[str, Field(description='A pattern track handle or path, for example tracks/"Beat".')],
    start: Annotated[float, Field(ge=0, description="Beats from the song start, for example 16 for bar 5 in 4/4.")],
    length: Annotated[
        float | None,
        Field(gt=0, description="Optional length in beats. Omit for the length of the pattern."),
    ] = None,
) -> models.Clip:
    """Add a clip to a pattern track, so that its pattern plays at that place in the song. One undo step."""
    params: dict[str, Any] = {"track": track, "start": ticks(start, "start")}
    if length is not None:
        params["length"] = ticks(length, "length")
    return models.Clip.from_socket(await call_lmms(ctx, "add_pattern_clip", params))


@mcp.tool(annotations=IDEMPOTENT_EDIT)
async def set_steps(
    ctx: Context[LmmsLink],
    clip: Annotated[
        str, Field(description='A Pattern Editor clip handle or path, for example pattern_editor/"Kick"/clips/0.')
    ],
    on: Annotated[
        list[int | StepIn] | None,
        Field(description='Steps to turn on, for example [0, 4, {"step": 8, "volume": 60}]. A step that is on gets the new values.'),
    ] = None,
    off: Annotated[list[int] | None, Field(description="Steps to turn off, for example [2, 6].")] = None,
    steps: Annotated[
        int | None,
        Field(gt=0, description="New step count, a whole number of bars (16, 32, ... in 4/4). Fewer steps removes the steps after the end."),
    ] = None,
) -> models.Clip:
    """Turn steps of a Pattern Editor clip on and off, or change its step count. One undo step.

    Steps count from 0; in 4/4 one step is a sixteenth note (0.25 beat). A new step uses the
    default pitch, volume 100 and pan 0. If one entry is wrong, nothing changes.
    """
    params: dict[str, Any] = {"clip": clip}
    if on is not None:
        params["on"] = steps_to_socket(on)
    if off is not None:
        params["off"] = off
    if steps is not None:
        params["steps"] = steps
    return models.Clip.from_socket(await call_lmms(ctx, "set_steps", params))


@mcp.tool(annotations=EDIT)
async def add_automation_track(
    ctx: Context[LmmsLink],
    name: Annotated[
        str | None,
        Field(description='Optional name. It must contain a character that is not a space. Default: "Automation track".'),
    ] = None,
    hold: Annotated[
        bool,
        Field(
            description='"Hold after clip end". true (default): a clip holds its last value after its end. '
            "false: in a gap between clips, the knobs go back to their controllers."
        ),
    ] = True,
) -> models.Track:
    """Add an automation track at the end of the Song Editor. This cannot be undone with undo.

    Then add a clip with add_automation_clip.
    """
    params: dict[str, Any] = {"name": name} if name is not None else {}
    if not hold:
        params["hold"] = False
    return models.Track.model_validate(await call_lmms(ctx, "add_automation_track", params))


@mcp.tool(annotations=EDIT)
async def add_automation_clip(
    ctx: Context[LmmsLink],
    track: Annotated[str, Field(description='An automation track handle or path, for example tracks/"Automation track".')],
    start: Annotated[float, Field(ge=0, description="Beats from the song start, for example 16 for bar 5 in 4/4.")],
    length: Annotated[
        float | None,
        Field(gt=0, description="Optional length in beats, for example 32. Omit to grow with the points."),
    ] = None,
) -> models.Clip:
    """Add an empty automation clip to an automation track in the Song Editor. One undo step.

    Then link knobs with set_automation_targets and add points with set_automation.
    """
    params: dict[str, Any] = {"track": track, "start": ticks(start, "start")}
    if length is not None:
        params["length"] = ticks(length, "length")
    return models.Clip.from_socket(await call_lmms(ctx, "add_automation_clip", params))


@mcp.tool(annotations=DESTRUCTIVE)
async def set_automation(
    ctx: Context[LmmsLink],
    clip: AutomationClipArg,
    replace: Annotated[
        list[PointIn] | None,
        Field(
            description="All the points of the clip; every other point goes. [] clears the clip, and then "
            "the clip loses its knob links on save and load."
        ),
    ] = None,
    add: Annotated[
        list[PointIn] | None,
        Field(description='Points to add, for example [{"start": 0, "value": 20}, {"start": 4, "value": 180}]. Not with replace.'),
    ] = None,
    remove: Annotated[
        list[float] | None,
        Field(description="Starts in beats of the points to remove, for example [2, 4.5]. Not with replace."),
    ] = None,
    progression: Annotated[
        Literal["discrete", "linear", "cubic"] | None,
        Field(description="Optional: discrete (steps), linear, or cubic (smooth; needed for tangents)."),
    ] = None,
    tension: Annotated[
        float | None, Field(ge=0, le=1, description="Optional tension of a cubic curve, 0 to 1.")
    ] = None,
) -> models.AutomationChanged:
    """Change the points, progression or tension of an automation clip. One undo step.

    Give `replace`, or `add` and/or `remove`. Removes happen before adds, so to change a
    point, remove it and add it in one call. Values are in the knob's own units (see
    get_automation). Tangents need progression "cubic" and are in stored units per beat;
    a knob with a log scale stores linear values. If one entry is wrong, nothing changes.
    """
    params: dict[str, Any] = {"clip": clip}
    if replace is not None:
        params["replace"] = points_to_socket(replace, "replace")
    if add is not None:
        params["add"] = points_to_socket(add, "add")
    if remove is not None:
        params["remove"] = [ticks(start, f"remove[{i}]") for i, start in enumerate(remove)]
    if progression is not None:
        params["progression"] = progression
    if tension is not None:
        params["tension"] = tension
    return models.AutomationChanged.from_socket(await call_lmms(ctx, "set_automation", params))


@mcp.tool(annotations=EDIT)
async def set_automation_targets(
    ctx: Context[LmmsLink],
    clip: AutomationClipArg,
    add: Annotated[
        list[str] | None,
        Field(description='Knob handles or paths from list_params to link, for example [\'tracks/"Bass"/knobs/"Volume"\'].'),
    ] = None,
    remove: Annotated[
        list[str] | None,
        Field(description="Knob handles or paths to unlink, as get_automation gives them in targets."),
    ] = None,
) -> models.AutomationTargets:
    """Link knobs to an automation clip, or unlink them. This cannot be undone with undo.

    Give at least one of add and remove. Removes happen before adds. All knobs of one clip
    must have the same range and scale. A link to a clip with no points adds a point at 0
    with the knob's value. An unlink of the last knob moves the points into the range 0 to 1.
    If one entry is wrong, nothing changes.
    """
    params: dict[str, Any] = {"clip": clip}
    if add is not None:
        params["add"] = add
    if remove is not None:
        params["remove"] = remove
    return models.AutomationTargets.from_socket(await call_lmms(ctx, "set_automation_targets", params))


@mcp.tool(annotations=IDEMPOTENT_EDIT)
async def edit_clip(
    ctx: Context[LmmsLink],
    clip: AnyClipArg,
    start: Annotated[
        float | None, Field(ge=0, description="New start in beats from the song start, for example 16.")
    ] = None,
    length: Annotated[
        float | None,
        Field(gt=0, description="New length in beats, for example 8. The clip then stops growing to fit its notes."),
    ] = None,
    name: Annotated[str | None, Field(description="New clip name. An empty name is allowed.")] = None,
    muted: Annotated[bool | None, Field(description="true mutes the clip, false unmutes it.")] = None,
) -> models.Clip:
    """Move, resize, rename or mute a clip of any kind. One undo step.

    A Pattern Editor clip takes only a name or a mute. Give at least one of start, length, name and muted. The handle stays the same; after a
    move the index path can change, and the result gives the new one. If one argument is
    wrong, nothing changes.
    """
    params: dict[str, Any] = {"clip": clip}
    if start is not None:
        params["start"] = ticks(start, "start")
    if length is not None:
        params["length"] = ticks(length, "length")
    if name is not None:
        params["name"] = name
    if muted is not None:
        params["muted"] = muted
    return models.Clip.from_socket(await call_lmms(ctx, "edit_clip", params))


@mcp.tool(annotations=DESTRUCTIVE)
async def remove_clip(ctx: Context[LmmsLink], clip: AnyClipArg) -> models.RemovedClip:
    """Remove a clip of any kind from the Song Editor, with its notes. One undo step.

    A Pattern Editor clip cannot be removed: clear it with set_notes and replace [].
    The index paths of later clips on the track move down by one. After undo the clip is
    back, but the clips of that track have new handles: call list_clips again.
    """
    return models.RemovedClip.from_socket(await call_lmms(ctx, "remove_clip", {"clip": clip}))


@mcp.tool(annotations=EDIT)
async def duplicate_clip(
    ctx: Context[LmmsLink],
    clip: AnyClipArg,
    count: Annotated[int, Field(ge=1, le=256, description="The number of copies, 1 to 256.")] = 1,
    start: Annotated[
        float | None,
        Field(ge=0, description="Optional start of the first copy in beats. Omit to start at the end of the clip."),
    ] = None,
    track: Annotated[
        str | None,
        Field(
            description="Optional track handle or path for the copies. It must take the clip kind "
            "(MIDI: instrument track, Pattern: pattern track). Default: the track of the clip."
        ),
    ] = None,
) -> models.ClipsDuplicated:
    """Copies a Song Editor clip `count` times, end to end. One undo step. A Pattern Editor cell cannot be copied: copy the Pattern clip.

    Use it to repeat a loop. Copy n starts at start + n x the clip length. Each copy is a
    full copy, with its notes or points. `overlaps` lists the clips that a copy overlaps;
    LMMS does not remove them. After undo or redo the clip handles of that track are
    stale: call list_clips again.
    """
    params: dict[str, Any] = {"clip": clip, "count": count}
    if start is not None:
        params["start"] = ticks(start, "start")
    if track is not None:
        params["track"] = track
    return models.ClipsDuplicated.from_socket(await call_lmms(ctx, "duplicate_clip", params))


@mcp.tool(annotations=DESTRUCTIVE)
async def set_notes(
    ctx: Context[LmmsLink],
    clip: ClipArg,
    replace: Annotated[
        list[NoteIn] | None,
        Field(description="All the notes of the clip; every other note goes. [] clears the clip."),
    ] = None,
    add: Annotated[
        list[NoteIn] | None,
        Field(description='Notes to add, for example [{"start": 0, "length": 1, "pitch": "C4"}]. Not with replace.'),
    ] = None,
    remove: Annotated[
        list[NoteSpot] | None,
        Field(description='Notes to remove by start and pitch, for example [{"start": 0, "pitch": 60}]. Not with replace.'),
    ] = None,
) -> models.NotesChanged:
    """Change the notes of a MIDI clip: give `replace`, or `add` and/or `remove`. One undo step.

    Removes happen before adds, so to move or resize a note, remove it and add it in one call.
    If one entry is wrong, nothing changes.
    """
    params: dict[str, Any] = {"clip": clip}
    if replace is not None:
        params["replace"] = notes_to_socket(replace, "replace")
    if add is not None:
        params["add"] = notes_to_socket(add, "add")
    if remove is not None:
        params["remove"] = [
            {"start": ticks(s.start, f"remove[{i}].start"), "key": key(s.pitch, f"remove[{i}].pitch")}
            for i, s in enumerate(remove)
        ]
    return models.NotesChanged.from_socket(await call_lmms(ctx, "set_notes", params))


# A default that is not null: set_param sends sync only when the model gives it, also as null
_OMITTED: Any = object()


@mcp.tool(annotations=IDEMPOTENT_EDIT)
async def set_param(
    ctx: Context[LmmsLink],
    knob: Annotated[
        str, Field(description='A knob handle or path from list_params, for example tracks/"Bass"/knobs/"Volume".')
    ],
    value: Annotated[
        bool | int | float | str | None,
        Field(
            default=None,
            description="A number from min to max, true or false for a bool, an option index or option name "
            'from options, or for "Mixer channel" a mixer channel path or handle such as mixer/"Drums". '
            "Give value or sync, not both."
        ),
    ],
    sync: Annotated[
        float | None,
        Field(
            default_factory=lambda: _OMITTED,
            description="Only for a knob with sync in list_params: the sync length in beats, for example 4 (1 bar), "
            "1 (1/4), 0.75 (3/16) or 0.3333 (1/3 beat). null stops sync and keeps the value.",
        ),
    ],
) -> models.Knob:
    """Set one knob to a value in its own units (see min, max and options from list_params), or set its tempo sync. One undo step.

    A value out of range is an error; it is not clamped. A knob with options takes an
    option name or its number. "Mixer channel" takes a number or a mixer channel path.
    A knob that a controller controls gives an error: change the controller instead.
    Do not change an unused knob.
    "Solo" of a mixer channel gives changed_channels: the other channels whose mute changed.
    A value on a synced knob stops sync: sync_stopped gives the old length.
    A sync on an LFO speed sets its multiplier to x1: multiplier_reset is then true.
    """
    params: dict[str, Any] = {"knob": knob}
    if value is not None:
        params["value"] = value
    if sync is not _OMITTED:
        params["sync"] = sync
    return models.Knob.model_validate(await call_lmms(ctx, "set_param", params))


@mcp.tool(annotations=IDEMPOTENT_EDIT)
async def set_tempo(
    ctx: Context[LmmsLink],
    bpm: Annotated[int, Field(description="Beats per minute, a whole number from 10 to 999, for example 120.")],
) -> models.Tempo:
    """Set the song tempo. One undo step.

    Synced knobs follow the tempo. off_beat_syncs gives the paths of the synced knobs that are
    not on the beat after the change (see sync_off_beat in list_params).
    """
    return models.Tempo.model_validate(await call_lmms(ctx, "set_tempo", {"bpm": bpm}))


@mcp.tool(annotations=IDEMPOTENT_EDIT)
async def transport(
    ctx: Context[LmmsLink],
    action: Annotated[
        Literal["play", "pause", "stop", "seek"],
        Field(description="play (or resume), pause, stop, or seek to a position."),
    ],
    position: Annotated[
        float | None,
        Field(ge=0, description="Beats from the song start, for example 16. Required for seek; play seeks first."),
    ] = None,
) -> models.Transport:
    """Play, pause, stop or seek the Song Editor. The same action twice has no extra effect. No undo step."""
    params: dict[str, Any] = {"action": action}
    if position is not None:
        params["position"] = ticks(position, "position")
    return models.Transport.from_socket(await call_lmms(ctx, "transport", params))


@mcp.tool(annotations=EDIT)
async def set_loop(
    ctx: Context[LmmsLink],
    enabled: Annotated[bool | None, Field(description="true turns the loop on, false turns it off.")] = None,
    begin: Annotated[float | None, Field(ge=0, description="Loop start in beats from the song start, for example 0.")] = None,
    end: Annotated[float | None, Field(ge=0, description="Loop end in beats, after begin, for example 16.")] = None,
) -> models.Loop:
    """Change the Song Editor loop. Give at least one argument. This cannot be undone with undo."""
    params: dict[str, Any] = {}
    if enabled is not None:
        params["enabled"] = enabled
    if begin is not None:
        params["begin"] = ticks(begin, "begin")
    if end is not None:
        params["end"] = ticks(end, "end")
    return models.Loop.from_socket(await call_lmms(ctx, "set_loop", params))


@mcp.tool(annotations=EDIT)
async def undo(ctx: Context[LmmsLink]) -> models.Undone:
    """Undo the most recent change in LMMS, like Edit > Undo. It can be the user's own edit.

    List again to see the result.
    """
    await call_lmms(ctx, "undo")
    return models.Undone()


@mcp.tool(annotations=EDIT)
async def redo(ctx: Context[LmmsLink]) -> models.Redone:
    """Redo the most recently undone change in LMMS, like Edit > Redo. List again to see the result."""
    await call_lmms(ctx, "redo")
    return models.Redone()


@mcp.tool(annotations=EDIT)
async def save_project(
    ctx: Context[LmmsLink],
    path: Annotated[
        str | None,
        Field(description="Optional absolute path ending in .mmp or .mmpz, for Save As. Omit to save to the current file."),
    ] = None,
    overwrite: Annotated[
        bool, Field(description="true replaces an existing file that is not the current project file.")
    ] = False,
) -> models.Saved:
    """Save the project, like File > Save, or like Save As when you give `path`. It never opens a dialog."""
    params: dict[str, Any] = {}
    if path is not None:
        params["path"] = path
    if overwrite:
        params["overwrite"] = True
    return models.Saved.model_validate(await call_lmms(ctx, "save_project", params))


@mcp.tool(annotations=DESTRUCTIVE)
async def open_project(
    ctx: Context[LmmsLink],
    path: Annotated[str, Field(description="Absolute path of a song file that ends in .mmp or .mmpz.")],
    discard: Annotated[
        bool,
        Field(
            description="true opens the song also when the current song has unsaved changes. The changes are "
            "lost. Ask the user first."
        ),
    ] = False,
) -> models.Opened:
    """Open a song file, like File > Open. It replaces the current song and never opens a dialog.

    When the current song has unsaved changes, LMMS refuses. A song that LMMS recovered after a
    crash also has unsaved changes. Save first with save_project, or ask the user and then give
    discard true. The open stops playback. It cannot be undone.

    After the open, all old handles are invalid: call get_project_summary and list_tracks again.
    load_errors lists the problems of the load, for example missing plugins or samples.
    """
    params: dict[str, Any] = {"path": path}
    if discard:
        params["discard"] = True
    return models.Opened.model_validate(await call_lmms(ctx, "open_project", params))


# ---------------------------------------------------------------------------
# Effects
# ---------------------------------------------------------------------------

ChainOwnerArg = Annotated[
    str,
    Field(
        description='An instrument track, a sample track or a mixer channel: a handle or a path, for example '
        'tracks/"Bass", mixer/"Drums" or mixer/0 (the master).'
    ),
]
EffectArg = Annotated[
    str,
    Field(description='An effect handle or path from list_effects, for example tracks/"Bass"/effects/"Delay".'),
]


@mcp.tool(annotations=READ)
async def find_effects(
    ctx: Context[LmmsLink],
    query: Annotated[
        str | None,
        Field(
            description='Optional words, for example "echo stereo". Every word must be in the name, display name '
            "or description; case is ignored. Omit for the built-in effects only."
        ),
    ] = None,
    limit: Annotated[int | None, Field(ge=1, le=500, description="Most effects to give, 1-500. Default 50.")] = None,
) -> models.FoundEffects:
    """Search the effect plugins that add_effect can add: built-in effects first, then LADSPA effects.

    Give an effect `name` to add_effect. A LADSPA name has the form ladspa:<file>/<label>, for
    example ladspa:tap_echo/tap_stereo_echo. ladspa_count is the number of LADSPA effects
    that a query can find. LV2 and VST effects cannot be added.
    """
    params: dict[str, Any] = {}
    if query is not None:
        params["query"] = query
    if limit is not None:
        params["limit"] = limit
    return models.FoundEffects.model_validate(await call_lmms(ctx, "find_effects", params))


@mcp.tool(annotations=READ)
async def list_effects(ctx: Context[LmmsLink], target: ChainOwnerArg) -> models.EffectList:
    """List the effects of a track or a mixer channel, in the order in which they run.

    `enabled` is the switch of the whole chain. Bypass one effect with set_param on its
    "Effect enabled" knob, and turn the chain off with the "Effects enabled" knob of its
    owner. list_params on an effect gives its knobs. A Peak Controller gives the knobs it
    controls in `targets`, each with the range of its link (min and max). A missing effect
    (kind "missing") has no knobs.
    """
    return models.EffectList.model_validate(await call_lmms(ctx, "list_effects", {"target": target}))


@mcp.tool(annotations=EDIT)
async def add_effect(
    ctx: Context[LmmsLink],
    target: ChainOwnerArg,
    plugin: Annotated[
        str,
        Field(
            description="A name from find_effects: a built-in name or display name (for example delay), "
            "or ladspa:<file>/<label> (for example ladspa:tap_echo/tap_stereo_echo)."
        ),
    ],
    position: Annotated[
        int | None,
        Field(ge=0, description="Optional place in the chain after the add, from 0. Default: the end."),
    ] = None,
) -> models.Effect:
    """Add an effect to a track or a mixer channel, and turn its chain on. One undo step.

    Call find_effects first. A LADSPA effect takes only its name ladspa:<file>/<label>.
    LV2 and VST effects cannot be added. list_params on the new effect gives its knobs.
    """
    params: dict[str, Any] = {"target": target, "plugin": plugin}
    if position is not None:
        params["position"] = position
    return models.Effect.model_validate(await call_lmms(ctx, "add_effect", params))


@mcp.tool(annotations=DESTRUCTIVE)
async def remove_effect(ctx: Context[LmmsLink], effect: EffectArg) -> models.EffectRemoved:
    """Remove an effect with its settings. One undo step.

    The index paths of later effects in the chain move down by one. For a Peak Controller,
    `targets` gives the links that the removal cut; undo makes them again.
    """
    return models.EffectRemoved.model_validate(await call_lmms(ctx, "remove_effect", {"effect": effect}))


@mcp.tool(annotations=IDEMPOTENT_EDIT)
async def move_effect(
    ctx: Context[LmmsLink],
    effect: EffectArg,
    position: Annotated[int, Field(ge=0, description="The place in the chain after the move, from 0.")],
) -> models.Effect:
    """Move an effect to another place in its own chain. One undo step; none if the place is the same."""
    return models.Effect.model_validate(
        await call_lmms(ctx, "move_effect", {"effect": effect, "position": position})
    )


@mcp.tool(annotations=EDIT)
async def set_controller_targets(
    ctx: Context[LmmsLink],
    controller: Annotated[
        str,
        Field(
            description='A Peak Controller effect or a rack controller (LFO or Macro): a handle or a path, for '
            'example mixer/"Kick"/effects/"Peak Controller" or controllers/"Master LFO".'
        ),
    ],
    add: Annotated[
        list[str | LinkEntry] | None,
        Field(description='Number knobs to link: a handle or a path, for example tracks/"Bass"/knobs/"Volume", '
              'or {"knob", "min", "max"} to link it over a range. On a knob that is linked to this controller, '
              "an entry with min or max changes only the range."),
    ] = None,
    remove: Annotated[
        list[str] | None,
        Field(description="Knob handles or paths to unlink, as list_effects or list_controllers gives them in targets."),
    ] = None,
    replace: Annotated[
        bool,
        Field(description="true takes over a knob that another controller controls. Ask the user first. Default false."),
    ] = False,
) -> models.ControllerTargets:
    """Link knobs to a Peak Controller effect or a rack LFO, or unlink them. This cannot be undone with undo.

    Give at least one of add and remove. Removes happen before adds. Only number knobs; the
    "Oscillator waveform" and "Frequency Multiplier" knobs of an LFO are whole-number knobs
    here, so they can be targets. Not a knob of the same controller, not a link that makes a
    loop, and not a knob with automation. A knob that another controller (for example a MIDI
    knob of the user) controls needs replace: ask the user first, because the old link is
    lost. After an unlink, the knob goes back to its old value. If one entry is wrong,
    nothing changes.

    Range: min and max are the knob values at controller 0 and 1, on the knob's step. min
    above max inverts the link. ranged counts links that got a new range; replaced gives the
    old range.
    """
    params: dict[str, Any] = {"controller": controller}
    if add is not None:
        params["add"] = [e if isinstance(e, str) else e.model_dump(exclude_unset=True) for e in add]
    if remove is not None:
        params["remove"] = remove
    if replace:
        params["replace"] = True
    return models.ControllerTargets.model_validate(await call_lmms(ctx, "set_controller_targets", params))


@mcp.tool(annotations=EDIT)
async def set_midi_controller(
    ctx: Context[LmmsLink],
    knob: Annotated[
        str, Field(description='A knob handle or path from list_params, for example tracks/"Bass"/knobs/"Volume".')
    ],
    cc: Annotated[
        int | None,
        Field(ge=0, le=127, description="The MIDI control change number (CC) of the hardware knob, 0 to 127. "
              "null removes the MIDI link of the knob."),
    ],
    channel: Annotated[
        int | None,
        Field(default=None, ge=0, le=16, description="Optional. The MIDI channel, 1 to 16. 0 or omitted: all channels."),
    ],
    device: Annotated[
        str | None,
        Field(default=None, description="Optional. One input device, by full name from list_midi_devices. Omit to "
              "receive from all inputs."),
    ],
    replace: Annotated[
        bool,
        Field(default=False, description="true takes over a knob that another controller controls, also another "
              "MIDI link. Ask the user first, unless the user asked for this remap. Default false."),
    ],
    min: Annotated[
        RangeEnd,
        Field(default_factory=lambda: _OMITTED,
              description="Optional. The knob value at hardware 0, in the knob's units (an option name or index on "
              "a knob with options, true or false on a switch). null: the knob's min. Omit to keep it."),
    ],
    max: Annotated[
        RangeEnd,
        Field(default_factory=lambda: _OMITTED,
              description="Optional. The knob value at hardware 127. null: the knob's max. Omit to keep it. "
              "min above max turns the link upside down."),
    ],
) -> models.MidiLink:
    """Link a knob to a knob or fader of a MIDI controller (a CC), or remove that link. This cannot be undone with undo.

    This is "Connect to controller" in LMMS. The knob keeps its value until the hardware
    knob first moves, then it follows the hardware over its full range (list_params gives
    min and max), or from min to max of this call. Each end must be on the knob's step; min
    above max turns the link upside down (on a switch: min true, max false). A second call
    with the same cc and channel on the knob changes only the range (replaced is null). The
    song saves the link. A knob with automation is refused, and so is "Mixer channel". If
    anything is wrong, nothing changes.

    Macro: on a Macro "Value", this sets the Macro's own MIDI input and makes no link (via:
    macro_input; midi: the new input; replaced: the old one). There is no min or max: link
    ranges go on the Macro targets. cc null removes the input.

    APC Key 25 (first model): knobs 1 to 8 send CC 48 to 55 on channel 1.
    """
    params: dict[str, Any] = {"knob": knob, "cc": cc}
    if channel is not None:
        params["channel"] = channel
    if device is not None:
        params["device"] = device
    if replace:
        params["replace"] = True
    if min is not _OMITTED:
        params["min"] = min
    if max is not _OMITTED:
        params["max"] = max
    return models.MidiLink.model_validate(await call_lmms(ctx, "set_midi_controller", params))


# ---------------------------------------------------------------------------
# Controller Rack
# ---------------------------------------------------------------------------

RackControllerArg = Annotated[
    str,
    Field(description='A rack controller (LFO or Macro) handle or path, for example controllers/"Master LFO" or '
          'controllers/0.'),
]


@mcp.tool(annotations=READ)
async def list_controllers(
    ctx: Context[LmmsLink],
    controller: Annotated[
        str | None,
        Field(description='Optional rack controller handle or path, for example controllers/"Master LFO". Omit '
              "for all."),
    ] = None,
) -> models.RackControllerList:
    """List the LFO and Macro controllers of the Controller Rack, with their knob values and the knobs they control.

    `kind` is "lfo" or "macro". A Macro has one knob, "Value" (0 to 1), and `midi`: its MIDI
    input (cc, channel, inputs) or null. `missing` (only when not empty) lists saved input
    devices that are not connected: the Macro connects each one when it comes back, so ask
    the user to connect it. An LFO gives six knobs by name: "Base value", "Oscillator speed" (the period in
    seconds, not a frequency), "Oscillator amount", "Oscillator phase", "Oscillator
    waveform" and "Frequency Multiplier" (option names). Change a knob with set_param on
    controllers/"Name"/knobs/"Knob name"; list_params on the LFO gives the ranges. Each
    entry of `targets` gives the range of its link (min and max). Other kinds of rack
    controller are not listed. `index` and controllers/<n> count LFOs and Macros.
    """
    params = {"controller": controller} if controller is not None else {}
    return models.RackControllerList.model_validate(await call_lmms(ctx, "list_controllers", params))


@mcp.tool(annotations=EDIT)
async def add_controller(
    ctx: Context[LmmsLink],
    name: Annotated[
        str,
        Field(description='The controller name, for example "Master LFO". It must contain a character that is '
              "not a space."),
    ],
    knobs: Annotated[
        dict[str, bool | int | float | str] | None,
        Field(
            description='Optional start values by knob name, with the set_param rules, for example '
            '{"Oscillator speed": 8, "Oscillator waveform": "Triangle"}, or {"Value": 0.5} on a Macro. '
            "Default: the LMMS values."
        ),
    ] = None,
    kind: Annotated[
        str | None,
        Field(description='Optional. "lfo" (default) or "macro". A Macro has one knob, "Value" (0 to 1).'),
    ] = None,
) -> models.RackController:
    """Add an LFO or Macro controller at the end of the Controller Rack. This cannot be undone with undo.

    The knobs get their values before the controller starts, so it never runs with the
    defaults. If one value is wrong, nothing is added. Another controller can have the same
    name: then use the handle or controllers/<n>. Then link knobs with
    set_controller_targets. A Macro holds one value, "Value", that set_param, an automation
    clip and its MIDI input (set_midi_controller on "Value") can move.
    """
    params: dict[str, Any] = {"name": name}
    if kind is not None:
        params["kind"] = kind
    if knobs is not None:
        params["knobs"] = knobs
    return models.RackController.model_validate(await call_lmms(ctx, "add_controller", params))


@mcp.tool(annotations=IDEMPOTENT_EDIT)
async def rename_controller(
    ctx: Context[LmmsLink],
    controller: RackControllerArg,
    name: Annotated[str, Field(description="The new name. It must contain a character that is not a space.")],
) -> models.RenamedRackController:
    """Rename an LFO or Macro controller of the Controller Rack. This cannot be undone with undo; the result gives old_name.

    The handle stays the same; the name path changes.
    """
    return models.RenamedRackController.model_validate(
        await call_lmms(ctx, "rename_controller", {"controller": controller, "name": name})
    )


@mcp.tool(annotations=DESTRUCTIVE)
async def remove_controller(ctx: Context[LmmsLink], controller: RackControllerArg) -> models.RackControllerRemoved:
    """Remove an LFO or Macro controller from the Controller Rack. Ask the user to confirm first: this cannot be undone; the links are cut.

    Each knob that it controlled goes back to its own value; `targets` lists them, so you
    can link them again. automation_to_check lists the automation clips of its knobs: they
    keep their points but control nothing now. Later index paths move down by one.
    """
    return models.RackControllerRemoved.model_validate(
        await call_lmms(ctx, "remove_controller", {"controller": controller})
    )


# ---------------------------------------------------------------------------
# MIDI devices
# ---------------------------------------------------------------------------


@mcp.tool(annotations=READ)
async def list_midi_devices(ctx: Context[LmmsLink]) -> models.MidiDevices:
    """List the MIDI input and output devices that LMMS knows, by their full names.

    The list comes from the MIDI driver when LMMS starts. A device that is connected
    later is not in it, and a listed device is possibly not connected now: ask the user
    to connect the device, then restart LMMS. driver_error not null: the driver cannot
    work (no devices); ask the user to restart LMMS. On macOS, a device whose name is not ASCII
    is in the list, but its notes do not arrive.

    automatic: true marks the input that LMMS gives to the track whose piano has the
    focus (Settings > MIDI). That track also plays from this device, so a device choice
    of this input on another track can give two sounds. To prevent it, give the other
    tracks another "Input channel", or ask the user to change that setting. No tool
    changes it.

    has_device_list: false means a driver with no device list (for example JACK or ALSA
    Raw). Then a track gets all MIDI inputs: use set_param on its "Receive MIDI-events"
    and "Input channel" knobs.
    """
    return models.MidiDevices.model_validate(await call_lmms(ctx, "list_midi_devices"))


@mcp.tool(annotations=IDEMPOTENT_EDIT)
async def set_midi_devices(
    ctx: Context[LmmsLink],
    track: TrackArg,
    inputs: Annotated[
        list[str] | None,
        Field(
            description="Optional. All input devices of the track, by full name from list_midi_devices, "
            "for example ['APC Key 25:APC Key 25']. It replaces the inputs that the track has. "
            "[] removes all. Omit to keep the inputs."
        ),
    ] = None,
    outputs: Annotated[
        list[str] | None,
        Field(
            description="Optional. All output devices of the track, as for inputs. Omit to keep the outputs."
        ),
    ] = None,
) -> models.Track:
    """Choose the MIDI input and output devices of an instrument track or a Pattern Editor row. One undo step.

    Each list replaces the full set of its direction: call list_tracks first to keep the
    other devices. [] removes all and leaves the switch on. Remove devices with this tool,
    not with the switch: a switch that goes off forgets the devices, and undo does not
    bring them back. If one name is wrong, nothing changes. The song saves the choices,
    but a device that is absent when a song loads is lost at the next save: connect
    devices before LMMS starts.

    Pad recipe: 1. list_midi_devices. 2. This tool with the pad track and that input.
    3. list_params on the track one time, then set_param on "Input channel", "Base
    velocity", and "First note", "Last note" and "Base note" (all three the pad note).
    APC Key 25 (first model): pads send notes 0 to 39 on channel 1, keys on channel 2.
    A pad always sends velocity 127, so set "Base velocity" to 127.
    """
    params: dict[str, Any] = {"track": track}
    if inputs is not None:
        params["inputs"] = inputs
    if outputs is not None:
        params["outputs"] = outputs
    return models.Track.model_validate(await call_lmms(ctx, "set_midi_devices", params))


# ---------------------------------------------------------------------------
# Mixer
# ---------------------------------------------------------------------------

ChannelArg = Annotated[
    str,
    Field(description='A mixer channel handle or path, for example mixer/"Drums", mixer/1 or mixer/0 (the master).'),
]


@mcp.tool(annotations=READ)
async def list_mixer_channels(
    ctx: Context[LmmsLink],
    channel: Annotated[
        str | None, Field(description='Optional mixer channel handle or path, for example mixer/"Drums". Omit for all.')
    ] = None,
) -> models.MixerChannelList:
    """List the mixer channels in mixer order, with volume, mute, solo, sends and the tracks on each.

    Channel 0 is the master. `volume` (0 to 2) and a send `amount` (0 to 1) are the raw knob
    values that set_param takes. list_params on a channel gives its knobs: "Volume", "Mute",
    "Solo", "Effects enabled" and one knob for each send, named "Send to <channel name>".
    """
    params = {"channel": channel} if channel is not None else {}
    return models.MixerChannelList.model_validate(await call_lmms(ctx, "list_mixer_channels", params))


@mcp.tool(annotations=EDIT)
async def add_mixer_channel(
    ctx: Context[LmmsLink],
    name: Annotated[
        str | None,
        Field(description="Optional name. It must contain a character that is not a space. Default: the LMMS name."),
    ] = None,
) -> models.MixerChannel:
    """Add a mixer channel at the end of the mixer, with a send to the master at 1.0.

    This cannot be undone with undo. To put a track on it, use set_param on the track's
    "Mixer channel" knob with the channel's path or handle. While a channel is solo, the new
    channel is muted until the solo goes off.
    """
    params = {"name": name} if name is not None else {}
    return models.MixerChannel.model_validate(await call_lmms(ctx, "add_mixer_channel", params))


@mcp.tool(annotations=IDEMPOTENT_EDIT)
async def rename_mixer_channel(
    ctx: Context[LmmsLink],
    channel: ChannelArg,
    name: Annotated[str, Field(description="The new name. It must contain a character that is not a space.")],
) -> models.RenamedMixerChannel:
    """Rename a mixer channel, also the master. This cannot be undone with undo; the result gives old_name.

    Another channel can have the same name: then use the handle or the number.
    """
    return models.RenamedMixerChannel.model_validate(
        await call_lmms(ctx, "rename_mixer_channel", {"channel": channel, "name": name})
    )


@mcp.tool(annotations=IDEMPOTENT_EDIT)
async def move_mixer_channel(
    ctx: Context[LmmsLink],
    channel: ChannelArg,
    position: Annotated[int, Field(ge=1, description="The channel number after the move, from 1 to the last channel.")],
) -> models.MovedMixerChannel:
    """Move a mixer channel to another number. Its tracks follow it. This cannot be undone with undo.

    The master cannot move. automation_to_check lists the automation clips of "Mixer channel"
    knobs: they keep their numbers, so they can now select another channel.
    """
    return models.MovedMixerChannel.model_validate(
        await call_lmms(ctx, "move_mixer_channel", {"channel": channel, "position": position})
    )


@mcp.tool(annotations=DESTRUCTIVE)
async def remove_mixer_channel(ctx: Context[LmmsLink], channel: ChannelArg) -> models.MixerChannelRemoved:
    """Remove a mixer channel and its effects. Ask the user to confirm first: this cannot be undone.

    The master cannot be removed. Its tracks go to the master (tracks_to_master). A channel whose
    only send went to it gets a send to the master (channels_to_master). The sound can be louder,
    because the effects of the channel are gone. Later channel numbers move down by one; see
    automation_to_check.
    """
    return models.MixerChannelRemoved.model_validate(
        await call_lmms(ctx, "remove_mixer_channel", {"channel": channel})
    )


@mcp.tool(annotations=EDIT)
async def add_send(
    ctx: Context[LmmsLink],
    from_channel: Annotated[
        str, Field(description='The channel that sends, for example mixer/"Drums". Not the master.')
    ],
    to_channel: Annotated[
        str, Field(description='The channel that gets the sound, for example mixer/"Reverb" or mixer/0.')
    ],
    amount: Annotated[float | None, Field(ge=0, le=1, description="Optional amount, 0 to 1. Default 1.")] = None,
    replace: Annotated[
        bool,
        Field(description="true makes this send the only output of the channel, in one edit. Default false."),
    ] = False,
) -> models.SendsChanged:
    """Send the sound of one mixer channel to another. This cannot be undone with undo.

    Without replace, the old sends stay, so the sound goes both ways. To change the amount
    of a send that exists, use set_param on its path. A send cannot make a loop.
    """
    params: dict[str, Any] = {"from": from_channel, "to": to_channel}
    if amount is not None:
        params["amount"] = amount
    if replace:
        params["replace"] = True
    return models.SendsChanged.model_validate(await call_lmms(ctx, "add_send", params))


@mcp.tool(annotations=DESTRUCTIVE)
async def remove_send(
    ctx: Context[LmmsLink],
    from_channel: Annotated[str, Field(description='The channel that sends, for example mixer/"Drums".')],
    to_channel: Annotated[str, Field(description="The channel that gets the sound now, for example mixer/0.")],
) -> models.SendsChanged:
    """Remove a send. This cannot be undone with undo.

    The last send of a channel can go: then the channel is silent, for example a kick that
    only drives a Peak Controller. A Peak Controller link to the send's knob goes too.
    """
    return models.SendsChanged.model_validate(await call_lmms(ctx, "remove_send", {"from": from_channel, "to": to_channel}))


def main() -> None:
    logging.basicConfig(stream=sys.stderr, level=logging.INFO, format="lmms-mcp: %(message)s")
    mcp.run()


if __name__ == "__main__":
    main()
