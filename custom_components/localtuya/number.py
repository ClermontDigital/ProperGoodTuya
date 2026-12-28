"""Platform to present any Tuya DP as a number."""
import logging
from functools import partial

import voluptuous as vol
from homeassistant.components.number import DOMAIN, NumberDeviceClass, NumberEntity
from homeassistant.const import (
    CONF_DEVICE_CLASS,
    CONF_UNIT_OF_MEASUREMENT,
    STATE_UNKNOWN,
)

from .common import LocalTuyaEntity, async_setup_entry
from .const import (
    CONF_DEFAULT_VALUE,
    CONF_MAX_VALUE,
    CONF_MIN_VALUE,
    CONF_PASSIVE_ENTITY,
    CONF_RESTORE_ON_RECONNECT,
    CONF_SCALING,
    CONF_STEPSIZE_VALUE,
)

_LOGGER = logging.getLogger(__name__)

DEFAULT_MIN = 0
DEFAULT_MAX = 100000
DEFAULT_STEP = 1.0


def flow_schema(dps):
    """Return schema used in config flow."""
    return {
        vol.Optional(CONF_MIN_VALUE, default=DEFAULT_MIN): vol.All(
            vol.Coerce(float),
            vol.Range(min=-1000000.0, max=1000000.0),
        ),
        vol.Required(CONF_MAX_VALUE, default=DEFAULT_MAX): vol.All(
            vol.Coerce(float),
            vol.Range(min=-1000000.0, max=1000000.0),
        ),
        vol.Required(CONF_STEPSIZE_VALUE, default=DEFAULT_STEP): vol.All(
            vol.Coerce(float),
            vol.Range(min=0.0, max=1000000.0),
        ),
        vol.Required(CONF_RESTORE_ON_RECONNECT): bool,
        vol.Required(CONF_PASSIVE_ENTITY): bool,
        vol.Optional(CONF_DEFAULT_VALUE): str,
        vol.Optional(CONF_DEVICE_CLASS): vol.In([dc.value for dc in NumberDeviceClass]),
        vol.Optional(CONF_UNIT_OF_MEASUREMENT): str,
        vol.Optional(CONF_SCALING): vol.All(
            vol.Coerce(float), vol.Range(min=-1000000.0, max=1000000.0)
        ),
    }


class LocaltuyaNumber(LocalTuyaEntity, NumberEntity):
    """Representation of a Tuya Number."""

    def __init__(
        self,
        device,
        config_entry,
        sensorid,
        **kwargs,
    ):
        """Initialize the Tuya sensor."""
        super().__init__(device, config_entry, sensorid, _LOGGER, **kwargs)
        self._state = STATE_UNKNOWN

        self._min_value = DEFAULT_MIN
        if CONF_MIN_VALUE in self._config:
            self._min_value = self._config.get(CONF_MIN_VALUE)

        self._max_value = DEFAULT_MAX
        if CONF_MAX_VALUE in self._config:
            self._max_value = self._config.get(CONF_MAX_VALUE)

        self._step_size = DEFAULT_STEP
        if CONF_STEPSIZE_VALUE in self._config:
            self._step_size = self._config.get(CONF_STEPSIZE_VALUE)

        # With a scaling factor the device's raw value, and the minimum, maximum
        # and step above (which are in raw units), are multiplied by it for
        # display: a raw 215 with scaling 0.1 shows as 21.5.
        scaling = self._config.get(CONF_SCALING)
        self._scaling = float(scaling) if scaling not in (None, 0, 1) else None

        # Override standard default value handling to cast to a float
        default_value = self._config.get(CONF_DEFAULT_VALUE)
        if default_value is not None:
            self._default_value = float(default_value)

    def _scaled(self, value):
        """Return a raw value as it is shown."""
        if self._scaling is None or isinstance(value, bool):
            return value
        if not isinstance(value, (int, float)):
            return value
        return round(value * self._scaling, 6)

    @property
    def native_value(self) -> float:
        """Return sensor state."""
        return self._scaled(self._state)

    @property
    def native_min_value(self) -> float:
        """Return the minimum value."""
        return self._scaled(self._min_value)

    @property
    def native_max_value(self) -> float:
        """Return the maximum value."""
        return self._scaled(self._max_value)

    @property
    def native_step(self) -> float:
        """Return the maximum value."""
        return self._scaled(self._step_size)

    @property
    def native_unit_of_measurement(self):
        """Return the unit, if one is set."""
        return self._config.get(CONF_UNIT_OF_MEASUREMENT) or None

    @property
    def device_class(self):
        """Return the class of this device."""
        return self._config.get(CONF_DEVICE_CLASS)

    async def async_set_native_value(self, value: float) -> None:
        """Update the current value."""
        if self._scaling is not None:
            value = round(value / self._scaling)
        await self._device.set_dp(value, self._dp_id)

    # Default value is the minimum value
    def entity_default_value(self):
        """Return the minimum value as the default for this entity type."""
        return self._min_value


async_setup_entry = partial(async_setup_entry, DOMAIN, LocaltuyaNumber, flow_schema)
