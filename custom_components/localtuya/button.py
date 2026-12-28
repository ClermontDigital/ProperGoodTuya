"""Platform to locally control Tuya-based button devices.

Ported from xZetsubou/hass-localtuya (GPL-3.0).
"""
import logging
from functools import partial

from homeassistant.components.button import DOMAIN, ButtonEntity

from .common import LocalTuyaEntity, async_setup_entry

_LOGGER = logging.getLogger(__name__)


def flow_schema(dps):
    """Return schema used in config flow."""
    return {}


class LocaltuyaButton(LocalTuyaEntity, ButtonEntity):
    """Representation of a Tuya button: pressing it writes True to its DP."""

    def __init__(self, device, config_entry, buttonid, **kwargs):
        """Initialize the Tuya button."""
        super().__init__(device, config_entry, buttonid, _LOGGER, **kwargs)

    @property
    def available(self):
        """Return if the device is there.

        Many button DPs are write-only and never appear in the device's status,
        so the button follows the device, not its own DP.
        """
        return bool(self._status)

    @property
    def extra_state_attributes(self):
        """Return nothing: a button has no state to save."""
        return None

    async def async_press(self):
        """Press the button."""
        await self._device.set_dp(True, self._dp_id)

    def status_updated(self):
        """Device status was updated: nothing to read for a button."""

    async def restore_state_when_connected(self):
        """Do nothing: a reconnect must never press a button."""
        return


async_setup_entry = partial(async_setup_entry, DOMAIN, LocaltuyaButton, flow_schema)
