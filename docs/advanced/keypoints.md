---
icon: lucide/map-pin
---

# Keypoints

Define brightness and color temperature at points of your choice during the day, anchored to solar events or clock times.

Set `brightness_mode` and/or `color_temp_mode` to `keypoints`. Both use the same `keypoints` list, and each can be used on its own. The list can be edited in the integration's options dialog (under **Advanced settings**) or in YAML.

```yaml
adaptive_lighting:
  - name: living_room
    lights: [light.living_room]
    brightness_mode: keypoints
    color_temp_mode: keypoints
    keypoints:
      - anchor: dawn
        brightness: 20
        color_temp: 2200
        curve: smooth
      - anchor: golden_hour_end
        min_time: "07:00:00"
        max_time: "09:00:00"
        brightness: 100
        color_temp: 4500
      - anchor: solar_noon
        color_temp: 5500 # brightness passes straight through this point
      - anchor: sunset
        offset: "-00:30:00"
        brightness: 70
        color_temp: 3000
      - anchor: time
        time: "22:30:00"
        brightness: 10
        color_temp: 2000
        curve: step # hold until the next point
```

Always quote times and offsets in YAML.

## Keypoint options

| Option | Description |
|--------|-------------|
| `anchor` | Required. A solar event (see below) or `time`. |
| `time` | Local clock time, required for and only allowed with `anchor: time`. |
| `offset` | Added to the anchor, `"±HH:MM:SS"` or seconds, at most 12 hours. |
| `min_time` | Earliest local time of this point. Not for `anchor: time`. |
| `max_time` | Latest local time of this point. Not for `anchor: time`. |
| `brightness` | Brightness in percent, 1–100. |
| `color_temp` | Color temperature in Kelvin, 1000–10000. |
| `curve` | Shape up to the next point: `linear` (default), `smooth`, or `step`. |

Each point needs `brightness`, `color_temp`, or both.

## Anchors

The events follow the definitions of the [suncalc](https://github.com/mourner/suncalc) library.

| Sun elevation | Morning | Evening |
|---------------|---------|---------|
| -18° | `night_end` | `night` |
| -12° | `nautical_dawn` | `nautical_dusk` |
| -6° | `dawn` | `dusk` |
| horizon | `sunrise` | `sunset` |
| -0.3° | `sunrise_end` | `sunset_start` |
| 6° | `golden_hour_end` | `golden_hour` |

In addition there are `solar_noon` and `solar_midnight`.

## How values are calculated

- **Interpolation:** a value changes from one point to the next one that sets it, also across midnight. A point that omits `brightness` does not affect the brightness curve, and likewise for `color_temp`.
- **Curves:** `smooth` is a monotone cubic, so it never goes beyond the values you set. The `curve` belongs to the segment that starts at the point.
- **Order:** points are used in the order in which they actually happen on each day, which can differ between seasons. Use `min_time`/`max_time` to prevent that. If two points coincide, the one listed later wins.
- **Time limits:** a limit applies to the occurrence of that clock time closest to the event, so it also works for events around midnight.
- **Missing events:** when the sun does not reach an elevation (for example no `night` in summer above about 48.5° latitude), the point is placed at solar midnight or solar noon, whichever is closer to that elevation. `sunrise` and `sunset` use the same polar day fallback as the other modes.
- **Limits:** results are limited to `min_brightness`/`max_brightness` and `min_color_temp`/`max_color_temp`. Widen these if a point is outside; a warning is logged. Automations that change them keep working.

## Interaction with other options

- `sunrise_time`, `sunset_time`, `sunrise_offset`, `sunset_offset` and the `min_`/`max_` variants do **not** move keypoints. Use the options of each point.
- Sleep mode and the intensity dial work as usual.
- `transition_until_sleep` does not change the color in `keypoints` mode; add a point at `solar_midnight` instead. It still selects the sleep settings as the floor of the intensity dial.

## Checking your setup

While a mode uses keypoints, the switch has a `keypoints_today` attribute with the resolved time and values of every point. `adjusted` shows when a point was moved by `min_time`, `max_time`, or because the sun does not reach that elevation (`no_sun_crossing`).

The [Interactive Simulator](https://adaptive-lighting.nijho.lt/simulator/) does not support keypoints.
