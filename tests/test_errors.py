from __future__ import annotations

from lmms_mcp.errors import LmmsReplyError, describe


def text(code, message, data=None, method=None):
    return LmmsReplyError(code, message, data, method).text


def test_busy_asks_the_user_to_close_dialogs():
    t = text(-32011, "LMMS is busy. Try again soon.", {"retry": True})
    assert t.startswith("LMMS is busy: a project is loading or a dialog is open.")
    assert "LMMS is busy. Try again soon." in t


def test_project_replaced_says_to_read_the_project_again():
    t = text(-32010, "The project was replaced.", {"reason": "project_replaced", "handle": "a:track:1"})
    assert "All handles are invalid" in t
    assert "get_project_summary" in t


def test_stale_object_says_to_list_again():
    t = text(-32010, "No such track.", {"reason": "not_found", "handle": "g:track:9"})
    assert t.startswith("This object no longer exists (deleted or undone). List again")
    assert "g:track:9" in t
    assert "No such track." in t


def test_a_handle_of_the_wrong_kind_is_not_called_deleted():
    t = text(-32010, "This handle is not a track.", {"reason": "wrong_kind", "param": "track", "handle": "g:knob:9"})
    assert t.startswith("This handle is not a track. Use a handle of the kind")
    assert "no longer exists" not in t


def test_path_not_found_shows_the_names():
    t = text(
        -32010,
        'Nothing matches "Bas" in the path.',
        {"reason": "path_not_found", "segment": '"Bas"', "names": ["Bass", "Drums"]},
    )
    assert 'Nothing matches "Bas" in the path.' in t
    assert "Bass, Drums" in t


def test_path_not_found_shows_only_50_names():
    names = [f"n{i}" for i in range(60)]
    t = text(-32010, "Nothing matches.", {"reason": "path_not_found", "names": names})
    assert "n49" in t
    assert "n50" not in t
    assert "and 10 more" in t


def test_ambiguous_path_shows_each_match():
    t = text(
        -32602,
        'More than one track is named "Bass". Use a handle or an index.',
        {
            "reason": "ambiguous_path",
            "matches": [{"index": 0, "handle": "g:track:1"}, {"index": 3, "handle": "g:track:4"}],
        },
    )
    assert "index 0 (handle g:track:1)" in t
    assert "index 3 (handle g:track:4)" in t
    assert "Use a handle or an index" in t


def test_ambiguous_knob_path_says_to_use_the_path_with_the_suffix():
    t = text(
        -32602,
        'More than one item is named "Cutoff frequency" at this level. Use the path with #<n>.',
        {
            "reason": "ambiguous_path",
            "segment": '"Cutoff frequency"',
            "matches": [
                {"name": "Cutoff frequency", "path": 'tracks/0/knobs/"Cutoff frequency"#0', "count": 9},
                {
                    "name": "Cutoff frequency",
                    "path": 'tracks/0/knobs/"Cutoff frequency"#1',
                    "count": 1,
                    "handle": "g:knob:7",
                },
            ],
        },
    )
    assert "Use the path with #<n>" in t
    assert "Use a handle or an index" not in t
    assert 'tracks/0/knobs/"Cutoff frequency"#0 (group of 9 knobs)' in t
    assert 'tracks/0/knobs/"Cutoff frequency"#1 (knob, handle g:knob:7)' in t


def test_invalid_params_and_not_allowed_give_the_message_and_param():
    t = text(-32602, "The value is out of range.", {"param": "value", "reason": "out_of_range", "min": 0, "max": 1})
    assert t.startswith("The value is out of range.")
    assert "param: value" in t
    assert "min: 0" in t
    assert text(-32012, "Nothing to redo.", {"reason": "nothing_to_redo"}).startswith("Nothing to redo.")


def test_an_unknown_reason_still_shows_the_socket_message():
    assert "A new message." in text(-32602, "A new message.", {"reason": "new_in_v2"})


def test_unsupported_protocol():
    t = text(-32004, "Protocol 1 is not supported.", {"supported": [2]})
    assert t.startswith("This bridge needs LMMS control protocol 1; LMMS supports [2].")


def test_internal_and_unknown_codes_are_bugs():
    for code in (-32603, -32099):
        t = describe(code, "Something broke.", {})
        assert t.startswith("LMMS reported an internal error: Something broke.")
        assert "probably a bug" in t


