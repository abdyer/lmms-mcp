"""Fakes of the LMMS control socket for tests.

- `FakeLmms`: a server on a real Unix socket (or a real named pipe on Windows) in a
  thread, with the framing, `hello` and token rules of the protocol. It runs outside
  the test's event loop, so its shutdown does not touch the loop.
- `FakeConnection`: a transport with scripted replies and no socket, for the
  `connect` seam of `LmmsLink`.
"""

from __future__ import annotations

import json
import os
import secrets
import socket
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import anyio

from lmms_mcp.transport import TransportClosed

PROTOCOL = 1

# Windows pipe modes; _winapi does not define them. QLocalServer uses byte mode too.
PIPE_TYPE_BYTE = 0
PIPE_READMODE_BYTE = 0
PIPE_WAIT = 0
METHODS = ["get_project_summary", "set_tempo"]


class FakeError(Exception):
    def __init__(self, code: int, message: str, data: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data


class Drop(Exception):
    """Raised by a handler: close the connection with no reply."""


Handler = Callable[[str, dict[str, Any]], Any]


def short_folder() -> Path:
    """A new folder with a short path. macOS limits a socket path to 104 bytes."""
    base = None if sys.platform == "win32" else "/tmp"
    return Path(tempfile.mkdtemp(prefix="lmms-mcp-", dir=base))


def default_handler(method: str, params: dict[str, Any]) -> Any:
    if method == "get_project_summary":
        return {"tempo": 140, "gen": "g1"}
    if method == "set_tempo":
        return {"tempo": params["bpm"]}
    raise FakeError(-32601, f"Unknown method '{method}'.")


@dataclass
class Request:
    method: str
    params: dict[str, Any]
    connection: int


class FakeLmms:
    def __init__(
        self,
        folder: Path,
        name: str = "control",
        handler: Handler = default_handler,
        protocol: int = PROTOCOL,
        pid: int | None = None,
    ) -> None:
        self.folder = folder
        self.name = name
        self.handler = handler
        self.protocol = protocol
        self.pid = os.getpid() if pid is None else pid
        self.token = secrets.token_hex(32)
        self.requests: list[Request] = []
        self.connections = 0
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._clients: list[Any] = []
        if sys.platform == "win32":
            self.address = f"\\\\.\\pipe\\lmms-{name}-{secrets.token_hex(16)}"
        else:
            self.address = str(folder / f"{name}.sock")

    @property
    def connection_file(self) -> Path:
        return self.folder / f"{self.name}.json"

    def write_connection_file(self, **changes: Any) -> None:
        data = {
            "socket": self.address,
            "token": self.token,
            "pid": self.pid,
            "protocol": self.protocol,
            "lmms": "1.3.0-fake",
        }
        data.update(changes)
        self.connection_file.write_text(json.dumps(data), encoding="utf-8")

    def methods_called(self) -> list[str]:
        return [r.method for r in self.requests]

    # Life cycle

    def start(self) -> FakeLmms:
        self.folder.mkdir(parents=True, exist_ok=True)
        if sys.platform == "win32":
            self._pipe_ready = threading.Event()
            accept = self._accept_pipes
        else:
            self._listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self._listener.bind(self.address)
            self._listener.listen(16)
            self._listener.settimeout(0.05)
            accept = self._accept_unix
        thread = threading.Thread(target=accept, daemon=True)
        thread.start()
        self._threads.append(thread)
        if sys.platform == "win32" and not self._pipe_ready.wait(5):
            raise RuntimeError("the fake named pipe server did not start")
        self.write_connection_file()
        return self

    def stop(self, remove_file: bool = True) -> None:
        """Stop like a clean exit (`remove_file`), or like a crash."""
        self._stop.set()
        for client in list(self._clients):
            client.stop()
        if sys.platform == "win32":
            self._unblock_pipe_accept()
        else:
            self._listener.close()
        for thread in self._threads:
            thread.join(5)
        if remove_file:
            self.connection_file.unlink(missing_ok=True)
            if sys.platform != "win32":
                Path(self.address).unlink(missing_ok=True)

    def __enter__(self) -> FakeLmms:
        return self.start()

    def __exit__(self, *exc: object) -> None:
        self.stop()

    # Connections

    def _accept_unix(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self._listener.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            conn.settimeout(None)
            self._serve(_UnixClient(conn))

    def _accept_pipes(self) -> None:
        import _winapi

        while not self._stop.is_set():
            handle = _winapi.CreateNamedPipe(
                self.address,
                _winapi.PIPE_ACCESS_DUPLEX,
                PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT,
                _winapi.PIPE_UNLIMITED_INSTANCES,
                65536,
                65536,
                0,
                _winapi.NULL,
            )
            self._pipe_ready.set()
            try:
                _winapi.ConnectNamedPipe(handle, False)
            except OSError as exc:
                if getattr(exc, "winerror", None) != 535:  # ERROR_PIPE_CONNECTED
                    _winapi.CloseHandle(handle)
                    continue
            if self._stop.is_set():
                _winapi.CloseHandle(handle)
                return
            self._serve(_PipeClient(handle))

    def _unblock_pipe_accept(self) -> None:
        try:
            with open(self.address, "r+b", buffering=0):
                pass
        except OSError:
            pass

    def _serve(self, client: Any) -> None:
        self.connections += 1
        self._clients.append(client)
        thread = threading.Thread(target=self._session, args=(client, self.connections), daemon=True)
        thread.start()
        self._threads.append(thread)

    def _session(self, client: Any, number: int) -> None:
        authenticated = False
        try:
            for line in client.lines():
                if not line.strip():
                    continue
                message = json.loads(line)
                method, params, rid = message["method"], message.get("params", {}), message["id"]
                self.requests.append(Request(method, params, number))
                if method == "hello":
                    if params.get("token") != self.token:
                        client.send(_error(rid, -32003, "The token is not correct."))
                        return
                    if params.get("protocol") != self.protocol:
                        client.send(
                            _error(rid, -32004, "Protocol not supported.", {"supported": [self.protocol]})
                        )
                        return
                    authenticated = True
                    client.send(
                        {
                            "jsonrpc": "2.0",
                            "id": rid,
                            "result": {
                                "protocol": self.protocol,
                                "lmms": "1.3.0-fake",
                                "gen": "g1",
                                "methods": ["hello", "ping", *METHODS],
                            },
                        }
                    )
                    continue
                if not authenticated:
                    client.send(_error(rid, -32002, "Send hello first."))
                    continue
                try:
                    result = self.handler(method, params)
                except FakeError as exc:
                    client.send(_error(rid, exc.code, exc.message, exc.data))
                except Drop:
                    return
                else:
                    if isinstance(result, RawReply):
                        for part in result.parts:
                            client.send_raw(part)
                            time.sleep(0.05)
                    else:
                        client.send({"jsonrpc": "2.0", "id": rid, "result": result})
        except OSError:
            pass
        finally:
            client.close()
            if client in self._clients:
                self._clients.remove(client)


@dataclass
class RawReply:
    """A handler result that the fake sends as it is, in parts, for bad replies and framing."""

    parts: list[bytes]


def _error(rid: Any, code: int, message: str, data: dict[str, Any] | None = None) -> dict[str, Any]:
    error: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        error["data"] = data
    return {"jsonrpc": "2.0", "id": rid, "error": error}


class _UnixClient:
    def __init__(self, conn: socket.socket) -> None:
        self._conn = conn
        self._lock = threading.Lock()

    def lines(self):
        buffer = b""
        while True:
            chunk = self._conn.recv(65536)
            if not chunk:
                return
            buffer += chunk
            while b"\n" in buffer:
                line, buffer = buffer.split(b"\n", 1)
                yield line

    def send(self, message: dict[str, Any]) -> None:
        self.send_raw(json.dumps(message).encode() + b"\n")

    def send_raw(self, data: bytes) -> None:
        with self._lock:
            self._conn.sendall(data)

    def stop(self) -> None:
        try:
            self._conn.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def close(self) -> None:
        try:
            self._conn.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self._conn.close()


class _PipeClient:
    """One pipe instance. It never blocks in ReadFile: a synchronous pipe handle runs one
    operation at a time, so a blocked read would also block the close from `stop()`."""

    def __init__(self, handle: int) -> None:
        self._handle = handle
        self._stop = threading.Event()
        self._closed = False

    def lines(self):
        import _winapi

        buffer = b""
        while not self._stop.is_set():
            try:
                available = _winapi.PeekNamedPipe(self._handle)[0]
                if not available:
                    time.sleep(0.005)
                    continue
                chunk, _ = _winapi.ReadFile(self._handle, available)
            except OSError:
                return
            buffer += chunk
            while b"\n" in buffer:
                line, buffer = buffer.split(b"\n", 1)
                yield line

    def send(self, message: dict[str, Any]) -> None:
        self.send_raw(json.dumps(message).encode() + b"\n")

    def send_raw(self, data: bytes) -> None:
        import _winapi

        _winapi.WriteFile(self._handle, data)

    def stop(self) -> None:
        """From another thread: the session thread stops and closes the pipe."""
        self._stop.set()

    def close(self) -> None:
        """From the session thread only."""
        import _winapi

        if not self._closed:
            self._closed = True
            _winapi.CloseHandle(self._handle)


# A scripted connection with no socket


@dataclass
class FakeConnection:
    """Answers `hello` itself. Other replies come from `script` in order, then from `handler`.

    A script item is a result, a `FakeError`, or `Drop` (the connection closes).
    """

    script: list[Any] = field(default_factory=list)
    handler: Handler = default_handler
    token: str = "t" * 64
    sent: list[dict[str, Any]] = field(default_factory=list)
    opened: int = 0
    closed: int = 0

    async def connect(self, address: str) -> _FakeTransport:
        self.opened += 1
        return _FakeTransport(self)

    def methods_called(self) -> list[str]:
        return [m["method"] for m in self.sent]


class _FakeTransport:
    def __init__(self, owner: FakeConnection) -> None:
        self._owner = owner
        self._replies: list[bytes] = []
        self._open = True

    async def send(self, data: bytes) -> None:
        if not self._open:
            raise TransportClosed("closed")
        message = json.loads(data)
        self._owner.sent.append(message)
        rid, method, params = message["id"], message["method"], message["params"]
        if method == "hello":
            if params["token"] != self._owner.token:
                reply = _error(rid, -32003, "The token is not correct.")
            else:
                reply = {
                    "jsonrpc": "2.0",
                    "id": rid,
                    "result": {"protocol": 1, "lmms": "fake", "gen": "g1", "methods": METHODS},
                }
        else:
            item = self._owner.script.pop(0) if self._owner.script else None
            if item is None:
                try:
                    item = self._owner.handler(method, params)
                except FakeError as exc:
                    item = exc
            if item is Drop or isinstance(item, Drop):
                self._open = False
                return
            if isinstance(item, FakeError):
                reply = _error(rid, item.code, item.message, item.data)
            else:
                reply = {"jsonrpc": "2.0", "id": rid, "result": item}
        self._replies.append(json.dumps(reply).encode())

    async def receive_line(self) -> bytes:
        if not self._replies:
            if not self._open:
                raise TransportClosed("LMMS closed the connection")
            await anyio.sleep_forever()
        return self._replies.pop(0)

    async def aclose(self) -> None:
        self._owner.closed += 1
        self._open = False
