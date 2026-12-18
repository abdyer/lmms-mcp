"""The tools: each one sends the correct method and params, and changes the units both ways.

The tools run in the real server, through the in-memory client, on a fake connection.
"""

from __future__ import annotations

import inspect
import json
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import pytest
from mcp import Client

from fake_lmms import FakeConnection, FakeError
from lmms_mcp import server as bridge
from lmms_mcp.link import LmmsLink
from lmms_mcp.units import BadValue, note_name, to_key, to_ticks

pytestmark = pytest.mark.anyio

TRACK = {"handle": "g:track:1", "path": 'tracks/"Bass"'}
CLIP = {"handle": "g:clip:2", "path": 'tracks/"Bass"/clips/0'}
TRANSPORT = {"state": "playing", "mode": "song", "position": 768}
LOOP = {"enabled": True, "begin": 0, "end": 768}
KNOB = {
    "handle": "g:knob:3", "path": 'tracks/"Bass"/knobs/"Volume"', "name": "Volume", "type": "float",
    "min": 0, "max": 200, "step": 0.1, "value": 80, "default": 100, "display": "80%",
    "log_scale": False, "automated": False, "controlled": False,
}
TRACK_ENTRY = {
    **TRACK, "index": 0, "type": "instrument", "name": "Bass", "muted": False, "solo": False, "clip_count": 1,
    "instrument": {"name": "tripleoscillator", "display_name": "TripleOscillator"},
    "volume": 100, "pan": 0, "mixer_channel": 0,
}
MIDI = {"receive": True, "send": False, "inputs": ["APC Key 25:APC Key 25"], "outputs": [], "automatic_input": None}
CLIP_ENTRY = {**CLIP, "index": 0, "kind": "midi", "name": "", "start": 192, "length": 384, "muted": False, "note_count": 2}

AUTO_CLIP = {"handle": "g:clip:8", "path": 'tracks/"Auto"/clips/0'}
AUTO_TARGET = {"name": "Bass>Volume", "handle": "g:knob:3", "path": 'tracks/"Bass"/knobs/"Volume"'}

EFFECT = {
    "handle": "g:effect:20", "path": 'tracks/"Bass"/effects/"Delay"', "index": 0, "name": "Delay",
    "plugin": "delay", "kind": "built_in", "enabled": True, "wet_dry": 1,
}
PEAK_REF = {"handle": "g:effect:21", "path": 'mixer/"Kick"/effects/"Peak Controller"'}
PEAK_TARGET = {"name": "Bass>Volume", "handle": "g:knob:3", "path": 'tracks/"Bass"/knobs/"Volume"', "unit": "%"}
PEAK = {
    **PEAK_REF, "index": 1, "name": "Peak Controller", "plugin": "peakcontrollereffect", "kind": "built_in",
    "enabled": True, "wet_dry": 1, "targets": [PEAK_TARGET],
}
CHANNEL_REF = {"handle": "g:channel:40", "path": 'mixer/"Drums"'}
SEND = {"handle": "g:knob:52", "path": 'mixer/"Drums"/sends/0', "to": "mixer/0", "to_index": 0, "amount": 1}
CHANNEL = {
    **CHANNEL_REF, "index": 1, "name": "Drums", "volume": 1, "muted": False, "solo": False,
    "effects_enabled": True, "effect_count": 2, "sends": [SEND], "tracks": [TRACK],
}
CONTROLLER = {"kind": "peak", "name": "Peak Controller", **PEAK_REF}
MIDI_LINK = {"kind": "midi", "name": "MIDI ch1 ctrl48", "cc": 48, "channel": 1, "inputs": ["APC Key 25:APC Key 25"]}
LFO_REF = {"handle": "g:controller:60", "path": 'controllers/"Master LFO"'}
LFO_KNOBS = {
    "Base value": 0.5, "Oscillator speed": 8, "Oscillator amount": 0.25, "Oscillator phase": 0,
    "Oscillator waveform": "Triangle", "Frequency Multiplier": "1x",
}
LFO_TARGET = {"name": "Bass>Cutoff frequency", "handle": "g:knob:4", "path": 'tracks/"Bass"/knobs/"Cutoff frequency"', "unit": "Hz"}
LFO = {**LFO_REF, "index": 0, "name": "Master LFO", "knobs": LFO_KNOBS, "targets": [LFO_TARGET]}

# A socket result of each method, in ticks
RESULTS: dict[str, Any] = {
    "get_project_summary": {
        "gen": "g", "file": None, "modified": True, "tempo": 120,
        "time_signature": {"numerator": 7, "denominator": 8}, "ticks_per_bar": 168, "beats_per_bar": 3.5,
        "length": 1344, "transport": TRANSPORT, "loop": LOOP,
        "tracks": [{**TRACK, "type": "instrument", "name": "Bass"}],
        "controllers": [{**LFO_REF, "name": "Master LFO"}],
    },
    "list_tracks": {"tracks": [
        TRACK_ENTRY | {"midi": MIDI},
        {k: v for k, v in TRACK_ENTRY.items() if k != "instrument"} | {"type": "sample", "name": "Drums"},
        {k: v for k, v in TRACK_ENTRY.items() if k not in ("instrument", "volume", "pan", "mixer_channel")}
        | {"type": "pattern", "name": "Beat"},
    ]},
    "list_clips": {"track": TRACK, "clips": [CLIP_ENTRY]},
    "get_notes": {
        "clip": {**CLIP, "start": 192, "length": 384},
        "notes": [
            {"start": 0, "length": 12, "key": 60, "volume": 100, "pan": 0},
            {"start": 24, "length": 48, "key": 63, "volume": 150, "pan": -20, "step": True},
        ],
    },
    "list_plugins": {"plugins": [{
        "name": "tripleoscillator", "display_name": "TripleOscillator", "description": "Three oscillators",
        "needs_file": False, "file_types": [],
    }]},
    "list_params": {"target": TRACK, "knobs": [KNOB], "groups": [{"path": 'tracks/"Bass"/knobs/"Env"', "name": "Env", "count": 9}]},
    "add_instrument_track": TRACK_ENTRY,
    "remove_track": {"removed": {**TRACK, "name": "Bass", "type": "instrument"}},
    "rename_track": {**TRACK_ENTRY, "name": "Sub", "path": 'tracks/"Sub"'},
    "add_midi_clip": CLIP_ENTRY,
    "edit_clip": {**CLIP_ENTRY, "start": 768, "name": "Fill", "muted": True},
    "remove_clip": {"removed": CLIP_ENTRY},
    "duplicate_clip": {
        "source": CLIP,
        "copies": [
            {**CLIP_ENTRY, "handle": "g:clip:30", "path": 'tracks/"Bass"/clips/1', "index": 1, "start": 576},
            {**CLIP_ENTRY, "handle": "g:clip:31", "path": 'tracks/"Bass"/clips/3', "index": 3, "start": 960},
        ],
        "overlaps": [{
            "copy": {"handle": "g:clip:31", "path": 'tracks/"Bass"/clips/3'},
            "clip": {"handle": "g:clip:9", "path": 'tracks/"Bass"/clips/2', "start": 768, "length": 384},
        }],
    },
    "add_pattern_track": {
        **{k: v for k, v in TRACK_ENTRY.items() if k not in ("instrument", "volume", "pan", "mixer_channel")},
        "type": "pattern", "name": "Chorus", "path": 'tracks/"Chorus"', "container": "song", "pattern": 1,
    },
    "add_pattern_clip": {**CLIP_ENTRY, "kind": "pattern", "pattern": 1, "start": 768, "length": 192},
    "list_patterns": {
        "patterns": [{"index": 0, "track": TRACK, "name": "Beat", "length": 384, "steps": 32}],
        "rows": [{
            "handle": "g:track:5", "path": 'pattern_editor/"Kick"', "index": 0, "type": "instrument",
            "name": "Kick", "muted": False,
            "clips": [{
                "handle": "g:clip:6", "path": 'pattern_editor/"Kick"/clips/0', "index": 0, "kind": "midi",
                "name": "", "start": 0, "length": 384, "muted": False, "note_count": 2, "pattern": 0,
                "steps": 32, "beat": True, "on": [0, 8],
            }],
        }],
    },
    "set_steps": {
        "handle": "g:clip:6", "path": 'pattern_editor/"Kick"/clips/0', "index": 0, "kind": "midi", "name": "",
        "start": 0, "length": 192, "muted": False, "note_count": 3, "pattern": 0, "steps": 16, "beat": True,
        "on": [0, 4, 8],
    },
    "set_notes": {"clip": {**CLIP, "start": 192, "length": 384}, "added": 1, "removed": 1, "note_count": 2},
    "add_automation_track": {
        **{k: v for k, v in TRACK_ENTRY.items() if k not in ("instrument", "volume", "pan", "mixer_channel")},
        "type": "automation", "name": "Auto", "path": 'tracks/"Auto"', "clip_count": 0, "hold": True,
    },
    "edit_track": {
        **{k: v for k, v in TRACK_ENTRY.items() if k not in ("instrument", "volume", "pan", "mixer_channel")},
        "type": "automation", "name": "K1", "path": 'tracks/"K1"', "clip_count": 2, "hold": False,
    },
    "add_automation_clip": {**CLIP_ENTRY, **AUTO_CLIP, "kind": "automation", "start": 768, "length": 192},
    "get_automation": {
        "clip": {**AUTO_CLIP, "start": 768, "length": 192}, "progression": "cubic", "tension": 1,
        "min": 0, "max": 200, "targets": [AUTO_TARGET, {"name": "Tempo", "handle": None, "path": None}],
        "points": [
            {"start": 0, "value": 100, "out_value": 100, "in_tan": 0, "out_tan": 0.5, "locked_tan": True},
            {"start": 96, "value": 50, "out_value": 150, "in_tan": -0.25, "out_tan": 0, "locked_tan": False},
        ],
    },
    "set_automation": {
        "clip": {**AUTO_CLIP, "start": 768, "length": 192}, "added": 2, "removed": 1, "point_count": 3,
        "progression": "linear", "tension": 0.5,
    },
    "set_automation_targets": {
        "clip": {**AUTO_CLIP, "start": 768, "length": 192}, "min": 0, "max": 200, "targets": [AUTO_TARGET],
        "linked": 1, "unlinked": 0,
    },
    "set_param": {**KNOB, "value": 50, "display": "50%"},
    "set_tempo": {"tempo": 128, "off_beat_syncs": []},
    "transport": TRANSPORT,
    "set_loop": LOOP,
    "undo": {},
    "redo": {},
    "save_project": {"file": "/music/song.mmpz", "modified": False},
    "open_project": {"file": "/music/other.mmpz", "gen": "b72c", "load_errors": []},
    "load_file": {
        **TRACK_ENTRY, "name": "kick01",
        "instrument": {"name": "audiofileprocessor", "display_name": "AudioFileProcessor"},
        "file": "factorysample:drums/kick01.ogg",
    },
    "find_files": {
        "files": [{"path": "factorysample:drums/kick01.ogg", "absolute": "/lmms/data/samples/drums/kick01.ogg", "size": 9876}],
        "total": 12, "truncated": True,
    },
    "find_effects": {
        "effects": [
            {"name": "delay", "display_name": "Delay", "kind": "built_in", "description": "A delay"},
            {"name": "ladspa:tap_echo/tap_stereo_echo", "display_name": "TAP Stereo Echo", "kind": "ladspa",
             "description": None},
        ],
        "total": 2, "truncated": False, "ladspa_count": 202,
    },
    "list_effects": {"target": TRACK, "enabled": True, "effects": [EFFECT, PEAK]},
    "add_effect": EFFECT,
    "remove_effect": {"removed": {**PEAK_REF, "name": "Peak Controller"}, "targets": [PEAK_TARGET]},
    "move_effect": {**EFFECT, "index": 1},
    "list_mixer_channels": {"channels": [CHANNEL]},
    "add_mixer_channel": {**CHANNEL, "name": "FX 2", "index": 2, "tracks": []},
    "rename_mixer_channel": {**CHANNEL, "old_name": "FX 1"},
    "move_mixer_channel": {**CHANNEL, "index": 3, "automation_to_check": [AUTO_CLIP]},
    "remove_mixer_channel": {
        "removed": {**CHANNEL_REF, "name": "Drums", "index": 1}, "tracks_to_master": [TRACK],
        "channels_to_master": [{"handle": "g:channel:41", "path": 'mixer/"Snare"'}], "automation_to_check": [],
    },
    "add_send": {**CHANNEL, "removed_sends": [{"to": "mixer/0", "to_index": 0, "amount": 0.5}]},
    "set_controller_targets": {
        "controller": PEAK_REF, "targets": [PEAK_TARGET], "linked": 1, "unlinked": 0,
        "replaced": [{**PEAK_TARGET, "controller": {"kind": "midi", "name": "MIDI controller"}}],
    },
    "list_controllers": {"controllers": [LFO]},
    "add_controller": {**LFO, "targets": []},
    "rename_controller": {**LFO, "old_name": "LFO 1"},
    "remove_controller": {
        "removed": {**LFO_REF, "name": "Master LFO"}, "targets": [LFO_TARGET], "automation_to_check": [AUTO_CLIP],
    },
    "remove_send": {**CHANNEL, "sends": [], "removed_sends": [{"to": "mixer/0", "to_index": 0, "amount": 1}]},
    "list_midi_devices": {
        "driver": "CoreMIDI", "has_device_list": True,
        "inputs": [{"name": "APC Key 25:APC Key 25", "automatic": False}, {"name": "IAC Driver:Bus 1", "automatic": True}],
        "outputs": [{"name": "APC Key 25:APC Key 25"}, {"name": "IAC Driver:Bus 1"}],
    },
    "set_midi_devices": TRACK_ENTRY | {"midi": MIDI},
    "set_midi_controller": {
        "knob": PEAK_TARGET, "controller": MIDI_LINK,
        "replaced": {"kind": "midi", "name": "MIDI ch1 ctrl49", "cc": 49, "channel": 1, "inputs": []},
    },
}