PEAK = {"kind": "peak", "name": "Peak Controller", "handle": "g:effect:21",
        "path": 'mixer/"Kick"/effects/"Peak Controller"'}

# Every reason that the socket gives, with an example of its data
REASONS = {
    (-32602, "bad_note"): ("add[1]: 'length' must be a whole number from 1 to 2147483647.", {"param": "add", "index": 1}),
    (-32602, "conflicting_params"): ("Give either 'replace', or 'add' and 'remove', not both.", {"param": "replace"}),
    (-32602, "out_of_range"): ("The value must be from 0 to 1.", {"param": "value", "min": 0, "max": 1}),
    (-32602, "not_whole"): ("The value must be a whole number.", {"param": "value"}),
    (-32602, "unknown_option"): ("'Saw' is not an option.", {"param": "value", "options": ["Sine", "Square"]}),
    (-32602, "bad_value"): ("The value must be a number.", {"param": "value"}),
    (-32602, "wrong_object"): ("Param 'knob' must address a knob.", {"param": "knob"}),
    (-32602, "bad_address"): ("This is not a handle or a path.", {"param": "track"}),
    (-32602, "wrong_track_type"): ("This track is not an instrument track.", {"param": "track", "type": "sample"}),
    (-32602, "wrong_clip_kind"): ("This clip is not a MIDI clip.", {"param": "clip", "kind": "automation"}),
    (-32602, "unknown_plugin"): ("There is no instrument plugin named 'x'.", {"param": "plugin", "valid": ["kicker"]}),
    (-32602, "note_not_found"): ("remove[0]: no note has start 96 and key 61.", {"param": "remove", "index": 0, "start": 96, "key": 61}),
    (-32602, "duplicate_note"): ("add[2]: another note has start 24 and key 60.", {"param": "add", "index": 2, "start": 24, "key": 60}),
    (-32602, "no_params"): ("Give at least one of 'enabled', 'begin' and 'end'.", {}),
    (-32602, "empty_loop"): ("The loop end must be after the loop begin.", {"begin": 192, "end": 96}),
    (-32602, "not_absolute"): ("Param 'path' must be an absolute path.", {"param": "path"}),
    (-32602, "bad_extension"): ("The file must end in .mmp or .mmpz.", {"param": "path", "valid": [".mmp", ".mmpz"]}),
    (-32602, "folder_not_found"): ("The folder does not exist.", {"param": "path"}),
    (-32602, "not_a_file"): ("The path is not a file.", {"param": "path"}),
    (-32012, "file_exists"): ("The file exists. Set 'overwrite' to true to replace it.", {"file": "/a/b.mmp"}),
    (-32012, "symlink"): ("The file is a symbolic link.", {"file": "/a/b.mmp"}),
    (-32012, "write_failed"): ("LMMS could not write the file.", {"file": "/a/b.mmp"}),
    (-32012, "no_file"): ("The project has no file yet. Give a 'path'.", {}),
    (-32012, "unsaved_changes"): ("The song has unsaved changes.", {"modified": True, "recovered": False}),
    (-32012, "not_readable"): ("LMMS cannot read this file.", {"file": "/a/b.mmp"}),
    (-32012, "not_a_project"): ("The file is not an LMMS project (it has no head).", {"file": "/a/b.mmp"}),
    (-32012, "not_a_song"): ("The file is not an LMMS song.", {"file": "/a/b.mmp"}),
    (-32012, "local_plugins"): ("The project contains local paths to plugins.", {"file": "/a/b.mmp"}),
    (-32012, "plugin_load_failed"): ("The plugin 'x' did not load.", {"param": "plugin"}),
    (-32012, "nothing_to_undo"): ("There is nothing to undo.", {}),
    (-32602, "no_file_support"): ("The plugin of this track cannot load files.", {"param": "track", "plugin": "kicker"}),
    (-32602, "file_not_found"): ("The file does not exist.", {"param": "path"}),
    (-32602, "unsupported_file_type"): (
        "audiofileprocessor does not load .sf2 files.",
        {"param": "path", "valid": ["wav", "ogg"], "plugins": ["sf2player"]},
    ),
    (-32602, "bad_file"): ("The file is not a file that sf2player can load.", {"param": "path"}),
    (-32012, "load_failed"): ("sf2player did not load the file. Call undo to restore the track.", {"param": "path"}),
    (-32012, "nothing_to_redo"): ("There is nothing to redo.", {}),
    (-32010, "project_replaced"): ("The project was replaced.", {"handle": "g:track:1"}),
    (-32010, "not_found"): ("This object no longer exists.", {"handle": "g:track:1"}),
    (-32010, "wrong_kind"): ("This handle is not a track.", {"handle": "g:knob:1"}),
    (-32010, "path_not_found"): ('Nothing matches "Bas".', {"names": ["Bass"]}),
    (-32602, "ambiguous_path"): ("Two tracks match.", {"matches": [{"index": 0, "handle": "g:track:1"}]}),
    (-32012, "no_device_list"): (
        "The MIDI driver 'JACK' has no device list, so a track cannot choose a device. The track receives "
        'from all MIDI inputs when its knob "Receive MIDI-events" is on: use set_param on that knob, and on '
        '"Input channel" to choose a channel.',
        {"driver": "JACK"},
    ),
    (-32602, "unknown_midi_device"): (
        "There is no MIDI input device named 'apc'.",
        {"param": "inputs", "index": 0, "name": "apc", "valid": ["APC Key 25:APC Key 25"]},
    ),
    (-32012, "fixed_clip"): ("A Pattern Editor clip cannot be removed.", {"param": "clip"}),
    (-32602, "bad_point"): ("add[0]: 'value' must be a number.", {"param": "add", "index": 0}),
    (-32602, "point_not_found"): ("remove[1]: No point has start 7.", {"param": "remove", "index": 1, "start": 7}),
    (-32602, "duplicate_point"): ("add[0]: Another point has start 96.", {"param": "add", "index": 0, "start": 96}),
    (-32602, "points_out_of_range"): (
        "The point at 0 is not in the range of the knob (-100 to 100).",
        {"param": "add", "start": 0, "min": -100, "max": 100},
    ),
    (-32602, "target_not_found"): ("remove[0]: this knob is not linked to the clip.", {"param": "remove", "index": 0}),
    (-32602, "range_mismatch"): ("add[0]: the range of this knob is not the range of the clip.",
                                 {"param": "add", "index": 0, "min": 0, "max": 200}),
    (-32602, "bad_step"): ("on[1]: a step must be a whole number from 0 to 15.", {"param": "on", "index": 1, "steps": 16}),
    (-32602, "unknown_effect"): ("There is no effect plugin named 'dely'. Use find_effects.",
                                 {"param": "plugin", "matches": ["delay"]}),
    (-32602, "unsupported_effect"): ("The control socket cannot add LV2 and VST effects.", {"param": "plugin"}),
    (-32012, "effect_load_failed"): ("The effect 'ladspa:x/y' did not load.", {"param": "plugin"}),
    (-32602, "master_channel"): ("The master channel cannot be removed.", {"param": "channel"}),
    (-32602, "send_loop"): ("This send makes a loop, or goes to its own channel.", {"param": "to"}),
    (-32602, "send_exists"): ("The send exists. Use set_param on its amount, or set 'replace' to true.",
                              {"param": "to", "send": 'mixer/"Drums"/sends/0'}),
    (-32602, "send_not_found"): ("There is no send from this channel to that channel.", {"param": "to"}),
    (-32602, "controlled"): ("A Peak Controller controls this knob.", {"param": "knob", "controller": PEAK}),
    (-32602, "not_a_controller"): ("This effect is not a Peak Controller.", {"param": "controller"}),
    (-32602, "already_controlled"): ("add[0]: another controller controls this knob.",
                                     {"param": "add", "index": 0, "controller": {"kind": "midi", "name": "MIDI"}}),
    (-32602, "already_automated"): ("add[0]: an automation clip controls this knob.",
                                    {"param": "add", "index": 0, "clips": [{"handle": "g:clip:8", "path": 'tracks/"Auto"/clips/0'}]}),
    (-32602, "unsupported_knob"): ("add[0]: a controller can control only number knobs.", {"param": "add", "index": 0}),
    (-32602, "controller_loop"): ("add[0]: this link makes a loop.", {"param": "add", "index": 0}),
    (-32602, "not_tempo_sync"): ("This knob cannot sync to the tempo.", {"param": "sync"}),
    (-32602, "not_a_note_length"): ("The sync length must be a note length.", {"param": "sync"}),
    (-32602, "off_step"): ("The value must be on the step of the knob (0.5).", {"param": "min", "step": 0.5}),
    (-32602, "empty_range"): ("The range is empty: 'min' and 'max' are the same.", {"param": "max", "min": 3, "max": 3}),
    (-32602, "unknown_kind"): ("'xy' is not a controller kind.", {"param": "kind", "kinds": ["lfo", "macro"]}),
    (-32602, "no_range_on_macro_input"): ("The MIDI input of a Macro has no range.", {"param": "max"}),
    (-32602, "unknown_field"): ("add[0]: 'low' is not a field of an entry. The fields are 'knob', 'min' and 'max'.",
                                {"param": "add", "index": 0, "field": "low"}),
}


