"""Async TCP stream transport. This layer knows nothing about GMS framing."""

import asyncio

from ..exceptions import TelenotConnectionError


class TCPTransport:
    def __init__(self, host: str, port: int, connect_timeout: float = 10.0) -> None:
        self.host = host
        self.port = port
        self.connect_timeout = connect_timeout
        self.reader: asyncio.StreamReader | None = None
        self.writer: asyncio.StreamWriter | None = None

    @property
    def connected(self) -> bool:
        return self.writer is not None and not self.writer.is_closing()

    async def connect(self) -> None:
        if self.connected:
            return
        try:
            self.reader, self.writer = await asyncio.wait_for(
                asyncio.open_connection(self.host, self.port),
                timeout=self.connect_timeout,
            )
        except (OSError, asyncio.TimeoutError) as exc:
            raise TelenotConnectionError(
                f"Could not connect to TCP bridge {self.host}:{self.port}"
            ) from exc

    async def receive(self, size: int = 4096, timeout: float | None = None) -> bytes:
        if self.reader is None:
            raise TelenotConnectionError("TCP transport is not connected")
        expired = asyncio.timeout(timeout)
        try:
            async with expired:
                return await self.reader.read(size)
        except TimeoutError as exc:
            if expired.expired():
                raise TelenotConnectionError("no valid telegram received in time") from exc
            raise TelenotConnectionError("TCP read failed") from exc
        except OSError as exc:
            raise TelenotConnectionError("TCP read failed") from exc

    async def drain_backlog(
        self, size: int = 4096, quiet: float = 0.25, limit: float = 5.0
    ) -> list[bytes]:
        """Read what the bridge stored while nobody was connected.

        Returns once the line is quiet for ``quiet`` seconds, or after ``limit``.
        """
        chunks: list[bytes] = []
        loop = asyncio.get_running_loop()
        deadline = loop.time() + limit
        while loop.time() < deadline:
            try:
                data = await asyncio.wait_for(self.receive(size), quiet)
            except TimeoutError:
                break
            if not data:
                break  # closed: the next receive() reports it
            chunks.append(data)
        return chunks

    async def send(self, data: bytes) -> None:
        if self.writer is None or self.writer.is_closing():
            raise TelenotConnectionError("TCP transport is not connected")
        self.writer.write(data)
        try:
            await self.writer.drain()
        except OSError as exc:
            raise TelenotConnectionError("TCP write failed") from exc

    async def disconnect(self) -> None:
        writer, self.writer = self.writer, None
        self.reader = None
        if writer is not None:
            writer.close()
            try:
                async with asyncio.timeout(2):
                    await writer.wait_closed()
            except (OSError, TimeoutError):
                writer.transport.abort()
