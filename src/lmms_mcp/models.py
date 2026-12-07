"""Typed tool results. The SDK makes an output schema and structured content from them.

Positions and lengths are in beats (one beat = one quarter note). Each `from_socket`
changes a socket result, which is in ticks, to the tool form.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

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


class Knob(Ref):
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
    options: list[str] | None = None


class KnobGroup(Result):
    path: str
    name: str
    count: int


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


class AutomationTarget(Result):
    name: str
    # None for a knob that no track holds, for example the tempo
    handle: str | None
    path: str | None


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


class Tempo(Result):
    tempo: int


class Undone(Result):
    undone: bool = True


class Redone(Result):
    redone: bool = True


class Saved(Result):
    file: str
    modified: bool