# Each tool, its arguments, and the params that the socket must get
CALLS = [
    ("get_project_summary", {}, {}),
    ("list_tracks", {}, {}),
    ("list_tracks", {"track": "tracks/0"}, {"track": "tracks/0"}),
    ("list_clips", {"track": "tracks/0"}, {"track": "tracks/0"}),
    ("get_notes", {"clip": "g:clip:2"}, {"clip": "g:clip:2"}),
    ("list_plugins", {}, {}),
    ("list_params", {"target": 'tracks/"Bass"'}, {"target": 'tracks/"Bass"'}),
    ("add_instrument_track", {"plugin": "tripleoscillator"}, {"plugin": "tripleoscillator"}),
    ("add_instrument_track", {"plugin": "Kicker", "name": "Kick"}, {"plugin": "Kicker", "name": "Kick"}),
    ("remove_track", {"track": "g:track:1"}, {"track": "g:track:1"}),
    ("rename_track", {"track": "tracks/0", "name": "Sub"}, {"track": "tracks/0", "name": "Sub"}),
    ("rename_track", {"track": "tracks/0", "name": " Pad 2 "}, {"track": "tracks/0", "name": " Pad 2 "}),
    ("add_midi_clip", {"track": "tracks/0", "start": 4}, {"track": "tracks/0", "start": 192}),
    ("add_midi_clip", {"track": "tracks/0", "start": 0.5, "length": 8}, {"track": "tracks/0", "start": 24, "length": 384}),
    ("edit_clip", {"clip": "c", "muted": False}, {"clip": "c", "muted": False}),
    (
        "edit_clip",
        {"clip": "c", "start": 16, "length": 0.5, "name": "", "muted": True},
        {"clip": "c", "start": 768, "length": 24, "name": "", "muted": True},
    ),
    ("remove_clip", {"clip": "g:clip:2"}, {"clip": "g:clip:2"}),
    ("duplicate_clip", {"clip": "g:clip:2"}, {"clip": "g:clip:2", "count": 1}),
    (
        "duplicate_clip",
        {"clip": "c", "count": 4, "start": 16.5, "track": 'tracks/"Lead"'},
        {"clip": "c", "count": 4, "start": 792, "track": 'tracks/"Lead"'},
    ),
    (
        "add_instrument_track",
        {"plugin": "kicker", "name": "Kick", "container": "pattern_editor"},
        {"plugin": "kicker", "name": "Kick", "container": "pattern_editor"},
    ),
    ("add_pattern_track", {}, {}),
    ("add_pattern_track", {"name": "Chorus"}, {"name": "Chorus"}),
    ("add_pattern_clip", {"track": "tracks/1", "start": 16}, {"track": "tracks/1", "start": 768}),
    ("add_pattern_clip", {"track": "t", "start": 0, "length": 2}, {"track": "t", "start": 0, "length": 96}),
    ("list_patterns", {}, {}),
    ("list_patterns", {"pattern": 1}, {"pattern": 1}),
    ("list_patterns", {"pattern": 'tracks/"Beat"'}, {"pattern": 'tracks/"Beat"'}),
    ("set_steps", {"clip": "c", "steps": 32}, {"clip": "c", "steps": 32}),
    (
        "set_steps",
        {"clip": "c", "on": [0, {"step": 4}, {"step": 8, "pitch": "C4", "volume": 60, "pan": -20}], "off": [2]},
        {"clip": "c", "on": [0, {"step": 4}, {"step": 8, "key": 60, "volume": 60, "pan": -20}], "off": [2]},
    ),
    (
        "set_notes",
        {"clip": "c", "add": [{"start": 1, "length": 0.25, "pitch": 57, "step": True}]},
        {"clip": "c", "add": [{"start": 48, "length": 12, "key": 57, "volume": 100, "pan": 0, "step": True}]},
    ),
    (
        "set_notes",
        {"clip": "c", "replace": [{"start": 0.25, "length": 1, "pitch": "C4"}, {"start": 1, "length": 0.5, "pitch": 64, "volume": 150, "pan": -30}]},
        {"clip": "c", "replace": [
            {"start": 12, "length": 48, "key": 60, "volume": 100, "pan": 0},
            {"start": 48, "length": 24, "key": 64, "volume": 150, "pan": -30},
        ]},
    ),
    ("set_notes", {"clip": "c", "replace": []}, {"clip": "c", "replace": []}),
    (
        "set_notes",
        {"clip": "c", "add": [{"start": 2, "length": 1, "pitch": "Bb2"}], "remove": [{"start": 0, "pitch": "F#3"}]},
        {"clip": "c", "add": [{"start": 96, "length": 48, "key": 46, "volume": 100, "pan": 0}], "remove": [{"start": 0, "key": 54}]},
    ),
    ("add_automation_track", {}, {}),
    ("add_automation_track", {"name": "Sweep"}, {"name": "Sweep"}),
    ("add_automation_track", {"name": "K1", "hold": False}, {"name": "K1", "hold": False}),
    ("edit_track", {"track": "tracks/1", "hold": False}, {"track": "tracks/1", "hold": False}),
    ("edit_track", {"track": "t", "hold": True}, {"track": "t", "hold": True}),
    ("add_automation_clip", {"track": "tracks/1", "start": 16}, {"track": "tracks/1", "start": 768}),
    ("add_automation_clip", {"track": "t", "start": 0.5, "length": 32}, {"track": "t", "start": 24, "length": 1536}),
    ("get_automation", {"clip": "g:clip:8"}, {"clip": "g:clip:8"}),
    (
        "set_automation",
        {"clip": "c", "replace": [{"start": 0, "value": 20}, {"start": 2, "value": 180.5, "out_value": 60}],
         "progression": "linear", "tension": 0.5},
        {"clip": "c", "replace": [{"start": 0, "value": 20}, {"start": 96, "value": 180.5, "out_value": 60}],
         "progression": "linear", "tension": 0.5},
    ),
    (
        "set_automation",
        {"clip": "c", "remove": [1, 0.25], "add": [{"start": 1, "value": 10, "in_tan": 0, "out_tan": 24}]},
        {"clip": "c", "remove": [48, 12], "add": [{"start": 48, "value": 10, "in_tan": 0, "out_tan": 0.5}]},
    ),
    ("set_automation", {"clip": "c", "replace": []}, {"clip": "c", "replace": []}),
    ("set_automation", {"clip": "c", "progression": "cubic"}, {"clip": "c", "progression": "cubic"}),
    (
        "set_automation_targets",
        {"clip": "c", "add": ['tracks/"Bass"/knobs/"Volume"']},
        {"clip": "c", "add": ['tracks/"Bass"/knobs/"Volume"']},
    ),
    ("set_automation_targets", {"clip": "c", "remove": ["g:knob:3"], "add": ["k"]}, {"clip": "c", "remove": ["g:knob:3"], "add": ["k"]}),
    ("set_param", {"knob": "k", "value": 0.5}, {"knob": "k", "value": 0.5}),
    ("set_param", {"knob": "k", "value": 3}, {"knob": "k", "value": 3}),
    ("set_param", {"knob": "k", "value": True}, {"knob": "k", "value": True}),
    ("set_param", {"knob": "k", "value": "Sine"}, {"knob": "k", "value": "Sine"}),
    ("set_param", {"knob": "k", "sync": 0.75}, {"knob": "k", "sync": 0.75}),
    ("set_param", {"knob": "k", "sync": 4}, {"knob": "k", "sync": 4}),
    ("set_param", {"knob": "k", "sync": None}, {"knob": "k", "sync": None}),
    # Neither and both go to LMMS, which gives no_params and conflicting_params
    ("set_param", {"knob": "k"}, {"knob": "k"}),
    ("set_param", {"knob": "k", "value": 1, "sync": 1}, {"knob": "k", "value": 1, "sync": 1}),
    ("set_tempo", {"bpm": 128}, {"bpm": 128}),
    ("transport", {"action": "pause"}, {"action": "pause"}),
    ("transport", {"action": "seek", "position": 16}, {"action": "seek", "position": 768}),
    ("set_loop", {"enabled": True}, {"enabled": True}),
    ("set_loop", {"begin": 0, "end": 16}, {"begin": 0, "end": 768}),
    ("undo", {}, {}),
    ("redo", {}, {}),
    ("load_file", {"track": "tracks/0", "path": "factorysample:drums/kick01.ogg"},
     {"track": "tracks/0", "path": "factorysample:drums/kick01.ogg"}),
    ("load_file", {"track": "g:track:1", "path": "/music/My Kick.wav"}, {"track": "g:track:1", "path": "/music/My Kick.wav"}),
    ("find_files", {}, {}),
    ("find_files", {"query": "kick 808", "plugin": "audiofileprocessor", "limit": 10},
     {"query": "kick 808", "plugin": "audiofileprocessor", "limit": 10}),
    ("find_files", {"extensions": ["sf2", "sf3"]}, {"extensions": ["sf2", "sf3"]}),
    ("find_effects", {}, {}),
    ("find_effects", {"query": "echo stereo", "limit": 10}, {"query": "echo stereo", "limit": 10}),
    ("list_effects", {"target": 'mixer/"Drums"'}, {"target": 'mixer/"Drums"'}),
    ("add_effect", {"target": "tracks/0", "plugin": "Delay"}, {"target": "tracks/0", "plugin": "Delay"}),
    (
        "add_effect",
        {"target": "mixer/0", "plugin": "ladspa:tap_echo/tap_stereo_echo", "position": 0},
        {"target": "mixer/0", "plugin": "ladspa:tap_echo/tap_stereo_echo", "position": 0},
    ),
    ("remove_effect", {"effect": "g:effect:21"}, {"effect": "g:effect:21"}),
    ("move_effect", {"effect": 'tracks/"Bass"/effects/"Delay"', "position": 1},
     {"effect": 'tracks/"Bass"/effects/"Delay"', "position": 1}),
    ("list_mixer_channels", {}, {}),
    ("list_mixer_channels", {"channel": "mixer/0"}, {"channel": "mixer/0"}),
    ("add_mixer_channel", {}, {}),
    ("add_mixer_channel", {"name": "Bass bus"}, {"name": "Bass bus"}),
    ("rename_mixer_channel", {"channel": "mixer/1", "name": "Drums"}, {"channel": "mixer/1", "name": "Drums"}),
    ("move_mixer_channel", {"channel": 'mixer/"Drums"', "position": 3}, {"channel": 'mixer/"Drums"', "position": 3}),
    ("remove_mixer_channel", {"channel": "g:channel:40"}, {"channel": "g:channel:40"}),
    ("add_send", {"from_channel": 'mixer/"Drums"', "to_channel": 'mixer/"Reverb"'}, {"from": 'mixer/"Drums"', "to": 'mixer/"Reverb"'}),
    (
        "add_send",
        {"from_channel": "mixer/1", "to_channel": "mixer/2", "amount": 0.5, "replace": True},
        {"from": "mixer/1", "to": "mixer/2", "amount": 0.5, "replace": True},
    ),
    ("remove_send", {"from_channel": "mixer/1", "to_channel": "mixer/0"}, {"from": "mixer/1", "to": "mixer/0"}),
    ("set_param", {"knob": 'tracks/"Kick"/knobs/"Mixer channel"', "value": 'mixer/"Drums"'},
     {"knob": 'tracks/"Kick"/knobs/"Mixer channel"', "value": 'mixer/"Drums"'}),
    (
        "set_controller_targets",
        {"controller": 'mixer/"Kick"/effects/"Peak Controller"', "add": ['tracks/"Bass"/knobs/"Volume"']},
        {"controller": 'mixer/"Kick"/effects/"Peak Controller"', "add": ['tracks/"Bass"/knobs/"Volume"']},
    ),
    (
        "set_controller_targets",
        {"controller": "e", "remove": ["k1"], "add": ["k2"], "replace": True},
        {"controller": "e", "remove": ["k1"], "add": ["k2"], "replace": True},
    ),
    (
        "set_controller_targets",
        {"controller": 'controllers/"Master LFO"', "add": ['controllers/"Drift LFO"/knobs/"Oscillator amount"']},
        {"controller": 'controllers/"Master LFO"', "add": ['controllers/"Drift LFO"/knobs/"Oscillator amount"']},
    ),
    ("list_controllers", {}, {}),
    ("list_controllers", {"controller": 'controllers/"Master LFO"'}, {"controller": 'controllers/"Master LFO"'}),
    ("add_controller", {"name": "Master LFO"}, {"name": "Master LFO"}),
    (
        "add_controller",
        {"name": "Master LFO", "knobs": {"Oscillator speed": 8, "Oscillator waveform": "Triangle", "Base value": 0.5}},
        {"name": "Master LFO", "knobs": {"Oscillator speed": 8, "Oscillator waveform": "Triangle", "Base value": 0.5}},
    ),
    ("add_controller", {"name": "Filter", "kind": "macro"}, {"name": "Filter", "kind": "macro"}),
    ("add_controller", {"name": "Filter", "kind": "macro", "knobs": {"Value": 0.5}},
     {"name": "Filter", "kind": "macro", "knobs": {"Value": 0.5}}),
    # Another kind goes to LMMS, which gives unknown_kind
    ("add_controller", {"name": "X", "kind": "xy"}, {"name": "X", "kind": "xy"}),
    ("rename_controller", {"controller": "controllers/0", "name": "Master LFO"}, {"controller": "controllers/0", "name": "Master LFO"}),
    ("remove_controller", {"controller": "g:controller:60"}, {"controller": "g:controller:60"}),
    ("list_midi_devices", {}, {}),
    (
        "set_midi_devices",
        {"track": 'tracks/"Bass"', "inputs": ["APC Key 25:APC Key 25"]},
        {"track": 'tracks/"Bass"', "inputs": ["APC Key 25:APC Key 25"]},
    ),
    ("set_midi_devices", {"track": "t", "outputs": []}, {"track": "t", "outputs": []}),
    ("set_midi_devices", {"track": "t", "inputs": [], "outputs": ["a"]}, {"track": "t", "inputs": [], "outputs": ["a"]}),
    (
        "set_midi_controller",
        {"knob": 'tracks/"Bass"/knobs/"Volume"', "cc": 48, "channel": 1, "device": "APC Key 25:APC Key 25"},
        {"knob": 'tracks/"Bass"/knobs/"Volume"', "cc": 48, "channel": 1, "device": "APC Key 25:APC Key 25"},
    ),
    ("set_midi_controller", {"knob": "k", "cc": 7, "replace": True}, {"knob": "k", "cc": 7, "replace": True}),
    ("set_midi_controller", {"knob": "k", "cc": None}, {"knob": "k", "cc": None}),
    # A range: an omitted end is not sent, a null end is sent as null
    ("set_midi_controller", {"knob": "k", "cc": 48, "min": 20, "max": 80}, {"knob": "k", "cc": 48, "min": 20, "max": 80}),
    ("set_midi_controller", {"knob": "k", "cc": 48, "min": None}, {"knob": "k", "cc": 48, "min": None}),
    ("set_midi_controller", {"knob": "k", "cc": 48, "max": "Saw"}, {"knob": "k", "cc": 48, "max": "Saw"}),
    ("set_midi_controller", {"knob": "k", "cc": 64, "min": True, "max": False},
     {"knob": "k", "cc": 64, "min": True, "max": False}),
    (
        "set_controller_targets",
        {"controller": "e", "add": ["k1", {"knob": "k2", "min": 0.5, "max": 2000}, {"knob": "k3", "min": None},
                                    {"knob": "k4", "max": "Saw"}, {"knob": "k5"}]},
        {"controller": "e", "add": ["k1", {"knob": "k2", "min": 0.5, "max": 2000}, {"knob": "k3", "min": None},
                                    {"knob": "k4", "max": "Saw"}, {"knob": "k5"}]},
    ),
    # Other fields go to LMMS, which gives unknown_field
    ("set_controller_targets", {"controller": "e", "add": [{"knob": "k", "low": 1}]},
     {"controller": "e", "add": [{"knob": "k", "low": 1}]}),
    ("save_project", {}, {}),
    ("save_project", {"path": "/music/a.mmp", "overwrite": True}, {"path": "/music/a.mmp", "overwrite": True}),
    # discard goes to LMMS only when it is true
    ("open_project", {"path": "/music/a.mmpz"}, {"path": "/music/a.mmpz"}),
    ("open_project", {"path": "/music/a.mmp", "discard": False}, {"path": "/music/a.mmp"}),
    ("open_project", {"path": "/music/a.mmp", "discard": True}, {"path": "/music/a.mmp", "discard": True}),
]


