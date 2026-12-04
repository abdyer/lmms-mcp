from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path, PurePath

import pytest

from lmms_mcp.connection_file import (
    ConnectionInfo,
    control_name,
    process_is_alive,
    read_connection_file,
    runtime_folder,
)
from lmms_mcp.errors import BadConfiguration, NotRunning


def test_macos_folder_is_lmms_in_tmpdir():
    folder = runtime_folder({"TMPDIR": "/var/folders/xy/T/"}, "darwin")
    assert PurePath(folder) == PurePath("/var/folders/xy/T/lmms")


def test_macos_folder_without_tmpdir_is_in_tmp():
    assert PurePath(runtime_folder({}, "darwin")) == PurePath("/tmp/lmms")


def test_linux_folder_is_lmms_in_xdg_runtime_dir():
    folder = runtime_folder({"XDG_RUNTIME_DIR": "/run/user/1000", "TMPDIR": "/x"}, "linux")
    assert PurePath(folder) == PurePath("/run/user/1000/lmms")


@pytest.mark.skipif(sys.platform == "win32", reason="needs a uid")
def test_linux_folder_without_xdg_runtime_dir_has_the_uid():
    folder = runtime_folder({"TMPDIR": "/scratch"}, "linux")
    assert PurePath(folder) == PurePath(f"/scratch/lmms-{os.getuid()}")


def test_windows_folder_is_in_local_app_data():
    folder = runtime_folder({"LOCALAPPDATA": "C:\\Users\\a\\AppData\\Local"}, "win32")
    assert folder.parts[-3:] == ("LMMS", "run") or str(folder).endswith(os.path.join("LMMS", "run"))


def test_windows_folder_needs_local_app_data():
    with pytest.raises(BadConfiguration, match="LOCALAPPDATA"):
        runtime_folder({}, "win32")


def test_control_name_default_and_from_env():
    assert control_name({}) == "control"
    assert control_name({"LMMS_CONTROL": ""}) == "control"
    assert control_name({"LMMS_CONTROL": "second_lmms-2"}) == "second_lmms-2"


@pytest.mark.parametrize("name", ["a b", "../x", "x" * 33, "naïve"])
def test_control_name_follows_the_lmms_name_rule(name):
    with pytest.raises(BadConfiguration, match="not a valid name"):
        control_name({"LMMS_CONTROL": name})


def test_no_file_means_lmms_is_not_running(tmp_path: Path):
    with pytest.raises(NotRunning) as info:
        read_connection_file(tmp_path / "control.json")
    assert "--control-socket" in info.value.text


def test_reads_the_file(tmp_path: Path):
    path = tmp_path / "control.json"
    path.write_text('{"socket": "/s", "token": "abc", "pid": 12, "protocol": 1, "lmms": "1.3"}')
    assert read_connection_file(path) == ConnectionInfo("/s", "abc", 12, 1, "1.3")


@pytest.mark.parametrize(
    "text",
    ["{", "[]", '{"socket": "/s"}', '{"socket": "/s", "token": 1, "pid": 1, "protocol": 1, "lmms": ""}'],
)
def test_damaged_file(tmp_path: Path, text: str):
    path = tmp_path / "control.json"
    path.write_text(text)
    with pytest.raises(BadConfiguration, match="damaged"):
        read_connection_file(path)


def test_this_process_is_alive():
    assert process_is_alive(os.getpid())


def test_an_ended_process_is_not_alive():
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait()
    assert not process_is_alive(child.pid)


def test_pid_zero_is_not_alive():
    assert not process_is_alive(0)
