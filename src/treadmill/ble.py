"""The real treadmill as a `Link`, over bleak."""

from __future__ import annotations

from collections.abc import Callable

from treadmill import fitshow, ftms
from treadmill.gatt import Char, Service, read_services


class BleakLink:
    """For belt tests and runs: writes to FitShow's `fff2`, listens there and on FTMS.

    `connect` may be called again after `close`; each time begins with a new client.
    """

    simulated = False

    def __init__(self, address: str) -> None:
        self.address = address
        self.services: list[Service] = []
        self._channels: dict[str, Char] = {}
        self._on_drop: Callable[[], None] = lambda: None
        self._client = None

    async def connect(self, on_drop: Callable[[], None]) -> None:
        from bleak import BleakClient

        self._on_drop = on_drop
        client = self._client = BleakClient(self.address, disconnected_callback=lambda _client: on_drop())
        await client.connect()
        if client is not self._client:  # given up, but it went on connecting, and there is a newer one
            await client.disconnect()
            raise ConnectionError("this attempt was given up")
        self.services = read_services(client.services)
        self._channels, _ = ftms.find_channels(self.services)
        if fitshow_channels := fitshow.find_channels(self.services):
            self._channels[fitshow.WRITE], self._channels[fitshow.NOTIFY] = fitshow_channels

    async def subscribe(self, channel: str, on_data: Callable[[bytes], None]) -> None:
        await self._client.start_notify(
            self._channels[channel].handle, lambda _sender, data: on_data(bytes(data))
        )

    async def write(self, data: bytes) -> None:
        # On macOS a write without response never fails, not even on a dead link.
        if not self._client.is_connected:
            self._on_drop()
            raise ConnectionError("not connected")
        # By handle, so only the fff2 inside service fff0 can ever be written.
        await self._client.write_gatt_char(self._channels[fitshow.WRITE].handle, data, response=False)

    async def close(self) -> None:
        if self._client is not None:
            await self._client.disconnect()


class BleakStatusLink:
    """The real treadmill's FitShow channel; it can send two fixed questions only."""

    simulated = False

    def __init__(self, address: str) -> None:
        self.address = address
        self.services: list[Service] = []
        self._client = None

    async def connect(self, on_drop: Callable[[], None]) -> None:
        from bleak import BleakClient

        self._client = BleakClient(self.address, disconnected_callback=lambda _client: on_drop())
        await self._client.connect()
        self.services = read_services(self._client.services)

    async def subscribe(self, char: Char, on_data: Callable[[bytes], None]) -> None:
        await self._client.start_notify(char.handle, lambda _sender, data: on_data(bytes(data)))

    async def ask_status(self) -> None:
        await self._ask(fitshow.STATUS_QUESTION)

    async def ask_range(self) -> None:
        await self._ask(fitshow.RANGE_QUESTION)

    async def _ask(self, question: bytes) -> None:
        if question not in fitshow.QUESTIONS:
            raise ValueError("only questions may be sent")
        channels = fitshow.find_channels(self.services)
        if channels is None:
            raise ConnectionError("no FitShow channel")
        await self._client.write_gatt_char(channels[0].handle, question, response=False)

    async def close(self) -> None:
        if self._client is not None:
            await self._client.disconnect()
