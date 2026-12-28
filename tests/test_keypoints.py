"""Tests for keypoint schedules."""

import datetime as dt
import zoneinfo

import pytest
import voluptuous as vol
from astral import Observer
from homeassistant.components.adaptive_lighting.color_and_brightness import (
    SunLightSettings,
)
from homeassistant.components.adaptive_lighting.const import (
    ANCHOR_LABELS,
    _keypoints_selector,
    check_keypoint_modes,
    normalize_keypoints,
)
from homeassistant.components.adaptive_lighting.keypoints import (
    ANCHORS,
    TIME_ANCHOR,
    parse_keypoints,
)

UTC = dt.timezone.utc
DATE = dt.date(2026, 3, 20)


def at(hour, minute=0, day=DATE, tz=UTC):
    return dt.datetime.combine(day, dt.time(hour, minute), tz).astimezone(UTC)


def clock(time, **values):
    return {"anchor": "time", "time": time, **values}


def make_settings(points, *, tz=UTC, latitude=52.0, longitude=0.0, **kwargs):
    defaults = {
        "name": "test",
        "astral_observer": Observer(latitude, longitude),
        "adapt_until_sleep": False,
        "max_brightness": 100,
        "max_color_temp": 10000,
        "min_brightness": 1,
        "min_color_temp": 1000,
        "sleep_brightness": 1,
        "sleep_color_temp": 1000,
        "sleep_rgb_or_color_temp": "color_temp",
        "sleep_rgb_color": (255, 56, 0),
        "sunrise_time": None,
        "min_sunrise_time": None,
        "max_sunrise_time": None,
        "sunset_time": None,
        "min_sunset_time": None,
        "max_sunset_time": None,
        "brightness_mode_time_dark": dt.timedelta(seconds=900),
        "brightness_mode_time_light": dt.timedelta(seconds=3600),
        "brightness_mode": "keypoints",
        "color_temp_mode": "keypoints",
        "timezone": tz,
        "keypoints": parse_keypoints(normalize_keypoints(points)),
    }
    return SunLightSettings(**(defaults | kwargs))


def brightness(settings, when):
    return settings.brightness_pct(when, is_sleep=False)


def resolved(settings, day=DATE):
    return {
        entry["anchor"]: (
            dt.datetime.fromisoformat(entry["time"]).astimezone(UTC),
            entry["adjusted"],
        )
        for entry in settings.keypoints_on(day)
    }


def assert_close(actual, expected, seconds=120):
    assert abs((actual - expected).total_seconds()) <= seconds, (actual, expected)


def test_anchor_times_match_suncalc():
    """Reference values from the test suite of the `suncalc` library."""
    day = dt.date(2013, 3, 5)
    expected = {
        "night_end": "02:46:17",
        "nautical_dawn": "03:24:31",
        "dawn": "04:02:17",
        "sunrise": "04:34:56",
        "sunrise_end": "04:38:19",
        "golden_hour_end": "05:19:01",
        "solar_noon": "10:10:57",
        "golden_hour": "15:02:52",
        "sunset_start": "15:43:34",
        "sunset": "15:46:57",
        "dusk": "16:19:36",
        "nautical_dusk": "16:57:22",
        "night": "17:35:36",
    }
    settings = make_settings(
        [{"anchor": anchor, "brightness": 50} for anchor in expected],
        latitude=50.5,
        longitude=30.5,
        color_temp_mode="default",
    )
    times = resolved(settings, day)
    for anchor, value in expected.items():
        when = dt.datetime.combine(day, dt.time.fromisoformat(value), UTC)
        assert_close(times[anchor][0], when)
        assert times[anchor][1] is None


