"""The tools: each one sends the correct method and params, and changes the units both ways.

The tools run in the real server, through the in-memory client, on a fake connection.
"""

from __future__ import annotations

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
CLIP_ENTRY = {**CLIP, "index": 0, "kind": "midi", "name": "", "start": 192, "length": 384, "muted": False, "note_count": 2}

AUTO_CLIP = {"handle": "g:clip:8", "path": 'tracks/"Auto"/clips/0'}
AUTO_TARGET = {"name": "Bass>Volume", "handle": "g:knob:3", "path": 'tracks/"Bass"/knobs/"Volume"'}

# A socket result of each method, in ticks
RESULTS: dict[str, Any] = {
    "get_project_summary": {
        "gen": "g", "file": None, "modified": True, "tempo": 120,
        "time_signature": {"numerator": 7, "denominator": 8}, "ticks_per_bar": 168, "beats_per_bar": 3.5,
        "length": 1344, "transport": TRANSPORT, "loop": LOOP,
        "tracks": [{**TRACK, "type": "instrument", "name": "Bass"}],
    },
    "list_tracks": {"tracks": [
        TRACK_ENTRY,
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
        "type": "automation", "name": "Auto", "path": 'tracks/"Auto"', "clip_count": 0,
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
    "set_tempo": {"tempo": 128},
    "transport": TRANSPORT,
    "set_loop": LOOP,
    "undo": {},
    "redo": {},
    "save_project": {"file": "/music/song.mmpz", "modified": False},
    "load_file": {
        **TRACK_ENTRY, "name": "kick01",
        "instrument": {"name": "audiofileprocessor", "display_name": "AudioFileProcessor"},
        "file": "factorysample:drums/kick01.ogg",
    },
    "find_files": {
        "files": [{"path": "factorysample:drums/kick01.ogg", "absolute": "/lmms/data/samples/drums/kick01.ogg", "size": 9876}],
        "total": 12, "truncated": True,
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
    ("save_project", {}, {}),
    ("save_project", {"path": "/music/a.mmp", "overwrite": True}, {"path": "/music/a.mmp", "overwrite": True}),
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


async def test_the_primer_is_there_and_short():
    _, instructions = await tools()
    assert instructions == bridge.INSTRUCTIONS
    assert len(instructions) < 2000
    for word in ("beat", "quarter note", "C4 = 60", "handle", "path", "get_project_summary", "undo", "#<n>",
                 "find_files", "needs_file", "load_file", "file_types", "pattern_editor/", "set_steps"):
        assert word in instructions


def test_results_serialize():
    json.dumps(RESULTS)