def test_effect_errors_say_what_to_do():
    t = text(-32602, "There is no effect plugin named 'dely'. Use find_effects.",
             {"reason": "unknown_effect", "param": "plugin", "matches": ["delay", "ladspa:cmt/delay_1s"]})
    assert "Nothing changed." in t
    assert "Close names: delay, ladspa:cmt/delay_1s" in t
    assert "ladspa:<file>/<label>" in t
    assert "find_effects" in text(-32602, "No LV2.", {"reason": "unsupported_effect"})
    t = text(-32012, "The effect did not load.", {"reason": "effect_load_failed", "param": "plugin"})
    assert "no undo step" in t
    assert "another effect" in t


def test_mixer_errors_say_what_to_do():
    assert "mixer/0" in text(-32602, "The master channel cannot be moved.", {"reason": "master_channel"})
    assert "Nothing changed." in text(-32602, "Loop.", {"reason": "send_loop"})
    t = text(-32602, "The send exists.", {"reason": "send_exists", "param": "to", "send": 'mixer/"Drums"/sends/0'})
    assert 'set_param on mixer/"Drums"/sends/0' in t
    assert "replace" in t
    assert "list_mixer_channels" in text(-32602, "No send.", {"reason": "send_not_found"})


def test_controller_errors_name_the_controller_and_what_to_do():
    t = text(-32602, "A Peak Controller controls this knob.", {"reason": "controlled", "param": "knob", "controller": PEAK})
    assert f"Controller: Peak Controller ({PEAK['path']})" in t
    assert "set_controller_targets" in t
    t = text(-32602, "add[0]: another controller controls this knob.",
             {"reason": "already_controlled", "param": "add", "index": 0, "controller": {"kind": "midi", "name": "MIDI"}})
    assert "Controller: MIDI (midi)" in t
    assert "Ask the user" in t
    t = text(-32602, "add[0]: an automation clip controls this knob.",
             {"reason": "already_automated", "index": 0, "clips": [{"handle": "g:clip:8", "path": 'tracks/"Auto"/clips/0'}]})
    assert 'Clips: tracks/"Auto"/clips/0' in t
    t = text(-32602, "add[0]: Bad.", {"reason": "not_a_controller"})
    assert "list_effects" in t and "list_controllers" in t
    assert "number knob" in text(-32602, "add[0]: Bad.", {"reason": "unsupported_knob"})
    assert "Nothing changed." in text(-32602, "add[0]: loop.", {"reason": "controller_loop"})
    assert "rack LFO" in text(-32602, "Controlled.", {"reason": "controlled"})
    t = text(-32602, "'Speed' is not a knob of an LFO controller.",
             {"reason": "unknown_knob", "param": "knobs", "knob": "Speed", "names": ["Base value", "Oscillator speed"]})
    assert t.startswith("'Speed' is not a knob of an LFO controller. Nothing was added.")
    assert "Base value, Oscillator speed" in t
    t = text(-32602, "remove[0]: this knob is not linked to the controller.", {"reason": "target_not_found"})
    assert "get_automation" in t and "list_effects" in t