@pytest.mark.parametrize(
    ("timezone", "latitude", "longitude"),
    [
        ("Europe/Berlin", 52.5, 13.4),
        ("US/Pacific", 32.9, -117.2),
        ("Pacific/Auckland", -36.8, 174.8),
        ("Pacific/Kiritimati", 1.9, -157.4),
    ],
)
def test_events_fall_on_the_requested_local_day_in_order(
    timezone,
    latitude,
    longitude,
):
    tz = zoneinfo.ZoneInfo(timezone)
    anchors = [a for a in ANCHORS if a not in (TIME_ANCHOR, "solar_midnight")]
    settings = make_settings(
        [{"anchor": anchor, "brightness": 50} for anchor in anchors],
        tz=tz,
        latitude=latitude,
        longitude=longitude,
    )
    described = settings.keypoints_on(DATE)
    assert [entry["anchor"] for entry in described] == anchors
    for entry in described:
        assert dt.datetime.fromisoformat(entry["time"]).date() == DATE


def test_offset():
    plain = make_settings([{"anchor": "sunset", "brightness": 50}])
    shifted = make_settings(
        [{"anchor": "sunset", "offset": "-01:30:00", "brightness": 50}],
    )
    difference = resolved(plain)["sunset"][0] - resolved(shifted)["sunset"][0]
    assert difference == dt.timedelta(hours=1, minutes=30)


@pytest.mark.parametrize(
    ("limits", "expected", "adjusted"),
    [
        ({"min_time": "19:00:00"}, at(19), "min_time"),
        ({"max_time": "17:00:00"}, at(17), "max_time"),
        ({"min_time": "17:00:00", "max_time": "19:00:00"}, None, None),
    ],
)
def test_time_limits(limits, expected, adjusted):
    settings = make_settings([{"anchor": "sunset", "brightness": 50, **limits}])
    when, reason = resolved(settings)["sunset"]
    assert reason == adjusted
    if expected:
        assert when == expected


def test_limits_apply_to_the_nearest_occurrence_across_midnight():
    # Solar midnight is shortly after 00:00, "not before 23:00" is in the past.
    unchanged = make_settings(
        [{"anchor": "solar_midnight", "min_time": "23:00:00", "brightness": 5}],
        longitude=-5.0,
    )
    when, reason = resolved(unchanged)["solar_midnight"]
    assert reason is None
    assert when.hour == 0

    limited = make_settings(
        [{"anchor": "solar_midnight", "max_time": "23:30:00", "brightness": 5}],
        longitude=-5.0,
    )
    when, reason = resolved(limited)["solar_midnight"]
    assert reason == "max_time"
    assert (when.hour, when.minute) == (23, 30)


def test_linear_interpolation_wraps_around_midnight():
    settings = make_settings(
        [clock("06:00", brightness=20), clock("18:00", brightness=80)],
        color_temp_mode="default",
    )
    assert brightness(settings, at(6)) == 20
    assert brightness(settings, at(12)) == 50
    assert brightness(settings, at(18)) == 80
    assert brightness(settings, at(0)) == 50


def test_step_holds_until_the_next_point():
    settings = make_settings(
        [
            clock("06:00", brightness=20, curve="step"),
            clock("18:00", brightness=80),
        ],
        color_temp_mode="default",
    )
    assert brightness(settings, at(17, 59)) == 20
    assert brightness(settings, at(18)) == 80


def test_smooth_passes_through_points_without_overshoot():
    values = [10, 20, 90, 90, 30]
    hours = [4, 8, 9, 15, 21]
    settings = make_settings(
        [
            clock(f"{hour:02}:00", brightness=value, curve="smooth")
            for hour, value in zip(hours, values, strict=True)
        ],
        color_temp_mode="default",
    )
    for hour, value in zip(hours, values, strict=True):
        assert brightness(settings, at(hour)) == pytest.approx(value)
    for (h0, v0), (h1, v1) in zip(
        zip(hours, values, strict=True),
        zip(hours[1:], values[1:], strict=True),
        strict=False,
    ):
        samples = [
            round(brightness(settings, at(h0) + dt.timedelta(minutes=m)), 9)
            for m in range((h1 - h0) * 60 + 1)
        ]
        assert samples == sorted(samples, reverse=v1 < v0)
        assert min(v0, v1) - 1e-9 <= min(samples)
        assert max(samples) <= max(v0, v1) + 1e-9


