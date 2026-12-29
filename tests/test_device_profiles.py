"""Device profiles offered at set-up."""
from homeassistant.const import CONF_ID, CONF_PLATFORM

from custom_components.localtuya.const import PLATFORMS
from custom_components.localtuya.device_profiles import DEVICE_PROFILES, match_profiles


def test_no_match_for_unknown_dps():
    assert match_profiles(set()) == []
    assert match_profiles({200, 201}) == []


def test_a_profile_needs_all_of_its_dps():
    wanted = DEVICE_PROFILES["hydro_garden"]["match_dps"]
    assert "hydro_garden" in [key for key, _ in match_profiles(set(wanted))]
    assert "hydro_garden" not in [key for key, _ in match_profiles(set(list(wanted)[1:]))]


def test_extra_dps_still_match_and_best_match_comes_first():
    every_dp = set().union(*(p["match_dps"] for p in DEVICE_PROFILES.values()))
    matches = match_profiles(every_dp)
    assert {key for key, _ in matches} == set(DEVICE_PROFILES)
    sizes = [len(profile["match_dps"]) for _, profile in matches]
    assert sizes == sorted(sizes, reverse=True)


def test_every_profile_is_well_formed():
    for key, profile in DEVICE_PROFILES.items():
        assert profile["name"], key
        ids = [entity[CONF_ID] for entity in profile["entities"]]
        assert len(ids) == len(set(ids)), f"{key}: an entity id is used twice"
        for entity in profile["entities"]:
            assert entity[CONF_PLATFORM] in PLATFORMS, key


def test_kettle_profile_has_the_target_on_dp_8_and_readings_on_2_and_3():
    profile = DEVICE_PROFILES["smart_kettle"]
    by_dp = {entity[CONF_ID]: entity for entity in profile["entities"]}

    assert by_dp[2][CONF_PLATFORM] == "sensor" and by_dp[2]["unit_of_measurement"] == "°C"
    assert by_dp[3][CONF_PLATFORM] == "sensor" and by_dp[3]["unit_of_measurement"] == "°F"
    assert by_dp[8][CONF_PLATFORM] == "number"
    assert by_dp[8]["friendly_name"] == "Target Temperature"
    assert (by_dp[8]["min_value"], by_dp[8]["max_value"]) == (40.0, 100.0)
    # the rest of the profile is as it was
    assert sorted(by_dp) == [1, 2, 3, 8, 12, 13, 14, 15, 16]
    assert by_dp[1][CONF_PLATFORM] == "switch" and by_dp[13][CONF_PLATFORM] == "switch"
    assert by_dp[12][CONF_PLATFORM] == "select" and by_dp[16][CONF_PLATFORM] == "select"
    assert by_dp[14][CONF_PLATFORM] == "number" and by_dp[15][CONF_PLATFORM] == "sensor"


def test_kettle_profile_needs_dp_8():
    dps = {1, 2, 3, 12, 13, 14, 15, 16}
    assert "smart_kettle" not in [key for key, _ in match_profiles(dps)]
    assert "smart_kettle" in [key for key, _ in match_profiles(dps | {8})]


async def test_an_entry_set_up_from_the_old_kettle_profile_still_loads(hass):
    """Profiles only apply at set-up: a stored number on DP 3 is left alone."""
    from .conftest import setup_entry_with

    old = [
        {CONF_ID: 1, CONF_PLATFORM: "switch", "friendly_name": "Power",
         "restore_on_reconnect": False, "is_passive_entity": False},
        {CONF_ID: 3, CONF_PLATFORM: "number", "friendly_name": "Target Temperature",
         "min_value": 40.0, "max_value": 100.0, "step_size": 1.0,
         "restore_on_reconnect": True, "is_passive_entity": False},
    ]
    entry, _ = await setup_entry_with(hass, old, {"1": False, "3": 97, "4": 90})
    assert hass.states.async_all("number")[0].state == "97"
    assert entry.data["devices"][next(iter(entry.data["devices"]))]["entities"] == old
