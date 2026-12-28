"""DP names from the Tuya cloud, shown beside the DP numbers in the config flow."""
import json
from unittest.mock import MagicMock, patch

import pytest
import requests
from homeassistant.const import CONF_DEVICES, CONF_ENTITIES, CONF_ID, CONF_PLATFORM
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant.common import MockConfigEntry

from custom_components.localtuya.cloud_api import TuyaCloudApi
from custom_components.localtuya.config_flow import label_dps_strings
from custom_components.localtuya.const import DOMAIN

from .conftest import DEVICE_ID, device_config, entry_data, make_interface

GET = "custom_components.localtuya.cloud_api.requests.get"
CONNECT = "custom_components.localtuya.common.pytuya.connect"

SHADOW = {
    "properties": [
        {"code": "start", "dp_id": 1, "type": "bool", "value": False},
        {"code": "temp_current", "dp_id": 2, "type": "value", "value": 36},
        {"code": "temp_current_f", "dp_id": 3, "type": "value", "value": 97},
        {"code": "temp_set", "dp_id": 4, "type": "value", "value": 90},
    ]
}
MODEL = {
    "model": json.dumps(
        {
            "services": [
                {
                    "properties": [
                        {
                            "abilityId": 4,
                            "code": "temp_set",
                            "accessMode": "rw",
                            "typeSpec": {"type": "value", "min": 40, "max": 100, "step": 1},
                        },
                        {
                            "abilityId": 13,
                            "code": "warm",
                            "accessMode": "rw",
                            "typeSpec": {"type": "bool"},
                        },
                    ]
                }
            ]
        }
    )
}
SPECS = {
    "category": "bh",
    "functions": [{"code": "temp_set", "dp_id": 4, "type": "Integer", "values": "{}"}],
    "status": [{"code": "status", "dp_id": 15, "type": "Enum", "values": "{}"}],
}


def response(result=None, success=True, code=None, ok=True):
    """Return a stand-in for a requests response."""
    resp = MagicMock()
    resp.ok = ok
    resp.status_code = 200 if ok else 500
    body = {"success": success, "result": result}
    if code is not None:
        body.update(code=code, msg="refused")
    resp.json.return_value = body
    return resp


def cloud(results=None, calls=None):
    """Return a fake requests.get that answers by url."""
    answers = {
        "/v1.0/token": {"access_token": "token"},
        "/v1.0/users/user/devices": [],
        "/shadow/properties": SHADOW,
        "/specifications": SPECS,
        "/model": MODEL,
    }
    answers.update(results or {})

    def get(url, **kwargs):
        if calls is not None:
            calls.append(url)
        for part, result in answers.items():
            if part in url:
                if isinstance(result, Exception):
                    raise result
                if isinstance(result, MagicMock):
                    return result
                return response(result)
        return response(None, success=False, code=1106)

    return get


def test_labels_are_appended_and_the_dp_number_stays_first():
    strings = ["1 (value: False)", "3 (value: 97)", "4 (value: 90)", "19 (value: 0)"]
    codes = {"1": "start", "3": "temp_current_f", "4": "temp_set"}
    labelled = label_dps_strings(strings, codes)
    assert labelled == [
        "1 (value: False) start",
        "3 (value: 97) temp_current_f",
        "4 (value: 90) temp_set",
        "19 (value: 0)",
    ]
    assert [s.split(" ")[0] for s in labelled] == ["1", "3", "4", "19"]
    # labelling again changes nothing, and no codes means no change
    assert label_dps_strings(labelled, codes) == labelled
    assert label_dps_strings(strings, {}) == strings


async def test_dp_data_merges_the_three_cloud_answers(hass):
    api = TuyaCloudApi(hass, "eu", "client", "secret", "user")
    calls = []
    with patch(GET, cloud(calls=calls)):
        data = await api.async_get_device_dps_data(DEVICE_ID)
        assert await api.async_get_dp_codes(DEVICE_ID) == {
            "1": "start",
            "2": "temp_current",
            "3": "temp_current_f",
            "4": "temp_set",
            "13": "warm",
            "15": "status",
        }
    assert data["4"]["value"] == 90 and data["4"]["accessMode"] == "rw"
    assert json.loads(data["4"]["values"]) == {"type": "value", "min": 40, "max": 100, "step": 1}
    # one token request and three lookups; the second question came from the cache
    assert len(calls) == 4


async def test_no_credentials_means_no_request(hass):
    api = TuyaCloudApi(hass, "eu", "", "", "")
    with patch(GET, side_effect=AssertionError("must not be called")):
        assert await api.async_get_device_dps_data(DEVICE_ID) == {}
        assert await api.async_get_dp_codes(DEVICE_ID) == {}


@pytest.mark.parametrize(
    "broken",
    [
        requests.exceptions.ReadTimeout("slow"),
        requests.exceptions.ConnectionError("down"),
        response(None, ok=False),
        response(None, success=False, code=28841002),
        response({"properties": "nonsense"}),
    ],
)
async def test_cloud_trouble_gives_no_names_and_no_error(hass, broken):
    api = TuyaCloudApi(hass, "eu", "client", "secret", "user")
    everything = {"/shadow/properties": broken, "/specifications": broken, "/model": broken}
    with patch(GET, cloud(everything)):
        assert await api.async_get_dp_codes(DEVICE_ID) == {}