@pytest.fixture
def client_for(monkeypatch: pytest.MonkeyPatch, fake_link: LmmsLink):
    """The real server, with its link replaced by `fake_link`."""

    @asynccontextmanager
    async def connect() -> AsyncIterator[Client]:
        monkeypatch.setattr(bridge, "LmmsLink", lambda: fake_link)
        async with Client(bridge.mcp, raise_exceptions=True) as client:
            yield client

    return connect


def socket_results(method: str, params: dict[str, Any]) -> Any:
    return RESULTS[method]


async def test_every_method_has_one_tool(client_for):
    async with client_for() as client:
        names = {t.name for t in (await client.list_tools()).tools}
    assert names == set(RESULTS)
    assert {c[0] for c in CALLS} == names


@pytest.mark.parametrize(("tool", "arguments", "params"), CALLS, ids=[f"{c[0]}-{i}" for i, c in enumerate(CALLS)])
async def test_a_tool_sends_its_method_and_params(client_for, fake: FakeConnection, tool, arguments, params):
    fake.handler = socket_results
    async with client_for() as client:
        result = await client.call_tool(tool, arguments)
    assert not result.is_error, result.content[0].text
    sent = fake.sent[-1]
    assert sent["method"] == tool
    assert sent["params"] == params
    assert result.structured_content is not None


async def call(client_for, fake: FakeConnection, tool: str, arguments: dict[str, Any] | None = None) -> Any:
    fake.handler = socket_results
    async with client_for() as client:
        result = await client.call_tool(tool, arguments or {})
    assert not result.is_error, result.content[0].text
    return result.structured_content


async def test_the_summary_gives_beats(client_for, fake):
    s = await call(client_for, fake, "get_project_summary")
    assert s["beats_per_bar"] == 3.5
    assert s["length"] == 28  # 1344 ticks
    assert s["transport"]["position"] == 16
    assert s["loop"] == {"enabled": True, "begin": 0, "end": 16}
    assert "ticks_per_bar" not in s
    assert s["controllers"] == [{**LFO_REF, "name": "Master LFO"}]


async def test_a_summary_from_an_older_lmms_has_no_controllers(client_for, fake):
    older = {k: v for k, v in RESULTS["get_project_summary"].items() if k != "controllers"}
    fake.handler = lambda method, params: older
    async with client_for() as client:
        result = await client.call_tool("get_project_summary", {})
    assert not result.is_error, result.content[0].text
    assert result.structured_content["controllers"] == []


async def test_clips_give_beats(client_for, fake):
    c = await call(client_for, fake, "list_clips", {"track": "tracks/0"})
    assert (c["clips"][0]["start"], c["clips"][0]["length"]) == (4, 8)


async def test_notes_give_beats_and_note_names(client_for, fake):
    n = await call(client_for, fake, "get_notes", {"clip": "c"})
    assert n["clip"]["start"] == 4
    first, second = n["notes"]
    assert first == {"start": 0, "length": 0.25, "pitch": 60, "pitch_name": "C4", "volume": 100, "pan": 0, "step": False}
    assert second["pitch_name"] == "D#4"
    assert (second["start"], second["length"], second["volume"], second["pan"], second["step"]) == (0.5, 1, 150, -20, True)


async def test_a_non_instrument_track_has_no_instrument(client_for, fake):
    t = await call(client_for, fake, "list_tracks")
    assert t["tracks"][1]["instrument"] is None


async def test_a_sample_track_gives_volume_pan_and_mixer_channel(client_for, fake):
    sample, pattern = (await call(client_for, fake, "list_tracks"))["tracks"][1:]
    assert sample["type"] == "sample"
    assert (sample["volume"], sample["pan"], sample["mixer_channel"]) == (100, 0, 0)
    assert pattern["type"] == "pattern"
    assert pattern["volume"] is None and pattern["mixer_channel"] is None


async def test_remove_track_gives_the_type(client_for, fake):
    removed = (await call(client_for, fake, "remove_track", {"track": "tracks/0"}))["removed"]
    assert removed == {**TRACK, "name": "Bass", "type": "instrument"}


async def test_edit_clip_and_remove_clip_give_beats(client_for, fake):
    edited = await call(client_for, fake, "edit_clip", {"clip": "c", "start": 16})
    assert (edited["start"], edited["length"], edited["name"], edited["muted"]) == (16, 8, "Fill", True)
    removed = (await call(client_for, fake, "remove_clip", {"clip": "c"}))["removed"]
    assert (removed["handle"], removed["kind"], removed["start"], removed["length"]) == ("g:clip:2", "midi", 4, 8)


async def test_duplicate_clip_gives_beats_and_the_overlaps(client_for, fake):
    result = await call(client_for, fake, "duplicate_clip", {"clip": "c", "count": 2})
    assert result["source"] == CLIP
    assert [(c["handle"], c["start"], c["length"]) for c in result["copies"]] == [
        ("g:clip:30", 12, 8), ("g:clip:31", 20, 8),
    ]
    (overlap,) = result["overlaps"]
    assert overlap["copy"]["handle"] == "g:clip:31"
    assert overlap["clip"] == {"handle": "g:clip:9", "path": 'tracks/"Bass"/clips/2', "start": 16, "length": 8}


async def test_duplicate_clip_gives_an_empty_overlap_list(client_for, fake):
    fake.handler = lambda method, params: {"source": CLIP, "copies": [CLIP_ENTRY], "overlaps": []}
    async with client_for() as client:
        result = await client.call_tool("duplicate_clip", {"clip": "c"})
    assert not result.is_error, result.content[0].text
    assert result.structured_content["overlaps"] == []


@pytest.mark.parametrize("arguments", [{"clip": "c", "count": 0}, {"clip": "c", "count": 257}, {"clip": "c", "start": -1}])
async def test_duplicate_clip_arguments_are_checked_by_the_schema(client_for, fake, arguments):
    async with client_for() as client:
        result = await client.call_tool("duplicate_clip", arguments)
    assert result.is_error
    assert fake.sent == []


