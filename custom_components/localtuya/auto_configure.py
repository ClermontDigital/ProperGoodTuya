"""Build entity configurations for a device from what the Tuya cloud says.

The per-category tables in core/ha_entities come from xZetsubou/hass-localtuya
(GPL-3.0), which in turn based them on Home Assistant's own Tuya integration.
They describe, for each Tuya device category, which DP code becomes which
entity. This module runs those tables against a device's DPs and turns the
result into entity configurations in *this* integration's stored format, so
nothing about existing config entries changes:

- DP ids are stored as numbers, as the config flow stores them;
- only keys the platform's own flow schema knows are kept;
- every entity is validated against that schema, and one that does not fit is
  left out rather than stored half-right.
"""
import logging
from enum import Enum

import voluptuous as vol
from homeassistant.const import (
    CONF_DEVICE_CLASS,
    CONF_ENTITY_CATEGORY,
    CONF_FRIENDLY_NAME,
    CONF_ICON,
    CONF_ID,
    CONF_PLATFORM,
    CONF_UNIT_OF_MEASUREMENT,
)

from .common import format_value_map
from .const import (
    CONF_ALARM_SUPPORTED_STATES,
    CONF_DPS_STRINGS,
    CONF_HUMIDIFIER_AVAILABLE_MODES,
    CONF_MAX_TEMP,
    CONF_MIN_TEMP,
    CONF_MODES,
    CONF_OPTIONS,
    CONF_OPTIONS_FRIENDLY,
    CONF_PASSIVE_ENTITY,
    CONF_PRECISION,
    CONF_RESTORE_ON_RECONNECT,
    CONF_SCALING,
    CONF_STATE_OFF,
    CONF_TARGET_PRECISION,
    CONF_TEMP_MAX,
    CONF_TEMP_MIN,
    PLATFORMS,
)
from .core.ha_entities import DEVICE_CLOUD_DATA, gen_localtuya_entities

_LOGGER = logging.getLogger(__name__)

# The sentinel choice in the config flow's profile step.
PROFILE_AUTO = "_auto_cloud_"

# Kept on an entity although no platform schema lists them: common.py reads them.
COMMON_KEYS = (CONF_ICON, CONF_ENTITY_CATEGORY)

# Platforms whose flow schema requires these two switches.
RESTORE_PLATFORMS = ("switch", "number", "select")

# Keys that hold a value map, by platform.
VALUE_MAP_KEYS = {
    "alarm_control_panel": (CONF_ALARM_SUPPORTED_STATES,),
    "humidifier": (CONF_HUMIDIFIER_AVAILABLE_MODES,),
    "water_heater": (CONF_MODES,),
}

# The cloud's own type names, as the tables expect them.
DP_TYPES = {
    "value": "Integer",
    "enum": "Enum",
    "bool": "Boolean",
    "string": "String",
    "raw": "Raw",
    "bitmap": "Bitmap",
}


