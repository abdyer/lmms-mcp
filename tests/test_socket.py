"""The link against a fake LMMS on a real Unix socket (a real named pipe on Windows)."""

from __future__ import annotations

import subprocess
import sys
import threading
from pathlib import Path

import anyio
import pytest

from fake_lmms import Drop, FakeError, FakeLmms, RawReply, default_handler
from lmms_mcp.errors import CannotConnect, ConnectionDropped, LmmsReplyError, NotRunning, StoppedUncleanly
from lmms_mcp.link import LmmsLink

pytestmark = pytest.mark.anyio


def link_for(server: FakeLmms, **options) -> LmmsLink:
    options.setdefault("busy_delays", (0.01, 0.01, 0.01))
    return LmmsLink(folder=server.folder, name=server.name, **options)


async def test_hello_and_a_call(lmms: FakeLmms):
    link = link_for(lmms)
    assert await link.call("set_tempo", {"bpm": 128}) == {"tempo": 128}
    assert lmms.methods_called() == ["hello", "set_tempo"]
    assert lmms.requests[0].params["token"] == lmms.token
    assert link.session.lmms == "1.3.0-fake"
    await link.aclose()


async def test_error_reply_keeps_the_connection(lmms: FakeLmms):
    link = link_for(lmms)
    with pytest.raises(LmmsReplyError) as info:
        await link.call("no_such_method")
    assert info.value.code == -32601
    await link.call("get_project_summary")
    assert lmms.connections == 1
    await link.aclose()


async def test_protocol_mismatch(folder: Path):
    with FakeLmms(folder, protocol=2) as server:
        link = link_for(server)
        with pytest.raises(LmmsReplyError) as info:
            await link.call("get_project_summary")
        assert info.value.code == -32004
        assert "LMMS supports [2]" in info.value.text
        assert link.session is None


async def test_lmms_restart_makes_a_new_connection(folder: Path):
    server = FakeLmms(folder).start()
    link = link_for(server)
    await link.call("get_project_summary")
    server.stop()

    with pytest.raises(NotRunning):
        await link.call("get_project_summary")

    with FakeLmms(folder) as again:
        assert await link.call("set_tempo", {"bpm": 99}) == {"tempo": 99}
        assert again.methods_called() == ["hello", "set_tempo"]
    await link.aclose()


async def test_a_crash_with_a_dead_pid(folder: Path):
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait()
    server = FakeLmms(folder, pid=child.pid).start()
    server.stop(remove_file=False)  # Like a crash: the connection file stays
    link = link_for(server)
    with pytest.raises(StoppedUncleanly):
        await link.call("get_project_summary")


async def test_a_crash_with_a_live_pid(folder: Path):
    server = FakeLmms(folder).start()
    server.stop(remove_file=False)
    link = link_for(server)
    with pytest.raises(CannotConnect):
        await link.call("get_project_summary")


async def test_a_drop_is_not_tried_again_and_the_next_call_connects(folder: Path):
    calls = []

    def handler(method, params):
        calls.append(method)
        if method == "set_tempo" and calls.count("set_tempo") == 1:
            raise Drop()
        return default_handler(method, params)

    with FakeLmms(folder, handler=handler) as server:
        link = link_for(server)
        with pytest.raises(ConnectionDropped):
            await link.call("set_tempo", {"bpm": 70})
        assert calls == ["set_tempo"]
        assert await link.call("set_tempo", {"bpm": 71}) == {"tempo": 71}
        assert server.connections == 2
        await link.aclose()


async def test_busy_is_tried_again(folder: Path):
    answers = iter([FakeError(-32011, "Busy.", {"retry": True})] * 2)

    def handler(method, params):
        error = next(answers, None)
        if error:
            raise error
        return default_handler(method, params)

    with FakeLmms(folder, handler=handler) as server:
        link = link_for(server)
        assert await link.call("set_tempo", {"bpm": 80}) == {"tempo": 80}
        assert server.methods_called() == ["hello"] + ["set_tempo"] * 3
        await link.aclose()


async def test_a_cancelled_call_leaves_no_unread_reply(folder: Path):
    release = threading.Event()

    def handler(method, params):
        if method == "set_tempo" and params["bpm"] == 1:
            release.wait(5)  # Answers only after the call was cancelled
        return default_handler(method, params)

    with FakeLmms(folder, handler=handler) as server:
        link = link_for(server)
        await link.call("get_project_summary")

        with anyio.move_on_after(0.2) as scope:
            await link.call("set_tempo", {"bpm": 1})
        assert scope.cancelled_caught
        release.set()

        # The late reply to bpm 1 must not become the reply to bpm 2
        assert await link.call("set_tempo", {"bpm": 2}) == {"tempo": 2}
        assert server.connections == 2
        await link.aclose()


async def test_a_reply_that_is_not_json(folder: Path):
    def handler(method, params):
        if method == "set_tempo":
            return RawReply([b"garbage\n"])
        return default_handler(method, params)

    with FakeLmms(folder, handler=handler) as server:
        link = link_for(server)
        with pytest.raises(ConnectionDropped, match="does not match"):
            await link.call("set_tempo", {"bpm": 1})
        assert await link.call("get_project_summary") == {"tempo": 140, "gen": "g1"}
        await link.aclose()


async def test_a_reply_in_two_parts(folder: Path):
    def handler(method, params):
        if method == "set_tempo":
            return RawReply([b'{"jsonrpc": "2.0", "id": 2, ', b'"result": {"tempo": 5}}\n'])
        return default_handler(method, params)

    with FakeLmms(folder, handler=handler) as server:
        link = link_for(server)
        assert await link.call("set_tempo", {"bpm": 5}) == {"tempo": 5}
        await link.aclose()


async def test_no_answer_in_time(folder: Path):
    release = threading.Event()

    def handler(method, params):
        if method == "set_tempo":
            release.wait(5)
        return default_handler(method, params)

    with FakeLmms(folder, handler=handler) as server:
        link = link_for(server, timeout=0.3)
        try:
            with pytest.raises(ConnectionDropped, match="did not answer"):
                await link.call("set_tempo", {"bpm": 1})
        finally:
            release.set()
        assert await link.call("get_project_summary") == {"tempo": 140, "gen": "g1"}
        await link.aclose()
