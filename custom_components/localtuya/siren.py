"""Platform to present any Tuya DP as a siren.

Ported from xZetsubou/hass-localtuya (GPL-3.0).
"""
import logging
from functools import partial

import voluptuous as vol
from homeassistant.components.siren import DOMAIN, SirenEntity, SirenEntityFeature

from .common import LocalTuyaEntity, async_setup_entry
from .const import CONF_STATE_ON

_LOGGER = logging.getLogger(__name__)


def flow_schema(dps):
    """Return schema used in config flow."""
    return {
        vol.Required(CONF_STATE_ON, default="true"): str,
    }


class LocaltuyaSiren(LocalTuyaEntity, SirenEntity):
    """Representation of a Tuya siren."""

    _attr_supported_features = SirenEntityFeature.TURN_ON | SirenEntityFeature.TURN_OFF

    def __init__(self, device, config_entry, sirenid, **kwargs):
        """Initialize the Tuya siren."""
        super().__init__(device, config_entry, sirenid, _LOGGER, **kwargs)
        self._is_on = False

    @property
    def is_on(self):
        """Return siren state."""
        return self._is_on

    async def async_turn_on(self, **kwargs):
        """Turn Tuya siren on."""
        await self._device.set_dp(True, self._dp_id)

    async def async_turn_off(self, **kwargs):
        """Turn Tuya siren off."""
        await self._device.set_dp(False, self._dp_id)

    async def restore_state_when_connected(self):
        """Do nothing: a reconnect must never sound a siren."""
        return

    def status_updated(self):
        """Device status was updated."""
        super().status_updated()

        state = str(self.dps(self._dp_id)).lower()
        on_state = str(self._config.get(CONF_STATE_ON, "true")).strip().lower()
        self._is_on = state in (on_state, "true")


async_setup_entry = partial(async_setup_entry, DOMAIN, LocaltuyaSiren, flow_schema)