def test_a_handle_of_the_wrong_kind_names_all_kinds():
    t = text(-32010, "This handle is not an effect.", {"reason": "wrong_kind", "handle": "g:knob:1"})
    assert "effect" in t.replace("This handle is not an effect.", "")
    assert "mixer channel" in t


def test_each_reason_has_its_own_text():
    texts = {}
    for (code, reason), (message, data) in REASONS.items():
        t = text(code, message, {"reason": reason, **data})
        # The text is more than the socket message: it says what to do
        assert t != message, reason
        texts[reason] = t.replace(message, "")
    # Take away the message and the details: what is left differs for each reason
    assert len(set(texts.values())) == len(texts)


def test_note_errors_give_beats_and_note_names():
    t = text(-32602, "remove[0]: no note has start 96 and key 61.",
             {"reason": "note_not_found", "param": "remove", "index": 0, "start": 96, "key": 61})
    assert t.startswith("remove[0]: this clip has no note at beat 2 with pitch 61 (C#4). Nothing changed.")
    assert "get_notes" in t
    t = text(-32602, "add[2]: another note has start 24 and key 60.",
             {"reason": "duplicate_note", "param": "add", "index": 2, "start": 24, "key": 60})
    assert t.startswith("add[2]: another note is at beat 0.5 with pitch 60 (C4). Nothing changed.")


