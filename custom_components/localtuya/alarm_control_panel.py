"""Platform to present a Tuya DP as an alarm control panel.

Ported from xZetsubou/hass-localtuya (GPL-3.0).
"""
import logging
from functools import partial

import voluptuous as vol
from homeassistant.components.alarm_control_panel import (
    DOMAIN,
    AlarmControlPanelEntity,
    AlarmControlPanelEntityFeature,
    AlarmControlPanelState,
)
from homeassistant.exceptions import HomeAssistantError

from .common import LocalTuyaEntity, async_setup_entry, parse_value_map
from .const import CONF_ALARM_SUPPORTED_STATES

_LOGGER = logging.getLogger(__name__)

# Home Assistant state = the value the device uses for it
DEFAULT_SUPPORTED_STATES = "disarmed=disarmed;armed_away=arm;armed_home=home;triggered=sos"

FEATURES = {
    AlarmControlPanelState.ARMED_HOME: AlarmControlPanelEntityFeature.ARM_HOME,
    AlarmControlPanelState.ARMED_AWAY: AlarmControlPanelEntityFeature.ARM_AWAY,
    AlarmControlPanelState.ARMED_NIGHT: AlarmControlPanelEntityFeature.ARM_NIGHT,
    AlarmControlPanelState.TRIGGERED: AlarmControlPanelEntityFeature.TRIGGER,
}


def flow_schema(dps):
    """Return schema used in config flow."""
    return {
        vol.Required(
            CONF_ALARM_SUPPORTED_STATES, default=DEFAULT_SUPPORTED_STATES
        ): str,
    }


class LocaltuyaAlarmControlPanel(LocalTuyaEntity, AlarmControlPanelEntity):
    """Representation of a Tuya alarm."""

    _attr_code_arm_required = False
    _attr_code_format = None

    def __init__(self, device, config_entry, dpid, **kwargs):
        """Initialize the Tuya alarm."""
        super().__init__(device, config_entry, dpid, _LOGGER, **kwargs)
        self._state = None

        # Home Assistant state -> device value, for the states HA knows
        self._to_device = {}
        configured = parse_value_map(
            self._config.get(CONF_ALARM_SUPPORTED_STATES, DEFAULT_SUPPORTED_STATES)
        )
        for ha_state, value in configured.items():
            try:
                self._to_device[AlarmControlPanelState(ha_state)] = value
            except ValueError:
                _LOGGER.warning("Ignoring unknown alarm state %r", ha_state)
        self._to_ha = {value: state for state, value in self._to_device.items()}

        features = AlarmControlPanelEntityFeature(0)
        for state, feature in FEATURES.items():
            if state in self._to_device:
                features |= feature
        self._attr_supported_features = features

    @property
    def alarm_state(self):
        """Return the state of the alarm, None when the device's value is not known."""
        return self._to_ha.get(str(self._state))

    async def _async_set(self, state):
        if state not in self._to_device:
            raise HomeAssistantError(f"{self.name} has no value set for {state.value}")
        await self._device.set_dp(self._to_device[state], self._dp_id)

    async def async_alarm_disarm(self, code=None):
        """Send disarm command."""
        await self._async_set(AlarmControlPanelState.DISARMED)

    async def async_alarm_arm_home(self, code=None):
        """Send arm home command."""
        await self._async_set(AlarmControlPanelState.ARMED_HOME)

    async def async_alarm_arm_away(self, code=None):
        """Send arm away command."""
        await self._async_set(AlarmControlPanelState.ARMED_AWAY)

    async def async_alarm_arm_night(self, code=None):
        """Send arm night command."""
        await self._async_set(AlarmControlPanelState.ARMED_NIGHT)

    async def async_alarm_trigger(self, code=None):
        """Send alarm trigger command."""
        await self._async_set(AlarmControlPanelState.TRIGGERED)

    async def restore_state_when_connected(self):
        """Do nothing: a reconnect must never arm, disarm or trigger an alarm."""
        return


async_setup_entry = partial(
    async_setup_entry, DOMAIN, LocaltuyaAlarmControlPanel, flow_schema
)
