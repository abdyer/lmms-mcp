from __future__ import annotations

import json
import os
import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest

from fake_lmms import FakeConnection, FakeLmms, short_folder
from lmms_mcp.link import LmmsLink


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def folder() -> Iterator[Path]:
    path = short_folder()
    yield path
    shutil.rmtree(path, ignore_errors=True)


@pytest.fixture
def lmms(folder: Path) -> Iterator[FakeLmms]:
    with FakeLmms(folder) as server:
        yield server


@pytest.fixture
def fake() -> FakeConnection:
    return FakeConnection()


def write_file(folder: Path, token: str, pid: int | None = None, socket: str = "fake-socket") -> None:
    data = {
        "socket": socket,
        "token": token,
        "pid": os.getpid() if pid is None else pid,
        "protocol": 1,
        "lmms": "fake",
    }
    (folder / "control.json").write_text(json.dumps(data), encoding="utf-8")


@pytest.fixture
def fake_link(folder: Path, fake: FakeConnection) -> LmmsLink:
    """A link that talks to `fake`, with a connection file for it."""
    write_file(folder, fake.token)
    return LmmsLink(folder=folder, name="control", busy_delays=(0.01, 0.01, 0.01), connect=fake.connect)