def test_properties_are_interpolated_independently():
    settings = make_settings(
        [
            clock("06:00", brightness=20, color_temp=2000),
            clock("12:00", color_temp=6000),
            clock("18:00", brightness=80, color_temp=3000),
        ],
    )
    assert brightness(settings, at(12)) == 50
    result = settings.brightness_and_color(at(12), is_sleep=False)
    assert result["color_temp_kelvin"] == 6000
    result = settings.brightness_and_color(at(9), is_sleep=False)
    assert result["color_temp_kelvin"] == 4000


def test_coinciding_points_jump_to_the_later_entry():
    settings = make_settings(
        [
            clock("06:00", brightness=10),
            clock("12:00", brightness=30),
            clock("12:00", brightness=70),
        ],
        color_temp_mode="default",
    )
    assert brightness(settings, at(12) - dt.timedelta(seconds=1)) < 30.1
    assert brightness(settings, at(12)) == 70


def test_points_are_used_in_the_order_they_happen():
    points = [
        clock("18:00", brightness=80),
        {"anchor": "sunset", "brightness": 20},
    ]
    settings = make_settings(points, color_temp_mode="default")
    # Around the March equinox sunset is after 18:00, in December before it.
    summer = dt.date(2026, 6, 21)
    winter = dt.date(2026, 12, 21)
    assert [e["anchor"] for e in settings.keypoints_on(summer)] == ["time", "sunset"]
    assert [e["anchor"] for e in settings.keypoints_on(winter)] == ["sunset", "time"]


@pytest.mark.parametrize("day", [dt.date(2026, 3, 29), dt.date(2026, 10, 25)])
def test_daylight_saving_changes(day):
    tz = zoneinfo.ZoneInfo("Europe/Berlin")
    settings = make_settings(
        [clock("01:00", brightness=10), clock("05:00", brightness=90)],
        tz=tz,
        color_temp_mode="default",
    )
    start, end = at(1, day=day, tz=tz), at(5, day=day, tz=tz)
    assert brightness(settings, start) == 10
    assert brightness(settings, end) == 90
    assert brightness(settings, start + (end - start) / 2) == pytest.approx(50)


def test_missing_twilight_approaches_solar_midnight():
    """There is no astronomical night at 52 degrees around midsummer."""
    settings = make_settings(
        [
            {"anchor": "night", "brightness": 10},
            {"anchor": "solar_midnight", "brightness": 10},
        ],
    )
    times = resolved(settings, dt.date(2026, 6, 21))
    assert times["night"][1] == "no_sun_crossing"
    assert_close(times["night"][0], at(0, day=dt.date(2026, 6, 22)), 600)

    # No jumps when the event starts or stops existing.
    previous = None
    for days in range(120):
        day = dt.date(2026, 4, 15) + dt.timedelta(days=days)
        when = resolved(settings, day)["night"][0]
        since_midnight = when - at(0, day=day)
        if previous is not None:
            assert abs(since_midnight - previous) < dt.timedelta(minutes=45)
        previous = since_midnight


@pytest.mark.parametrize("day", [dt.date(2026, 6, 21), dt.date(2026, 12, 21)])
def test_polar_days(day):
    settings = make_settings(
        [{"anchor": anchor, "brightness": 50} for anchor in ANCHORS[:-1]],
        latitude=78.2,
        longitude=15.6,
    )
    assert len(settings.keypoints_on(day)) == len(ANCHORS) - 1
    assert brightness(settings, at(12, day=day)) == 50


def test_values_are_limited_and_rounded():
    settings = make_settings(
        [
            clock("00:00", brightness=1, color_temp=1800),
            clock("12:00", brightness=100, color_temp=6001),
        ],
        min_brightness=20,
        max_brightness=60,
        min_color_temp=2000,
    )
    result = settings.brightness_and_color(at(0), is_sleep=False)
    assert (result["brightness_pct"], result["color_temp_kelvin"]) == (20, 2000)
    result = settings.brightness_and_color(at(12), is_sleep=False)
    assert (result["brightness_pct"], result["color_temp_kelvin"]) == (60, 6001)
    result = settings.brightness_and_color(at(7), is_sleep=False)
    assert result["color_temp_kelvin"] % 5 == 0


