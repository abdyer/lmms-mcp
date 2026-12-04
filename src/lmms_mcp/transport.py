"""Line transports to the LMMS control socket.

LMMS listens with `QLocalServer`: a Unix socket on macOS and Linux, a named pipe on
Windows. Both transports have the same small interface, so the link code does not
know which one it uses.
"""

from __future__ import annotations

import sys
from typing import Protocol

import anyio
from anyio.streams.buffered import BufferedByteReceiveStream

PIPE_PREFIX = "\\\\.\\pipe\\"
MAX_LINE = 1 << 20  # The protocol limit for one line, 1 MiB


class TransportClosed(Exception):
    """The other side closed the connection, or a line was not complete."""


class Transport(Protocol):
    async def send(self, data: bytes) -> None: ...

    async def receive_line(self) -> bytes:
        """One line without its newline. Raises `TransportClosed` at the end of the stream."""
        ...

    async def aclose(self) -> None: ...


async def open_transport(address: str) -> Transport:
    """Connect to the socket address from the connection file. Raises `OSError`."""
    if address.startswith(PIPE_PREFIX):
        return await PipeTransport.open(address)
    return await UnixTransport.open(address)


class UnixTransport:
    def __init__(self, stream: anyio.abc.SocketStream) -> None:
        self._stream = stream
        self._reader = BufferedByteReceiveStream(stream)

    @classmethod
    async def open(cls, path: str) -> UnixTransport:
        if sys.platform == "win32":
            raise OSError(f"'{path}' is not a named pipe address")
        return cls(await anyio.connect_unix(path))

    async def send(self, data: bytes) -> None:
        try:
            await self._stream.send(data)
        except (anyio.BrokenResourceError, anyio.ClosedResourceError) as exc:
            raise TransportClosed(str(exc) or type(exc).__name__) from exc

    async def receive_line(self) -> bytes:
        try:
            return await self._reader.receive_until(b"\n", MAX_LINE)
        except (anyio.EndOfStream, anyio.IncompleteRead):
            raise TransportClosed("LMMS closed the connection") from None
        except anyio.DelimiterNotFound:
            raise TransportClosed("LMMS sent a line longer than 1 MiB") from None
        except (anyio.BrokenResourceError, anyio.ClosedResourceError) as exc:
            raise TransportClosed(str(exc) or type(exc).__name__) from exc

    async def aclose(self) -> None:
        await self._stream.aclose()


class PipeTransport:
    """A Windows named pipe client. Blocking file I/O runs in a worker thread."""

    def __init__(self, file) -> None:
        self._file = file
        self._buffer = bytearray()
        self._closed = False

    @classmethod
    async def open(cls, address: str) -> PipeTransport:
        if sys.platform != "win32":
            raise OSError(f"named pipes need Windows: '{address}'")
        file = await anyio.to_thread.run_sync(lambda: open(address, "r+b", buffering=0))
        return cls(file)

    async def send(self, data: bytes) -> None:
        try:
            await anyio.to_thread.run_sync(self._write_all, data, abandon_on_cancel=True)
        except (OSError, ValueError) as exc:
            raise TransportClosed(str(exc)) from exc

    def _write_all(self, data: bytes) -> None:
        view = memoryview(data)
        while view:
            written = self._file.write(view)
            view = view[written:]

    async def receive_line(self) -> bytes:
        while True:
            end = self._buffer.find(b"\n")
            if end >= 0:
                line = bytes(self._buffer[:end])
                del self._buffer[: end + 1]
                return line
            if len(self._buffer) > MAX_LINE:
                raise TransportClosed("LMMS sent a line longer than 1 MiB")
            try:
                chunk = await anyio.to_thread.run_sync(self._file.read, 65536, abandon_on_cancel=True)
            except (OSError, ValueError) as exc:
                raise TransportClosed(str(exc)) from exc
            if not chunk:
                raise TransportClosed("LMMS closed the connection")
            self._buffer += chunk

    async def aclose(self) -> None:
        if self._closed:
            return
        self._closed = True
        # A worker thread can still wait in ReadFile. Cancel its I/O so that it returns.
        _cancel_pending_io(self._file)
        try:
            self._file.close()
        except OSError:
            pass


def _cancel_pending_io(file) -> None:
    if sys.platform != "win32":
        return
    import ctypes
    import msvcrt
    from ctypes import wintypes

    try:
        handle = msvcrt.get_osfhandle(file.fileno())
    except (OSError, ValueError):
        return
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CancelIoEx.argtypes = (wintypes.HANDLE, ctypes.c_void_p)
    kernel32.CancelIoEx(handle, None)