async def test_duplicate_clip_start_off_the_grid_sends_nothing(client_for, fake):
    async with client_for() as client:
        result = await client.call_tool("duplicate_clip", {"clip": "c", "start": 0.01})
    assert result.is_error
    assert "Param 'start'" in result.content[0].text
    assert fake.sent == []


async def test_a_fixed_clip_error_reaches_the_model(client_for, fake):
    fake.script = [FakeError(-32012, "A Pattern Editor clip cannot be copied: copy the Pattern clip.",
                             {"reason": "fixed_clip"})]
    async with client_for() as client:
        result = await client.call_tool("duplicate_clip", {"clip": 'pattern_editor/"Kick"/clips/0'})
    assert result.is_error
    assert "copy the Pattern clip" in result.content[0].text


async def test_the_duplicate_clip_description_states_the_rules():
    listed, _ = await tools()
    tool = next(t for t in listed if t.name == "duplicate_clip")
    description = " ".join(tool.description.split())
    for words in ("`count` times, end to end", "One undo step", "A Pattern Editor cell cannot be copied",
                  "copy the Pattern clip", "does not remove them", "stale", "list_clips again"):
        assert words in description, words
    assert tool.annotations.destructive_hint is False
    assert not tool.annotations.idempotent_hint


async def test_list_patterns_gives_beats(client_for, fake):
    result = await call(client_for, fake, "list_patterns")
    assert result["patterns"][0]["length"] == 8
    cell = result["rows"][0]["clips"][0]
    assert (cell["length"], cell["steps"], cell["beat"], cell["on"], cell["pattern"]) == (8, 32, True, [0, 8], 0)


async def test_set_steps_and_add_pattern_clip_give_beats(client_for, fake):
    clip = await call(client_for, fake, "set_steps", {"clip": "c", "on": [4]})
    assert (clip["length"], clip["on"], clip["steps"]) == (4, [0, 4, 8], 16)
    added = await call(client_for, fake, "add_pattern_clip", {"track": "t", "start": 16})
    assert (added["kind"], added["pattern"], added["start"], added["length"]) == ("pattern", 1, 16, 4)
    track = await call(client_for, fake, "add_pattern_track")
    assert (track["type"], track["pattern"], track["container"]) == ("pattern", 1, "song")


async def test_automation_tools_give_beats(client_for, fake):
    track = await call(client_for, fake, "add_automation_track")
    assert (track["type"], track["name"]) == ("automation", "Auto")
    clip = await call(client_for, fake, "add_automation_clip", {"track": "t", "start": 16})
    assert (clip["kind"], clip["start"], clip["length"]) == ("automation", 16, 4)
    changed = await call(client_for, fake, "set_automation", {"clip": "c", "replace": []})
    assert changed["clip"]["start"] == 16
    assert (changed["added"], changed["removed"], changed["point_count"]) == (2, 1, 3)
    assert (changed["progression"], changed["tension"]) == ("linear", 0.5)
    linked = await call(client_for, fake, "set_automation_targets", {"clip": "c", "add": ["k"]})
    assert (linked["clip"]["length"], linked["linked"], linked["max"]) == (4, 1, 200)
    assert linked["targets"] == [AUTO_TARGET]


async def test_get_automation_gives_beats_and_tangents_per_beat(client_for, fake):
    a = await call(client_for, fake, "get_automation", {"clip": "c"})
    assert (a["clip"]["start"], a["clip"]["length"]) == (16, 4)
    assert (a["progression"], a["tension"], a["min"], a["max"]) == ("cubic", 1, 0, 200)
    assert a["targets"][1] == {"name": "Tempo", "handle": None, "path": None}
    first, second = a["points"]
    assert first == {"start": 0, "value": 100, "out_value": 100, "in_tan": 0, "out_tan": 24, "locked_tan": True}
    assert (second["start"], second["value"], second["out_value"], second["in_tan"]) == (2, 50, 150, -12)


async def test_a_tangent_read_by_get_automation_goes_back_unchanged(client_for, fake):
    point = (await call(client_for, fake, "get_automation", {"clip": "c"}))["points"][1]
    point = {k: point[k] for k in ("start", "value", "out_value", "in_tan", "out_tan")}
    await call(client_for, fake, "set_automation", {"clip": "c", "add": [point]})
    sent = fake.sent[-1]["params"]["add"][0]
    assert sent == {k: v for k, v in RESULTS["get_automation"]["points"][1].items() if k != "locked_tan"}


async def test_automation_tracks_give_hold(client_for, fake):
    track = await call(client_for, fake, "add_automation_track")
    assert track["hold"] is True
    edited = await call(client_for, fake, "edit_track", {"track": "t", "hold": False})
    assert (edited["name"], edited["hold"]) == ("K1", False)


async def test_the_hold_descriptions_state_the_rules():
    listed, _ = await tools()
    by_name = {t.name: t for t in listed}
    text = by_name["edit_track"].description
    for words in ("One undo step", "Hold after clip end", "gap", "Pattern Editor"):
        assert words in text, words
    assert by_name["edit_track"].annotations.idempotent_hint is True
    assert "hold" in by_name["add_automation_track"].input_schema["properties"]


async def test_rename_track_gives_the_track_after_the_change(client_for, fake):
    t = await call(client_for, fake, "rename_track", {"track": "g:track:1", "name": "Sub"})
    assert (t["handle"], t["path"], t["name"]) == ("g:track:1", 'tracks/"Sub"', "Sub")


async def test_load_file_gives_the_track_and_the_stored_file(client_for, fake):
    result = await call(client_for, fake, "load_file", {"track": "tracks/0", "path": "factorysample:drums/kick01.ogg"})
    assert result["file"] == "factorysample:drums/kick01.ogg"
    assert result["name"] == "kick01"
    assert result["instrument"]["name"] == "audiofileprocessor"


async def test_load_file_gives_no_file_for_plugins_that_store_none(client_for, fake):
    fake.handler = lambda method, params: {**RESULTS["load_file"], "file": None}
    async with client_for() as client:
        result = await client.call_tool("load_file", {"track": "tracks/0", "path": "/presets/a.xiz"})
    assert not result.is_error, result.content[0].text
    assert result.structured_content["file"] is None


async def test_find_files_gives_paths_total_and_truncated(client_for, fake):
    result = await call(client_for, fake, "find_files", {"query": "kick"})
    assert result["files"][0] == RESULTS["find_files"]["files"][0]
    assert result["total"] == 12
    assert result["truncated"] is True


async def test_find_files_limit_is_checked_by_the_schema(client_for, fake):
    fake.handler = socket_results
    async with client_for() as client:
        result = await client.call_tool("find_files", {"limit": 501})
    assert result.is_error
    assert not fake.sent


async def test_find_effects_gives_built_in_and_ladspa_effects(client_for, fake):
    result = await call(client_for, fake, "find_effects", {"query": "echo"})
    assert result["effects"][1]["name"] == "ladspa:tap_echo/tap_stereo_echo"
    assert result["effects"][1]["description"] is None
    assert (result["total"], result["truncated"], result["ladspa_count"]) == (2, False, 202)


async def test_list_effects_gives_the_chain_and_the_links_of_a_peak_controller(client_for, fake):
    result = await call(client_for, fake, "list_effects", {"target": "tracks/0"})
    assert result["enabled"] is True
    delay, peak = result["effects"]
    assert delay == {**EFFECT, "targets": None}
    assert peak["targets"] == [PEAK_TARGET]


async def test_a_missing_effect_has_no_switch_and_no_plugin(client_for, fake):
    missing = {k: v for k, v in EFFECT.items() if k not in ("enabled", "wet_dry")} | {"kind": "missing", "plugin": None}
    fake.handler = lambda method, params: {"target": TRACK, "enabled": True, "effects": [missing]}
    async with client_for() as client:
        result = await client.call_tool("list_effects", {"target": "tracks/0"})
    assert not result.is_error, result.content[0].text
    entry = result.structured_content["effects"][0]
    assert (entry["kind"], entry["plugin"], entry["enabled"], entry["wet_dry"]) == ("missing", None, None, None)


async def test_remove_effect_gives_the_cut_links(client_for, fake):
    result = await call(client_for, fake, "remove_effect", {"effect": "e"})
    assert result["removed"] == {**PEAK_REF, "name": "Peak Controller"}
    assert result["targets"] == [PEAK_TARGET]


async def test_effect_positions_are_checked_by_the_schema(client_for, fake):
    async with client_for() as client:
        moved = await client.call_tool("move_effect", {"effect": "e", "position": -1})
        added = await client.call_tool("add_effect", {"target": "t", "plugin": "delay", "position": -1})
        found = await client.call_tool("find_effects", {"limit": 501})
    assert moved.is_error and added.is_error and found.is_error
    assert fake.sent == []


async def test_list_mixer_channels_gives_sends_and_tracks(client_for, fake):
    result = await call(client_for, fake, "list_mixer_channels")
    assert result["channels"] == [CHANNEL]


async def test_channel_edits_give_what_changed_around_them(client_for, fake):
    renamed = await call(client_for, fake, "rename_mixer_channel", {"channel": "mixer/1", "name": "Drums"})
    assert renamed["old_name"] == "FX 1"
    moved = await call(client_for, fake, "move_mixer_channel", {"channel": "mixer/1", "position": 3})
    assert (moved["index"], moved["automation_to_check"]) == (3, [AUTO_CLIP])
    removed = await call(client_for, fake, "remove_mixer_channel", {"channel": "mixer/1"})
    assert removed["removed"] == {**CHANNEL_REF, "name": "Drums", "index": 1}
    assert removed["tracks_to_master"] == [TRACK]
    assert removed["channels_to_master"] == [{"handle": "g:channel:41", "path": 'mixer/"Snare"'}]
    assert removed["automation_to_check"] == []


async def test_send_edits_give_the_removed_sends(client_for, fake):
    added = await call(client_for, fake, "add_send", {"from_channel": "mixer/1", "to_channel": "mixer/2", "replace": True})
    assert added["removed_sends"] == [{"to": "mixer/0", "to_index": 0, "amount": 0.5}]
    removed = await call(client_for, fake, "remove_send", {"from_channel": "mixer/1", "to_channel": "mixer/0"})
    assert (removed["sends"], removed["removed_sends"][0]["amount"]) == ([], 1)


async def test_a_solo_gives_the_changed_channels(client_for, fake):
    changed = [{"handle": "g:channel:41", "path": 'mixer/"Snare"', "muted": True, "solo": False}]
    fake.handler = lambda method, params: {**KNOB, "name": "Solo", "type": "bool", "changed_channels": changed}
    async with client_for() as client:
        result = await client.call_tool("set_param", {"knob": 'mixer/"Drums"/knobs/"Solo"', "value": True})
    assert not result.is_error, result.content[0].text
    assert result.structured_content["changed_channels"] == changed


SPEED = {
    **KNOB, "handle": "g:knob:61", "path": 'controllers/"Master LFO"/knobs/"Oscillator speed"',
    "name": "Oscillator speed", "min": 0.001, "max": 20, "value": 1.5, "display": "1.5 s", "unit": "s",
}


async def test_list_params_gives_the_sync_of_each_knob_that_can_sync(client_for, fake):
    synced = {**SPEED, "sync": 0.75}
    off = {**SPEED, "name": "Off", "sync": None}
    clamped = {**SPEED, "name": "Clamped", "sync": 32, "sync_off_beat": "clamped"}
    fake.handler = lambda method, params: {"target": LFO_REF, "knobs": [synced, off, clamped, KNOB], "groups": []}
    async with client_for() as client:
        result = await client.call_tool("list_params", {"target": 'controllers/"Master LFO"'})
    assert not result.is_error, result.content[0].text
    synced, off, clamped, volume = result.structured_content["knobs"]
    assert synced["sync"] == 0.75 and "sync_off_beat" not in synced
    # null is "sync off": it stays, so the model can tell it from a knob that cannot sync
    assert "sync" in off and off["sync"] is None
    assert clamped["sync_off_beat"] == "clamped"
    for name in ("sync", "sync_off_beat", "sync_stopped", "multiplier_reset"):
        assert name not in volume, name


