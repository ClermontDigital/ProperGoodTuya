"""Teardown and reconnect: mid-connect unload, failing connects, backoff, logging."""
import asyncio
import logging
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import requests
from homeassistant.config_entries import ConfigEntryState

from custom_components.localtuya import CLOSE_TIMEOUT, common, pytuya
from custom_components.localtuya.cloud_api import TuyaCloudApi
from custom_components.localtuya.common import (
    RECONNECT_BASE,
    RECONNECT_MAX,
    TuyaDevice,
    backoff_delay,
)
from custom_components.localtuya.const import DOMAIN, TUYA_DEVICES

from .conftest import DEVICE_ID, make_interface

CONNECT = "custom_components.localtuya.common.pytuya.connect"


class Clock:
    """A monotonic clock the test moves by hand."""

    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    clock = Clock()
    with patch.object(common.time, "monotonic", clock):
        yield clock


async def settle(device):
    """Let a device's connect task run to its end."""
    for _ in range(20):
        if device._connect_task is None:
            return
        await asyncio.sleep(0)
    raise AssertionError("connect task did not finish")


def test_backoff_schedule_doubles_to_a_cap():
    assert backoff_delay(0) == 0
    assert [backoff_delay(n) for n in range(1, 8)] == [60, 120, 240, 480, 900, 900, 900]
    assert RECONNECT_BASE == 60 and RECONNECT_MAX == 900


async def test_unload_while_a_device_is_mid_connect(hass, config_entry):
    started = asyncio.Event()
    cancelled = asyncio.Event()

    async def never_connects(*args, **kwargs):
        started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.set()
            raise

    with patch(CONNECT, never_connects):
        assert await hass.config_entries.async_setup(config_entry.entry_id)
        await started.wait()
        device = hass.data[DOMAIN][TUYA_DEVICES][DEVICE_ID]
        assert device.is_connecting and not device.connected

        assert await hass.config_entries.async_unload(config_entry.entry_id)

    assert config_entry.state is ConfigEntryState.NOT_LOADED
    assert cancelled.is_set()
    assert device._connect_task is None and not device.connected
    # a closed device never starts another attempt
    device.async_connect()
    device.async_connect(discovered=True)
    assert device._connect_task is None


async def test_unload_is_not_held_by_a_device_that_will_not_close(hass, config_entry, caplog):
    interface = make_interface()

    async def hangs():
        await asyncio.Event().wait()

    interface.close = hangs
    with patch(CONNECT, return_value=interface), patch(
        "custom_components.localtuya.CLOSE_TIMEOUT", 0.01
    ):
        assert await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()
        assert await hass.config_entries.async_unload(config_entry.entry_id)

    assert config_entry.state is ConfigEntryState.NOT_LOADED
    assert "unloading anyway" in caplog.text
    assert CLOSE_TIMEOUT == 10


async def test_unload_survives_a_close_that_raises(hass, config_entry):
    interface = make_interface()
    interface.close = AsyncMock(side_effect=AttributeError("transport gone"))
    with patch(CONNECT, return_value=interface):
        assert await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()
        assert await hass.config_entries.async_unload(config_entry.entry_id)
    assert config_entry.state is ConfigEntryState.NOT_LOADED


async def test_a_connect_that_raises_is_retried_with_backoff(hass, config_entry, clock, caplog):
    caplog.set_level(logging.DEBUG)
    connect = AsyncMock(side_effect=OSError("No route to host"))
    with patch(CONNECT, connect):
        assert await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()
        device = hass.data[DOMAIN][TUYA_DEVICES][DEVICE_ID]
        assert connect.await_count == 1
        assert device._connect_task is None and not device.connected

        # the retry timer ticks every 60 s; attempts happen at +60, +180, +420, +900
        attempts_at = []
        for tick in range(1, 40):
            clock.now = 1000.0 + 60 * tick
            before = connect.await_count
            device.async_connect()
            await settle(device)
            if connect.await_count > before:
                attempts_at.append(60 * tick)
        assert attempts_at == [60, 180, 420, 900, 1800]
        gaps = [b - a for a, b in zip([0] + attempts_at, attempts_at)]
        assert gaps == [60, 120, 240, 480, 900]

    warnings = [r for r in caplog.records if r.levelno == logging.WARNING and "Failed to connect" in r.message]
    assert len(warnings) == 1 and "No route to host" in warnings[0].message
    quiet = [r for r in caplog.records if "Still failing to connect" in r.message]
    assert len(quiet) == 5 and all(r.levelno == logging.DEBUG for r in quiet)


