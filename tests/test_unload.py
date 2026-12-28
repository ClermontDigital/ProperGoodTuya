"""Set-up, unload and reload of the config entry."""
from unittest.mock import patch

from homeassistant.config_entries import ConfigEntryState

from custom_components.localtuya.const import DOMAIN, TUYA_DEVICES

from .conftest import DEVICE_ID, make_interface

CONNECT = "custom_components.localtuya.common.pytuya.connect"


async def test_setup_connects_and_reports_state(hass, config_entry):
    interface = make_interface({"1": True})
    with patch(CONNECT, return_value=interface):
        assert await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    assert config_entry.state is ConfigEntryState.LOADED
    device = hass.data[DOMAIN][TUYA_DEVICES][DEVICE_ID]
    assert device.connected and not device.is_connecting
    interface.start_heartbeat.assert_called_once()
    states = hass.states.async_all("switch")
    assert len(states) == 1 and states[0].state == "on"


async def test_unload_closes_the_connection(hass, config_entry):
    interface = make_interface()
    with patch(CONNECT, return_value=interface):
        assert await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()
        assert await hass.config_entries.async_unload(config_entry.entry_id)
        await hass.async_block_till_done()

    assert config_entry.state is ConfigEntryState.NOT_LOADED
    interface.close.assert_awaited()
    assert hass.data[DOMAIN][TUYA_DEVICES] == {}


async def test_reload_twice_ends_loaded(hass, config_entry):
    with patch(CONNECT, side_effect=lambda *a, **k: make_interface()):
        assert await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()
        for _ in range(2):
            assert await hass.config_entries.async_reload(config_entry.entry_id)
            await hass.async_block_till_done()

    assert config_entry.state is ConfigEntryState.LOADED
    assert hass.data[DOMAIN][TUYA_DEVICES][DEVICE_ID].connected