async def test_set_param_sync_gives_the_multiplier_reset(client_for, fake):
    fake.handler = lambda method, params: {**SPEED, "sync": params["sync"], "multiplier_reset": True}
    async with client_for() as client:
        result = await client.call_tool("set_param", {"knob": SPEED["path"], "sync": 0.3333})
    assert not result.is_error, result.content[0].text
    assert fake.sent[-1]["params"] == {"knob": SPEED["path"], "sync": 0.3333}
    assert (result.structured_content["sync"], result.structured_content["multiplier_reset"]) == (0.3333, True)


async def test_a_value_on_a_synced_knob_gives_sync_stopped(client_for, fake):
    fake.handler = lambda method, params: {**SPEED, "value": 2, "sync": None, "sync_stopped": 4}
    async with client_for() as client:
        result = await client.call_tool("set_param", {"knob": SPEED["path"], "value": 2})
    assert not result.is_error, result.content[0].text
    assert fake.sent[-1]["params"] == {"knob": SPEED["path"], "value": 2}
    assert (result.structured_content["sync"], result.structured_content["sync_stopped"]) == (None, 4)


async def tempo_result(client_for, fake, reply: dict[str, Any]) -> Any:
    fake.handler = lambda method, params: reply
    async with client_for() as client:
        result = await client.call_tool("set_tempo", {"bpm": reply["tempo"]})
    assert not result.is_error, result.content[0].text
    return result.structured_content


async def test_set_tempo_gives_the_synced_knobs_off_the_beat(client_for, fake):
    off_beat = ['controllers/"Master LFO"/knobs/"Oscillator speed"']
    assert await tempo_result(client_for, fake, {"tempo": 60, "off_beat_syncs": off_beat}) == {
        "tempo": 60, "off_beat_syncs": off_beat,
    }
    assert await tempo_result(client_for, fake, {"tempo": 61, "off_beat_syncs": []}) == {"tempo": 61, "off_beat_syncs": []}


async def test_set_tempo_from_an_lmms_without_sync_gives_no_off_beat_syncs(client_for, fake):
    assert await tempo_result(client_for, fake, {"tempo": 90}) == {"tempo": 90}


async def test_a_sync_error_reaches_the_model(client_for, fake):
    def handler(method, params):
        raise FakeError(-32602, "At this tempo the sync length must be from 0.125 to 8 beats.",
                        {"reason": "out_of_range", "param": "sync", "min_beats": 0.125, "max_beats": 8})

    fake.handler = handler
    async with client_for() as client:
        result = await client.call_tool("set_param", {"knob": SPEED["path"], "sync": 16})
    assert result.is_error
    assert "from 0.125 to 8 beats" in result.content[0].text
    assert "change the tempo first" in result.content[0].text


async def test_the_set_param_schema_takes_sync_as_beats_or_null():
    async with Client(bridge.mcp, raise_exceptions=True) as client:
        listed = {t.name: t for t in (await client.list_tools()).tools}
    schema = listed["set_param"].input_schema
    assert schema["required"] == ["knob"]
    sync = schema["properties"]["sync"]
    assert {"type": "number"} in sync["anyOf"] and {"type": "null"} in sync["anyOf"]
    # No default: an omitted sync and a null sync differ
    assert "default" not in sync
    for words in ("beats", "null stops sync"):
        assert words in sync["description"], words
    assert "not both" in schema["properties"]["value"]["description"]
    knob = listed["list_params"].output_schema["$defs"]["Knob"]["properties"]
    for name in ("sync", "sync_off_beat", "sync_stopped", "multiplier_reset"):
        assert name in knob, name
    assert "off_beat_syncs" in listed["set_tempo"].output_schema["properties"]


async def test_the_sync_descriptions_state_the_rules():
    listed, _ = await tools()
    by_name = {t.name: t.description for t in listed}
    for words in ("tempo sync", "stops sync", "sync_stopped", "multiplier", "multiplier_reset"):
        assert words in by_name["set_param"], words
    assert "off_beat_syncs" in by_name["set_tempo"]
    assert "sync" in by_name["list_params"]


RANGED_TARGET = {**LFO_TARGET, "min": 200, "max": 2000}


async def test_list_params_gives_the_link_range_of_each_controlled_knob(client_for, fake):
    cutoff = {**KNOB, "name": "Cutoff frequency", "controlled": True, "controller": CONTROLLER,
              "link_range": {"min": 2000, "max": 200}}
    wave = {**KNOB, "name": "Waveform", "type": "combo", "min": 0, "max": 3, "step": 1, "value": 0, "default": 0,
            "options": ["Sine", "Triangle", "Saw", "Square"], "controlled": True, "controller": CONTROLLER,
            "link_range": {"min": 0, "max": 2, "min_option": "Sine", "max_option": "Saw"}}
    fake.handler = lambda method, params: {"target": LFO_REF, "knobs": [cutoff, wave, KNOB], "groups": []}
    async with client_for() as client:
        result = await client.call_tool("list_params", {"target": 'tracks/"Bass"'})
    assert not result.is_error, result.content[0].text
    cutoff, wave, volume = result.structured_content["knobs"]
    # min above max: the link is upside down
    assert cutoff["link_range"] == {"min": 2000, "max": 200}
    assert wave["link_range"] == {"min": 0, "max": 2, "min_option": "Sine", "max_option": "Saw"}
    assert "link_range" not in volume


async def test_set_controller_targets_gives_ranged_and_the_ranges(client_for, fake):
    old = {**PEAK_TARGET, "min": 0, "max": 200, "controller": {"kind": "midi", "name": "MIDI controller"}}
    fake.handler = lambda method, params: {
        "controller": LFO_REF, "targets": [RANGED_TARGET], "linked": 0, "unlinked": 0, "ranged": 1, "replaced": [old],
    }
    async with client_for() as client:
        result = await client.call_tool("set_controller_targets", {
            "controller": 'controllers/"Master LFO"', "add": [{"knob": LFO_TARGET["path"], "min": 200, "max": 2000}],
        })
    assert not result.is_error, result.content[0].text
    assert fake.sent[-1]["params"]["add"] == [{"knob": LFO_TARGET["path"], "min": 200, "max": 2000}]
    content = result.structured_content
    assert (content["linked"], content["unlinked"], content["ranged"]) == (0, 0, 1)
    assert content["targets"] == [RANGED_TARGET]
    # The replaced link gives its old range
    assert (content["replaced"][0]["min"], content["replaced"][0]["max"]) == (0, 200)


async def test_set_controller_targets_from_an_lmms_without_ranges_gives_no_ranged(client_for, fake):
    result = await call(client_for, fake, "set_controller_targets", {"controller": "e", "add": ["k"]})
    assert "ranged" not in result
    assert "min" not in result["targets"][0] and "max" not in result["targets"][0]


async def test_list_controllers_and_list_effects_give_the_range_of_each_target(client_for, fake):
    peak = {**PEAK, "targets": [{**PEAK_TARGET, "min": 100, "max": 0}]}
    fake.handler = lambda method, params: (
        {"controllers": [{**LFO, "targets": [RANGED_TARGET]}]} if method == "list_controllers"
        else {"target": TRACK, "enabled": True, "effects": [peak]}
    )
    async with client_for() as client:
        rack = await client.call_tool("list_controllers", {})
        effects = await client.call_tool("list_effects", {"target": 'tracks/"Kick"'})
    assert not rack.is_error, rack.content[0].text
    assert not effects.is_error, effects.content[0].text
    assert rack.structured_content["controllers"][0]["targets"] == [RANGED_TARGET]
    target = effects.structured_content["effects"][0]["targets"][0]
    assert (target["min"], target["max"]) == (100, 0)


async def test_a_second_midi_link_call_changes_only_the_range(client_for, fake):
    fake.handler = lambda method, params: {
        "knob": {**PEAK_TARGET, "min": 20, "max": 80}, "controller": MIDI_LINK, "replaced": None,
    }
    async with client_for() as client:
        result = await client.call_tool("set_midi_controller", {"knob": "k", "cc": 48, "channel": 1, "min": 20, "max": 80})
    assert not result.is_error, result.content[0].text
    assert fake.sent[-1]["params"] == {"knob": "k", "cc": 48, "channel": 1, "min": 20, "max": 80}
    content = result.structured_content
    assert (content["knob"]["min"], content["knob"]["max"]) == (20, 80)
    assert content["replaced"] is None


async def test_a_replaced_midi_link_gives_its_old_range(client_for, fake):
    fake.handler = lambda method, params: {
        "knob": {**PEAK_TARGET, "min": 0, "max": 200}, "controller": MIDI_LINK,
        "replaced": {"kind": "midi", "name": "MIDI ch1 ctrl49", "cc": 49, "channel": 1, "inputs": [], "min": 50, "max": 150},
    }
    async with client_for() as client:
        result = await client.call_tool("set_midi_controller", {"knob": "k", "cc": 48, "replace": True})
    assert not result.is_error, result.content[0].text
    replaced = result.structured_content["replaced"]
    assert (replaced["min"], replaced["max"]) == (50, 150)


async def test_a_range_error_reaches_the_model(client_for, fake):
    def handler(method, params):
        raise FakeError(-32602, "add[0].min: The value is out of range.",
                        {"reason": "out_of_range", "param": "add", "index": 0, "field": "min", "min": 0, "max": 200})

    fake.handler = handler
    async with client_for() as client:
        result = await client.call_tool("set_controller_targets", {"controller": "e", "add": [{"knob": "k", "min": 300}]})
    assert result.is_error
    text = result.content[0].text
    assert "add[0].min: The value is out of range." in text
    assert "from 0 to 200" in text and "null for the limit" in text


async def test_the_range_arguments_have_no_default():
    async with Client(bridge.mcp, raise_exceptions=True) as client:
        listed = {t.name: t for t in (await client.list_tools()).tools}
    midi = listed["set_midi_controller"].input_schema
    assert midi["required"] == ["knob", "cc"]
    targets = listed["set_controller_targets"].input_schema
    entry = targets["$defs"]["LinkEntry"]
    assert entry["required"] == ["knob"]
    for schema in (midi["properties"], entry["properties"]):
        for end in ("min", "max"):
            # No default: an omitted end stays as it is, and a null end is the knob's limit
            assert "default" not in schema[end], end
            assert {"type": "null"} in schema[end]["anyOf"] and {"type": "string"} in schema[end]["anyOf"]
            assert "null" in schema[end]["description"]
    assert '{"knob", "min", "max"}' in targets["properties"]["add"]["description"]
    knob = listed["list_params"].output_schema["$defs"]["Knob"]["properties"]
    assert "link_range" in knob
    assert "ranged" in listed["set_controller_targets"].output_schema["properties"]


async def test_the_range_descriptions_state_the_rules():
    listed, _ = await tools()
    by_name = {t.name: " ".join(t.description.split()) for t in listed}
    for words in ("controller 0 and 1", "step", "min above max inverts", "ranged", "old range"):
        assert words in by_name["set_controller_targets"], words
    for words in ("from min to max of this call", "step", "upside down", "changes only the range", "replaced is null"):
        assert words in by_name["set_midi_controller"], words
    for words in ("link_range", "min_option", "max_option"):
        assert words in by_name["list_params"], words
    assert "min and max" in by_name["list_effects"] and "min and max" in by_name["list_controllers"]


async def test_mixer_arguments_are_checked_by_the_schema(client_for, fake):
    async with client_for() as client:
        moved = await client.call_tool("move_mixer_channel", {"channel": "mixer/1", "position": 0})
        loud = await client.call_tool("add_send", {"from_channel": "mixer/1", "to_channel": "mixer/0", "amount": 1.5})
    assert moved.is_error and loud.is_error
    assert fake.sent == []


async def test_set_controller_targets_gives_the_links_and_the_replaced_controllers(client_for, fake):
    result = await call(client_for, fake, "set_controller_targets", {"controller": "e", "add": ["k"], "replace": True})
    assert result["controller"] == PEAK_REF
    assert result["targets"] == [PEAK_TARGET]
    assert (result["linked"], result["unlinked"]) == (1, 0)
    # A MIDI controller has no handle and no path
    assert result["replaced"][0]["controller"] == {"kind": "midi", "name": "MIDI controller", "handle": None, "path": None}


