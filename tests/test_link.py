"""The link against the scripted fake connection: retries, errors and request shape."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import anyio
import pytest

from conftest import write_file
from fake_lmms import Drop, FakeConnection, FakeError
from lmms_mcp.errors import (
    BadConfiguration,
    CannotConnect,
    CannotSignIn,
    ConnectionDropped,
    LmmsReplyError,
    NotRunning,
    StoppedUncleanly,
)
from lmms_mcp.link import LmmsLink

pytestmark = pytest.mark.anyio

BUSY = FakeError(-32011, "LMMS is busy. Try again soon.", {"retry": True})


async def test_first_call_sends_hello_then_the_request(fake_link, fake):
    assert await fake_link.call("set_tempo", {"bpm": 120}) == {"tempo": 120}
    hello, request = fake.sent
    assert hello["jsonrpc"] == "2.0"
    assert hello["method"] == "hello"
    assert hello["params"] == {"token": fake.token, "protocol": 1, "client": "lmms-mcp"}
    assert request["method"] == "set_tempo"
    assert request["params"] == {"bpm": 120}
    assert request["id"] != hello["id"]
    assert fake_link.session is not None
    assert fake_link.session.methods == ("get_project_summary", "set_tempo")


async def test_params_default_to_an_empty_object(fake_link, fake):
    await fake_link.call("get_project_summary")
    assert fake.sent[-1]["params"] == {}


async def test_one_connection_for_many_calls(fake_link, fake):
    for _ in range(3):
        await fake_link.call("get_project_summary")
    assert fake.opened == 1
    assert fake.methods_called() == ["hello"] + ["get_project_summary"] * 3


async def test_busy_is_tried_three_more_times(fake_link, fake):
    fake.script = [BUSY, BUSY, BUSY, {"ok": True}]
    assert await fake_link.call("set_tempo", {"bpm": 90}) == {"ok": True}
    assert fake.methods_called().count("set_tempo") == 4


async def test_busy_four_times_is_an_error(fake_link, fake):
    fake.script = [BUSY, BUSY, BUSY, BUSY, {"never": True}]
    with pytest.raises(LmmsReplyError) as info:
        await fake_link.call("set_tempo", {"bpm": 90})
    assert info.value.code == -32011
    assert info.value.text.startswith("LMMS is busy")
    assert fake.methods_called().count("set_tempo") == 4


async def test_busy_waits_100_300_800_ms_by_default(folder, fake, monkeypatch):
    write_file(folder, fake.token)
    link = LmmsLink(folder=folder, name="control", connect=fake.connect)
    waits = []

    async def no_sleep(seconds):
        waits.append(seconds)

    monkeypatch.setattr(anyio, "sleep", no_sleep)
    fake.script = [BUSY, BUSY, BUSY, BUSY]
    with pytest.raises(LmmsReplyError):
        await link.call("set_tempo", {"bpm": 90})
    assert waits == [0.1, 0.3, 0.8]


async def test_other_errors_are_not_tried_again(fake_link, fake):
    fake.script = [FakeError(-32012, "Nothing to undo.", {"reason": "nothing_to_undo"})]
    with pytest.raises(LmmsReplyError) as info:
        await fake_link.call("undo")
    assert info.value.reason == "nothing_to_undo"
    assert fake.methods_called().count("undo") == 1
    # An error reply keeps the connection
    await fake_link.call("get_project_summary")
    assert fake.opened == 1


async def test_a_drop_during_a_call_is_not_tried_again(fake_link, fake):
    fake.script = [Drop]
    with pytest.raises(ConnectionDropped) as info:
        await fake_link.call("set_tempo", {"bpm": 100})
    assert "may or may not have happened" in info.value.text
    assert fake.methods_called().count("set_tempo") == 1
    assert fake_link.session is None


async def test_the_next_call_after_a_drop_connects_again(fake_link, fake):
    fake.script = [Drop]
    with pytest.raises(ConnectionDropped):
        await fake_link.call("set_tempo", {"bpm": 100})
    assert await fake_link.call("get_project_summary") == {"tempo": 140, "gen": "g1"}
    assert fake.opened == 2
    assert fake.methods_called() == ["hello", "set_tempo", "hello", "get_project_summary"]


async def test_no_file_means_not_running(folder, fake):
    link = LmmsLink(folder=folder, name="control", connect=fake.connect)
    with pytest.raises(NotRunning):
        await link.call("get_project_summary")
    assert fake.opened == 0


async def test_a_dead_pid_means_lmms_stopped_without_a_clean_exit(folder):
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait()
    write_file(folder, "t", pid=child.pid, socket=str(folder / "gone.sock"))
    link = LmmsLink(folder=folder, name="control")
    with pytest.raises(StoppedUncleanly) as info:
        await link.call("get_project_summary")
    assert info.value.text.startswith("LMMS stopped without a clean exit.")


async def test_a_live_pid_with_a_broken_socket_is_a_different_error(folder):
    write_file(folder, "t", pid=os.getpid(), socket=str(folder / "gone.sock"))
    link = LmmsLink(folder=folder, name="control")
    with pytest.raises(CannotConnect) as info:
        await link.call("get_project_summary")
    assert "does not accept a connection" in info.value.text


async def test_a_bad_token_reads_the_file_again_once(folder, fake):
    write_file(folder, "old-token")
    link = LmmsLink(folder=folder, name="control", connect=fake.connect)
    original = fake.connect

    async def connect_and_fix_the_file(address):
        # LMMS restarted between the read and the connection: the file is new now
        write_file(folder, fake.token)
        return await original(address)

    link.connect = connect_and_fix_the_file
    assert await link.call("get_project_summary") == {"tempo": 140, "gen": "g1"}
    assert fake.methods_called() == ["hello", "hello", "get_project_summary"]


async def test_a_bad_token_twice_is_an_error(folder, fake):
    write_file(folder, "wrong")
    link = LmmsLink(folder=folder, name="control", connect=fake.connect)
    with pytest.raises(CannotSignIn) as info:
        await link.call("get_project_summary")
    assert info.value.text.startswith("Cannot sign in to LMMS")
    assert fake.methods_called() == ["hello", "hello"]


async def test_a_new_connection_file_makes_a_new_connection(folder, fake, fake_link):
    await fake_link.call("get_project_summary")
    write_file(folder, fake.token, socket="another-socket")
    await fake_link.call("get_project_summary")
    assert fake.opened == 2
    assert fake.closed == 1


async def test_a_reply_with_another_id_closes_the_connection(fake_link, fake):
    await fake_link.call("get_project_summary")

    transport = fake_link._transport
    real_receive = transport.receive_line

    async def wrong_id():
        await real_receive()
        return b'{"jsonrpc": "2.0", "id": 999, "result": {}}'

    transport.receive_line = wrong_id
    with pytest.raises(ConnectionDropped, match="does not match"):
        await fake_link.call("get_project_summary")
    assert fake_link.session is None


async def test_a_reply_that_is_not_json_closes_the_connection(fake_link, fake):
    await fake_link.call("get_project_summary")
    transport = fake_link._transport

    async def garbage():
        return b"not json"

    transport.receive_line = garbage
    with pytest.raises(ConnectionDropped):
        await fake_link.call("get_project_summary")
    assert fake.closed == 1


async def test_no_reply_in_time_is_a_drop(folder, fake):
    write_file(folder, fake.token)
    link = LmmsLink(folder=folder, name="control", timeout=0.2, connect=fake.connect)
    await link.call("get_project_summary")
    transport = link._transport

    async def never():
        await anyio.sleep_forever()

    transport.receive_line = never
    with pytest.raises(ConnectionDropped, match="did not answer in 0.2 s"):
        await link.call("get_project_summary")
    assert link.session is None


async def test_calls_at_the_same_time_go_one_by_one(fake_link, fake):
    results = []

    async def one(bpm):
        results.append(await fake_link.call("set_tempo", {"bpm": bpm}))

    async with anyio.create_task_group() as tg:
        for bpm in (100, 110, 120):
            tg.start_soon(one, bpm)
    assert sorted(r["tempo"] for r in results) == [100, 110, 120]
    assert fake.opened == 1


async def test_a_bad_control_name(folder):
    link = LmmsLink(folder=folder, env={"LMMS_CONTROL": "no/slashes"})
    with pytest.raises(BadConfiguration):
        await link.call("get_project_summary")


async def test_the_name_comes_from_lmms_control(folder, fake):
    (folder / "second.json").write_text(
        f'{{"socket": "s", "token": "{fake.token}", "pid": {os.getpid()}, "protocol": 1, "lmms": "x"}}'
    )
    link = LmmsLink(folder=folder, env={"LMMS_CONTROL": "second"}, connect=fake.connect)
    assert link.connection_file == folder / "second.json"
    await link.call("get_project_summary")


async def test_the_folder_comes_from_the_environment(tmp_path: Path):
    link = LmmsLink(env={"TMPDIR": str(tmp_path), "XDG_RUNTIME_DIR": str(tmp_path), "LOCALAPPDATA": str(tmp_path)})
    assert link.connection_file.name == "control.json"
    assert str(link.connection_file).startswith(str(tmp_path))
