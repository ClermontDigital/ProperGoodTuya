"""Platform to locally control Tuya-based water heaters.

Ported from xZetsubou/hass-localtuya (GPL-3.0).
"""
import logging
from functools import partial

import voluptuous as vol
from homeassistant.components.water_heater import (
    DOMAIN,
    WaterHeaterEntity,
    WaterHeaterEntityFeature,
)
from homeassistant.const import (
    ATTR_TEMPERATURE,
    CONF_TEMPERATURE_UNIT,
    PRECISION_HALVES,
    PRECISION_TENTHS,
    PRECISION_WHOLE,
    UnitOfTemperature,
)

from .common import LocalTuyaEntity, async_setup_entry, parse_value_map
from .const import (
    CONF_CURRENT_TEMPERATURE_DP,
    CONF_MAX_TEMP,
    CONF_MIN_TEMP,
    CONF_MODE_DP,
    CONF_MODES,
    CONF_PRECISION,
    CONF_TARGET_PRECISION,
    CONF_TARGET_TEMPERATURE_DP,
    CONF_TARGET_TEMPERATURE_HIGH_DP,
    CONF_TARGET_TEMPERATURE_LOW_DP,
)

_LOGGER = logging.getLogger(__name__)

TEMPERATURE_CELSIUS = "celsius"
TEMPERATURE_FAHRENHEIT = "fahrenheit"

DEFAULT_PRECISION = PRECISION_TENTHS
DEFAULT_MIN_TEMP = 30.0
DEFAULT_MAX_TEMP = 75.0
PRECISIONS = [PRECISION_WHOLE, PRECISION_HALVES, PRECISION_TENTHS]

OFF_MODE = "Off"


def flow_schema(dps):
    """Return schema used in config flow."""
    return {
        vol.Optional(CONF_TARGET_TEMPERATURE_DP): vol.In(dps),
        vol.Optional(CONF_TARGET_TEMPERATURE_LOW_DP): vol.In(dps),
        vol.Optional(CONF_TARGET_TEMPERATURE_HIGH_DP): vol.In(dps),
        vol.Optional(CONF_CURRENT_TEMPERATURE_DP): vol.In(dps),
        vol.Optional(CONF_MIN_TEMP, default=DEFAULT_MIN_TEMP): vol.Coerce(float),
        vol.Optional(CONF_MAX_TEMP, default=DEFAULT_MAX_TEMP): vol.Coerce(float),
        vol.Optional(CONF_PRECISION, default=DEFAULT_PRECISION): vol.In(PRECISIONS),
        vol.Optional(CONF_TARGET_PRECISION, default=DEFAULT_PRECISION): vol.In(
            PRECISIONS
        ),
        vol.Optional(CONF_MODE_DP): vol.In(dps),
        # device value = shown name, e.g. "eco=Eco;boost=Boost"
        vol.Optional(CONF_MODES): str,
        vol.Optional(CONF_TEMPERATURE_UNIT): vol.In(
            [TEMPERATURE_CELSIUS, TEMPERATURE_FAHRENHEIT]
        ),
    }


