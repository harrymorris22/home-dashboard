from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.config.schema import Heating, HeatingBlock
from app.heating.decide import Override, PriorState, ThermostatState, decide_heating
from app.sensors.source import ZoneSensorReading

TZ = "Europe/London"
ALL = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
# Wednesday 2026-12-16 23:00 UTC == 23:00 London (GMT) → Night block.
NOW = datetime(2026, 12, 16, 23, 0, tzinfo=UTC)
NO_STAT = ThermostatState(configured=False, available=False)


def _cfg(**kw) -> Heating:
    night = kw.pop(
        "night",
        HeatingBlock(
            label="Night", days=ALL, start_local="21:00", target_c=19.0,
            sensors=["bedroom"], fallback="thermostat",
        ),
    )
    day = HeatingBlock(
        label="Day", days=ALL, start_local="07:00", target_c=20.0, sensors=["downstairs"]
    )
    return Heating(blocks=[day, night], **kw)


def _r(zone, temp, age_min=1):
    return ZoneSensorReading(
        zone=zone, ts=NOW - timedelta(minutes=age_min), temp_c=temp,
        humidity_pct=None, lux_indoor=None,
    )


def _decide(cfg=None, readings=(), thermostat=NO_STAT, override=None, prior=None, now=NOW):
    return decide_heating(
        cfg or _cfg(), TZ, now, {r.zone: r for r in readings}, thermostat,
        override, prior or PriorState(),
    )


def test_uses_block_sensor_and_calls_for_heat_below_band():
    d = _decide(readings=[_r("bedroom", 18.0), _r("downstairs", 15.0)])
    assert d.block_label == "Night"
    assert d.sources_used == ["bedroom"]
    assert d.measured_c == 18.0
    assert d.heat_on is True
    assert d.desired_setpoint_c == 28.0


def test_day_block_uses_downstairs():
    d = _decide(readings=[_r("bedroom", 15.0), _r("downstairs", 21.0)],
                now=datetime(2026, 12, 16, 12, 0, tzinfo=UTC))
    assert d.block_label == "Day" and d.sources_used == ["downstairs"]
    assert d.heat_on is False
    assert d.desired_setpoint_c == 7.0


@pytest.mark.parametrize(
    "temp, prior_on, expected",
    [
        (18.69, False, True),   # below target-h
        (18.8, False, False),   # deadband keeps off
        (18.8, True, True),     # deadband keeps on
        (19.3, True, False),    # at target+h turns off
    ],
)
def test_hysteresis(temp, prior_on, expected):
    d = _decide(readings=[_r("bedroom", temp)], prior=PriorState(heat_on=prior_on))
    assert d.heat_on is expected


def test_min_off_time_holds():
    prior = PriorState(heat_on=False, changed_at=NOW - timedelta(minutes=3))
    d = _decide(readings=[_r("bedroom", 17.0)], prior=prior)
    assert d.heat_on is False
    assert any("minimum run time" in r for r in d.reasons)
    prior = PriorState(heat_on=False, changed_at=NOW - timedelta(minutes=11))
    assert _decide(readings=[_r("bedroom", 17.0)], prior=prior).heat_on is True


def test_min_on_time_holds():
    prior = PriorState(heat_on=True, changed_at=NOW - timedelta(minutes=3))
    assert _decide(readings=[_r("bedroom", 22.0)], prior=prior).heat_on is True


def _multi(combine):
    return _cfg(night=HeatingBlock(
        label="Night", days=ALL, start_local="21:00", target_c=19.0,
        sensors=["bedroom", "mezzanine"], combine=combine,
    ))


def test_average_and_coldest():
    readings = [_r("bedroom", 20.0), _r("mezzanine", 18.0)]
    avg = _decide(cfg=_multi("average"), readings=readings)
    assert avg.measured_c == pytest.approx(19.0)
    assert avg.heat_on is False
    cold = _decide(cfg=_multi("coldest"), readings=readings)
    assert cold.measured_c == 18.0
    assert cold.heat_on is True


def test_stale_sensor_dropped_from_combination():
    d = _decide(cfg=_multi("average"), readings=[_r("bedroom", 20.0), _r("mezzanine", 10.0, age_min=45)])
    assert d.sources_used == ["bedroom"]
    assert d.measured_c == 20.0


def test_stale_primary_uses_thermostat_fallback():
    stat = ThermostatState(configured=True, available=True, current_c=17.5, setpoint_c=7.0)
    d = _decide(readings=[_r("bedroom", 22.0, age_min=60)], thermostat=stat)
    assert d.used_fallback is True
    assert d.sources_used == ["thermostat"]
    assert d.measured_c == 17.5
    assert d.heat_on is True


def test_everything_stale_is_failsafe():
    d = _decide(readings=[])
    assert d.failsafe is True
    assert d.heat_on is None
    assert d.desired_setpoint_c == 19.0  # block target; iT500 regulates itself


def test_thermostat_as_primary_source():
    cfg = _cfg(night=HeatingBlock(
        label="Night", days=ALL, start_local="21:00", target_c=19.0, sensors=["thermostat"]
    ))
    stat = ThermostatState(configured=True, available=True, current_c=20.0)
    d = _decide(cfg=cfg, thermostat=stat)
    assert d.sources_used == ["thermostat"] and d.heat_on is False


def test_override_target_wins_and_bypasses_hold():
    prior = PriorState(heat_on=False, changed_at=NOW - timedelta(minutes=2))
    ov = Override(target_c=22.0, expires_at=NOW + timedelta(hours=1),
                  created_at=NOW - timedelta(minutes=1))
    d = _decide(readings=[_r("bedroom", 20.0)], override=ov, prior=prior)
    assert d.target_c == 22.0
    assert d.sources_used == ["bedroom"]  # still the block's sensors
    assert d.heat_on is True
    assert d.override_until == ov.expires_at


def test_expired_override_ignored():
    ov = Override(target_c=25.0, expires_at=NOW - timedelta(minutes=1),
                  created_at=NOW - timedelta(hours=1))
    d = _decide(readings=[_r("bedroom", 20.0)], override=ov)
    assert d.target_c == 19.0
    assert d.override_until is None


def test_no_blocks_idle_and_override_uses_thermostat():
    cfg = Heating(blocks=[])
    d = decide_heating(cfg, TZ, NOW, {}, NO_STAT, None, PriorState())
    assert d.heat_on is False and d.desired_setpoint_c == 7.0
    stat = ThermostatState(configured=True, available=True, current_c=16.0)
    ov = Override(target_c=21.0, expires_at=NOW + timedelta(hours=1), created_at=NOW)
    d = decide_heating(cfg, TZ, NOW, {}, stat, ov, PriorState())
    assert d.heat_on is True and d.sources_used == ["thermostat"]


def test_next_change_reported():
    d = _decide(readings=[_r("bedroom", 19.0)])
    assert d.next_change_label == "Day"
    assert d.next_change_target_c == 20.0
