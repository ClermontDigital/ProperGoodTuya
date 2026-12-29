"""Entities built from the Tuya cloud's description of a device."""
import json
from unittest.mock import AsyncMock, patch

import voluptuous as vol
from homeassistant.const import CONF_DEVICES, CONF_ENTITIES, CONF_ID, CONF_PLATFORM
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.localtuya import config_flow
from custom_components.localtuya.auto_configure import PROFILE_AUTO, generate_entities
from custom_components.localtuya.const import DOMAIN, PLATFORMS
from custom_components.localtuya.core import ha_entities

from .conftest import DEVICE_ID, entry_data, make_interface, setup_entry_with
from .test_cloud_dp_names import GET, cloud

CONNECT = "custom_components.localtuya.common.pytuya.connect"

KETTLE_DPS = [
    "1 (value: False) start",
    "2 (value: 36) temp_current",
    "3 (value: 97) temp_current_f",
    "4 (value: 90) temp_set",
    "13 (value: False) warm",
    "15 (value: standby) status",
    "99 (value: 0)",
]
KETTLE_CLOUD = {
    "1": {"code": "start", "type": "bool"},
    "2": {"code": "temp_current", "type": "value"},
    "3": {"code": "temp_current_f", "type": "value"},
    "4": {
        "code": "temp_set",
        "type": "value",
        "values": json.dumps({"min": 40, "max": 100, "step": 5, "scale": 0, "unit": "℃"}),
    },
    "13": {"code": "warm", "type": "bool"},
    "15": {"code": "status", "type": "enum"},
}


def by_dp(entities):
    return {entity[CONF_ID]: entity for entity in entities}


def test_kettle_gets_the_target_on_the_dp_named_temp_set():
    entities = by_dp(generate_entities("Kettle", KETTLE_DPS, "bh", KETTLE_CLOUD))
    assert sorted(entities) == [1, 2, 3, 4, 13, 15]

    target = entities[4]
    assert target[CONF_PLATFORM] == "number"
    # the range comes from the cloud, not from the table's defaults
    assert (target["min_value"], target["max_value"], target["step_size"]) == (40, 100, 5)
    assert target["restore_on_reconnect"] is False and target["is_passive_entity"] is False
    assert "scaling" not in target

    assert entities[1][CONF_PLATFORM] == "switch" and entities[13][CONF_PLATFORM] == "switch"
    assert entities[2][CONF_PLATFORM] == "sensor" and entities[3][CONF_PLATFORM] == "sensor"
    assert entities[2]["device_class"] == "temperature"
    assert entities[2]["state_class"] == "measurement"
    # the same table entry serves C and F, so the names are told apart
    names = [entity["friendly_name"] for entity in entities.values()]
    assert len(names) == len(set(names)) and all(names)


def test_nothing_without_a_category_codes_or_a_known_category():
    assert generate_entities("Kettle", KETTLE_DPS, None, KETTLE_CLOUD) == []
    assert generate_entities("Kettle", KETTLE_DPS, "no-such-category", KETTLE_CLOUD) == []
    assert generate_entities("Kettle", [], "bh", KETTLE_CLOUD) == []
    unnamed = [dps.rsplit(" ", 1)[0] for dps in KETTLE_DPS[:-1]]
    assert generate_entities("Kettle", unnamed, "bh", {}) == []


def test_a_broken_table_lookup_gives_nothing_not_an_error():
    with patch(
        "custom_components.localtuya.auto_configure.gen_localtuya_entities",
        side_effect=RuntimeError("boom"),
    ):
        assert generate_entities("Kettle", KETTLE_DPS, "bh", KETTLE_CLOUD) == []


def test_select_options_become_the_two_lists_this_integration_stores():
    dps = ["1 (value: True) switch", "38 (value: memory) relay_status"]
    entities = by_dp(generate_entities("Plug", dps, "cz", {}))
    select = entities[38]
    assert select[CONF_PLATFORM] == "select"
    values = select["select_options"].split(";")
    names = select["select_options_friendly"].split(";")
    assert len(values) == len(names) > 1 and "memory" in values
    assert entities[1][CONF_PLATFORM] == "switch"


