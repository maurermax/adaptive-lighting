"""Keypoint schedules: values anchored to solar events or clock times.

This module does not depend on Home Assistant. Every anchor is resolved to an
instant for each day, the instants are sorted, and brightness and color
temperature are interpolated between neighbouring keypoints.
"""

from __future__ import annotations

import bisect
import datetime
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, timedelta
from typing import Any

import astral.sun

# Sun elevation in degrees and whether the sun is rising, using the definitions
# of the `suncalc` library.
ELEVATION_ANCHORS: dict[str, tuple[float, bool]] = {
    "night_end": (-18.0, True),
    "nautical_dawn": (-12.0, True),
    "dawn": (-6.0, True),
    "sunrise_end": (-0.3, True),
    "golden_hour_end": (6.0, True),
    "golden_hour": (6.0, False),
    "sunset_start": (-0.3, False),
    "dusk": (-6.0, False),
    "nautical_dusk": (-12.0, False),
    "night": (-18.0, False),
}
TIME_ANCHOR = "time"
# In the order in which they happen during a day.
ANCHORS = (
    "solar_midnight",
    "night_end",
    "nautical_dawn",
    "dawn",
    "sunrise",
    "sunrise_end",
    "golden_hour_end",
    "solar_noon",
    "golden_hour",
    "sunset_start",
    "sunset",
    "dusk",
    "nautical_dusk",
    "night",
    TIME_ANCHOR,
)
CURVES = ("linear", "smooth", "step")

# Days before and after the requested one that are included in a timeline. It
# covers events whose date differs from the local date, large offsets, and
# properties that are only set on a few keypoints.
_DAYS_AROUND = 2

PolarFallback = Callable[[str, datetime.date], datetime.datetime]


@dataclass(frozen=True)
class Keypoint:
    """One point of the daily schedule."""

    anchor: str
    offset: timedelta = timedelta()
    time: datetime.time | None = None
    min_time: datetime.time | None = None
    max_time: datetime.time | None = None
    brightness: int | None = None
    color_temp: int | None = None
    curve: str = "linear"


@dataclass(frozen=True)
class ResolvedKeypoint:
    """A keypoint placed at an instant."""

    when: datetime.datetime
    point: Keypoint
    # Why `when` differs from the anchor plus offset:
    # "min_time", "max_time" or "no_sun_crossing".
    adjusted: str | None = None


def _parse_time(value: str | None) -> datetime.time | None:
    return None if value is None else datetime.time.fromisoformat(value)


def _parse_offset(value: str | None) -> timedelta:
    if value is None:
        return timedelta()
    sign = -1 if value.startswith("-") else 1
    hours, minutes, seconds = (int(part) for part in value.lstrip("+-").split(":"))
    return sign * timedelta(hours=hours, minutes=minutes, seconds=seconds)


def parse_keypoints(data: list[Mapping[str, Any]]) -> tuple[Keypoint, ...]:
    """Convert validated, JSON-safe keypoint mappings into `Keypoint`s."""
    return tuple(
        Keypoint(
            anchor=item["anchor"],
            offset=_parse_offset(item.get("offset")),
            time=_parse_time(item.get("time")),
            min_time=_parse_time(item.get("min_time")),
            max_time=_parse_time(item.get("max_time")),
            brightness=item.get("brightness"),
            color_temp=item.get("color_temp"),
            curve=item.get("curve", "linear"),
        )
        for item in data
    )


def _elevation_time(
    observer: astral.Observer,
    date: datetime.date,
    elevation: float,
    *,
    rising: bool,
) -> tuple[datetime.datetime, bool]:
    """Return when the sun's center crosses `elevation`, ignoring refraction.

    If the sun does not cross it on this half of the day, return solar midnight
    or solar noon, whichever is closest to the requested elevation, and `False`.
    This is continuous: close to such dates the crossing approaches that instant.
    """
    noon = astral.sun.noon(observer, date)
    midnight = astral.sun.midnight(
        observer,
        date if rising else date + timedelta(days=1),
    )
    # `low` is the end with the lower sun.
    low, high = midnight, noon

    def is_above(when: datetime.datetime) -> bool:
        return astral.sun.elevation(observer, when, with_refraction=False) >= elevation

    if is_above(low):
        return low, False
    if not is_above(high):
        return high, False
    while abs(high - low) > timedelta(seconds=1):
        middle = low + (high - low) / 2
        if is_above(middle):
            high = middle
        else:
            low = middle
    return high, True


def _astral_date(
    observer: astral.Observer,
    date: datetime.date,
    timezone: datetime.tzinfo,
) -> datetime.date:
    """Return the date to ask astral for to get the sun events of local `date`.

    Astral's dates refer to UTC, which for timezones far from their longitude
    can put solar noon on another local day.
    """
    noon = astral.sun.noon(observer, date).astimezone(timezone)
    return date - (noon.date() - date)


