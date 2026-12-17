"""Typed tool results. The SDK makes an output schema and structured content from them.

Positions and lengths are in beats (one beat = one quarter note). Each `from_socket`
changes a socket result, which is in ticks, to the tool form.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, SerializerFunctionWrapHandler, model_serializer

from .units import TICKS_PER_BEAT, note_name, to_beats


class Result(BaseModel):
    # A newer LMMS can add keys. Keep them, so that the model sees them.
    model_config = ConfigDict(extra="allow")


class Ref(Result):
    handle: str
    path: str


class TimeSignature(Result):
    numerator: int
    denominator: int


class Transport(Result):
    state: Literal["playing", "paused", "stopped"] | str
    mode: str
    position: float

    @classmethod
    def from_socket(cls, d: dict[str, Any]) -> Transport:
        return cls.model_validate({**d, "position": to_beats(d["position"])})


class Loop(Result):
    enabled: bool
    begin: float
    end: float

    @classmethod
    def from_socket(cls, d: dict[str, Any]) -> Loop:
        return cls.model_validate({**d, "begin": to_beats(d["begin"]), "end": to_beats(d["end"])})


class TrackRef(Ref):
    type: str
    name: str


class ControllerRef(Ref):
    name: str
    # "lfo" or "macro". An older LMMS does not give it.
    kind: str | None = None

    @model_serializer(mode="wrap")
    def _drop_missing_kind(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        return _drop_unset(self, handler(self), ("kind",))


class ProjectSummary(Result):
    gen: str
    file: str | None
    modified: bool
    tempo: int
    time_signature: TimeSignature
    beats_per_bar: float
    length: float
    transport: Transport
    loop: Loop
    tracks: list[TrackRef]
    # The LFO and Macro controllers of the Controller Rack. An older LMMS does not give them.
    controllers: list[ControllerRef] = []

    @classmethod
    def from_socket(cls, d: dict[str, Any]) -> ProjectSummary:
        d = {k: v for k, v in d.items() if k != "ticks_per_bar"}
        return cls.model_validate(
            {
                **d,
                "length": to_beats(d["length"]),
                "transport": Transport.from_socket(d["transport"]),
                "loop": Loop.from_socket(d["loop"]),
            }
        )


class Instrument(Result):
    name: str
    display_name: str


class TrackMidi(Result):
    receive: bool
    send: bool
    # Device choices only, sorted by name
    inputs: list[str]
    outputs: list[str]
    # The device that the track has automatically now, or None
    automatic_input: str | None = None


class Track(Ref):
    index: int
    type: str
    name: str
    muted: bool
    solo: bool
    clip_count: int
    # "song" or "pattern_editor"
    container: str | None = None
    # Pattern tracks only: the number of their pattern
    pattern: int | None = None
    # Instrument tracks only
    instrument: Instrument | None = None
    # Instrument and sample tracks
    volume: float | None = None
    pan: float | None = None
    mixer_channel: int | None = None
    # Instrument and sample tracks: the number of effects in the chain
    effect_count: int | None = None
    # Instrument tracks and Pattern Editor rows: the MIDI device choices
    midi: TrackMidi | None = None
    # Song Editor automation tracks only: "Hold after clip end"
    hold: bool | None = None


class TrackList(Result):
    tracks: list[Track]


class LoadedFile(Track):
    # The path as the plugin stores it, for example factorysample:drums/kick01.ogg.
    # None for plugins that keep only the settings from the file (OpulenZ, ZynAddSubFX).
    file: str | None


class FoundFile(Result):
    path: str
    absolute: str
    size: int


class FoundFiles(Result):
    files: list[FoundFile]
    total: int
    truncated: bool


class Clip(Ref):
    index: int
    kind: str
    name: str
    start: float
    length: float
    muted: bool
    note_count: int | None = None
    # Pattern clips and Pattern Editor clips: the number of the pattern
    pattern: int | None = None
    # Pattern Editor MIDI clips: the step count, true if it holds step notes only,
    # and (from list_patterns and set_steps) the steps that are on
    steps: int | None = None
    beat: bool | None = None
    on: list[int] | None = None

    @classmethod
    def from_socket(cls, d: dict[str, Any]) -> Clip:
        return cls.model_validate({**d, "start": to_beats(d["start"]), "length": to_beats(d["length"])})


class ClipList(Result):
    track: Ref
    clips: list[Clip]

    @classmethod
    def from_socket(cls, d: dict[str, Any]) -> ClipList:
        return cls(track=Ref.model_validate(d["track"]), clips=[Clip.from_socket(c) for c in d["clips"]])


class ClipPlace(Ref):
    start: float
    length: float

    @classmethod
    def from_socket(cls, d: dict[str, Any]) -> ClipPlace:
        return cls.model_validate({**d, "start": to_beats(d["start"]), "length": to_beats(d["length"])})


class Note(Result):
    start: float
    length: float
    pitch: int
    pitch_name: str
    volume: int
    pan: int
    step: bool = False

    @classmethod
    def from_socket(cls, d: dict[str, Any]) -> Note:
        rest = {k: v for k, v in d.items() if k not in ("start", "length", "key")}
        return cls.model_validate(
            {
                **rest,
                "start": to_beats(d["start"]),
                "length": to_beats(d["length"]),
                "pitch": d["key"],
                "pitch_name": note_name(d["key"]),
            }
        )


class Notes(Result):
    clip: ClipPlace
    notes: list[Note]

    @classmethod
    def from_socket(cls, d: dict[str, Any]) -> Notes:
        return cls(clip=ClipPlace.from_socket(d["clip"]), notes=[Note.from_socket(n) for n in d["notes"]])


class NotesChanged(Result):
    clip: ClipPlace
    added: int
    removed: int
    note_count: int

    @classmethod
    def from_socket(cls, d: dict[str, Any]) -> NotesChanged:
        return cls.model_validate({**d, "clip": ClipPlace.from_socket(d["clip"])})


class Plugin(Result):
    name: str
    display_name: str
    description: str
    needs_file: bool
    file_types: list[str]


class PluginList(Result):
    plugins: list[Plugin]


class KnobData(Result):
    """The knob table fields. LMMS gives a field only if it has a value, and so does the bridge."""

    # The unit of value, min, max and step, for example "cents", "Hz" or "%". None: not known.
    unit: str | None = None
    # The real time at the current value, for a knob whose value is not a time
    time_ms: float | None = None
    # The names of the values from 0; set_param also takes a name
    options: list[str] | None = None
    # True if the knob does nothing on this instrument: do not change it
    unused: bool | None = None
    # A formula, a warning, or the knob that sets the range
    description: str | None = None
    # The controller that controls the knob; set_param on the knob is then an error
    controller: Controller | None = None
    # Only a knob that can sync to the tempo has this field. The sync length in beats
    # (4 = 1 bar, 0.75 = 3/16), or None (null) when sync is off.
    sync: float | None = None
    # Only on a synced knob that is not on the beat: "clamped" (the length does not fit the
    # range at this tempo) or "multiplier" (an LFO multiplier is not x1)
    sync_off_beat: str | None = None
    # Only in a set_param result: the sync length in beats that the new value stopped
    sync_stopped: float | None = None
    # Only in a set_param result: true if the sync set the LFO multiplier back to x1
    multiplier_reset: bool | None = None
    # Only on a controlled knob: the knob values at controller 0 (min) and 1 (max)
    link_range: LinkRange | None = None

    @model_serializer(mode="wrap")
    def _drop_empty_fields(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data = handler(self)
        # null sync means "sync off", so keep it when LMMS gave it
        keep = {"sync"} & self.model_fields_set
        return {k: v for k, v in data.items() if not (v is None and k in _KNOB_DATA_FIELDS and k not in keep)}


_KNOB_DATA_FIELDS = frozenset((
    "unit", "time_ms", "options", "unused", "description", "controller",
    "sync", "sync_off_beat", "sync_stopped", "multiplier_reset", "link_range", "min", "max",
))


class LinkRange(Result):
    """The range of a controller link, in the knob's own units. min above max turns the link upside down."""

    # The knob value at controller 0
    min: bool | int | float
    # The knob value at controller 1
    max: bool | int | float
    # Only on a knob with options: the option names of min and max
    min_option: str | None = None
    max_option: str | None = None

    @model_serializer(mode="wrap")
    def _drop_missing_options(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data = handler(self)
        return {k: v for k, v in data.items() if not (v is None and k in ("min_option", "max_option"))}


class Controller(Result):
    # "peak", "midi", "lfo" or "macro"
    kind: str
    name: str
    # Only a Peak Controller effect and a rack controller (LFO or Macro) have a handle and a path
    handle: str | None = None
    path: str | None = None
    # A MIDI link also has "cc", "channel" (0 is all channels) and "inputs". They come
    # as extra keys, so that the other kinds do not get them as null.


class Knob(KnobData):
    handle: str
    path: str
    name: str
    type: Literal["float", "int", "bool", "combo"] | str
    min: float
    max: float
    step: float
    value: bool | int | float
    default: bool | int | float
    display: str
    log_scale: bool
    automated: bool
    controlled: bool


class KnobGroup(Result):
    path: str
    name: str
    count: int
    # What makes the group do nothing, for example a switch that is off
    description: str | None = None


class Target(Result):
    handle: str | None = None
    path: str


class ParamList(Result):
    target: Target
    knobs: list[Knob]
    groups: list[KnobGroup] | None = None


class RemovedTrack(Ref):
    name: str
    type: str


class Removed(Result):
    removed: RemovedTrack


class Pattern(Result):
    index: int
    track: Ref
    name: str
    length: float
    steps: int

    @classmethod
    def from_socket(cls, d: dict[str, Any]) -> Pattern:
        return cls.model_validate({**d, "length": to_beats(d["length"])})


class PatternRow(Ref):
    index: int
    type: str
    name: str
    muted: bool
    clips: list[Clip]

    @classmethod
    def from_socket(cls, d: dict[str, Any]) -> PatternRow:
        return cls.model_validate({**d, "clips": [Clip.from_socket(c) for c in d["clips"]]})


class PatternList(Result):
    patterns: list[Pattern]
    rows: list[PatternRow]

    @classmethod
    def from_socket(cls, d: dict[str, Any]) -> PatternList:
        return cls(
            patterns=[Pattern.from_socket(p) for p in d["patterns"]],
            rows=[PatternRow.from_socket(r) for r in d["rows"]],
        )


class AutomationTarget(KnobData):
    name: str
    # None for a knob that no track holds, for example the tempo
    handle: str | None
    path: str | None
    # Only on a controller target: the range of the link, the knob values at controller 0
    # (min) and 1 (max). An option index on a knob with options.
    min: bool | int | float | None = None
    max: bool | int | float | None = None


class AutomationPoint(Result):
    start: float
    value: float
    out_value: float
    # Stored units per beat (the socket gives stored units per tick)
    in_tan: float
    out_tan: float
    locked_tan: bool

    @classmethod
    def from_socket(cls, d: dict[str, Any]) -> AutomationPoint:
        return cls.model_validate(
            {
                **d,
                "start": to_beats(d["start"]),
                "in_tan": d["in_tan"] * TICKS_PER_BEAT,
                "out_tan": d["out_tan"] * TICKS_PER_BEAT,
            }
        )


class Automation(Result):
    clip: ClipPlace
    progression: str
    tension: float
    min: float
    max: float
    targets: list[AutomationTarget]
    points: list[AutomationPoint]

    @classmethod
    def from_socket(cls, d: dict[str, Any]) -> Automation:
        return cls.model_validate(
            {
                **d,
                "clip": ClipPlace.from_socket(d["clip"]),
                "points": [AutomationPoint.from_socket(p) for p in d["points"]],
            }
        )


class AutomationChanged(Result):
    clip: ClipPlace
    added: int
    removed: int
    point_count: int
    progression: str
    tension: float

    @classmethod
    def from_socket(cls, d: dict[str, Any]) -> AutomationChanged:
        return cls.model_validate({**d, "clip": ClipPlace.from_socket(d["clip"])})


class AutomationTargets(Result):
    clip: ClipPlace
    min: float
    max: float
    targets: list[AutomationTarget]
    linked: int
    unlinked: int

    @classmethod
    def from_socket(cls, d: dict[str, Any]) -> AutomationTargets:
        return cls.model_validate({**d, "clip": ClipPlace.from_socket(d["clip"])})


class RemovedClip(Result):
    removed: Clip

    @classmethod
    def from_socket(cls, d: dict[str, Any]) -> RemovedClip:
        return cls(removed=Clip.from_socket(d["removed"]))


class ClipOverlap(Result):
    # The key is "copy". The field has another name because BaseModel has a copy method.
    model_config = ConfigDict(extra="allow", validate_by_name=True, serialize_by_alias=True)

    copy_of: Ref = Field(alias="copy")
    clip: ClipPlace

    @classmethod
    def from_socket(cls, d: dict[str, Any]) -> ClipOverlap:
        return cls(copy_of=Ref.model_validate(d["copy"]), clip=ClipPlace.from_socket(d["clip"]))


class ClipsDuplicated(Result):
    source: Ref
    # In start order
    copies: list[Clip]
    # Clips that a copy overlaps. LMMS lists them and does not remove them.
    overlaps: list[ClipOverlap]

    @classmethod
    def from_socket(cls, d: dict[str, Any]) -> ClipsDuplicated:
        return cls.model_validate(
            {
                **d,
                "source": Ref.model_validate(d["source"]),
                "copies": [Clip.from_socket(c) for c in d["copies"]],
                "overlaps": [ClipOverlap.from_socket(o) for o in d["overlaps"]],
            }
        )


class Tempo(Result):
    tempo: int
    # The paths of the synced knobs that are not on the beat after the change. An LMMS
    # without tempo sync on the socket does not give it.
    off_beat_syncs: list[str] | None = None

    @model_serializer(mode="wrap")
    def _drop_missing_syncs(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data = handler(self)
        if data.get("off_beat_syncs") is None:
            data.pop("off_beat_syncs", None)
        return data


class Undone(Result):
    undone: bool = True


class Redone(Result):
    redone: bool = True


class FoundEffect(Result):
    # The string that add_effect takes: a built-in name, or ladspa:<file>/<label>
    name: str
    display_name: str
    kind: Literal["built_in", "ladspa"] | str
    # None for LADSPA effects
    description: str | None


class FoundEffects(Result):
    effects: list[FoundEffect]
    total: int
    truncated: bool
    ladspa_count: int


class Effect(Ref):
    index: int
    name: str
    # The string that add_effect takes; None for LV2, VST and missing effects
    plugin: str | None
    kind: Literal["built_in", "ladspa", "lv2", "vst", "missing"] | str
    # Not there for a missing effect
    enabled: bool | None = None
    wet_dry: float | None = None
    # Peak Controller effects only: the knobs that it controls
    targets: list[AutomationTarget] | None = None


class EffectList(Result):
    target: Ref
    # The switch of the whole chain ("Effects enabled")
    enabled: bool
    effects: list[Effect]


class RemovedEffect(Ref):
    name: str


class EffectRemoved(Result):
    removed: RemovedEffect
    # The links that the removal of a Peak Controller cut; empty for other effects
    targets: list[AutomationTarget]


class Send(Ref):
    # The path and the number of the channel that gets the sound
    to: str
    to_index: int
    # 0 to 1; set it with set_param on the send's path
    amount: float


class RemovedSend(Result):
    to: str
    to_index: int
    amount: float


class MixerChannel(Ref):
    index: int
    name: str
    # 0 to 2, the raw "Volume" knob value
    volume: float
    muted: bool
    solo: bool
    effects_enabled: bool
    effect_count: int
    sends: list[Send]
    # The tracks and Pattern Editor rows that use the channel
    tracks: list[Ref]


class MixerChannelList(Result):
    channels: list[MixerChannel]


class RenamedMixerChannel(MixerChannel):
    old_name: str


class MovedMixerChannel(MixerChannel):
    # Automation clips that control a "Mixer channel" knob: their numbers did not change
    automation_to_check: list[Ref]


class SendsChanged(MixerChannel):
    removed_sends: list[RemovedSend]


class RemovedChannel(Ref):
    name: str
    index: int


class MixerChannelRemoved(Result):
    removed: RemovedChannel
    tracks_to_master: list[Ref]
    channels_to_master: list[Ref]
    automation_to_check: list[Ref]


class ReplacedTarget(AutomationTarget):
    # The controller that the knob had before
    controller: Controller


class ControllerTargets(Result):
    controller: Ref
    targets: list[AutomationTarget]
    linked: int
    unlinked: int
    # The knobs that were linked already and got a new range. An LMMS without link
    # ranges does not give it.
    ranged: int | None = None
    replaced: list[ReplacedTarget]

    @model_serializer(mode="wrap")
    def _drop_missing_ranged(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data = handler(self)
        if data.get("ranged") is None:
            data.pop("ranged", None)
        return data


class MacroMidiInput(Result):
    """The MIDI input of a Macro: a hardware knob (CC) that sets its "Value"."""

    cc: int
    # 0 is all channels
    channel: int
    # The input devices that are connected; empty (with no missing) is all inputs
    inputs: list[str]
    # The saved input devices that are not connected. The Macro connects each one when it comes back.
    # An older LMMS does not give it. Only shown when it is not empty.
    missing: list[str] = Field(default_factory=list)

    @model_serializer(mode="wrap")
    def _drop_empty_missing(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data = handler(self)
        if not data.get("missing"):
            data.pop("missing", None)
        return data


class RackController(Ref):
    """An LFO or Macro controller of the Controller Rack."""

    # The place among the rack LFOs and Macros, from 0. It can differ from the place in the rack window.
    index: int
    name: str
    # "lfo" or "macro". An older LMMS does not give it (then it is an LFO).
    kind: str | None = None
    # The current value of each knob. An LFO has six; "Oscillator waveform" and
    # "Frequency Multiplier" give their option name. A Macro has only "Value" (0 to 1).
    knobs: dict[str, int | float | str]
    # The knobs that the controller controls
    targets: list[AutomationTarget]
    # Only on a Macro: its MIDI input, or None when it has no input
    midi: MacroMidiInput | None = None

    @model_serializer(mode="wrap")
    def _drop_missing_fields(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        return _drop_unset(self, handler(self), ("kind", "midi"))


class RackControllerList(Result):
    controllers: list[RackController]


class RenamedRackController(RackController):
    old_name: str


class RemovedRackController(Ref):
    name: str


class RackControllerRemoved(Result):
    removed: RemovedRackController
    # The links that the removal cut. Each knob went back to its own value.
    targets: list[AutomationTarget]
    # Automation clips that controlled a knob of the LFO. They keep their points but control nothing now.
    automation_to_check: list[Ref]


class MidiLink(Result):
    knob: AutomationTarget
    # None after a remove. On a Macro "Value": the Macro.
    controller: Controller | None
    # Only on a Macro "Value": "macro_input". The call set the MIDI input of the Macro, not a link.
    via: str | None = None
    # Only on a Macro "Value": the new MIDI input of the Macro, or None after a remove
    midi: MacroMidiInput | None = None
    # The controller that the knob had before, or None. A MIDI link with the same CC and
    # channel only changes the range: replaced is then None. A replaced link also gives
    # "min" and "max", its old range, as extra keys. On a Macro "Value": the old MIDI input.
    # (Controller first: a MIDI link also has cc, channel and inputs.)
    replaced: Controller | MacroMidiInput | None = Field(union_mode="left_to_right")

    @model_serializer(mode="wrap")
    def _drop_macro_fields(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        return _drop_unset(self, handler(self), ("via", "midi"))


def _drop_unset(model: BaseModel, data: dict[str, Any], keys: tuple[str, ...]) -> dict[str, Any]:
    """Drop the keys that LMMS did not give, so that a null that LMMS gave stays."""
    for key in keys:
        if key not in model.model_fields_set:
            data.pop(key, None)
    return data


class Saved(Result):
    file: str
    modified: bool


class Opened(Result):
    file: str
    # The new handle generation. All older handles are invalid.
    gen: str
    # The problems of the load, for example a missing plugin or sample. Empty when there are none.
    load_errors: list[str] = Field(default_factory=list)


class MidiInput(Result):
    name: str
    # True for the device that the LMMS setting gives to the track with the focus
    automatic: bool


class MidiOutput(Result):
    name: str


class MidiDevices(Result):
    driver: str
    has_device_list: bool
    inputs: list[MidiInput]
    outputs: list[MidiOutput]
    # None, or a text when the MIDI driver cannot work (for example CoreMIDI cannot connect).
    # Then the lists are empty until the user restarts LMMS. An older LMMS does not give it.
    driver_error: str | None = None

    @model_serializer(mode="wrap")
    def _drop_missing_driver_error(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        return _drop_unset(self, handler(self), ("driver_error",))