async def test_list_controllers_gives_the_knobs_and_the_targets(client_for, fake):
    result = await call(client_for, fake, "list_controllers")
    assert result["controllers"] == [LFO]
    knobs = result["controllers"][0]["knobs"]
    # Options come as names, and whole numbers stay whole
    assert knobs["Oscillator waveform"] == "Triangle"
    assert knobs["Oscillator speed"] == 8 and isinstance(knobs["Oscillator speed"], int)


async def test_rack_edits_give_the_entry_and_what_changed(client_for, fake):
    added = await call(client_for, fake, "add_controller", {"name": "Master LFO", "knobs": {"Oscillator speed": 8}})
    assert added == {**LFO, "targets": []}
    renamed = await call(client_for, fake, "rename_controller", {"controller": "controllers/0", "name": "Master LFO"})
    assert (renamed["name"], renamed["old_name"]) == ("Master LFO", "LFO 1")
    removed = await call(client_for, fake, "remove_controller", {"controller": "controllers/0"})
    assert removed["removed"] == {**LFO_REF, "name": "Master LFO"}
    assert removed["targets"] == [LFO_TARGET]
    assert removed["automation_to_check"] == [AUTO_CLIP]


async def test_set_controller_targets_gives_an_lfo_as_the_controller(client_for, fake):
    fake.handler = lambda method, params: {
        "controller": LFO_REF, "targets": [LFO_TARGET], "linked": 1, "unlinked": 0, "replaced": [],
    }
    async with client_for() as client:
        result = await client.call_tool("set_controller_targets", {"controller": 'controllers/"Master LFO"', "add": ["k"]})
    assert not result.is_error, result.content[0].text
    assert result.structured_content["controller"] == LFO_REF


async def test_a_wrong_lfo_knob_value_reaches_the_model(client_for, fake):
    fake.script = [FakeError(-32602, "knobs['Oscillator waveform']: 'User-defined' is not an option.",
                             {"reason": "unknown_option", "param": "knobs", "knob": "Oscillator waveform"})]
    async with client_for() as client:
        result = await client.call_tool("add_controller", {"name": "L", "knobs": {"Oscillator waveform": "User-defined"}})
    assert result.is_error
    assert "'User-defined' is not an option." in result.content[0].text
    assert "option label" in result.content[0].text


async def test_an_unknown_lfo_knob_name_gives_the_names(client_for, fake):
    names = list(LFO_KNOBS)
    fake.script = [FakeError(-32602, "'Speed' is not a knob of an LFO controller.",
                             {"reason": "unknown_knob", "param": "knobs", "knob": "Speed", "names": names})]
    async with client_for() as client:
        result = await client.call_tool("add_controller", {"name": "L", "knobs": {"Speed": 8}})
    assert result.is_error
    text = result.content[0].text
    assert "Nothing was added." in text
    assert '"Oscillator speed"' not in text and "Oscillator speed" in text


MACRO_REF = {"handle": "g:controller:61", "path": 'controllers/"Filter"'}
MACRO_MIDI = {"cc": 48, "channel": 1, "inputs": ["APC Key 25:APC Key 25"]}
MACRO = {**MACRO_REF, "index": 1, "name": "Filter", "kind": "macro", "knobs": {"Value": 0.25}, "targets": [LFO_TARGET],
         "midi": MACRO_MIDI}
MACRO_CONTROLLER = {"kind": "macro", "name": "Filter", **MACRO_REF}
MACRO_VALUE = {"name": "Filter>Value", "handle": "g:knob:9", "path": 'controllers/"Filter"/knobs/"Value"'}


async def test_list_controllers_gives_the_kind_and_the_macro_midi_input(client_for, fake):
    no_input = {**MACRO, "index": 2, "name": "Drive", "midi": None}
    fake.handler = lambda method, params: {"controllers": [{**LFO, "kind": "lfo"}, MACRO, no_input]}
    async with client_for() as client:
        result = await client.call_tool("list_controllers", {})
    assert not result.is_error, result.content[0].text
    lfo, macro, drive = result.structured_content["controllers"]
    assert lfo == {**LFO, "kind": "lfo"}
    # An LFO has no MIDI input: the field is not there
    assert "midi" not in lfo
    assert macro == MACRO
    # A Macro with no input gives midi null
    assert drive["midi"] is None


async def test_list_controllers_gives_the_missing_devices_of_a_macro(client_for, fake):
    kept = {**MACRO_MIDI, "inputs": [], "missing": ["APC Key 25:APC Key 25"]}
    none_missing = {**MACRO, "index": 2, "name": "Drive", "midi": {**MACRO_MIDI, "missing": []}}
    fake.handler = lambda method, params: {"controllers": [{**MACRO, "midi": kept}, none_missing]}
    async with client_for() as client:
        result = await client.call_tool("list_controllers", {})
    assert not result.is_error, result.content[0].text
    macro, drive = result.structured_content["controllers"]
    assert macro["midi"] == kept
    # An empty missing list is not shown
    assert drive["midi"] == MACRO_MIDI


async def test_a_macro_input_from_an_lmms_without_missing_gives_no_missing(client_for, fake):
    fake.handler = lambda method, params: {"controllers": [MACRO]}
    async with client_for() as client:
        result = await client.call_tool("list_controllers", {})
    assert "missing" not in result.structured_content["controllers"][0]["midi"]


async def test_set_midi_controller_on_a_macro_gives_the_dropped_missing_devices(client_for, fake):
    old = {"cc": 48, "channel": 1, "inputs": [], "missing": ["APC Key 25:APC Key 25"]}
    fake.handler = lambda method, params: {
        "knob": MACRO_VALUE, "via": "macro_input", "controller": MACRO_CONTROLLER,
        "midi": {**MACRO_MIDI, "missing": []}, "replaced": old,
    }
    async with client_for() as client:
        result = await client.call_tool("set_midi_controller", {"knob": MACRO_VALUE["path"], "cc": 48, "channel": 1})
    assert not result.is_error, result.content[0].text
    content = result.structured_content
    # The new input has no missing devices: missing is not shown. replaced shows the dropped ones.
    assert content["midi"] == MACRO_MIDI
    assert content["replaced"] == old


async def test_a_macro_input_with_missing_devices_shows_them_in_midi(client_for, fake):
    kept = {**MACRO_MIDI, "missing": ["Launch Control:Launch Control"]}
    fake.handler = lambda method, params: {
        "knob": MACRO_VALUE, "via": "macro_input", "controller": MACRO_CONTROLLER, "midi": kept, "replaced": None,
    }
    async with client_for() as client:
        result = await client.call_tool("set_midi_controller", {"knob": MACRO_VALUE["path"], "cc": 48, "channel": 1})
    assert not result.is_error, result.content[0].text
    assert result.structured_content["midi"] == kept


async def test_the_macro_texts_name_the_missing_devices(client_for):
    async with client_for() as client:
        listed = {t.name: t for t in (await client.list_tools()).tools}
    listing = " ".join(listed["list_controllers"].description.split())
    for words in ("`missing` (only when not empty)", "not connected", "when it comes back", "ask the user to connect it"):
        assert words in listing, words


async def test_rack_entries_from_an_lmms_without_kind_give_no_kind(client_for, fake):
    rack = await call(client_for, fake, "list_controllers")
    assert "kind" not in rack["controllers"][0] and "midi" not in rack["controllers"][0]
    summary = await call(client_for, fake, "get_project_summary")
    assert "kind" not in summary["controllers"][0]


async def test_add_controller_makes_a_macro(client_for, fake):
    fake.handler = lambda method, params: {**MACRO, "targets": [], "midi": None}
    async with client_for() as client:
        result = await client.call_tool("add_controller", {"name": "Filter", "kind": "macro", "knobs": {"Value": 0.25}})
    assert not result.is_error, result.content[0].text
    assert fake.sent[-1]["params"] == {"name": "Filter", "kind": "macro", "knobs": {"Value": 0.25}}
    content = result.structured_content
    assert (content["kind"], content["knobs"], content["midi"]) == ("macro", {"Value": 0.25}, None)


async def test_the_summary_and_a_controlled_knob_give_the_kind(client_for, fake):
    summary = {**RESULTS["get_project_summary"], "controllers": [
        {**LFO_REF, "name": "Master LFO", "kind": "lfo"}, {**MACRO_REF, "name": "Filter", "kind": "macro"},
    ]}
    cutoff = {**KNOB, "name": "Cutoff frequency", "controlled": True, "controller": MACRO_CONTROLLER}
    fake.handler = lambda method, params: (
        summary if method == "get_project_summary" else {"target": LFO_REF, "knobs": [cutoff], "groups": []}
    )
    async with client_for() as client:
        s = await client.call_tool("get_project_summary", {})
        params = await client.call_tool("list_params", {"target": 'tracks/"Bass"'})
    assert not s.is_error, s.content[0].text
    assert not params.is_error, params.content[0].text
    assert [c["kind"] for c in s.structured_content["controllers"]] == ["lfo", "macro"]
    assert params.structured_content["knobs"][0]["controller"] == MACRO_CONTROLLER


async def test_set_midi_controller_on_a_macro_value_sets_its_input(client_for, fake):
    old = {"cc": 49, "channel": 0, "inputs": []}
    fake.handler = lambda method, params: {
        "knob": MACRO_VALUE, "via": "macro_input", "controller": MACRO_CONTROLLER, "midi": MACRO_MIDI, "replaced": old,
    }
    async with client_for() as client:
        result = await client.call_tool("set_midi_controller", {"knob": MACRO_VALUE["path"], "cc": 48, "channel": 1})
    assert not result.is_error, result.content[0].text
    content = result.structured_content
    assert (content["via"], content["midi"], content["replaced"]) == ("macro_input", MACRO_MIDI, old)
    assert content["controller"] == MACRO_CONTROLLER


async def test_removing_a_macro_input_gives_midi_null(client_for, fake):
    fake.handler = lambda method, params: {
        "knob": MACRO_VALUE, "via": "macro_input", "controller": MACRO_CONTROLLER, "midi": None, "replaced": MACRO_MIDI,
    }
    async with client_for() as client:
        result = await client.call_tool("set_midi_controller", {"knob": MACRO_VALUE["path"], "cc": None})
    assert not result.is_error, result.content[0].text
    assert fake.sent[-1]["params"] == {"knob": MACRO_VALUE["path"], "cc": None}
    content = result.structured_content
    assert content["midi"] is None and content["replaced"] == MACRO_MIDI


async def test_a_midi_link_gives_no_via_and_no_midi(client_for, fake):
    replaced = {**MIDI_LINK, "cc": 49}
    fake.handler = lambda method, params: {"knob": PEAK_TARGET, "controller": MIDI_LINK, "replaced": replaced}
    async with client_for() as client:
        result = await client.call_tool("set_midi_controller", {"knob": "k", "cc": 48, "replace": True})
    assert not result.is_error, result.content[0].text
    content = result.structured_content
    assert "via" not in content and "midi" not in content
    # The replaced MIDI link stays a controller, with its kind and name
    assert {k: content["replaced"][k] for k in replaced} == replaced


async def test_macro_errors_reach_the_model(client_for, fake):
    fake.script = [
        FakeError(-32602, "'xy' is not a controller kind.",
                  {"reason": "unknown_kind", "param": "kind", "kinds": ["lfo", "macro"]}),
        FakeError(-32602, "The MIDI input of a Macro has no range.", {"reason": "no_range_on_macro_input", "param": "min"}),
    ]
    async with client_for() as client:
        kind = await client.call_tool("add_controller", {"name": "X", "kind": "xy"})
        ranged = await client.call_tool("set_midi_controller", {"knob": MACRO_VALUE["path"], "cc": 48, "min": 0.2})
    assert kind.is_error and ranged.is_error
    assert 'Use kind "lfo" or "macro"' in kind.content[0].text and "Nothing was added." in kind.content[0].text
    assert "omit min and max" in ranged.content[0].text and "set_controller_targets" in ranged.content[0].text


async def test_the_macro_descriptions_state_the_rules():
    listed, _ = await tools()
    by_name = {t.name: " ".join(t.description.split()) for t in listed}
    for words in ("LFO or Macro", '"Value"', "set_param", "automation clip", "MIDI input"):
        assert words in by_name["add_controller"], words
    for words in ('"lfo" or "macro"', "midi", "count LFOs and Macros"):
        assert words in by_name["list_controllers"], words
    for words in ("macro_input", "own MIDI input", "makes no link", "no min or max", "cc null removes the input"):
        assert words in by_name["set_midi_controller"], words
    for name in ("rename_controller", "remove_controller"):
        assert "LFO or Macro" in by_name[name], name
    async with Client(bridge.mcp, raise_exceptions=True) as client:
        add = {t.name: t for t in (await client.list_tools()).tools}["add_controller"].input_schema
    assert add["required"] == ["name"]
    assert '"macro"' in add["properties"]["kind"]["description"]