def test_climate_value_maps_are_stored_as_maps_and_fan_speeds_are_translated():
    dps = [
        "1 (value: True) switch",
        "2 (value: 24) temp_set",
        "3 (value: 26) temp_current",
        "4 (value: cold) mode",
        "5 (value: low) fan_speed_enum",
    ]
    climate = by_dp(generate_entities("AC", dps, "kt", {}))[1]
    assert climate[CONF_PLATFORM] == "climate"
    assert (climate["target_temperature_dp"], climate["current_temperature_dp"]) == (2, 3)
    assert climate["hvac_mode_dp"] == 4
    assert climate["hvac_mode_set"] == {"auto": "auto", "cool": "cold", "heat": "hot", "dry": "wet"}
    assert climate["hvac_fan_mode_dp"] == 5
    assert climate["hvac_fan_mode_set"] == {"auto": "auto", "low": "low", "medium": "middle", "high": "high"}
    assert "fan_speed_dp" not in climate and "min_temperature" not in climate
    assert climate["max_temperature_const"] == 35


def all_codes(category):
    codes = []
    for data in ha_entities.DATA_PLATFORMS.values():
        for entity in data.get(category, ()):
            for code in entity.localtuya_conf.values():
                for one in code if isinstance(code, tuple) else (code,):
                    one = ha_entities.parse_enum(one)
                    if one and one not in codes:
                        codes.append(one)
    return codes


def test_every_category_gives_entities_this_integration_can_store_and_load():
    """Run every table against a device that has all of its codes."""
    categories = set()
    for data in ha_entities.DATA_PLATFORMS.values():
        categories |= set(data)
    assert len(categories) > 80

    made = 0
    for category in sorted(categories):
        dps = [f"{n} (value: 0) {code}" for n, code in enumerate(all_codes(category), 1)]
        entities = generate_entities("Device", dps, category, {})
        assert json.loads(json.dumps(entities)) == entities, category
        ids = [entity[CONF_ID] for entity in entities]
        names = [entity["friendly_name"] for entity in entities]
        assert len(ids) == len(set(ids)), category
        assert len(names) == len(set(names)) and all(names), category
        for entity in entities:
            assert isinstance(entity[CONF_ID], int)
            platform = entity[CONF_PLATFORM]
            assert platform in PLATFORMS
            # what is stored passes the platform's own form, as a hand-made entity does
            schema = config_flow.flow_schema(platform, dps)
            known = {key.schema for key in schema}
            form = {}
            for key, value in entity.items():
                if key not in known or isinstance(value, dict):
                    continue
                is_dp = isinstance(value, int) and not isinstance(value, bool) and (
                    key.endswith("_dp") or key in DP_KEYS
                )
                form[key] = dps[value - 1] if is_dp else value
            vol.Schema(schema)(form)
            made += 1
    assert made > 1200


DP_KEYS = {
    "brightness", "color_temp", "color", "color_mode", "scene",
    "fan_speed_control", "fan_oscillating_control", "fan_direction",
    "current", "current_consumption", "voltage",
}


async def test_generated_entities_load_and_behave(hass):
    entities = generate_entities("Kettle", KETTLE_DPS, "bh", KETTLE_CLOUD)
    await setup_entry_with(
        hass, entities, {"1": False, "2": 36, "3": 97, "4": 90, "13": True, "15": "standby"}
    )
    numbers = hass.states.async_all("number")
    assert len(numbers) == 1 and numbers[0].state == "90"
    assert numbers[0].attributes["min"] == 40 and numbers[0].attributes["max"] == 100
    sensors = {state.state: state for state in hass.states.async_all("sensor")}
    assert sensors["36"].attributes["state_class"] == "measurement"
    assert sensors["36"].attributes["device_class"] == "temperature"
    assert {state.state for state in hass.states.async_all("switch")} == {"on", "off"}

    registry = er.async_get(hass)
    number = registry.async_get(numbers[0].entity_id)
    assert number.entity_category == "config"
    assert number.unique_id == f"local_{DEVICE_ID}_4"
    assert numbers[0].attributes["icon"] == "mdi:thermometer"


