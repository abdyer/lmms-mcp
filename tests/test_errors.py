from __future__ import annotations

from lmms_mcp.errors import LmmsReplyError, describe


def text(code, message, data=None):
    return LmmsReplyError(code, message, data).text


def test_busy_asks_the_user_to_close_dialogs():
    t = text(-32011, "LMMS is busy. Try again soon.", {"retry": True})
    assert t.startswith("LMMS is busy: a project is loading or a dialog is open.")
    assert "LMMS is busy. Try again soon." in t


def test_project_replaced_says_to_read_the_project_again():
    t = text(-32010, "The project was replaced.", {"reason": "project_replaced", "handle": "a:track:1"})
    assert "All handles are invalid" in t
    assert "get_project_summary" in t


def test_stale_object_says_to_list_again():
    for reason in ("not_found", "wrong_kind"):
        t = text(-32010, "No such track.", {"reason": reason, "handle": "g:track:9"})
        assert t.startswith("This object no longer exists (deleted or undone). List again")
        assert "g:track:9" in t
        assert "No such track." in t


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