def _plain(value):
    """Return a value that can be stored as JSON: enums become their value."""
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, dict):
        return {_plain(key): _plain(val) for key, val in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return value


def _dp_fields(platform, flow_schema):
    """Return the keys of a platform's flow schema that hold a DP."""
    marker = ["__dps__"]
    fields = set()
    for key, validator in flow_schema(platform, marker).items():
        if isinstance(validator, vol.In) and validator.container is marker:
            fields.add(key.schema)
    return fields


def _default_name(entity, codes):
    """Return a name for an entity the tables leave unnamed."""
    code = codes.get(str(entity[CONF_ID]))
    if code and entity[CONF_PLATFORM] in ("sensor", "binary_sensor", "number", "select"):
        return code.replace("_", " ").capitalize()
    return entity[CONF_PLATFORM].replace("_", " ").capitalize()


def _adapt(entity):
    """Turn one generated entity into this integration's keys. None to skip."""
    platform = entity[CONF_PLATFORM]

    if entity.get(CONF_ENTITY_CATEGORY) in (None, "None", ""):
        entity.pop(CONF_ENTITY_CATEGORY, None)
    for key in (CONF_ICON, CONF_UNIT_OF_MEASUREMENT, CONF_DEVICE_CLASS):
        if not entity.get(key):
            entity.pop(key, None)

    if platform in RESTORE_PLATFORMS:
        entity.setdefault(CONF_RESTORE_ON_RECONNECT, False)
        entity.setdefault(CONF_PASSIVE_ENTITY, False)

    if platform == "select":
        # the tables give {value: name}; this integration stores two ";" lists
        options = entity.get(CONF_OPTIONS)
        if not isinstance(options, dict) or not options:
            return None
        values = [str(value) for value in options]
        names = [str(name) for name in options.values()]
        if any(";" in text for text in values + names):
            return None
        entity[CONF_OPTIONS] = ";".join(values)
        entity[CONF_OPTIONS_FRIENDLY] = ";".join(names)

    if platform == "binary_sensor":
        # the tables give the on values only; a blank off value means "the rest"
        entity.setdefault(CONF_STATE_OFF, "")

    for key in VALUE_MAP_KEYS.get(platform, ()):
        # the tables give a map; these platforms store it as "value=Name;..."
        mapping = entity.get(key)
        if isinstance(mapping, dict) and mapping:
            entity[key] = format_value_map(mapping)
            if entity[key] is None:
                return None
        elif not isinstance(mapping, str) or not mapping:
            entity.pop(key, None)

    if platform == "water_heater":
        for key in (CONF_PRECISION, CONF_TARGET_PRECISION):
            try:
                entity[key] = float(entity[key])
            except (KeyError, TypeError, ValueError):
                entity.pop(key, None)
            if entity.get(key) not in (1.0, 0.5, 0.1):
                entity.pop(key, None)

    if platform == "climate":
        if CONF_MIN_TEMP in entity:
            entity[CONF_TEMP_MIN] = entity.pop(CONF_MIN_TEMP)
        if CONF_MAX_TEMP in entity:
            entity[CONF_TEMP_MAX] = entity.pop(CONF_MAX_TEMP)
        for key in ("temperature_step", "precision", "target_precision"):
            if key in entity:
                try:
                    entity[key] = float(entity[key])
                except (TypeError, ValueError):
                    entity.pop(key)

    return entity


# Tuya's fan speed words, as Home Assistant's fan modes.
FAN_MODE_NAMES = {
    "auto": "auto",
    "low": "low",
    "middle": "medium",
    "mid": "medium",
    "medium": "medium",
    "high": "high",
    "strong": "top",
}

# Climate keys that hold a value map instead of the name of a predefined set.
CLIMATE_SET_KEYS = ("hvac_mode_set", "hvac_action_set", "preset_set", "hvac_fan_mode_set")


def _climate_sets(entity):
    """Bring the tables' climate value maps into this integration's keys.

    The config flow stores the *name* of a predefined set (see climate.py). The
    tables give the map itself, as the cloud describes the device. Where it
    equals a predefined set the name is stored; otherwise the map is, which
    climate.py accepts too. An empty map removes the feature and its DP.
    Returns the maps to store that the flow schema cannot validate.
    """
    from . import climate  # pylint: disable=import-outside-toplevel

    # fan speeds: "fan_speed_dp" + "auto,low,middle,high" in the tables
    speeds = entity.pop("fan_speed_list", None)
    fan_dp = entity.pop("fan_speed_dp", None)
    if fan_dp and isinstance(speeds, str) and speeds:
        entity["hvac_fan_mode_dp"] = fan_dp
        entity["hvac_fan_mode_set"] = {
            FAN_MODE_NAMES.get(speed.strip().lower(), speed.strip()): speed.strip()
            for speed in speeds.split(",")
            if speed.strip()
        }

    maps = {}
    for dp_key, set_key, known in (
        ("hvac_mode_dp", "hvac_mode_set", climate.HVAC_MODE_SETS),
        ("hvac_action_dp", "hvac_action_set", climate.HVAC_ACTION_SETS),
        ("preset_dp", "preset_set", climate.PRESET_SETS),
        ("hvac_fan_mode_dp", "hvac_fan_mode_set", climate.HVAC_FAN_MODE_SETS),
    ):
        wanted = entity.pop(set_key, None)
        if not isinstance(wanted, dict) or not wanted or dp_key not in entity:
            entity.pop(dp_key, None)
            continue
        wanted = {str(_plain(key)): value for key, value in wanted.items()}
        for name, mapping in known.items():
            if {str(_plain(key)): value for key, value in mapping.items()} == wanted:
                entity[set_key] = name
                break
        else:
            maps[set_key] = wanted
    return maps


def generate_entities(friendly_name, dps_strings, category, dps_data=None):
    """Return entity configurations for a device, or [] if none can be made.

    dps_strings are the config flow's DP strings *with* their Tuya codes
    ("4 (value: 90) temp_set"); category is the device's Tuya category ("bh");
    dps_data is TuyaCloudApi.async_get_device_dps_data()'s answer. Never raises.
    """
    try:
        return _generate(friendly_name, dps_strings, category, dps_data or {})
    except Exception:  # pylint: disable=broad-except
        _LOGGER.exception("Auto-configuration failed for category %s", category)
        return []


def _generate(friendly_name, dps_strings, category, dps_data):
    from .config_flow import flow_schema  # pylint: disable=import-outside-toplevel

    if not category or not dps_strings:
        return []

    cloud_data = {}
    codes = {}
    for dp_id, info in dps_data.items():
        info = dict(info)
        dp_type = str(info.get("type") or "")
        info["type"] = DP_TYPES.get(dp_type.lower(), dp_type)
        cloud_data[str(dp_id)] = info
        if info.get("code"):
            codes[str(dp_id)] = info["code"]

    generated = gen_localtuya_entities(
        {
            CONF_FRIENDLY_NAME: friendly_name or "",
            CONF_DPS_STRINGS: list(dps_strings),
            DEVICE_CLOUD_DATA: {"dps_data": cloud_data},
        },
        category,
    )

    by_id = {str(dps).split(" ")[0]: dps for dps in dps_strings}
    entities = []
    for raw in generated or []:
        entity = _plain(dict(raw))
        platform = str(entity.get(CONF_PLATFORM))
        entity[CONF_PLATFORM] = platform
        if platform not in PLATFORMS or str(entity.get(CONF_ID)) not in by_id:
            continue

        value_maps = _climate_sets(entity) if platform == "climate" else {}
        entity = _adapt(entity)
        if entity is None:
            continue

        schema = flow_schema(platform, list(dps_strings))
        known = {key.schema for key in schema}
        dp_fields = _dp_fields(platform, flow_schema)

        # validate what the platform's own schema knows, in the form the flow uses
        candidate = {}
        for key, value in entity.items():
            if key not in known:
                continue
            if key in dp_fields:
                if str(value) not in by_id:
                    continue
                value = by_id[str(value)]
            candidate[key] = value
        try:
            validated = vol.Schema(schema)(candidate)
        except vol.Invalid as ex:
            _LOGGER.debug("Leaving out %s on DP %s: %s", platform, entity[CONF_ID], ex)
            continue

        config = {
            CONF_ID: int(entity[CONF_ID]),
            CONF_PLATFORM: platform,
        }
        for key, value in validated.items():
            config[key] = int(str(value).split(" ")[0]) if key in dp_fields else value
        for key in COMMON_KEYS:
            if entity.get(key):
                config[key] = entity[key]
        config.update(value_maps)
        if config.get(CONF_SCALING) in (1, 1.0):
            config.pop(CONF_SCALING)
        config[CONF_FRIENDLY_NAME] = entity.get(CONF_FRIENDLY_NAME) or _default_name(
            config, codes
        )
        entities.append(_plain(config))

    # two entities must not share a name: the entity id is made from it
    taken = {entity[CONF_FRIENDLY_NAME] for entity in entities}
    seen = set()
    for entity in entities:
        name = entity[CONF_FRIENDLY_NAME]
        if name in seen:
            number = 2
            while f"{name} {number}" in taken:
                number += 1
            name = entity[CONF_FRIENDLY_NAME] = f"{name} {number}"
            taken.add(name)
        seen.add(name)

    return entities