RICH_KNOB = {
    **KNOB, "name": "Env attack", "unit": None, "time_ms": 1250, "options": None, "unused": True,
    "description": "Time = 5 s x value^2", "controlled": True, "controller": CONTROLLER,
}
RICH_KNOB = {k: v for k, v in RICH_KNOB.items() if v is not None}


async def test_list_params_gives_the_knob_data_and_the_controller(client_for, fake):
    group = {"path": 'tracks/"Bass"/knobs/"Arpeggio"', "name": "Arpeggio", "count": 6,
             "description": 'These knobs do nothing while "Arpeggio enabled" is off.'}
    pitch = {**KNOB, "name": "Pitch", "unit": "cents", "description": 'The range is set by "Pitch range".'}
    wave = {**KNOB, "name": "Waveform", "type": "int", "options": ["Saw", "Triangle", "Square"]}
    fake.handler = lambda method, params: {"target": TRACK, "knobs": [RICH_KNOB, pitch, wave], "groups": [group]}
    async with client_for() as client:
        result = await client.call_tool("list_params", {"target": "tracks/0"})
    assert not result.is_error, result.content[0].text
    rich, cents, options = result.structured_content["knobs"]
    assert (rich["time_ms"], rich["unused"], rich["description"]) == (1250, True, "Time = 5 s x value^2")
    assert rich["controller"] == CONTROLLER
    assert (cents["unit"], cents["description"]) == ("cents", 'The range is set by "Pitch range".')
    assert options["options"] == ["Saw", "Triangle", "Square"]
    assert result.structured_content["groups"][0]["description"] == group["description"]


async def test_the_knob_schema_names_the_new_fields():
    async with Client(bridge.mcp, raise_exceptions=True) as client:
        listed = {t.name: t for t in (await client.list_tools()).tools}
    knob = listed["list_params"].output_schema["$defs"]["Knob"]["properties"]
    for name in ("unit", "time_ms", "options", "unused", "description", "controller"):
        assert name in knob, name
    assert "description" in listed["list_params"].output_schema["$defs"]["KnobGroup"]["properties"]
    track = listed["list_tracks"].output_schema["$defs"]["Track"]["properties"]
    assert "effect_count" in track
    target = listed["get_automation"].output_schema["$defs"]["AutomationTarget"]["properties"]
    for name in ("unit", "unused", "controller"):
        assert name in target, name


async def test_undo_gives_a_result(client_for, fake):
    assert await call(client_for, fake, "undo") == {"undone": True}


async def test_a_new_key_from_lmms_reaches_the_model(client_for, fake):
    fake.handler = lambda m, p: {"tempo": 128, "new_in_v2": "x"}
    async with client_for() as client:
        result = await client.call_tool("set_tempo", {"bpm": 128})
    assert result.structured_content == {"tempo": 128, "new_in_v2": "x"}


@pytest.mark.parametrize(
    ("tool", "arguments", "text"),
    [
        ("add_midi_clip", {"track": "t", "start": 0.01}, "Param 'start' is 0.01 beats, which is not on the grid"),
        ("transport", {"action": "seek", "position": 0.3}, "Param 'position'"),
        ("set_notes", {"clip": "c", "add": [{"start": 0, "length": 1, "pitch": "H4"}]}, "Param 'add[0].pitch' is 'H4', which is not a note name"),
        ("set_notes", {"clip": "c", "add": [{"start": 0, "length": 1, "pitch": 128}]}, "from 0 (C-1) to 127 (G9)"),
        ("set_notes", {"clip": "c", "remove": [{"start": 0.1, "pitch": 60}]}, "Param 'remove[0].start'"),
        ("add_automation_clip", {"track": "t", "start": 0, "length": 0.3}, "Param 'length'"),
        ("set_automation", {"clip": "c", "add": [{"start": 0.01, "value": 1}]}, "Param 'add[0].start'"),
        ("set_automation", {"clip": "c", "remove": [0, 0.1]}, "Param 'remove[1]'"),
    ],
)
async def test_a_bad_value_is_a_tool_error_and_sends_nothing(client_for, fake, tool, arguments, text):
    async with client_for() as client:
        result = await client.call_tool(tool, arguments)
    assert result.is_error
    assert text in result.content[0].text
    assert "Nothing changed" in result.content[0].text
    assert [m for m in fake.methods_called() if m != "hello"] == []


async def test_an_argument_out_of_range_is_refused_by_the_schema(client_for, fake):
    async with client_for() as client:
        result = await client.call_tool("set_notes", {"clip": "c", "add": [{"start": 0, "length": 1, "pitch": 60, "volume": 201}]})
    assert result.is_error
    assert fake.sent == []


async def test_the_schema_refuses_a_bad_progression_or_tension(client_for, fake):
    async with client_for() as client:
        for arguments in ({"clip": "c", "progression": "smooth"}, {"clip": "c", "tension": 1.5},
                          {"clip": "c", "add": [{"start": 0, "value": 1, "curve": 2}]}):
            result = await client.call_tool("set_automation", arguments)
            assert result.is_error, arguments
    assert fake.sent == []


async def test_a_point_error_reaches_the_model_in_beats(client_for, fake):
    fake.script = [FakeError(-32602, "remove[1]: No point has start 7.",
                             {"reason": "point_not_found", "param": "remove", "index": 1, "start": 96})]
    async with client_for() as client:
        result = await client.call_tool("set_automation", {"clip": "c", "remove": [0, 2]})
    assert result.is_error
    assert "remove[1]: this clip has no point at beat 2. Nothing changed." in result.content[0].text


async def test_a_socket_error_reaches_the_model_in_beats(client_for, fake):
    fake.script = [FakeError(-32602, "remove[0]: no note has start 96 and key 61.",
                             {"reason": "note_not_found", "param": "remove", "index": 0, "start": 96, "key": 61})]
    async with client_for() as client:
        result = await client.call_tool("set_notes", {"clip": "c", "remove": [{"start": 2, "pitch": "C#4"}]})
    assert result.is_error
    assert "remove[0]: this clip has no note at beat 2 with pitch 61 (C#4)" in result.content[0].text


# ---------------------------------------------------------------------------
# Units
# ---------------------------------------------------------------------------


def test_beats_to_ticks():
    assert to_ticks(1, "x") == 48
    assert to_ticks(0.25, "x") == 12
    assert to_ticks(1 / 48, "x") == 1
    assert to_ticks((1 / 48) * 7, "x") == 7  # Float error is allowed
    assert to_ticks(1 / 3, "x") == 16  # A triplet eighth note is on the grid


@pytest.mark.parametrize(
    ("beats", "ticks"),
    [(5.8333, 280), (5.83333, 280), (0.5833, 28), (0.3333, 16), (0.6667, 32), (1000.8333, 48040), (-0.5833, -28)],
)
def test_a_typed_value_with_4_or_more_decimals_is_on_the_grid(beats, ticks):
    assert to_ticks(beats, "x") == ticks


@pytest.mark.parametrize("beats", [5.83, 5.833, 0.01, 0.3, 1 / 96, 1.99])
def test_a_value_off_the_grid_is_refused(beats):
    with pytest.raises(BadValue, match="not on the grid"):
        to_ticks(beats, "x")


@pytest.mark.parametrize("beats", [5.83, 5.833, 0.01, 0.3, 0.5, 1.99])
def test_the_suggestion_in_the_error_is_accepted(beats):
    try:
        to_ticks(beats, "x")
        return
    except BadValue as exc:
        match = re.search(r"for example (-?[0-9.]+)", exc.text)
    assert match is not None
    suggestion = float(match.group(1))
    assert abs(suggestion - beats) <= 1 / 96
    to_ticks(suggestion, "x")


def test_the_suggestion_shows_beats_and_48ths():
    with pytest.raises(BadValue) as info:
        to_ticks(5.83, "start")
    assert "for example 5.8333 (5 + 40/48 beats)" in info.value.text


def test_note_names():
    assert to_key("C4") == 60
    assert to_key("c4") == 60
    assert to_key("A4") == 69
    assert to_key("F#3") == 54
    assert to_key("Bb2") == 46
    assert to_key("C-1") == 0
    assert to_key("G9") == 127
    assert to_key("60") == 60
    assert to_key(127) == 127
    for key in range(128):
        assert to_key(note_name(key)) == key


# ---------------------------------------------------------------------------
# Metadata
# ---------------------------------------------------------------------------


async def tools():
    async with Client(bridge.mcp, raise_exceptions=True) as client:
        return (await client.list_tools()).tools, client.instructions


async def test_descriptions_have_no_docstring_indent():
    # Python 3.13 removes the docstring indent when it compiles; Python 3.10 to 3.12 do not.
    # The model must get the same text on each Python, with no indent.
    listed, _ = await tools()
    for tool in listed:
        assert tool.description == inspect.cleandoc(tool.description), tool.name


async def test_descriptions_are_short_and_every_argument_has_one():
    listed, _ = await tools()
    for tool in listed:
        assert tool.description and len(tool.description) < 1000, tool.name
        schema = tool.input_schema
        for name, prop in schema.get("properties", {}).items():
            assert prop.get("description"), f"{tool.name}.{name}"
        for model, definition in schema.get("$defs", {}).items():
            for name, prop in definition.get("properties", {}).items():
                assert prop.get("description"), f"{tool.name}.{model}.{name}"


async def test_every_tool_has_annotations_and_an_output_schema():
    listed, _ = await tools()
    by_name = {t.name: t for t in listed}
    for tool in listed:
        assert tool.annotations is not None, tool.name
        assert tool.annotations.open_world_hint is False
        assert tool.output_schema is not None, tool.name
    for name in ("get_project_summary", "list_tracks", "list_clips", "get_notes", "list_plugins", "list_params",
                 "find_files", "list_patterns", "get_automation"):
        assert by_name[name].annotations.read_only_hint is True
    for name in ("remove_track", "remove_clip", "set_notes", "set_automation"):
        assert by_name[name].annotations.destructive_hint is True
    for name in ("set_param", "set_tempo", "transport", "rename_track", "edit_clip", "set_steps"):
        assert by_name[name].annotations.idempotent_hint is True
    load = by_name["load_file"].annotations
    assert load.read_only_hint is False
    assert load.destructive_hint is False
    assert not load.idempotent_hint


async def test_descriptions_state_what_cannot_be_undone():
    listed, _ = await tools()
    by_name = {t.name: t.description for t in listed}
    for name in ("add_instrument_track", "add_pattern_track", "add_automation_track", "set_automation_targets",
                 "remove_track", "set_loop"):
        assert "cannot be undone" in by_name[name]
    assert "confirm" in by_name["remove_track"]
    assert "any kind" in by_name["remove_track"]
    assert "Pattern Editor" in by_name["remove_track"]
    for name in ("rename_track", "edit_clip", "remove_clip", "add_pattern_clip", "set_steps",
                 "add_automation_clip", "set_automation"):
        assert "One undo step" in by_name[name]
    assert "user's own edit" in by_name["undo"]
    assert "One undo step" in by_name["load_file"]


async def test_the_load_file_description_states_the_rules():
    listed, _ = await tools()
    text = next(t.description for t in listed if t.name == "load_file")
    for words in ("never changes", "stop all audio", '"Bank" and "Patch"', "set_param", "General MIDI",
                  "knob handles are invalid"):
        assert words in text, words


async def test_the_automation_descriptions_state_the_rules():
    listed, _ = await tools()
    by_name = {t.name: t.description for t in listed}
    for name in ("get_automation", "set_automation"):
        for words in ("stored units per beat", "log scale stores linear values"):
            assert words in by_name[name], (name, words)
    assert 'progression "cubic"' in by_name["set_automation"]
    assert "knob's own units" in by_name["set_automation"]
    for words in ("adds a point at 0", "same range and scale", "range 0 to 1"):
        assert words in by_name["set_automation_targets"], words