async def test_an_unexpected_error_after_connecting_does_not_stick_the_device(hass, config_entry, clock):
    broken = make_interface()
    broken.status = AsyncMock(side_effect=[RuntimeError("boom")])
    with patch(CONNECT, AsyncMock(side_effect=[broken, make_interface()])):
        assert await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()
        device = hass.data[DOMAIN][TUYA_DEVICES][DEVICE_ID]
        assert not device.connected and not device.is_connecting
        broken.close.assert_awaited()

        clock.now += 60
        device.async_connect()
        await settle(device)
        assert device.connected


async def test_error_while_restoring_entities_clears_the_connect_task(hass, config_entry, clock):
    interface = make_interface()
    with patch(CONNECT, return_value=interface), patch(
        "custom_components.localtuya.common.LocalTuyaEntity.restore_state_when_connected",
        AsyncMock(side_effect=RuntimeError("restore failed")),
    ):
        assert await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()
        device = hass.data[DOMAIN][TUYA_DEVICES][DEVICE_ID]
    assert device._connect_task is None and not device.connected
    interface.close.assert_awaited()


async def test_back_online_is_logged_once_and_resets_the_backoff(hass, config_entry, clock, caplog):
    caplog.set_level(logging.INFO)
    connect = AsyncMock(side_effect=[OSError("down"), OSError("down"), make_interface()])
    with patch(CONNECT, connect):
        assert await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()
        device = hass.data[DOMAIN][TUYA_DEVICES][DEVICE_ID]
        for step in (60, 120):
            clock.now += step
            device.async_connect()
            await settle(device)

    assert device.connected and device._connect_failures == 0
    assert caplog.text.count("again after 2 failed attempts") == 1
    assert caplog.text.count("Failed to connect") == 1


async def test_a_discovery_broadcast_cuts_the_wait_to_the_base_interval(hass, config_entry, clock):
    connect = AsyncMock(side_effect=OSError("down"))
    with patch(CONNECT, connect):
        assert await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()
        device = hass.data[DOMAIN][TUYA_DEVICES][DEVICE_ID]
        for step in (60, 120, 240):
            clock.now += step
            device.async_connect()
            await settle(device)
        assert connect.await_count == 4  # next timer attempt is 480 s away

        clock.now += 30
        device.async_connect(discovered=True)
        await settle(device)
        assert connect.await_count == 4  # seen, but tried only 30 s ago

        clock.now += 30
        device.async_connect(discovered=True)
        await settle(device)
        assert connect.await_count == 5


async def test_a_drop_during_set_up_counts_as_a_failure(hass, config_entry, clock, caplog):
    holder = {}

    async def connects_then_drops(*args, **kwargs):
        interface = make_interface()

        async def status():
            # the device hangs up while the first state is being read
            holder["device"].disconnected()
            await asyncio.sleep(0)
            return {"1": True}

        interface.status = status
        return interface

    with patch(CONNECT, connects_then_drops):
        config_entry_setup = hass.config_entries.async_setup(config_entry.entry_id)

        real_init = TuyaDevice.__init__

        def spy(self, *args, **kwargs):
            real_init(self, *args, **kwargs)
            holder["device"] = self

        with patch.object(TuyaDevice, "__init__", spy):
            assert await config_entry_setup
            await hass.async_block_till_done()

    device = holder["device"]
    assert not device.connected and device._connect_task is None
    assert device._connect_failures == 1
    assert caplog.text.count("closed by the device during set-up") == 1
    assert "Disconnected - waiting" not in caplog.text


