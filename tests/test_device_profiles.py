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