async def test_the_effect_mixer_and_controller_descriptions_state_the_rules():
    listed, _ = await tools()
    by_name = {t.name: t.description for t in listed}
    assert "ladspa:<file>/<label>" in by_name["find_effects"]
    assert "ladspa:<file>/<label>" in by_name["add_effect"]
    for name in ("add_effect", "remove_effect", "move_effect"):
        assert "One undo step" in by_name[name], name
    for name in ("add_mixer_channel", "rename_mixer_channel", "move_mixer_channel", "remove_mixer_channel",
                 "add_send", "remove_send", "set_controller_targets"):
        assert "cannot be undone" in by_name[name], name
    assert "Ask the user to confirm first" in by_name["remove_mixer_channel"]
    assert "Ask the user first" in by_name["set_controller_targets"] or "ask the user first" in by_name["set_controller_targets"]
    for words in ("option name", '"Mixer channel"', "mixer channel path", "controller", "unused"):
        assert words in by_name["set_param"], words
    for words in ("unused", "time_ms", "description", "effect", "mixer channel"):
        assert words in by_name["list_params"], words


async def test_the_rack_descriptions_state_the_rules():
    listed, _ = await tools()
    by_name = {t.name: t.description for t in listed}
    for name in ("add_controller", "rename_controller", "remove_controller"):
        assert "cannot be undone" in by_name[name], name
    assert "the links are cut" in by_name["remove_controller"]
    assert "Ask the user to confirm first" in by_name["remove_controller"]
    assert "automation_to_check" in by_name["remove_controller"]
    assert "nothing is added" in by_name["add_controller"]
    assert "old_name" in by_name["rename_controller"]
    assert "period in" in by_name["list_controllers"]
    text = by_name["set_controller_targets"]
    for words in ("rack LFO", '"Oscillator waveform"', '"Frequency Multiplier"', "whole-number knobs", "loop"):
        assert words in text, words
    by_schema = {t.name: t.input_schema for t in listed}
    assert 'controllers/"Master LFO"' in by_schema["set_controller_targets"]["properties"]["controller"]["description"]
    assert "loses its knob links" in by_schema["set_automation"]["properties"]["replace"]["description"]


async def test_the_new_tools_have_the_right_annotations():
    listed, _ = await tools()
    by_name = {t.name: t.annotations for t in listed}
    for name in ("find_effects", "list_effects", "list_mixer_channels", "list_controllers"):
        assert by_name[name].read_only_hint is True, name
    for name in ("remove_effect", "remove_mixer_channel", "remove_send", "remove_controller"):
        assert by_name[name].destructive_hint is True, name
    assert by_name["add_controller"].destructive_hint is False
    for name in ("move_effect", "rename_mixer_channel", "move_mixer_channel", "rename_controller"):
        assert by_name[name].idempotent_hint is True, name


async def test_the_primer_is_there_and_short():
    _, instructions = await tools()
    assert instructions == bridge.INSTRUCTIONS
    assert len(instructions) < 5480
    for word in ("beat", "quarter note", "C4 = 60", "handle", "path", "get_project_summary", "undo", "#<n>",
                 "find_files", "needs_file", "load_file", "file_types", "pattern_editor/", "set_steps",
                 'tracks/"Bass"/effects/"Delay"', 'mixer/"Drums"', "mixer/0", 'mixer/"Drums"/sends/"Reverb"',
                 '"Filter enabled"', '"Arpeggio enabled"', '"Osc 1 wavetable enabled"', '"Send to Reverb"',
                 "unused", "Peak Controller", "set_controller_targets", '"Base value"', '"Modulation amount"',
                 "To repeat a loop, use duplicate_clip, not one add call for each copy",
                 'controllers/"Master LFO"', 'controllers/"Master LFO"/knobs/"Oscillator speed"', "controllers/<n>",
                 "list_controllers", "add_controller", "rename_controller", "remove_controller",
                 "rack controller tools cannot be undone", "ask the user before you remove a track, a mixer channel or a rack controller",
                 "no points loses its links when the project is saved and opened again",
                 "The sync length is in beats", "Custom n/d in LMMS is n/d beats", "sync null stops sync",
                 "so does a value", "automation clip on the knob wins over sync",
                 "A controller link keeps sync, but sync does nothing", "off_beat_syncs",
                 "min and max are the knob values at controller 0 and 1", "option names", "min above max inverts",
                 '{"knob", "min", "max"}', "A second call on a linked knob changes only the range",
                 "null puts an end back to the knob's limit", "replace resets the range", "link range",
                 'add_controller kind "macro"', 'one knob, "Value" (0 to 1)', "set_controller_targets and link ranges",
                 'set_midi_controller on "Value"', "own MIDI input (no range)", "the APC, set_param and automation",
                 "the APC must", "pass the value first (pickup), and a clip blocks it",
                 'A link on "Value" stops all three',
                 "open_project opens a song", "save_project first", "ask the user before discard",
                 "(New, Open or open_project)", "set_loop, open_project and",
                 "not connected (missing) and connects it when it comes back", "ask the user to connect it",
                 'set_midi_controller on "Value" drops it', "driver_error not null: ask the user to restart LMMS"):
        assert word in instructions, word


def test_results_serialize():
    json.dumps(RESULTS)


async def test_list_midi_devices_gives_the_names_and_the_automatic_input(client_for, fake):
    d = await call(client_for, fake, "list_midi_devices")
    assert (d["driver"], d["has_device_list"]) == ("CoreMIDI", True)
    assert d["inputs"][1] == {"name": "IAC Driver:Bus 1", "automatic": True}
    assert d["outputs"][0] == {"name": "APC Key 25:APC Key 25"}


async def test_a_raw_driver_gives_empty_lists(client_for, fake):
    raw = {"driver": "Dummy MIDI", "has_device_list": False, "inputs": [], "outputs": []}
    fake.handler = lambda method, params: raw
    async with client_for() as client:
        result = await client.call_tool("list_midi_devices", {})
    assert result.structured_content == raw


async def test_list_midi_devices_gives_the_driver_error(client_for, fake):
    error = "CoreMIDI cannot connect to the MIDI server of macOS (status -304). There are no MIDI devices until you restart LMMS."
    failed = {"driver": "CoreMIDI", "has_device_list": True, "inputs": [], "outputs": [], "driver_error": error}
    fake.handler = lambda method, params: failed
    async with client_for() as client:
        result = await client.call_tool("list_midi_devices", {})
    assert not result.is_error, result.content[0].text
    assert result.structured_content == failed


async def test_a_working_driver_gives_driver_error_null(client_for, fake):
    working = {**RESULTS["list_midi_devices"], "driver_error": None}
    fake.handler = lambda method, params: working
    async with client_for() as client:
        result = await client.call_tool("list_midi_devices", {})
    assert result.structured_content == working


async def test_an_lmms_without_driver_error_gives_no_driver_error(client_for, fake):
    assert "driver_error" not in await call(client_for, fake, "list_midi_devices")


async def test_the_list_midi_devices_text_says_to_restart_lmms(client_for):
    async with client_for() as client:
        listed = {t.name: t for t in (await client.list_tools()).tools}
    description = " ".join(listed["list_midi_devices"].description.split())
    for words in ("driver_error not null", "the driver cannot work (no devices)", "ask the user to restart LMMS"):
        assert words in description, words


async def test_tracks_give_their_midi_devices(client_for, fake):
    instrument, sample, pattern = (await call(client_for, fake, "list_tracks"))["tracks"]
    assert instrument["midi"] == MIDI
    assert sample["midi"] is None and pattern["midi"] is None


async def test_set_midi_devices_gives_the_track(client_for, fake):
    t = await call(client_for, fake, "set_midi_devices", {"track": "tracks/0", "inputs": ["APC Key 25:APC Key 25"]})
    assert t["handle"] == TRACK["handle"]
    assert t["midi"]["inputs"] == ["APC Key 25:APC Key 25"]


async def test_set_midi_devices_texts_give_the_pad_recipe_and_the_limits(client_for):
    async with client_for() as client:
        listed = {t.name: t for t in (await client.list_tools()).tools}
    tool = listed["set_midi_devices"]
    description = " ".join(tool.description.split())
    for words in ("replaces the full set", "not with the switch", "undo does not bring them back",
                  "list_midi_devices", '"Base velocity" to 127', "First note", "Last note", "Base note",
                  "channel 1", "connect devices before LMMS starts"):
        assert words in description, words
    listing = listed["list_midi_devices"]
    description = " ".join(listing.description.split())
    for words in ("not ASCII", "Input channel", "No tool changes it", "Receive MIDI-events"):
        assert words in description, words


async def test_set_midi_controller_gives_the_new_and_the_old_link(client_for, fake):
    result = await call(client_for, fake, "set_midi_controller", {"knob": "k", "cc": 48, "replace": True})
    assert result["knob"]["path"] == PEAK_TARGET["path"]
    assert result["controller"] == {**MIDI_LINK, "handle": None, "path": None}
    assert result["replaced"]["cc"] == 49


async def test_set_midi_controller_refuses_a_cc_out_of_range(client_for, fake):
    async with client_for() as client:
        result = await client.call_tool("set_midi_controller", {"knob": "k", "cc": 128})
    assert result.is_error
    assert fake.sent == []


# ---------------------------------------------------------------------------
# open_project
# ---------------------------------------------------------------------------


async def test_open_project_gives_the_file_the_new_gen_and_the_load_errors(client_for, fake):
    opened = {"file": "/music/old.mmp", "gen": "c3d4",
              "load_errors": ["The plugin 'zynaddsubfx' is not installed.", "Sample not found: /x/kick.wav"]}
    fake.handler = lambda method, params: opened
    async with client_for() as client:
        result = await client.call_tool("open_project", {"path": "/music/old.mmp"})
    assert not result.is_error, result.content[0].text
    assert result.structured_content == opened


async def test_open_project_without_load_errors_gives_an_empty_list(client_for, fake):
    o = await call(client_for, fake, "open_project", {"path": "/music/other.mmpz"})
    assert o == {"file": "/music/other.mmpz", "gen": "b72c", "load_errors": []}


async def test_unsaved_changes_reach_the_model(client_for, fake):
    fake.script = [
        FakeError(-32012, "The song has unsaved changes.",
                  {"reason": "unsaved_changes", "modified": True, "recovered": False}),
    ]
    async with client_for() as client:
        result = await client.call_tool("open_project", {"path": "/music/other.mmpz"})
    assert result.is_error
    t = result.content[0].text
    assert "Nothing changed." in t and "save_project" in t and "discard true" in t and "ask the user" in t
    assert "modified: True" in t


async def test_open_project_errors_get_the_open_project_text(client_for, fake):
    fake.script = [
        FakeError(-32602, "The file does not exist.", {"reason": "file_not_found", "param": "path"}),
        FakeError(-32012, "LMMS could not load the file.", {"reason": "load_failed", "file": "/m/a.mmp"}),
        FakeError(-32602, "The file does not exist.", {"reason": "file_not_found", "param": "path"}),
    ]
    async with client_for() as client:
        missing = await client.call_tool("open_project", {"path": "/m/b.mmp"})
        failed = await client.call_tool("open_project", {"path": "/m/a.mmp"})
        sample = await client.call_tool("load_file", {"track": "tracks/0", "path": "/m/kick.wav"})
    assert "the path of the song file" in missing.content[0].text
    assert "The current song is still open." in failed.content[0].text
    assert "find_files" in sample.content[0].text


async def test_the_open_project_description_states_the_rules():
    listed, _ = await tools()
    tool = {t.name: t for t in listed}["open_project"]
    assert tool.annotations.destructive_hint is True
    assert not tool.annotations.read_only_hint
    text = " ".join(tool.description.split())
    for words in ("save_project", "discard true", "never opens a dialog", "recovered after a crash", "stops playback", "cannot be undone",
                  "all old handles are invalid", "list_tracks again", "load_errors", "missing plugins or samples"):
        assert words in text, words
    schema = tool.input_schema
    assert schema["required"] == ["path"]
    assert ".mmpz" in schema["properties"]["path"]["description"]
    assert "Ask the user first" in schema["properties"]["discard"]["description"]
    assert schema["properties"]["discard"]["default"] is False
