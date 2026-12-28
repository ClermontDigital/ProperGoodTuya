"""Platform to locally control Tuya-based humidifiers and dehumidifiers.

Ported from xZetsubou/hass-localtuya (GPL-3.0).
"""
import logging
from functools import partial

import voluptuous as vol
from homeassistant.components.humidifier import (
    DOMAIN,
    HumidifierDeviceClass,
    HumidifierEntity,
    HumidifierEntityFeature,
)
from homeassistant.components.humidifier.const import (
    ATTR_MAX_HUMIDITY,
    ATTR_MIN_HUMIDITY,
    DEFAULT_MAX_HUMIDITY,
    DEFAULT_MIN_HUMIDITY,
)
from homeassistant.const import CONF_DEVICE_CLASS

from .common import LocalTuyaEntity, async_setup_entry, parse_value_map
from .const import (
    CONF_HUMIDIFIER_AVAILABLE_MODES,
    CONF_HUMIDIFIER_CURRENT_HUMIDITY_DP,
    CONF_HUMIDIFIER_MODE_DP,
    CONF_HUMIDIFIER_SET_HUMIDITY_DP,
)

_LOGGER = logging.getLogger(__name__)


def flow_schema(dps):
    """Return schema used in config flow."""
    return {
        vol.Optional(CONF_HUMIDIFIER_SET_HUMIDITY_DP): vol.In(dps),
        vol.Optional(CONF_HUMIDIFIER_CURRENT_HUMIDITY_DP): vol.In(dps),
        vol.Optional(CONF_HUMIDIFIER_MODE_DP): vol.In(dps),
        vol.Required(ATTR_MIN_HUMIDITY, default=DEFAULT_MIN_HUMIDITY): vol.Coerce(int),
        vol.Required(ATTR_MAX_HUMIDITY, default=DEFAULT_MAX_HUMIDITY): vol.Coerce(int),
        # device value = shown name, e.g. "large=Large;middle=Middle;small=Small"
        vol.Optional(CONF_HUMIDIFIER_AVAILABLE_MODES): str,
        vol.Optional(CONF_DEVICE_CLASS): vol.In(
            [dc.value for dc in HumidifierDeviceClass]
        ),
    }


class LocaltuyaHumidifier(LocalTuyaEntity, HumidifierEntity):
    """Representation of a Tuya humidifier or dehumidifier."""

    def __init__(self, device, config_entry, humidifierid, **kwargs):
        """Initialize the Tuya humidifier."""
        super().__init__(device, config_entry, humidifierid, _LOGGER, **kwargs)
        self._state = None
        self._current_mode = None

        # device value -> shown name
        self._modes = {}
        if self.has_config(CONF_HUMIDIFIER_MODE_DP):
            self._modes = parse_value_map(
                self._config.get(CONF_HUMIDIFIER_AVAILABLE_MODES)
            )
        self._mode_values = {name: value for value, name in self._modes.items()}

        features = HumidifierEntityFeature(0)
        if self._modes:
            features |= HumidifierEntityFeature.MODES
        self._attr_supported_features = features
        self._attr_min_humidity = self._config.get(
            ATTR_MIN_HUMIDITY, DEFAULT_MIN_HUMIDITY
        )
        self._attr_max_humidity = self._config.get(
            ATTR_MAX_HUMIDITY, DEFAULT_MAX_HUMIDITY
        )

    @property
    def is_on(self):
        """Return if the device is on."""
        return self._state

    @property
    def device_class(self):
        """Return humidifier or dehumidifier, if set."""
        return self._config.get(CONF_DEVICE_CLASS) or None

    @property
    def mode(self):
        """Return the current mode."""
        return self._current_mode

    @property
    def available_modes(self):
        """Return the modes this device has."""
        return list(self._modes.values()) or None

    @property
    def target_humidity(self):
        """Return the humidity we try to reach."""
        return self.dps_or_none(CONF_HUMIDIFIER_SET_HUMIDITY_DP)

    @property
    def current_humidity(self):
        """Return the current humidity."""
        return self.dps_or_none(CONF_HUMIDIFIER_CURRENT_HUMIDITY_DP)

    async def async_turn_on(self, **kwargs):
        """Turn the device on."""
        await self._device.set_dp(True, self._dp_id)

    async def async_turn_off(self, **kwargs):
        """Turn the device off."""
        await self._device.set_dp(False, self._dp_id)

    async def async_set_humidity(self, humidity):
        """Set new target humidity."""
        if self.has_config(CONF_HUMIDIFIER_SET_HUMIDITY_DP):
            await self._device.set_dp(
                int(humidity), self._config[CONF_HUMIDIFIER_SET_HUMIDITY_DP]
            )

    async def async_set_mode(self, mode):
        """Set new mode."""
        if mode in self._mode_values:
            await self._device.set_dp(
                self._mode_values[mode], self._config[CONF_HUMIDIFIER_MODE_DP]
            )

    def status_updated(self):
        """Device status was updated."""
        super().status_updated()
        value = self.dps_or_none(CONF_HUMIDIFIER_MODE_DP)
        self._current_mode = self._modes.get(str(value)) if value is not None else None

    async def restore_state_when_connected(self):
        """Do nothing: a reconnect must never switch the device."""
        return


async_setup_entry = partial(async_setup_entry, DOMAIN, LocaltuyaHumidifier, flow_schema)