async def test_an_established_connection_dropping_is_still_reported(hass, config_entry, caplog):
    with patch(CONNECT, return_value=make_interface()):
        assert await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()
    device = hass.data[DOMAIN][TUYA_DEVICES][DEVICE_ID]
    device.disconnected()
    await asyncio.sleep(0)  # the status dispatch is handed to the loop
    await hass.async_block_till_done()
    assert not device.connected
    assert caplog.text.count("Disconnected - waiting for discovery broadcast") == 1
    assert hass.states.async_all("switch")[0].state == "unavailable"
    # the echo of our own close says nothing more
    device.disconnected()
    assert caplog.text.count("Disconnected - waiting for discovery broadcast") == 1


async def test_protocol_close_survives_a_dead_heartbeat_task():
    protocol = pytuya.TuyaProtocol("dev", "0123456789abcdef", 3.3, False, None, pytuya.EmptyListener())

    async def dies():
        raise AttributeError("'NoneType' object has no attribute 'close'")

    protocol.heartbeater = asyncio.get_running_loop().create_task(dies())
    await asyncio.sleep(0)
    protocol.transport = MagicMock()
    transport = protocol.transport
    await protocol.close()
    assert protocol.heartbeater is None and protocol.transport is None
    transport.close.assert_called_once()


async def test_heartbeat_loop_ends_cleanly_when_the_transport_is_already_gone():
    protocol = pytuya.TuyaProtocol("dev", "0123456789abcdef", 3.3, False, None, pytuya.EmptyListener())
    protocol.heartbeat = AsyncMock(side_effect=asyncio.TimeoutError)
    protocol.transport = None
    protocol.start_heartbeat()
    await protocol.heartbeater  # must not raise


async def test_connect_times_out_on_an_address_that_does_not_answer():
    loop = asyncio.get_running_loop()

    async def never(*args, **kwargs):
        await asyncio.Event().wait()

    with patch.object(loop, "create_connection", never):
        with pytest.raises(asyncio.TimeoutError):
            await pytuya.connect("192.0.2.1", "dev", "0123456789abcdef", 3.3, False, timeout=0.01)


async def test_connect_closes_the_socket_when_the_handshake_wait_fails():
    loop = asyncio.get_running_loop()
    transport = MagicMock()

    async def connects(factory, *args, **kwargs):
        return transport, factory()

    with patch.object(loop, "create_connection", connects):
        with pytest.raises(asyncio.TimeoutError):
            await pytuya.connect("192.0.2.1", "dev", "0123456789abcdef", 3.3, False, timeout=0.01)
    transport.close.assert_called_once()


@pytest.mark.parametrize(
    "error",
    [requests.exceptions.ReadTimeout("slow"), requests.exceptions.ConnectionError("down"), requests.exceptions.SSLError("tls")],
)
async def test_cloud_errors_come_back_as_text_not_exceptions(hass, error):
    api = TuyaCloudApi(hass, "eu", "client", "secret", "user")
    with patch("custom_components.localtuya.cloud_api.requests.get", side_effect=error):
        assert (await api.async_get_access_token()).startswith("Request failed")
        assert (await api.async_get_devices_list()).startswith("Request failed")
    assert api.device_list == {}


async def test_setup_survives_a_cloud_timeout(hass):
    from pytest_homeassistant.common import MockConfigEntry

    from .conftest import entry_data

    entry = MockConfigEntry(domain=DOMAIN, version=2, title=DOMAIN, data=entry_data(no_cloud=False))
    entry.add_to_hass(hass)
    with patch(
        "custom_components.localtuya.cloud_api.requests.get",
        side_effect=requests.exceptions.ReadTimeout("slow"),
    ), patch(CONNECT, return_value=make_interface()):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
