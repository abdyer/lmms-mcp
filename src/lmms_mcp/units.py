"""Unit changes between the tools and the control socket.

- Tools use beats, where one beat is one quarter note. The socket uses ticks: 48 in a beat.
  This does not depend on the time signature, so the bridge keeps no state.
- Tools take a pitch as a MIDI number or a note name (C4 = 60). The socket uses MIDI numbers.
"""

from __future__ import annotations

import math
import re

from .errors import BridgeError

TICKS_PER_BEAT = 48

# The smallest step in beats is 1/48. A typed value such as 5.8333 is rounded: with
# 4 decimals it is at most 0.0024 tick from the grid. Accept up to 0.01 tick. This is
# much less than half a tick, so two grid points cannot both match.
_TOLERANCE = 0.01

_NOTE_NAME = re.compile(r"^\s*([A-Ga-g])([#♯b♭]?)\s*(-?\d+)\s*$")
_SEMITONES = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
_ACCIDENTALS = {"": 0, "#": 1, "♯": 1, "b": -1, "♭": -1}
_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


class BadValue(BridgeError):
    """A tool argument that the bridge cannot change to socket units."""


def to_ticks(beats: float, param: str) -> int:
    """Change beats to ticks. A value that is not a whole number of ticks is an error."""
    if not math.isfinite(beats):
        raise BadValue(f"Param '{param}' must be a number of beats, not {beats}.")
    ticks = beats * TICKS_PER_BEAT
    whole = round(ticks)
    if abs(ticks - whole) > _TOLERANCE:
        raise BadValue(
            f"Param '{param}' is {beats:g} beats, which is not on the grid. "
            f"Use a multiple of 1/48 beat, for example {_grid_text(whole)}. Nothing changed."
        )
    return whole


def _grid_text(ticks: int) -> str:
    """A grid point as beats with 4 decimals, which to_ticks accepts, then as beats plus 48ths."""
    text = f"{ticks / TICKS_PER_BEAT:.4f}".rstrip("0").rstrip(".")
    whole_beats, rest = divmod(ticks, TICKS_PER_BEAT)
    if rest == 0 or ticks < 0:
        return text
    if whole_beats == 0:
        return f"{text} ({rest}/{TICKS_PER_BEAT} beat)"
    return f"{text} ({whole_beats} + {rest}/{TICKS_PER_BEAT} beats)"


def to_beats(ticks: float) -> float:
    """Change ticks to beats."""
    return ticks / TICKS_PER_BEAT


def to_key(pitch: int | str, param: str = "pitch") -> int:
    """Change a MIDI number or a note name to a MIDI number from 0 to 127."""
    if isinstance(pitch, bool):
        raise BadValue(f"Param '{param}' must be a MIDI number or a note name, not {pitch}.")
    if isinstance(pitch, int):
        key = pitch
    else:
        match = _NOTE_NAME.match(pitch)
        if match is None:
            if pitch.strip().lstrip("-").isdigit():
                key = int(pitch)
            else:
                raise BadValue(
                    f"Param '{param}' is '{pitch}', which is not a note name. "
                    "Use a letter, an optional # or b, and an octave, for example C4, F#3 or Bb2 "
                    "(C4 = 60), or a MIDI number from 0 to 127. Nothing changed."
                )
        else:
            letter, accidental, octave = match.groups()
            key = (int(octave) + 1) * 12 + _SEMITONES[letter.upper()] + _ACCIDENTALS[accidental]
    if not 0 <= key <= 127:
        raise BadValue(
            f"Param '{param}' is {pitch!r}, which is MIDI number {key}. "
            "A pitch must be from 0 (C-1) to 127 (G9). Nothing changed."
        )
    return key


def note_name(key: int) -> str:
    """The note name of a MIDI number, with sharps: 60 is C4, 61 is C#4."""
    return f"{_NAMES[key % 12]}{key // 12 - 1}"
