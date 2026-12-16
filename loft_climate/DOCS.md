# Loft Climate Dashboard

Smart climate control for a SW-facing London loft. Recommends per-zone blind
positions and window open/closed states based on indoor sensors, outdoor weather,
sun position, and a configurable rule engine.

## Configuration

| Option | Description |
|--------|-------------|
| `owm_api_key` | OpenWeatherMap API key with [One Call 3.0](https://openweathermap.org/api/one-call-3) access (free tier — 1000 calls/day). |
| `ha_token` | A long-lived access token for Home Assistant. Create one at *Profile → Security → Long-Lived Access Tokens*. |
| `ha_entity_map` | JSON object mapping zone IDs to their HA entity IDs. See below. |
| `ha_outdoor_entities` | JSON object mapping outdoor sensor entities. See below. |
| `ha_sunshine_entity` | Entity ID of the SW glazing lux sensor (e.g. Aqara Light Sensor T1). When set, replaces the manual 0-5 sunshine scale. |
| `ha_blind_entities` | JSON object mapping blind group → list of HA `cover.*` entity IDs (Phase 2: Tahoma via Overkiz). When set, current blind position is read live from HA instead of from manual entry. Multi-entity groups are averaged. See below. |
| `ha_heating_entity` | HA `climate.*` entity for the Salus iT500 (e.g. `climate.salus_it500`) from a HACS Salus integration. Needed for the heating schedule to read the iT500 and, in `control` mode, set its target. See **Heating schedule** below. |
| `vapid_subject` | Identity for VAPID claims (`mailto:` URL or `https:` URL). Default `mailto:harrymorris22@gmail.com`. |
| `notify_email_smtp_password` | Optional Gmail app password used to send a fallback email when an iPhone subscription is detected as stale (>7 days no successful push). |
| `notify_email_to` | Optional override for the staleness-email recipient. Defaults to the email portion of `vapid_subject`. |
| `log_level` | Standard log level. Default `info`. |

## Push notifications (v0.3.0+)

The Add-on includes a Web Push subsystem that pings your iPhone when the
engine wants you to act, even when the dashboard isn't open.

**iPhone setup:**
1. Open `https://loft.harrymorris.me` in Safari (signed in via Cloudflare Access).
2. Tap **Share → Add to Home Screen**.
3. Open the new icon (PWA standalone window).
4. Navigate to `Notifications` → tap **Enable notifications** → Allow.
5. Tap **Send test push** to verify delivery.

**Trigger model:**
- RED urgency anywhere → push always (incl. quiet hours)
- AMBER actions due within 15 min → push during waking hours
- Scenario green→amber transitions → push during waking hours
- Quiet hours default 23:00–07:00 (configurable via `/config`)
- 30-min cooldown per `(actuator, scenario)`

**Snooze:** the `/notifications` page has Snooze 2h / Snooze until 07:00 / Resume.

### `ha_entity_map` format

```json
{
  "downstairs": {
    "temp": "sensor.lumi_lumi_weather_temperature",
    "humidity": "sensor.lumi_lumi_weather_humidity"
  },
  "bedroom": {
    "temp": "sensor.bedroom_aqara_temperature",
    "humidity": "sensor.bedroom_aqara_humidity"
  }
}
```

Valid zone IDs: `mezzanine`, `downstairs`, `ceiling_apex`, `bedroom`. Any zone
without a mapping falls back to whatever the dashboard's manual-entry form has
last submitted.

### `ha_outdoor_entities` format

```json
{
  "temp": "sensor.indoor_outdoor_meter_6d73_temperature",
  "humidity": "sensor.indoor_outdoor_meter_6d73_humidity"
}
```

When present, the dashboard uses these readings instead of OpenWeatherMap's
forecast for the *current* outdoor temperature + humidity. OWM still provides
wind, cloud cover, UV, sunrise/sunset, and the hourly forecast.

### `ha_blind_entities` format

```json
{
  "mezz":       ["cover.left_office", "cover.right_office"],
  "downstairs": ["cover.downstairs_blinds"],
  "bedroom":    ["cover.left_bedroom", "cover.right_bedroom"]
}
```

Multiple entities per group are averaged. Position is automatically inverted
from HA's convention (100 = open) to the dashboard's convention (100 = down /
closed). Groups not listed (or whose entities are unknown to HA) fall back to
manual current-state entry on `/entry`.

The dashboard refers to the `mezz` group as **Office** in the UI; internal
keys keep `mezz` for backwards compatibility with existing data.

## Heating schedule (Salus iT500, v0.22.0+)

The add-on can run the iT500 from a schedule where each block picks which
thermometer(s) count, e.g. "from 21:00 use the bedroom, from 07:00 use
downstairs".

**Setup**

1. Install a Salus iT500 integration from HACS (it talks to the
   salus-it500.com cloud; there is no official HA integration). Note the
   `climate.*` entity it creates.
2. Set the add-on option `ha_heating_entity` to that entity and restart.
3. Edit blocks on **Config → Heating schedule**. Leave the mode on
   **Advise** for a few days and watch the Dashboard's Heating card, which
   says what it would set the iT500 to. Switch to **Control** when happy.
4. Keep a sensible schedule on the iT500 itself as a backup in case HA or
   the add-on is down.

**How it works**

- A block starts at its time on its ticked days and runs until the next
  block starts, so it can cross midnight.
- Its thermometers (Office, Downstairs, Ceiling apex, Bedroom, or the
  iT500's own sensor) are combined as the **average** or the **coldest**.
  Readings older than `sensor_stale_minutes` (30) are ignored.
- If all are stale the block's **fallback** sensor is used. If that's
  stale too, the iT500 is set to the block target and left to regulate on
  its own sensor (fail-safe).
- Heat turns on below `target − hysteresis_c` and off at
  `target + hysteresis_c` (0.3 °C). It stays in each state for at least
  `min_on_minutes` / `min_off_minutes` (10).
- In **Control** mode, "heat" sets the iT500 to `call_heat_setpoint_c`
  (28 °C) and "idle" to `idle_setpoint_c` (7 °C). A write is only sent when
  the iT500's target differs, and at most once per
  `min_write_interval_minutes` (5), to go easy on the Salus cloud.
- **Boost** on the Dashboard heats to a chosen temperature for up to 12 h,
  still using the current block's thermometers, then the schedule resumes.

The tuning values above live in the `heating` section of the config
(Config → Advanced).

## Networking

The Add-on runs on host network and listens on **port 8000**. After starting,
the dashboard is reachable at:

- `http://homeassistant.local:8000` (LAN)
- `http://<pi-ip>:8000`

For internet access (anywhere in the world, behind Google login), pair this
Add-on with the **Cloudflare Tunnel** Add-on and configure a Cloudflare Access
policy on the chosen hostname.

## Persistent state

The Add-on stores its SQLite database (`climate.db`) and live config
(`config.json`) under `/data` inside the container, which HA persists across
restarts and updates.

## Project layout

This Add-on is the production deployment of the project at
[github.com/harrymorris22/home-dashboard](https://github.com/harrymorris22/home-dashboard).
The dev environment (Vite + uvicorn `--reload`) lives in the same repo under
`loft_climate/{backend,frontend}/`.