def test_point_errors_give_beats():
    t = text(-32602, "remove[1]: No point has start 7.",
             {"reason": "point_not_found", "param": "remove", "index": 1, "start": 96})
    assert t.startswith("remove[1]: this clip has no point at beat 2. Nothing changed.")
    assert "get_automation" in t
    t = text(-32602, "add[0]: Another point has start 24.",
             {"reason": "duplicate_point", "param": "add", "index": 0, "start": 24})
    assert t.startswith("add[0]: another point is at beat 0.5. Nothing changed.")
    t = text(-32602, "The point at 96 is not in the range of the knob (-100 to 100).",
             {"reason": "points_out_of_range", "param": "add", "start": 96, "min": -100, "max": 100})
    assert t.startswith("The point at beat 2 is not in the range of the new knob (-100 to 100). Nothing changed.")


def test_automation_target_errors_say_what_to_do():
    t = text(-32602, "add[0]: the range does not match.", {"reason": "range_mismatch", "param": "add", "index": 0,
                                                           "min": 0, "max": 200})
    assert "another automation clip" in t
    assert "min: 0; max: 200" in t
    assert "get_automation" in text(-32602, "Not linked.", {"reason": "target_not_found", "param": "remove"})


def test_an_empty_loop_gives_beats():
    t = text(-32602, "The loop end must be after the loop begin.", {"reason": "empty_loop", "begin": 192, "end": 96})
    assert t.startswith("The loop end (beat 2) must be after the loop begin (beat 4). Nothing changed.")


def test_an_empty_track_name_names_the_param():
    t = text(-32602, "The name must contain a character that is not a space.", {"reason": "bad_value", "param": "name"})
    assert "Nothing changed." in t
    assert "param: name" in t


def test_details_of_wrong_types_and_files_are_shown():
    assert "type: sample" in text(-32602, "Not an instrument track.", {"reason": "wrong_track_type", "type": "sample"})
    assert "kind: automation" in text(-32602, "Not a MIDI clip.", {"reason": "wrong_clip_kind", "kind": "automation"})
    assert "file: /a/b.mmp" in text(-32012, "The file exists.", {"reason": "file_exists", "file": "/a/b.mmp"})
    assert "options: Sine, Square" in text(-32602, "Bad.", {"reason": "unknown_option", "options": ["Sine", "Square"]})


def test_file_errors_say_what_to_do():
    t = text(-32602, "audiofileprocessor does not load .sf2 files.",
             {"reason": "unsupported_file_type", "param": "path", "valid": ["wav", "ogg"], "plugins": ["sf2player"]})
    assert "Nothing changed." in t
    assert "loads: wav, ogg" in t
    assert "load this file: sf2player" in t
    assert "plugin: kicker" in text(-32602, "Cannot load files.", {"reason": "no_file_support", "plugin": "kicker"})
    assert "find_files" in text(-32602, "The file does not exist.", {"reason": "file_not_found"})
    assert "Nothing changed." in text(-32602, "Bad.", {"reason": "bad_file"})
    assert "call undo" in text(-32012, "Did not load.", {"reason": "load_failed"})


def test_midi_device_errors_say_what_to_do():
    t = text(-32602, "There is no MIDI input device named 'apc'.",
             {"reason": "unknown_midi_device", "param": "inputs", "index": 0, "name": "apc",
              "valid": ["APC Key 25:APC Key 25", "IAC Driver:Bus 1"]})
    assert "list_midi_devices" in t
    assert "valid: APC Key 25:APC Key 25, IAC Driver:Bus 1" in t
    t = text(-32012, "The MIDI driver 'JACK' has no device list. Use set_param on \"Receive MIDI-events\" "
             "and on \"Input channel\".", {"reason": "no_device_list", "driver": "JACK"})
    assert "set_param" in t and "Receive MIDI-events" in t and "Input channel" in t
    assert "Nothing changed." in t


