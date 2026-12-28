"""Button, siren, alarm control panel, humidifier and water heater."""
import pytest
from homeassistant.const import CONF_ID, CONF_PLATFORM
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from custom_components.localtuya.auto_configure import generate_entities
from custom_components.localtuya.common import format_value_map, parse_value_map

from .conftest import DEVICE_ID, setup_entry_with


def only(hass, domain):
    states = hass.states.async_all(domain)
    assert len(states) == 1
    return states[0]


def test_value_maps_round_trip_and_tolerate_hand_editing():
    mapping = {"large": "Large", "middle": "Middle"}
    assert format_value_map(mapping) == "large=Large;middle=Middle"
    assert parse_value_map("large=Large;middle=Middle") == mapping
    assert parse_value_map(" eco = Eco mode ; boost ;") == {"eco": "Eco mode", "boost": "boost"}
    assert parse_value_map(mapping) == mapping
    assert parse_value_map(None) == {} and parse_value_map("") == {}
    assert format_value_map({"a;b": "x"}) is None and format_value_map({"a": "x=y"}) is None


async def test_button_writes_true_and_is_there_without_its_own_dp(hass):
    _, interface = await setup_entry_with(
        hass, [{CONF_ID: 9, CONF_PLATFORM: "button", "friendly_name": "Scene 1"}], {"1": True}
    )
    state = only(hass, "button")
    assert state.state != "unavailable"
    interface.set_dp.assert_not_awaited()  # connecting never presses it
    await hass.services.async_call("button", "press", {"entity_id": state.entity_id}, blocking=True)
    interface.set_dp.assert_awaited_once_with(True, 9)
    assert er.async_get(hass).async_get(state.entity_id).unique_id == f"local_{DEVICE_ID}_9"


async def test_siren_follows_its_dp_and_is_never_switched_by_a_connect(hass):
    _, interface = await setup_entry_with(
        hass,
        [{CONF_ID: 13, CONF_PLATFORM: "siren", "friendly_name": "Siren", "state_on": "true"}],
        {"13": True},
    )
    state = only(hass, "siren")
    assert state.state == "on"
    interface.set_dp.assert_not_awaited()
    await hass.services.async_call("siren", "turn_off", {"entity_id": state.entity_id}, blocking=True)
    interface.set_dp.assert_awaited_once_with(False, 13)


async def test_siren_off_and_custom_on_value(hass):
    entities = [
        {CONF_ID: 13, CONF_PLATFORM: "siren", "friendly_name": "A", "state_on": "true"},
        {CONF_ID: 14, CONF_PLATFORM: "siren", "friendly_name": "B", "state_on": "alarm_sound"},
    ]
    await setup_entry_with(hass, entities, {"13": False, "14": "alarm_sound"})
    states = {s.name.split()[-1]: s.state for s in hass.states.async_all("siren")}
    assert states == {"A": "off", "B": "on"}


ALARM = {
    CONF_ID: 1,
    CONF_PLATFORM: "alarm_control_panel",
    "friendly_name": "Alarm",
    "alarm_supported_states": "disarmed=disarmed;armed_away=arm;armed_home=home;triggered=sos",
}


async def test_alarm_states_and_commands(hass):
    _, interface = await setup_entry_with(hass, [dict(ALARM)], {"1": "home"})
    state = only(hass, "alarm_control_panel")
    assert state.state == "armed_home"
    assert state.attributes["code_arm_required"] is False
    interface.set_dp.assert_not_awaited()  # connecting never arms or disarms

    for service, value in (
        ("alarm_arm_away", "arm"),
        ("alarm_arm_home", "home"),
        ("alarm_disarm", "disarmed"),
        ("alarm_trigger", "sos"),
    ):
        await hass.services.async_call(
            "alarm_control_panel", service, {"entity_id": state.entity_id}, blocking=True
        )
        interface.set_dp.assert_awaited_with(value, 1)


async def test_alarm_only_offers_what_is_mapped_and_shows_unknown_for_other_values(hass):
    entity = dict(ALARM, alarm_supported_states="disarmed=0;armed_away=1")
    _, interface = await setup_entry_with(hass, [entity], {"1": "7"})
    state = only(hass, "alarm_control_panel")
    assert state.state == "unknown"
    # arm away only: 2; home would be 1, trigger 8
    assert state.attributes["supported_features"] == 2
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            "alarm_control_panel", "alarm_arm_home", {"entity_id": state.entity_id}, blocking=True
        )
    interface.set_dp.assert_not_awaited()


HUMIDIFIER = {
    CONF_ID: 1,
    CONF_PLATFORM: "humidifier",
    "friendly_name": "Dehumidifier",
    "humidifier_set_humidity_dp": 2,
    "humidifier_current_humidity_dp": 3,
    "humidifier_mode_dp": 4,
    "min_humidity": 35,
    "max_humidity": 80,
    "humidifier_available_modes": "dehumidify=Dehumidify;drying=Drying",
    "device_class": "dehumidifier",
}


