"""Tests for keypoint schedules inside Home Assistant."""

import pytest
import voluptuous as vol
from homeassistant.components import adaptive_lighting
from homeassistant.components.adaptive_lighting.const import (
    CONF_BRIGHTNESS_MODE,
    CONF_COLOR_TEMP_MODE,
    CONF_KEYPOINTS,
    CONF_MAX_BRIGHTNESS,
    CONF_USE_DEFAULTS,
    DOMAIN,
    SERVICE_CHANGE_SWITCH_SETTINGS,
)
from homeassistant.components.adaptive_lighting.diagnostics import (
    async_get_config_entry_diagnostics,
)
from homeassistant.const import ATTR_ENTITY_ID, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.setup import async_setup_component

# HA 2026.11 moved the test helpers from `tests` into the `pytest_homeassistant` package.
try:
    from pytest_homeassistant.common import MockConfigEntry
except ImportError:
    from tests.common import MockConfigEntry

from .test_switch import setup_switch

# One point for the whole day makes the values independent of the current time.
CONSTANT = [{"anchor": "solar_noon", "brightness": 42, "color_temp": 3000}]
KEYPOINT_DATA = {
    CONF_BRIGHTNESS_MODE: "keypoints",
    CONF_COLOR_TEMP_MODE: "keypoints",
    CONF_KEYPOINTS: CONSTANT,
}


async def _change(hass, switch, **data):
    await hass.services.async_call(
        DOMAIN,
        SERVICE_CHANGE_SWITCH_SETTINGS,
        {ATTR_ENTITY_ID: switch.entity_id, **data},
        blocking=True,
    )
    await hass.async_block_till_done()


def _current(switch):
    settings = switch._sun_light_settings.get_settings(False, 0)
    return settings["brightness_pct"], settings["color_temp_kelvin"]


async def test_switch_setup_and_preview(hass):
    """Keypoints are used and listed in the switch attributes."""
    _, switch = await setup_switch(hass, KEYPOINT_DATA)
    assert _current(switch) == (42, 3000)
    (point,) = switch.extra_state_attributes["keypoints_today"]
    assert point["anchor"] == "solar_noon"
    assert point["brightness"] == 42
    assert "time" in point


async def test_no_preview_without_keypoint_mode(hass):
    """Other modes are unaffected."""
    _, switch = await setup_switch(hass, {CONF_KEYPOINTS: CONSTANT})
    assert "keypoints_today" not in switch.extra_state_attributes


async def test_change_switch_settings(hass):
    """Keypoints can be changed at runtime and are still clamped."""
    _, switch = await setup_switch(hass, KEYPOINT_DATA)

    await _change(hass, switch, **{CONF_MAX_BRIGHTNESS: 30})
    assert _current(switch) == (30, 3000)

    changed = [{"anchor": "sunset", "brightness": 20, "color_temp": 2500}]
    await _change(hass, switch, **{CONF_KEYPOINTS: changed})
    assert _current(switch) == (20, 2500)

    # The stored points are validated again by the next call.
    await _change(hass, switch, **{CONF_MAX_BRIGHTNESS: 100})
    assert _current(switch) == (20, 2500)

    await _change(hass, switch, **{CONF_USE_DEFAULTS: "configuration"})
    assert _current(switch) == (42, 3000)

    with pytest.raises(vol.Invalid):
        await _change(
            hass,
            switch,
            **{CONF_KEYPOINTS: [{"anchor": "sunset", "brightness": 1}]},
        )
    assert _current(switch) == (42, 3000)


async def test_options_flow(hass):
    """Keypoints are stored in canonical form and can be removed again."""
    entry, _ = await setup_switch(hass, {})

    async def submit(advanced):
        result = await hass.config_entries.options.async_init(entry.entry_id)
        result = await hass.config_entries.options.async_configure(
            result["flow_id"],
            user_input={"advanced": advanced},
        )
        await hass.async_block_till_done()
        return result

    result = await submit(
        {
            CONF_BRIGHTNESS_MODE: "keypoints",
            CONF_KEYPOINTS: [
                {"anchor": "sunset", "offset": "-00:30", "brightness": 50},
            ],
        },
    )
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_KEYPOINTS] == [
        {"anchor": "sunset", "offset": "-00:30:00", "brightness": 50},
    ]

    result = await submit({CONF_BRIGHTNESS_MODE: "keypoints"})
    assert result["type"] == FlowResultType.FORM
    assert result["errors"] == {"base": "keypoint_error"}

    result = await submit({CONF_BRIGHTNESS_MODE: "default"})
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_KEYPOINTS] == []


async def test_yaml(hass):
    """Keypoints can be configured in YAML."""
    config = {CONF_NAME: "keypoints", **KEYPOINT_DATA}
    assert await async_setup_component(hass, DOMAIN, {DOMAIN: config})
    await hass.async_block_till_done()
    (entry,) = hass.config_entries.async_entries(DOMAIN)
    assert entry.data[CONF_KEYPOINTS] == CONSTANT


def test_yaml_needs_keypoints():
    """A keypoint mode without points is rejected."""
    with pytest.raises(vol.Invalid):
        adaptive_lighting.CONFIG_SCHEMA(
            {DOMAIN: {CONF_BRIGHTNESS_MODE: "keypoints"}},
        )


async def test_diagnostics_omit_times(hass):
    """Exact times would reveal the approximate location."""
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_NAME: "x", **KEYPOINT_DATA})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    result = await async_get_config_entry_diagnostics(hass, entry)
    (point,) = result["keypoints_today"]
    assert point["anchor"] == "solar_noon"
    assert "time" not in point
