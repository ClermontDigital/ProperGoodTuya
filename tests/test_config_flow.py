"""The config flow still imports and creates an entry."""
from homeassistant import config_entries
from homeassistant.const import CONF_DEVICES, CONF_USERNAME
from homeassistant.data_entry_flow import FlowResultType

from custom_components.localtuya import config_flow
from custom_components.localtuya.const import CONF_NO_CLOUD, DOMAIN, PLATFORMS


def test_config_flow_imports_every_platform():
    assert set(config_flow._PLATFORM_MODULES) == set(PLATFORMS)
    assert config_flow.LocaltuyaConfigFlow.VERSION == config_flow.ENTRIES_VERSION == 2


async def test_user_step_without_cloud_creates_an_empty_entry(hass):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "user"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_USERNAME: "home", CONF_NO_CLOUD: True}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "home" and result["data"][CONF_DEVICES] == {}
    assert result["result"].state is config_entries.ConfigEntryState.LOADED


async def test_options_flow_opens(hass, config_entry):
    from unittest.mock import patch

    from .conftest import make_interface

    with patch(
        "custom_components.localtuya.common.pytuya.connect",
        return_value=make_interface(),
    ):
        assert await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()
        result = await hass.config_entries.options.async_init(config_entry.entry_id)
        assert result["type"] is FlowResultType.FORM and result["step_id"] == "init"