def test_sync_errors_say_what_to_do():
    t = text(-32602, "At this tempo the sync length must be from 0.125 to 8 beats.",
             {"reason": "out_of_range", "param": "sync", "min_beats": 0.125, "max_beats": 8})
    assert "from 0.125 to 8 beats, or change the tempo first" in t
    assert "from min to max" not in t
    # A value out of range keeps its own text
    assert "from min to max" in text(-32602, "Out of range.", {"reason": "out_of_range", "min": 0, "max": 1})
    assert "list_params" in text(-32602, "This knob cannot sync to the tempo.", {"reason": "not_tempo_sync"})
    assert "n/d" in text(-32602, "Not a note length.", {"reason": "not_a_note_length"})


def test_range_errors_say_what_to_do():
    # An end of a range out of the knob's limits, on set_midi_controller and in an add entry
    t = text(-32602, "The value is out of range.", {"reason": "out_of_range", "param": "max", "min": 0, "max": 200})
    assert "each end of the link range from 0 to 200" in t and "null for the limit" in t
    t = text(-32602, "add[1].min: The value is out of range.",
             {"reason": "out_of_range", "param": "add", "index": 1, "field": "min", "min": 0, "max": 1})
    assert "from 0 to 1" in t and "field: min" in t and "index: 1" in t
    # A value out of range keeps its own text
    assert "Use a value from min to max" in text(-32602, "Out of range.", {"reason": "out_of_range", "param": "value"})
    t = text(-32602, "add[0].max: The value must be on the step of the knob (0.5).",
             {"reason": "off_step", "param": "add", "index": 0, "field": "max", "step": 0.5})
    assert "on the knob's step" in t and "step: 0.5" in t and "field: max" in t
    t = text(-32602, "The range is empty.", {"reason": "empty_range", "param": "max", "min": 3, "max": 3})
    assert "must differ" in t and "min above max" in t
    t = text(-32602, "add[0]: 'low' is not a field.", {"reason": "unknown_field", "param": "add", "index": 0, "field": "low"})
    assert '"knob", "min" and "max"' in t and "field: low" in t


def test_macro_errors_say_what_to_do():
    t = text(-32602, "'xy' is not a controller kind.", {"reason": "unknown_kind", "param": "kind", "kinds": ["lfo", "macro"]})
    assert 'Use kind "lfo" or "macro"' in t and "Nothing was added." in t and "kinds: " in t
    t = text(-32602, "The MIDI input of a Macro has no range.", {"reason": "no_range_on_macro_input", "param": "min"})
    assert "omit min and max" in t and '{"knob", "min", "max"}' in t and "param: min" in t
    # Not the text of a range end out of range
    assert "null for the limit" not in t


def test_unsaved_changes_say_what_to_do():
    t = text(-32012, "The song has unsaved changes.", {"reason": "unsaved_changes", "modified": True, "recovered": False})
    assert t.startswith("The song has unsaved changes. Nothing changed.")
    assert "save_project" in t and "ask the user" in t and "discard true" in t
    assert "reason: unsaved_changes" in t and "modified: True" in t and "recovered: False" in t
    t = text(-32012, "The song was recovered after a crash and is not saved.",
             {"reason": "unsaved_changes", "modified": False, "recovered": True})
    assert "recovered: True" in t


def test_open_project_file_errors_say_what_to_do():
    for reason, words in (("not_readable", "permissions"), ("not_a_project", "not an LMMS file"),
                          ("not_a_song", "Use a song file"), ("local_plugins", "Do not try this file again")):
        t = text(-32012, "Refused.", {"reason": reason, "file": "/music/x.mmp"}, method="open_project")
        assert t.startswith("Refused. Nothing changed."), reason
        assert words in t and "file: /music/x.mmp" in t, reason


def test_a_reason_can_have_a_text_for_one_method():
    # open_project: the song file is not a sample, and nothing was undoable
    t = text(-32602, "The file does not exist.", {"reason": "file_not_found", "param": "path"}, method="open_project")
    assert "Ask the user for the path of the song file." in t and "find_files" not in t
    t = text(-32012, "LMMS could not load the file.", {"reason": "load_failed", "file": "/m/a.mmp"},
             method="open_project")
    assert "The current song is still open." in t and "undo" not in t and "file: /m/a.mmp" in t
    # load_file keeps its texts, with or without the method
    for method in ("load_file", None):
        assert "find_files" in text(-32602, "The file does not exist.", {"reason": "file_not_found"}, method)
        assert "call undo" in text(-32012, "Did not load.", {"reason": "load_failed"}, method)
