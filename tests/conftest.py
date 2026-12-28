"""Shared fixtures."""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.const import (
    CONF_CLIENT_ID,
    CONF_CLIENT_SECRET,
    CONF_DEVICE_ID,
    CONF_DEVICES,
    CONF_ENTITIES,
    CONF_FRIENDLY_NAME,
    CONF_HOST,
    CONF_ID,
    CONF_PLATFORM,
    CONF_REGION,
    CONF_USERNAME,
)
from pytest_homeassistant.common import MockConfigEntry

from custom_components.localtuya.const import (
    ATTR_UPDATED_AT,
    CONF_LOCAL_KEY,
    CONF_NO_CLOUD,
    CONF_PASSIVE_ENTITY,
    CONF_PROTOCOL_VERSION,
    CONF_RESTORE_ON_RECONNECT,
    CONF_USER_ID,
    DOMAIN,
)

DEVICE_ID = "bf0123456789abcdefghij"
LOCAL_KEY = "0123456789abcdef"


def device_config(dev_id=DEVICE_ID, host="192.0.2.10", version="3.3"):
    """Return a stored device config with one switch on DP 1."""
    return {
        CONF_DEVICE_ID: dev_id,
        CONF_HOST: host,
        CONF_LOCAL_KEY: LOCAL_KEY,
        CONF_PROTOCOL_VERSION: version,
        CONF_FRIENDLY_NAME: f"Plug {dev_id[-4:]}",
        "dps_strings": ["1 (value: False)"],
        CONF_ENTITIES: [
            {
                CONF_ID: 1,
                CONF_PLATFORM: "switch",
                CONF_FRIENDLY_NAME: "Power",
                CONF_RESTORE_ON_RECONNECT: False,
                CONF_PASSIVE_ENTITY: False,
            }
        ],
    }


def entry_data(devices=None, no_cloud=True):
    """Return config entry data in the stored (version 2) shape."""
    if devices is None:
        devices = {DEVICE_ID: device_config()}
    return {
        CONF_REGION: "eu",
        CONF_CLIENT_ID: "" if no_cloud else "client",
        CONF_CLIENT_SECRET: "" if no_cloud else "secret",
        CONF_USER_ID: "" if no_cloud else "user",
        CONF_USERNAME: DOMAIN,
        CONF_NO_CLOUD: no_cloud,
        CONF_DEVICES: devices,
        ATTR_UPDATED_AT: "0",
    }


@pytest.fixture
def config_entry(hass):
    """Return a config entry with one device, added to hass."""
    entry = MockConfigEntry(
        domain=DOMAIN, version=2, title=DOMAIN, data=entry_data(), unique_id="user"
    )
    entry.add_to_hass(hass)
    return entry


@pytest.fixture(autouse=True)
def no_discovery():
    """Never open the UDP discovery sockets in tests."""
    with patch(
        "custom_components.localtuya.TuyaDiscovery.start", AsyncMock()
    ), patch("custom_components.localtuya.TuyaDiscovery.close", MagicMock()):
        yield


@pytest.fixture(autouse=True)
def no_migration_wait():
    """Skip the one second wait the no-cloud set-up does."""
    real_sleep = __import__("asyncio").sleep

    async def _sleep(delay, *args, **kwargs):
        await real_sleep(0)

    with patch("custom_components.localtuya.asyncio.sleep", _sleep):
        yield


def make_interface(status=None):
    """Return a stand-in for a connected pytuya.TuyaProtocol."""
    interface = MagicMock()
    interface.status = AsyncMock(return_value={"1": True} if status is None else status)
    interface.close = AsyncMock()
    interface.set_dp = AsyncMock()
    interface.set_dps = AsyncMock()
    interface.update_dps = AsyncMock()
    interface.reset = AsyncMock()
    return interface


async def setup_entry_with(hass, entities, status, dev_id=DEVICE_ID):
    """Set up an entry whose single device has the given entities and status."""
    device = device_config(dev_id)
    device[CONF_ENTITIES] = entities
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        title=DOMAIN,
        data=entry_data({dev_id: device}),
        unique_id="user",
    )
    entry.add_to_hass(hass)
    interface = make_interface(status)
    with patch(
        "custom_components.localtuya.common.pytuya.connect", return_value=interface
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    return entry, interface