def _anchor_time(
    point: Keypoint,
    date: datetime.date,
    observer: astral.Observer,
    timezone: datetime.tzinfo,
    polar_fallback: PolarFallback,
) -> tuple[datetime.datetime, str | None]:
    if point.anchor == TIME_ANCHOR:
        assert point.time is not None
        return _local(date, point.time, timezone), None
    date = _astral_date(observer, date, timezone)
    if point.anchor == "solar_noon":
        return astral.sun.noon(observer, date), None
    if point.anchor == "solar_midnight":
        return astral.sun.midnight(observer, date), None
    if point.anchor in ("sunrise", "sunset"):
        event = getattr(astral.sun, point.anchor)
        try:
            return event(observer, date), None
        except ValueError:
            return polar_fallback(point.anchor, date), "no_sun_crossing"
    elevation, rising = ELEVATION_ANCHORS[point.anchor]
    when, crossed = _elevation_time(observer, date, elevation, rising=rising)
    return when, None if crossed else "no_sun_crossing"


def _local(
    date: datetime.date,
    time: datetime.time,
    timezone: datetime.tzinfo,
) -> datetime.datetime:
    return datetime.datetime.combine(date, time, timezone).astimezone(UTC)


def _nearest_occurrence(
    time: datetime.time,
    reference: datetime.datetime,
    timezone: datetime.tzinfo,
) -> datetime.datetime:
    """Return the occurrence of the local clock `time` closest to `reference`.

    Events such as solar midnight fall on either side of 00:00, so a limit
    cannot simply use the event's date.
    """
    date = reference.astimezone(timezone).date()
    return min(
        (_local(date + timedelta(days=days), time, timezone) for days in (-1, 0, 1)),
        key=lambda candidate: abs(candidate - reference),
    )


def resolve_keypoint(
    point: Keypoint,
    date: datetime.date,
    observer: astral.Observer,
    timezone: datetime.tzinfo,
    polar_fallback: PolarFallback,
) -> ResolvedKeypoint:
    """Place `point` on `date`, applying its offset and time limits."""
    when, adjusted = _anchor_time(point, date, observer, timezone, polar_fallback)
    when += point.offset
    if point.min_time is not None:
        limit = _nearest_occurrence(point.min_time, when, timezone)
        if when < limit:
            when, adjusted = limit, "min_time"
    if point.max_time is not None:
        limit = _nearest_occurrence(point.max_time, when, timezone)
        if when > limit:
            when, adjusted = limit, "max_time"
    return ResolvedKeypoint(when, point, adjusted)


def build_timeline(
    points: tuple[Keypoint, ...],
    date: datetime.date,
    observer: astral.Observer,
    timezone: datetime.tzinfo,
    polar_fallback: PolarFallback,
) -> tuple[ResolvedKeypoint, ...]:
    """Resolve all keypoints around `date` and sort them by time.

    The sort is stable, so of two keypoints at the same instant the one listed
    later takes effect.
    """
    resolved = [
        resolve_keypoint(
            point,
            date + timedelta(days=days),
            observer,
            timezone,
            polar_fallback,
        )
        for days in range(-_DAYS_AROUND, _DAYS_AROUND + 1)
        for point in points
    ]
    return tuple(sorted(resolved, key=lambda item: item.when))


def interpolate(
    timeline: tuple[ResolvedKeypoint, ...],
    dt: datetime.datetime,
    attribute: str,
) -> tuple[float, int, int]:
    """Return the value of `attribute` at `dt` and the surrounding keypoint values.

    Only keypoints that set `attribute` take part. The `curve` of the keypoint
    that starts a segment determines its shape.
    """
    known = [
        (item.when.timestamp(), value, item.point.curve)
        for item in timeline
        if (value := getattr(item.point, attribute)) is not None
    ]
    if not known:
        msg = f"No keypoint sets {attribute!r}."
        raise ValueError(msg)
    now = dt.timestamp()
    index = bisect.bisect_right(known, now, key=lambda item: item[0]) - 1
    if index < 0:
        return known[0][1], known[0][1], known[0][1]
    start, y_start, curve = known[index]
    if index + 1 == len(known) or curve == "step":
        return y_start, y_start, y_start
    end, y_end, _ = known[index + 1]
    duration = end - start
    fraction = (now - start) / duration
    if curve == "linear":
        return y_start + (y_end - y_start) * fraction, y_start, y_end
    m_start = _tangent(known, index) * duration
    m_end = _tangent(known, index + 1) * duration
    squared, cubed = fraction**2, fraction**3
    value = (
        (2 * cubed - 3 * squared + 1) * y_start
        + (cubed - 2 * squared + fraction) * m_start
        + (-2 * cubed + 3 * squared) * y_end
        + (cubed - squared) * m_end
    )
    return value, y_start, y_end


def _tangent(known: list[tuple[float, int, str]], index: int) -> float:
    """Slope at a keypoint for a monotone cubic (Fritsch-Butland).

    Zero at extrema, next to flat or `step` segments and at coinciding points,
    which guarantees that the curve never overshoots a keypoint value.
    """
    if not 0 < index < len(known) - 1:
        return 0.0
    (t0, y0, curve0), (t1, y1, curve1), (t2, y2, _) = known[index - 1 : index + 2]
    h0, h1 = t1 - t0, t2 - t1
    if h0 <= 0 or h1 <= 0 or "step" in (curve0, curve1):
        return 0.0
    d0, d1 = (y1 - y0) / h0, (y2 - y1) / h1
    if d0 * d1 <= 0:
        return 0.0
    w0, w1 = 2 * h1 + h0, h1 + 2 * h0
    return (w0 + w1) / (w0 / d0 + w1 / d1)