async def test_number_scaling_shows_and_sends_scaled_values(hass):
    _, interface = await setup_entry_with(
        hass,
        [
            {
                CONF_ID: 2,
                CONF_PLATFORM: "number",
                "friendly_name": "Setpoint",
                "min_value": 50.0,
                "max_value": 350.0,
                "step_size": 5.0,
                "scaling": 0.1,
                "restore_on_reconnect": False,
                "is_passive_entity": False,
            }
        ],
        {"2": 215},
    )
    state = hass.states.async_all("number")[0]
    assert state.state == "21.5"
    assert (state.attributes["min"], state.attributes["max"], state.attributes["step"]) == (5, 35, 0.5)
    await hass.services.async_call(
        "number", "set_value", {"entity_id": state.entity_id, "value": 22.5}, blocking=True
    )
    interface.set_dp.assert_awaited_with(225, 2)


async def test_binary_sensor_takes_several_on_values_and_a_blank_off_value(hass):
    entities = [
        {CONF_ID: 1, CONF_PLATFORM: "binary_sensor", "friendly_name": "Motion",
         "state_on": "true,1,pir", "state_off": ""},
        {CONF_ID: 2, CONF_PLATFORM: "binary_sensor", "friendly_name": "Door",
         "state_on": "True", "state_off": "False"},
    ]
    await setup_entry_with(hass, entities, {"1": "pir", "2": False})
    states = {s.name.split()[-1]: s.state for s in hass.states.async_all("binary_sensor")}
    assert states == {"Motion": "on", "Door": "off"}


async def test_climate_with_stored_value_maps(hass):
    dps = [
        "1 (value: True) switch",
        "2 (value: 24) temp_set",
        "3 (value: 26) temp_current",
        "4 (value: cold) mode",
        "5 (value: low) fan_speed_enum",
    ]
    climate = [e for e in generate_entities("AC", dps, "kt", {}) if e[CONF_PLATFORM] == "climate"]
    _, interface = await setup_entry_with(
        hass, climate, {"1": True, "2": 24, "3": 260, "4": "cold", "5": "middle"}
    )
    state = hass.states.async_all("climate")[0]
    assert state.state == "cool"
    assert set(state.attributes["hvac_modes"]) == {"auto", "cool", "heat", "dry", "off"}
    assert state.attributes["fan_mode"] == "medium"
    assert state.attributes["fan_modes"] == ["auto", "low", "medium", "high"]
    await hass.services.async_call(
        "climate", "set_hvac_mode", {"entity_id": state.entity_id, "hvac_mode": "heat"}, blocking=True
    )
    interface.set_dp.assert_awaited_with("hot", 4)


async def add_device_to_profile_step(hass, entry, detected):
    """Walk the options flow for a new device up to the profile choice."""
    interface = make_interface()
    interface.detect_available_dps = AsyncMock(return_value=detected)
    with patch("custom_components.localtuya.config_flow.pytuya.connect", return_value=interface):
        flow = await hass.config_entries.options.async_init(entry.entry_id)
        flow = await hass.config_entries.options.async_configure(
            flow["flow_id"], {"action": "add_device"}
        )
        flow = await hass.config_entries.options.async_configure(
            flow["flow_id"], {"selected_device": "..."}
        )
        assert flow["step_id"] == "configure_device"
        return await hass.config_entries.options.async_configure(
            flow["flow_id"],
            {
                "friendly_name": "Kettle",
                "host": "192.0.2.20",
                "device_id": "kettle0123456789abcdef",
                "local_key": "0123456789abcdef",
                "protocol_version": "3.3",
                "enable_debug": False,
            },
        )


