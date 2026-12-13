"""One shared connection to the LMMS control socket.

The SDK runs tool calls at the same time, so a lock keeps one request on the wire.
The link connects on the first call, not at start-up, because the client can start
the bridge before LMMS. After any failure it closes the connection, and the next call
connects again.
"""

from __future__ import annotations

import itertools
import json
import logging
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import anyio

from . import connection_file
from .connection_file import ConnectionInfo
from .errors import (
    BUSY,
    INVALID_TOKEN,
    BridgeError,
    CannotConnect,
    CannotSignIn,
    ConnectionDropped,
    LmmsReplyError,
    StoppedUncleanly,
)
from .transport import Transport, TransportClosed, open_transport

log = logging.getLogger("lmms_mcp")

PROTOCOL = 1
CLIENT_NAME = "lmms-mcp"
# A Busy request did nothing, so it is safe to send it again after these delays
BUSY_DELAYS = (0.1, 0.3, 0.8)


@dataclass(frozen=True)
class Session:
    """What LMMS said in its `hello` result."""

    info: ConnectionInfo
    protocol: int
    lmms: str
    # The handle generation at hello time. It is old after an open (open_project or File > Open).
    # Do not use it to check handles: LMMS checks them.
    gen: str
    methods: tuple[str, ...]


@dataclass
class LmmsLink:
    folder: Path | None = None
    name: str | None = None
    timeout: float = 5.0
    busy_delays: Sequence[float] = BUSY_DELAYS
    env: Mapping[str, str] | None = None
    connect: Callable[[str], Awaitable[Transport]] = open_transport

    _transport: Transport | None = field(default=None, init=False)
    _session: Session | None = field(default=None, init=False)
    _lock: anyio.Lock = field(default_factory=anyio.Lock, init=False)
    _ids: itertools.count = field(default_factory=lambda: itertools.count(1), init=False)

    @property
    def session(self) -> Session | None:
        """The current session, or None when the link is not connected."""
        return self._session

    @property
    def connection_file(self) -> Path:
        folder = self.folder if self.folder is not None else connection_file.runtime_folder(self.env)
        name = self.name if self.name is not None else connection_file.control_name(self.env)
        return folder / f"{name}.json"

    async def call(self, method: str, params: Mapping[str, Any] | None = None) -> Any:
        """Send one request and return its result. Raises `BridgeError`."""
        async with self._lock:
            delays = iter(self.busy_delays)
            while True:
                try:
                    return await self._call_once(method, dict(params or {}))
                except LmmsReplyError as exc:
                    delay = next(delays, None) if exc.code == BUSY else None
                    if delay is None:
                        raise
                    log.info("LMMS is busy, %s again in %.1f s", method, delay)
                    await anyio.sleep(delay)

    async def aclose(self) -> None:
        async with self._lock:
            await self._drop()

    async def _call_once(self, method: str, params: dict[str, Any]) -> Any:
        info = connection_file.read_connection_file(self.connection_file)
        if self._session is not None and self._session.info != info:
            # LMMS restarted (or another LMMS took the name): the old connection is dead
            await self._drop()
        if self._transport is None:
            await self._connect(info)
        return await self._request(method, params)

    async def _connect(self, info: ConnectionInfo) -> None:
        try:
            await self._open_and_hello(info)
        except LmmsReplyError as exc:
            if exc.code != INVALID_TOKEN:
                raise
            # The file can change between the read and the connection. Read it again, once.
            log.info("LMMS refused the token, reading the connection file again")
            info = connection_file.read_connection_file(self.connection_file)
            try:
                await self._open_and_hello(info)
            except LmmsReplyError as again:
                if again.code == INVALID_TOKEN:
                    raise CannotSignIn(again.message) from again
                raise

    async def _open_and_hello(self, info: ConnectionInfo) -> None:
        try:
            with anyio.fail_after(self.timeout):
                self._transport = await self.connect(info.socket)
        except (OSError, TimeoutError) as exc:
            self._transport = None
            if not connection_file.process_is_alive(info.pid):
                raise StoppedUncleanly(info.pid) from exc
            raise CannotConnect(info.socket, _reason(exc)) from exc

        result = await self._request(
            "hello", {"token": info.token, "protocol": PROTOCOL, "client": CLIENT_NAME}
        )
        if not isinstance(result, dict) or result.get("protocol") != PROTOCOL:
            await self._drop()
            raise ConnectionDropped(f"LMMS gave an unexpected hello result: {result!r}")
        self._session = Session(
            info=info,
            protocol=PROTOCOL,
            lmms=str(result.get("lmms", "")),
            gen=str(result.get("gen", "")),
            methods=tuple(m for m in result.get("methods", []) if isinstance(m, str)),
        )
        log.info("connected to LMMS %s at %s", self._session.lmms, info.socket)

    async def _request(self, method: str, params: dict[str, Any]) -> Any:
        assert self._transport is not None
        request_id = next(self._ids)
        line = json.dumps(
            {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params},
            separators=(",", ":"),
        )
        reply_read = False
        try:
            with anyio.fail_after(self.timeout):
                await self._transport.send(line.encode() + b"\n")
                raw = await self._transport.receive_line()
            reply_read = True
        except TransportClosed as exc:
            raise ConnectionDropped(str(exc)) from exc
        except TimeoutError as exc:
            raise ConnectionDropped(f"LMMS did not answer in {self.timeout:g} s") from exc
        except OSError as exc:
            raise ConnectionDropped(_reason(exc)) from exc
        finally:
            if not reply_read:
                # A failed or cancelled call can leave a reply on the socket. Close it, so
                # that the next call cannot read that reply as its own.
                with anyio.CancelScope(shield=True):
                    await self._drop()

        reply = _parse(raw)
        if reply is None or reply.get("id") != request_id:
            # Do not guess which request the line belongs to
            await self._drop()
            raise ConnectionDropped(f"LMMS sent a reply that does not match the request: {raw[:200]!r}")
        if "error" in reply:
            error = reply["error"] if isinstance(reply["error"], dict) else {}
            data = error.get("data")
            exc = LmmsReplyError(
                int(error.get("code", 0)),
                str(error.get("message", "")),
                data if isinstance(data, dict) else None,
                method,
            )
            if exc.code == INVALID_TOKEN or method == "hello":
                # LMMS closes the connection after a refused hello
                await self._drop()
            raise exc
        return reply.get("result")

    async def _drop(self) -> None:
        transport, self._transport, self._session = self._transport, None, None
        if transport is not None:
            try:
                await transport.aclose()
            except (OSError, TransportClosed, anyio.BrokenResourceError, anyio.ClosedResourceError):
                pass


def _parse(raw: bytes) -> dict[str, Any] | None:
    try:
        reply = json.loads(raw)
    except ValueError:
        return None
    return reply if isinstance(reply, dict) else None


def _reason(exc: BaseException) -> str:
    text = str(exc)
    return f"{type(exc).__name__}: {text}" if text else type(exc).__name__


__all__ = ["BridgeError", "LmmsLink", "Session"]
