"""The real treadmill as a `Link`, over bleak."""

from __future__ import annotations

from collections.abc import Callable

from treadmill import ftms
from treadmill.gatt import Char, Service, read_services


class BleakLink:
    simulated = False

    def __init__(self, address: str) -> None:
        self.address = address
        self.services: list[Service] = []
        self._channels: dict[str, Char] = {}
        self._client = None

    async def connect(self, on_drop: Callable[[], None]) -> None:
        from bleak import BleakClient

        self._client = BleakClient(self.address, disconnected_callback=lambda _client: on_drop())
        await self._client.connect()
        self.services = read_services(self._client.services)
        self._channels, _ = ftms.find_channels(self.services)

    async def subscribe(self, channel: str, on_data: Callable[[bytes], None]) -> None:
        await self._client.start_notify(
            self._channels[channel].handle, lambda _sender, data: on_data(bytes(data))
        )

    async def write(self, data: bytes) -> None:
        # By handle, so only the 2ad9 inside service 1826 can ever be written.
        await self._client.write_gatt_char(self._channels[ftms.CONTROL].handle, data, response=True)

    async def close(self) -> None:
        if self._client is not None:
            await self._client.disconnect()