class LocaltuyaWaterHeater(LocalTuyaEntity, WaterHeaterEntity):
    """Tuya water heater."""

    def __init__(self, device, config_entry, switchid, **kwargs):
        """Initialize a new water heater."""
        super().__init__(device, config_entry, switchid, _LOGGER, **kwargs)
        self._state = None
        self._target_temperature = None
        self._current_temperature = None
        self._target_high = None
        self._target_low = None
        self._operation = None

        # device value -> shown name
        self._modes = {}
        if self.has_config(CONF_MODE_DP):
            self._modes = parse_value_map(self._config.get(CONF_MODES))
        self._mode_values = {name: value for value, name in self._modes.items()}

        self._precision = float(self._config.get(CONF_PRECISION, DEFAULT_PRECISION))
        self._precision_target = float(
            self._config.get(CONF_TARGET_PRECISION, DEFAULT_PRECISION)
        )

    @property
    def supported_features(self):
        """Flag supported features."""
        features = WaterHeaterEntityFeature.ON_OFF
        if self.has_config(CONF_TARGET_TEMPERATURE_DP):
            features |= WaterHeaterEntityFeature.TARGET_TEMPERATURE
        if self._modes:
            features |= WaterHeaterEntityFeature.OPERATION_MODE
        return features

    @property
    def precision(self):
        """Return the precision of the system."""
        return self._precision

    @property
    def native_temperature_unit(self):
        """Return the unit of measurement used by the platform."""
        if self._config.get(CONF_TEMPERATURE_UNIT) == TEMPERATURE_FAHRENHEIT:
            return UnitOfTemperature.FAHRENHEIT
        return UnitOfTemperature.CELSIUS

    @property
    def min_temp(self):
        """Return the minimum temperature."""
        return self._config.get(CONF_MIN_TEMP, DEFAULT_MIN_TEMP)

    @property
    def max_temp(self):
        """Return the maximum temperature."""
        return self._config.get(CONF_MAX_TEMP, DEFAULT_MAX_TEMP)

    @property
    def current_operation(self):
        """Return the current operation: a mode, or Off."""
        return self._operation

    @property
    def operation_list(self):
        """Return the list of available operation modes."""
        return list(self._modes.values()) + [OFF_MODE]

    @property
    def native_current_temperature(self):
        """Return the current temperature."""
        return self._current_temperature

    @property
    def native_target_temperature(self):
        """Return the temperature we try to reach."""
        return self._target_temperature

    @property
    def native_target_temperature_high(self):
        """Return the upper bound of the target temperature."""
        return self._target_high

    @property
    def native_target_temperature_low(self):
        """Return the lower bound of the target temperature."""
        return self._target_low

    # Home Assistant before 2026.11 reads the names without "native_".
    if not hasattr(WaterHeaterEntity, "native_temperature_unit"):
        temperature_unit = native_temperature_unit
        current_temperature = native_current_temperature
        target_temperature = native_target_temperature
        target_temperature_high = native_target_temperature_high
        target_temperature_low = native_target_temperature_low

    async def async_set_temperature(self, **kwargs):
        """Set new target temperature."""
        if ATTR_TEMPERATURE in kwargs and self.has_config(CONF_TARGET_TEMPERATURE_DP):
            temperature = round(kwargs[ATTR_TEMPERATURE] / self._precision_target)
            await self._device.set_dp(
                temperature, self._config[CONF_TARGET_TEMPERATURE_DP]
            )

    async def async_set_operation_mode(self, operation_mode):
        """Set new target operation mode."""
        if operation_mode == OFF_MODE:
            await self.async_turn_off()
            return
        if operation_mode not in self._mode_values:
            return
        states = {}
        if not self._state:
            states[self._dp_id] = True
        states[self._config[CONF_MODE_DP]] = self._mode_values[operation_mode]
        await self._device.set_dps(states)

    async def async_turn_on(self, **kwargs):
        """Turn the entity on."""
        await self._device.set_dp(True, self._dp_id)

    async def async_turn_off(self, **kwargs):
        """Turn the entity off."""
        await self._device.set_dp(False, self._dp_id)

    def status_updated(self):
        """Device status was updated."""
        super().status_updated()

        value = self.dps_or_none(CONF_TARGET_TEMPERATURE_DP)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            self._target_temperature = round(value * self._precision_target, 2)

        value = self.dps_or_none(CONF_CURRENT_TEMPERATURE_DP)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            self._current_temperature = round(value * self._precision, 2)

        value = self.dps_or_none(CONF_TARGET_TEMPERATURE_HIGH_DP)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            self._target_high = round(value * self._precision_target, 2)

        value = self.dps_or_none(CONF_TARGET_TEMPERATURE_LOW_DP)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            self._target_low = round(value * self._precision_target, 2)

        if not self._state:
            self._operation = OFF_MODE
        else:
            mode = self.dps_or_none(CONF_MODE_DP)
            self._operation = self._modes.get(str(mode)) if mode is not None else None

    async def restore_state_when_connected(self):
        """Do nothing: a reconnect must never switch a water heater."""
        return


async_setup_entry = partial(
    async_setup_entry, DOMAIN, LocaltuyaWaterHeater, flow_schema
)