async def test_one_working_endpoint_is_enough(hass):
    api = TuyaCloudApi(hass, "eu", "client", "secret", "user")
    refused = response(None, success=False, code=28841002)
    with patch(GET, cloud({"/shadow/properties": refused, "/specifications": refused})):
        assert await api.async_get_dp_codes(DEVICE_ID) == {"4": "temp_set", "13": "warm"}


async def test_an_expired_token_is_renewed_once(hass):
    api = TuyaCloudApi(hass, "eu", "client", "secret", "user")
    api._access_token = "old"
    answers = iter([response(None, success=False, code=1010), response(SHADOW)])
    calls = []

    def get(url, **kwargs):
        calls.append(url)
        if "/shadow/properties" in url:
            return next(answers)
        return cloud()(url)

    with patch(GET, get):
        codes = await api.async_get_dp_codes(DEVICE_ID)
    assert codes["4"] == "temp_set"
    assert sum("/v1.0/token" in url for url in calls) == 1
    assert sum("/shadow/properties" in url for url in calls) == 2


def kettle_entry(hass, no_cloud):
    device = device_config()
    device["dps_strings"] = ["1 (value: False)", "3 (value: 97)", "4 (value: 90)"]
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        title=DOMAIN,
        data=entry_data({DEVICE_ID: device}, no_cloud=no_cloud),
        unique_id="user",
    )
    entry.add_to_hass(hass)
    return entry


async def dp_choices_when_adding_a_number(hass, entry):
    """Walk the options flow to the DP picker of a new number entity."""
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    flow = await hass.config_entries.options.async_configure(
        flow["flow_id"], {"action": "edit_device"}
    )
    assert flow["step_id"] == "edit_device"
    flow = await hass.config_entries.options.async_configure(
        flow["flow_id"], {"selected_device": DEVICE_ID}
    )
    assert flow["step_id"] == "configure_device"
    device = entry.data[CONF_DEVICES][DEVICE_ID]
    flow = await hass.config_entries.options.async_configure(
        flow["flow_id"],
        {
            "friendly_name": device["friendly_name"],
            "host": device["host"],
            "local_key": device["local_key"],
            "protocol_version": "3.3",
            "enable_debug": False,
            "entities": ["1: Power"],
            "add_entities": True,
        },
    )
    assert flow["step_id"] == "pick_entity_type"
    flow = await hass.config_entries.options.async_configure(
        flow["flow_id"], {"platform_to_add": "number"}
    )
    assert flow["type"] is FlowResultType.FORM and flow["step_id"] == "configure_entity"
    picker = next(v for k, v in flow["data_schema"].schema.items() if k.schema == CONF_ID)
    return flow, list(picker.container)


async def test_flow_shows_names_and_stores_the_dp_number(hass):
    entry = kettle_entry(hass, no_cloud=False)
    with patch(GET, cloud()), patch(CONNECT, side_effect=lambda *a, **k: make_interface()):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        flow, choices = await dp_choices_when_adding_a_number(hass, entry)
        assert choices == ["3 (value: 97) temp_current_f", "4 (value: 90) temp_set"]

        flow = await hass.config_entries.options.async_configure(
            flow["flow_id"],
            {
                CONF_ID: "4 (value: 90) temp_set",
                "friendly_name": "Target Temperature",
                "min_value": 40,
                "max_value": 100,
                "step_size": 1,
                "restore_on_reconnect": False,
                "is_passive_entity": False,
            },
        )
        assert flow["step_id"] == "pick_entity_type"
        flow = await hass.config_entries.options.async_configure(
            flow["flow_id"], {"platform_to_add": "number", "no_additional_entities": True}
        )
        assert flow["type"] is FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()

    entities = entry.data[CONF_DEVICES][DEVICE_ID][CONF_ENTITIES]
    assert [(e[CONF_ID], e[CONF_PLATFORM]) for e in entities] == [(1, "switch"), (4, "number")]


async def test_flow_without_credentials_is_as_before(hass):
    entry = kettle_entry(hass, no_cloud=True)
    with patch(GET, side_effect=AssertionError("must not be called")), patch(
        CONNECT, side_effect=lambda *a, **k: make_interface()
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        _, choices = await dp_choices_when_adding_a_number(hass, entry)
    assert choices == ["3 (value: 97)", "4 (value: 90)"]


@pytest.mark.parametrize("trouble", ["error", "timeout"])
async def test_flow_with_a_failing_or_slow_cloud_is_as_before(hass, trouble):
    entry = kettle_entry(hass, no_cloud=False)
    with patch(GET, cloud()), patch(CONNECT, side_effect=lambda *a, **k: make_interface()):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    async def slow(self, device_id):
        import asyncio

        await asyncio.Event().wait()

    patches = (
        patch(GET, side_effect=requests.exceptions.ReadTimeout("slow"))
        if trouble == "error"
        else patch.multiple(
            "custom_components.localtuya.config_flow", DP_NAMES_TIMEOUT=0.01
        )
    )
    with patches, patch(CONNECT, side_effect=lambda *a, **k: make_interface()):
        if trouble == "timeout":
            with patch.object(TuyaCloudApi, "async_get_dp_codes", slow):
                _, choices = await dp_choices_when_adding_a_number(hass, entry)
        else:
            _, choices = await dp_choices_when_adding_a_number(hass, entry)
    assert choices == ["3 (value: 97)", "4 (value: 90)"]