async def test_humidifier(hass):
    _, interface = await setup_entry_with(
        hass, [dict(HUMIDIFIER)], {"1": True, "2": 50, "3": 61, "4": "drying"}
    )
    state = only(hass, "humidifier")
    assert state.state == "on"
    attrs = state.attributes
    assert (attrs["humidity"], attrs["current_humidity"]) == (50, 61)
    assert (attrs["min_humidity"], attrs["max_humidity"]) == (35, 80)
    assert attrs["mode"] == "Drying" and attrs["available_modes"] == ["Dehumidify", "Drying"]
    assert attrs["device_class"] == "dehumidifier"
    interface.set_dp.assert_not_awaited()

    call = hass.services.async_call
    await call("humidifier", "set_humidity", {"entity_id": state.entity_id, "humidity": 45}, blocking=True)
    interface.set_dp.assert_awaited_with(45, 2)
    await call("humidifier", "set_mode", {"entity_id": state.entity_id, "mode": "Dehumidify"}, blocking=True)
    interface.set_dp.assert_awaited_with("dehumidify", 4)
    await call("humidifier", "turn_off", {"entity_id": state.entity_id}, blocking=True)
    interface.set_dp.assert_awaited_with(False, 1)


async def test_humidifier_with_only_a_switch(hass):
    entity = {CONF_ID: 1, CONF_PLATFORM: "humidifier", "friendly_name": "Mist",
              "min_humidity": 0, "max_humidity": 100}
    await setup_entry_with(hass, [entity], {"1": False})
    state = only(hass, "humidifier")
    assert state.state == "off"
    assert "mode" not in state.attributes and state.attributes["supported_features"] == 0


WATER_HEATER = {
    CONF_ID: 1,
    CONF_PLATFORM: "water_heater",
    "friendly_name": "Hot water",
    "target_temperature_dp": 2,
    "current_temperature_dp": 3,
    "min_temperature": 35.0,
    "max_temperature": 75.0,
    "precision": 0.1,
    "target_precision": 1.0,
    "mode_dp": 4,
    "modes": "eco=Eco;boost=Boost",
}


async def test_water_heater(hass):
    _, interface = await setup_entry_with(
        hass, [dict(WATER_HEATER)], {"1": True, "2": 60, "3": 548, "4": "eco"}
    )
    state = only(hass, "water_heater")
    assert state.state == "Eco"
    attrs = state.attributes
    assert attrs["temperature"] == 60 and attrs["current_temperature"] == 54.8
    assert (attrs["min_temp"], attrs["max_temp"]) == (35, 75)
    assert attrs["operation_list"] == ["Eco", "Boost", "Off"]
    interface.set_dp.assert_not_awaited()

    call = hass.services.async_call
    await call("water_heater", "set_temperature", {"entity_id": state.entity_id, "temperature": 65}, blocking=True)
    interface.set_dp.assert_awaited_with(65, 2)
    await call("water_heater", "set_operation_mode", {"entity_id": state.entity_id, "operation_mode": "Boost"}, blocking=True)
    interface.set_dps.assert_awaited_with({4: "boost"})
    await call("water_heater", "set_operation_mode", {"entity_id": state.entity_id, "operation_mode": "Off"}, blocking=True)
    interface.set_dp.assert_awaited_with(False, 1)


async def test_water_heater_that_is_off_is_switched_on_with_its_mode(hass):
    _, interface = await setup_entry_with(
        hass, [dict(WATER_HEATER)], {"1": False, "2": 60, "3": 548, "4": "eco"}
    )
    state = only(hass, "water_heater")
    assert state.state == "Off"
    await hass.services.async_call(
        "water_heater", "set_operation_mode",
        {"entity_id": state.entity_id, "operation_mode": "Boost"}, blocking=True,
    )
    interface.set_dps.assert_awaited_with({1: True, 4: "boost"})


def by_platform(entities):
    return {entity[CONF_PLATFORM]: entity for entity in entities}


def test_auto_configuration_builds_the_new_platforms():
    alarm = by_platform(
        generate_entities("Alarm", ["1 (value: home) master_mode"], "mal", {})
    )["alarm_control_panel"]
    assert alarm["alarm_supported_states"] == (
        "disarmed=disarmed;armed_away=arm;armed_home=home;triggered=sos"
    )

    dps = [
        "1 (value: True) switch",
        "2 (value: 50) dehumidify_set_value",
        "3 (value: 60) humidity_indoor",
        "4 (value: drying) mode",
    ]
    humidifier = by_platform(generate_entities("Dry", dps, "cs", {}))["humidifier"]
    assert humidifier[CONF_ID] == 1 and humidifier["humidifier_set_humidity_dp"] == 2
    assert humidifier["humidifier_current_humidity_dp"] == 3 and humidifier["humidifier_mode_dp"] == 4
    assert humidifier["humidifier_available_modes"] == (
        "dehumidify=Dehumidify;drying=Drying;continuous=Continuous"
    )
    assert humidifier["device_class"] == "dehumidifier"

    dps = ["1 (value: True) switch", "2 (value: 60) temp_set", "3 (value: 548) temp_current"]
    heater = by_platform(generate_entities("Hot", dps, "rs", {}))["water_heater"]
    assert (heater["target_temperature_dp"], heater["current_temperature_dp"]) == (2, 3)
    assert heater["precision"] == 0.1 and "modes" not in heater

    siren = by_platform(generate_entities("Siren", ["13 (value: False) alarm_switch"], "sgbj", {}))
    assert siren["siren"][CONF_ID] == 13


async def test_generated_new_platform_entities_load(hass):
    dps = [
        "1 (value: True) switch",
        "2 (value: 50) dehumidify_set_value",
        "3 (value: 60) humidity_indoor",
        "4 (value: drying) mode",
    ]
    entities = [e for e in generate_entities("Dry", dps, "cs", {}) if e[CONF_PLATFORM] == "humidifier"]
    await setup_entry_with(hass, entities, {"1": True, "2": 50, "3": 60, "4": "drying"})
    assert only(hass, "humidifier").attributes["mode"] == "Drying"
