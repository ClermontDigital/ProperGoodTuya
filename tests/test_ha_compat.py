"""Home Assistant API changes: 2027.5 config flow, 2027.11 climate, vacuum."""
import logging

from homeassistant import config_entries
from homeassistant.components.climate import ClimateEntity
from homeassistant.components.vacuum import VacuumActivity
from homeassistant.const import (
    CONF_DEVICES,
    CONF_FRIENDLY_NAME,
    CONF_ID,
    CONF_PLATFORM,
)
from pytest_homeassistant.common import MockConfigEntry

from custom_components.localtuya import config_flow
from custom_components.localtuya.climate import LocaltuyaClimate
from custom_components.localtuya.const import DOMAIN
from custom_components.localtuya.vacuum import LocaltuyaVacuum

from .conftest import DEVICE_ID, device_config, setup_entry_with


def test_config_flow_does_not_use_the_removed_connection_class():
    assert "CONNECTION_CLASS" not in vars(config_flow.LocaltuyaConfigFlow)
    source = open(config_flow.__file__, encoding="utf-8").read()
    assert "CONN_CLASS" not in source


def test_climate_only_defines_the_names_this_home_assistant_reads():
    own = vars(LocaltuyaClimate)
    assert "native_temperature_unit" in own
    assert "native_current_temperature" in own
    assert "native_target_temperature" in own
    if hasattr(ClimateEntity, "native_temperature_unit"):
        for old in ("temperature_unit", "current_temperature", "target_temperature"):
            assert old not in own


async def test_climate_reports_temperatures(hass, caplog):
    caplog.set_level(logging.WARNING)
    await setup_entry_with(
        hass,
        [
            {
                CONF_ID: 1,
                CONF_PLATFORM: "climate",
                CONF_FRIENDLY_NAME: "Heater",
                "target_temperature_dp": 2,
                "current_temperature_dp": 3,
                "temperature_step": 1.0,
                "min_temperature_const": 5.0,
                "max_temperature_const": 35.0,
                "precision": 0.1,
                "target_precision": 1.0,
            }
        ],
        {"1": True, "2": 21, "3": 195},
    )
    state = hass.states.async_all("climate")[0]
    assert state.attributes["temperature"] == 21
    assert state.attributes["current_temperature"] == 19.5
    assert state.attributes["min_temp"] == 5 and state.attributes["max_temp"] == 35
    assert "deprecated" not in caplog.text.lower()


async def test_vacuum_reports_activity_and_keeps_the_battery_reading(hass, caplog):
    caplog.set_level(logging.WARNING)
    assert "state" not in vars(LocaltuyaVacuum)
    assert "battery_level" not in vars(LocaltuyaVacuum)
    await setup_entry_with(
        hass,
        [
            {
                CONF_ID: 5,
                CONF_PLATFORM: "vacuum",
                CONF_FRIENDLY_NAME: "Robot",
                "idle_status_value": "standby,sleep",
                "powergo_dp": 1,
                "docked_status_value": "charging,chargecompleted",
                "returning_status_value": "docking",
                "battery_dp": 6,
                "paused_state": "paused",
                "stop_status": "standby",
            }
        ],
        {"1": False, "5": "charging", "6": 87},
    )
    state = hass.states.async_all("vacuum")[0]
    assert state.state == VacuumActivity.DOCKED
    assert state.attributes["battery_level"] == 87
    assert "deprecated" not in caplog.text.lower()


async def test_version_1_entry_migrates_through_the_config_entries_api(hass):
    entry = MockConfigEntry(
        domain=DOMAIN, version=1, title="Old plug", data=device_config()
    )
    entry.add_to_hass(hass)
    from unittest.mock import patch

    from .conftest import make_interface

    with patch(
        "custom_components.localtuya.common.pytuya.connect",
        return_value=make_interface(),
    ):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    assert entry.version == 2
    assert list(entry.data[CONF_DEVICES]) == [DEVICE_ID]
    assert entry.state is config_entries.ConfigEntryState.LOADED