def test_sleep_and_intensity_still_apply():
    points = [clock("12:00", brightness=80, color_temp=5000)]
    settings = make_settings(points, sleep_color_temp=2000, sleep_brightness=10)
    asleep = settings.brightness_and_color(at(12), is_sleep=True)
    assert (asleep["brightness_pct"], asleep["color_temp_kelvin"]) == (10, 2000)

    dimmed = make_settings(
        points,
        sleep_color_temp=2000,
        sleep_brightness=10,
        intensity=50,
    ).brightness_and_color(at(12), is_sleep=False)
    assert (dimmed["brightness_pct"], dimmed["color_temp_kelvin"]) == (45, 3500)


@pytest.mark.parametrize("rgb_or_color_temp", ["color_temp", "rgb_color"])
def test_transition_until_sleep_is_ignored(rgb_or_color_temp):
    settings = make_settings(
        [clock("12:00", color_temp=4000)],
        adapt_until_sleep=True,
        sleep_rgb_or_color_temp=rgb_or_color_temp,
        brightness_mode="default",
    )
    result = settings.brightness_and_color(at(0), is_sleep=False)
    assert result["color_temp_kelvin"] == 4000
    assert not result["force_rgb_color"]


def test_each_mode_is_independent():
    settings = make_settings(
        [clock("12:00", brightness=42)],
        color_temp_mode="default",
    )
    result = settings.brightness_and_color(at(0), is_sleep=False)
    assert result["brightness_pct"] == 42
    assert result["color_temp_kelvin"] == 1000


def test_anchor_dropdown_is_labelled_in_day_order():
    selector = _keypoints_selector()
    options = selector.config["fields"]["anchor"]["selector"]["select"]["options"]
    assert [option["value"] for option in options] == list(ANCHORS)
    assert tuple(ANCHOR_LABELS) == ANCHORS
    for anchor in ANCHORS:
        assert selector([{"anchor": anchor, "brightness": 1}])


def test_normalize_is_idempotent_and_json_safe():
    normalized = normalize_keypoints(
        [
            {"anchor": "sunset", "offset": -1800, "brightness": 50.0},
            {
                "anchor": "time",
                "time": dt.time(22, 30),
                "color_temp": "2000",
                "min_time": "",
                "offset": "01:00",
            },
        ],
    )
    assert normalized == [
        {"anchor": "sunset", "offset": "-00:30:00", "brightness": 50},
        {
            "anchor": "time",
            "time": "22:30:00",
            "color_temp": 2000,
            "offset": "01:00:00",
        },
    ]
    assert normalize_keypoints(normalized) == normalized


@pytest.mark.parametrize(
    "point",
    [
        {"anchor": "sunset"},
        {"anchor": "moonrise", "brightness": 1},
        {"anchor": "time", "brightness": 1},
        {"anchor": "time", "time": "10:00", "min_time": "09:00", "brightness": 1},
        {"anchor": "sunset", "time": "10:00", "brightness": 1},
        {"anchor": "sunset", "brightness": 0},
        {"anchor": "sunset", "color_temp": 500},
        {"anchor": "sunset", "brightness": 1, "offset": "13:00:00"},
        {"anchor": "sunset", "brightness": 1, "curve": "cubic"},
        {"anchor": "sunset", "brightnes": 1},
    ],
)
def test_invalid_keypoints(point):
    with pytest.raises(vol.Invalid):
        normalize_keypoints([point])


@pytest.mark.parametrize("mode", ["brightness_mode", "color_temp_mode"])
def test_keypoint_mode_needs_a_value(mode):
    other = "color_temp" if mode == "brightness_mode" else "brightness"
    with pytest.raises(vol.Invalid):
        check_keypoint_modes({mode: "keypoints", "keypoints": []})
    with pytest.raises(vol.Invalid):
        check_keypoint_modes(
            {mode: "keypoints", "keypoints": [{"anchor": "sunset", other: 1}]},
        )