async def test_flow_offers_auto_configuration_and_stores_its_entities(hass):
    entry = MockConfigEntry(
        domain=DOMAIN, version=2, title=DOMAIN,
        data=entry_data({}, no_cloud=False), unique_id="user",
    )
    entry.add_to_hass(hass)
    devices = [{"id": "kettle0123456789abcdef", "name": "Kettle", "category": "bh", "local_key": "k"}]
    detected = {"1": False, "2": 36, "3": 97, "4": 90, "8": 100, "12": "c", "13": False, "14": 60, "15": "standby", "16": "boil"}
    with patch(GET, cloud({"/v1.0/users/user/devices": devices})), patch(
        CONNECT, side_effect=lambda *a, **k: make_interface()
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        flow = await add_device_to_profile_step(hass, entry, detected)
        assert flow["type"] is FlowResultType.FORM and flow["step_id"] == "choose_profile"
        choices = next(iter(flow["data_schema"].schema.values())).container
        # the cloud's description, the built-in kettle profile, and by hand
        assert list(choices) == [PROFILE_AUTO, "smart_kettle", "_manual_"]
        assert "Tuya cloud" in choices[PROFILE_AUTO]

        flow = await hass.config_entries.options.async_configure(
            flow["flow_id"], {"selected_profile": PROFILE_AUTO}
        )
        assert flow["type"] is FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()

    stored = entry.data[CONF_DEVICES]["kettle0123456789abcdef"]
    entities = by_dp(stored[CONF_ENTITIES])
    assert entities[4][CONF_PLATFORM] == "number"
    assert (entities[4]["min_value"], entities[4]["max_value"]) == (40, 100)
    assert entities[3][CONF_PLATFORM] == "sensor"
    assert "4 (value: 90) temp_set" in stored["dps_strings"]


async def test_flow_without_cloud_offers_what_it_did_before(hass):
    entry = MockConfigEntry(
        domain=DOMAIN, version=2, title=DOMAIN, data=entry_data({}), unique_id="user"
    )
    entry.add_to_hass(hass)
    detected = {"1": False, "2": 36, "3": 97, "4": 90, "8": 100, "12": "c", "13": False, "14": 60, "15": "standby", "16": "boil"}
    with patch(GET, side_effect=AssertionError("must not be called")), patch(
        CONNECT, side_effect=lambda *a, **k: make_interface()
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        flow = await add_device_to_profile_step(hass, entry, detected)
    choices = next(iter(flow["data_schema"].schema.values())).container
    assert list(choices) == ["smart_kettle", "_manual_"]


async def test_editing_an_auto_configured_entity_keeps_its_icon_category_and_maps(hass):
    dps = ["1 (value: True) switch", "2 (value: 24) temp_set", "4 (value: cold) mode"]
    climate = [e for e in generate_entities("AC", dps, "kt", {}) if e[CONF_PLATFORM] == "climate"][0]
    climate["icon"] = "mdi:air-conditioner"
    entry, _ = await setup_entry_with(hass, [climate], {"1": True, "2": 24, "4": "cold"})
    data = dict(entry.data)
    data[CONF_DEVICES][DEVICE_ID]["dps_strings"] = dps
    hass.config_entries.async_update_entry(entry, data=data)

    with patch(CONNECT, side_effect=lambda *a, **k: make_interface()):
        flow = await hass.config_entries.options.async_init(entry.entry_id)
        flow = await hass.config_entries.options.async_configure(flow["flow_id"], {"action": "edit_device"})
        flow = await hass.config_entries.options.async_configure(flow["flow_id"], {"selected_device": DEVICE_ID})
        device = entry.data[CONF_DEVICES][DEVICE_ID]
        flow = await hass.config_entries.options.async_configure(
            flow["flow_id"],
            {
                "friendly_name": device["friendly_name"], "host": device["host"],
                "local_key": device["local_key"], "protocol_version": "3.3",
                "enable_debug": False, "entities": [f"1: {climate['friendly_name']}"],
                "add_entities": False,
            },
        )
        assert flow["type"] is FlowResultType.FORM and flow["step_id"] == "configure_entity"
        flow = await hass.config_entries.options.async_configure(
            flow["flow_id"],
            {"friendly_name": "Lounge AC", "target_temperature_dp": dps[1], "hvac_mode_dp": dps[2]},
        )
        assert flow["type"] is FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()

    stored = entry.data[CONF_DEVICES][DEVICE_ID][CONF_ENTITIES][0]
    assert stored["friendly_name"] == "Lounge AC"
    assert stored["icon"] == "mdi:air-conditioner"
    assert stored["hvac_mode_set"] == {"auto": "auto", "cool": "cold", "heat": "hot", "dry": "wet"}
