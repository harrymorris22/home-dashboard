"""Pure heating decision: which sensors count, what the target is, and
whether to call for heat.

Inputs are plain values so this is testable without HA or the DB. The
controller (``app/heating/controller.py``) gathers them, calls
``decide_heating``, and — in ``control`` mode — writes the resulting
setpoint to the iT500.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from statistics import fmean
from zoneinfo import ZoneInfo

from app.config.schema import Heating, HeatingBlock
from app.heating.schedule import active_block, next_change
from app.sensors.source import ZoneSensorReading

SOURCE_LABEL = {
    "mezzanine": "Office",
    "downstairs": "Downstairs",
    "ceiling_apex": "Ceiling apex",
    "bedroom": "Bedroom",
    "thermostat": "iT500",
}


@dataclass(frozen=True)
class ThermostatState:
    """The iT500 as seen through its HA climate entity."""

    configured: bool
    available: bool
    current_c: float | None = None  # its own sensor
    setpoint_c: float | None = None  # its current target
    hvac_mode: str | None = None


@dataclass(frozen=True)
class Override:
    target_c: float
    expires_at: datetime
    created_at: datetime


@dataclass(frozen=True)
class PriorState:
    heat_on: bool = False
    changed_at: datetime | None = None


@dataclass(frozen=True)
class HeatingDecision:
    ts: datetime
    mode: str
    # True = call for heat, False = idle, None = fail-safe (iT500 regulates itself).
    heat_on: bool | None
    desired_setpoint_c: float
    target_c: float | None
    measured_c: float | None
    sources_used: list[str]
    used_fallback: bool
    failsafe: bool
    block_label: str | None
    block_sensors: list[str]
    block_started_at: datetime | None
    override_until: datetime | None
    next_change_at: datetime | None
    next_change_label: str | None
    next_change_target_c: float | None
    reasons: list[str] = field(default_factory=list)


def _aware(d: datetime) -> datetime:
    return d if d.tzinfo else d.replace(tzinfo=UTC)


def _describe_block(block: HeatingBlock) -> str:
    if block.label:
        return block.label
    names = ", ".join(SOURCE_LABEL[s] for s in block.sensors)
    return f"{block.start_local} {names}"


def _read_source(
    source: str,
    now: datetime,
    readings: dict[str, ZoneSensorReading],
    thermostat: ThermostatState,
    stale_after: timedelta,
) -> float | None:
    """Temperature from one source, or None when missing or stale.

    The iT500 reading isn't age-checked: HA only bumps a climate entity's
    timestamp when something changes, so an unchanged-but-live thermostat
    would look stale. Availability is the signal instead.
    """
    if source == "thermostat":
        if thermostat.available and thermostat.current_c is not None:
            return thermostat.current_c
        return None
    r = readings.get(source)
    if r is None:
        return None
    if now - _aware(r.ts) > stale_after:
        return None
    return r.temp_c


def decide_heating(
    cfg: Heating,
    tz: str,
    now: datetime,
    readings: dict[str, ZoneSensorReading],
    thermostat: ThermostatState,
    override: Override | None,
    prior: PriorState,
) -> HeatingDecision:
    now = _aware(now)
    now_local = now.astimezone(ZoneInfo(tz))
    reasons: list[str] = []

    active = active_block(cfg.blocks, now_local)
    upcoming = next_change(cfg.blocks, now_local)
    block, block_start = active if active else (None, None)

    if override is not None and _aware(override.expires_at) <= now:
        override = None

    common = dict(
        ts=now,
        mode=cfg.mode,
        block_label=_describe_block(block) if block else None,
        block_sensors=list(block.sensors) if block else [],
        block_started_at=block_start,
        override_until=override.expires_at if override else None,
        next_change_at=upcoming[1] if upcoming else None,
        next_change_label=_describe_block(upcoming[0]) if upcoming else None,
        next_change_target_c=upcoming[0].target_c if upcoming else None,
    )

    if block is None and override is None:
        return HeatingDecision(
            heat_on=False,
            desired_setpoint_c=cfg.idle_setpoint_c,
            target_c=None,
            measured_c=None,
            sources_used=[],
            used_fallback=False,
            failsafe=False,
            reasons=["No heating schedule blocks — heating idle."],
            **common,
        )

    # Target: override wins; sensors always come from the block (or the
    # iT500 itself when there's no schedule at all).
    sensors = list(block.sensors) if block else ["thermostat"]
    combine = block.combine if block else "average"
    fallback = block.fallback if block else None
    if override is not None:
        target = override.target_c
        until_local = _aware(override.expires_at).astimezone(ZoneInfo(tz))
        reasons.append(f"Boost to {target:.1f}°C until {until_local:%H:%M}.")
    else:
        assert block is not None
        target = block.target_c
        reasons.append(f"Schedule block '{_describe_block(block)}' → {target:.1f}°C.")

    stale_after = timedelta(minutes=cfg.sensor_stale_minutes)
    values = {
        s: v
        for s in sensors
        if (v := _read_source(s, now, readings, thermostat, stale_after)) is not None
    }
    used_fallback = False
    if values:
        measured = min(values.values()) if combine == "coldest" else fmean(values.values())
        sources_used = list(values)
        missing = [s for s in sensors if s not in values]
        if missing:
            reasons.append(
                "No fresh reading from " + ", ".join(SOURCE_LABEL[s] for s in missing) + "."
            )
        if len(sources_used) > 1:
            reasons.append(
                f"{'Coldest' if combine == 'coldest' else 'Average'} of "
                + ", ".join(SOURCE_LABEL[s] for s in sources_used)
                + f" = {measured:.1f}°C."
            )
    elif fallback is not None and (
        fb := _read_source(fallback, now, readings, thermostat, stale_after)
    ) is not None:
        measured = fb
        sources_used = [fallback]
        used_fallback = True
        reasons.append(
            "No fresh reading from "
            + ", ".join(SOURCE_LABEL[s] for s in sensors)
            + f"; using fallback {SOURCE_LABEL[fallback]} ({fb:.1f}°C)."
        )
    else:
        # Fail-safe: hand regulation back to the iT500 at the block target so
        # the flat still gets heated on the thermostat's own sensor.
        reasons.append(
            "No fresh reading from any chosen sensor — iT500 set to the target "
            "so it regulates on its own sensor."
        )
        return HeatingDecision(
            heat_on=None,
            desired_setpoint_c=target,
            target_c=target,
            measured_c=None,
            sources_used=[],
            used_fallback=False,
            failsafe=True,
            reasons=reasons,
            **common,
        )

    h = cfg.hysteresis_c
    if measured < target - h:
        want_on = True
    elif measured >= target + h:
        want_on = False
    else:
        want_on = prior.heat_on  # inside the deadband: keep doing what we were doing

    heat_on = want_on
    if want_on != prior.heat_on and prior.changed_at is not None:
        min_hold = timedelta(minutes=cfg.min_on_minutes if prior.heat_on else cfg.min_off_minutes)
        elapsed = now - _aware(prior.changed_at)
        # A boost created after the last switch skips the hold so it acts at once.
        boost_bypass = override is not None and _aware(override.created_at) > _aware(
            prior.changed_at
        )
        if elapsed < min_hold and not boost_bypass:
            heat_on = prior.heat_on
            left = int((min_hold - elapsed).total_seconds() // 60) + 1
            reasons.append(
                f"Holding heating {'on' if prior.heat_on else 'off'} for ~{left} more min "
                "(minimum run time)."
            )

    label = " + ".join(SOURCE_LABEL[s] for s in sources_used)
    if heat_on:
        reasons.append(f"{label} {measured:.1f}°C vs {target:.1f}°C target — calling for heat.")
    else:
        reasons.append(f"{label} {measured:.1f}°C vs {target:.1f}°C target — no heat needed.")

    return HeatingDecision(
        heat_on=heat_on,
        desired_setpoint_c=cfg.call_heat_setpoint_c if heat_on else cfg.idle_setpoint_c,
        target_c=target,
        measured_c=measured,
        sources_used=sources_used,
        used_fallback=used_fallback,
        failsafe=False,
        reasons=reasons,
        **common,
    )
