"""Heating controller loop.

Every ``interval_s`` it gathers zone readings (HA-first, DB fallback — the
same source the dashboard uses), the iT500's state, any active boost and
the remembered on/off state, then runs ``decide_heating``. In ``control``
mode it writes the resulting setpoint to the iT500 via
``climate.set_temperature`` — only when it differs from what the iT500 is
already set to, and at most once per ``min_write_interval_minutes`` so the
Salus cloud isn't hammered.

Runs as its own task (not inside PushScheduler, which only exists when
push is enabled).
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from app.config.loader import load_config
from app.db.models import HeatingOverride, HeatingState
from app.db.session import session_scope
from app.heating.decide import (
    HeatingDecision,
    Override,
    PriorState,
    ThermostatState,
    decide_heating,
)
from app.settings import get_settings
from app.snapshot.service import _build_sensor_source

log = logging.getLogger(__name__)

STATE_ROW_ID = 1


def _aware(d: datetime | None) -> datetime | None:
    if d is None:
        return None
    return d if d.tzinfo else d.replace(tzinfo=UTC)


def _float(v) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def read_thermostat(ha_client, entity_id: str) -> ThermostatState:
    if not entity_id:
        return ThermostatState(configured=False, available=False)
    st = ha_client.get_state(entity_id) if ha_client is not None else None
    if st is None or st.get("state") in (None, "unavailable", "unknown"):
        return ThermostatState(configured=True, available=False)
    attrs = st.get("attributes") or {}
    return ThermostatState(
        configured=True,
        available=True,
        current_c=_float(attrs.get("current_temperature")),
        setpoint_c=_float(attrs.get("temperature")),
        hvac_mode=st.get("state"),
    )


# --- DB helpers ------------------------------------------------------------


def get_override(session: Session, now: datetime) -> Override | None:
    row = session.query(HeatingOverride).order_by(HeatingOverride.id.desc()).first()
    if row is None:
        return None
    expires = _aware(row.expires_at)
    assert expires is not None
    if expires <= now:
        return None
    created = _aware(row.created_at)
    assert created is not None
    return Override(target_c=row.target_c, expires_at=expires, created_at=created)


def set_override(session: Session, target_c: float, hours: float, now: datetime) -> Override:
    session.query(HeatingOverride).delete()
    expires = now + timedelta(hours=hours)
    session.add(HeatingOverride(target_c=target_c, expires_at=expires, created_at=now))
    session.commit()
    return Override(target_c=target_c, expires_at=expires, created_at=now)


def clear_override(session: Session) -> None:
    session.query(HeatingOverride).delete()
    session.commit()


def _state_row(session: Session) -> HeatingState:
    row = session.get(HeatingState, STATE_ROW_ID)
    if row is None:
        row = HeatingState(id=STATE_ROW_ID, heat_on=False)
        session.add(row)
    return row


@dataclass(frozen=True)
class HeatingStatus:
    decision: HeatingDecision
    thermostat: ThermostatState
    entity_id: str
    override: Override | None
    last_write_at: datetime | None
    last_written_setpoint_c: float | None
    last_error: str | None
    would_write: bool  # control mode would (or did) push a new setpoint now


class HeatingController:
    def __init__(self, ha_client, interval_s: int = 60) -> None:
        self.ha_client = ha_client
        self.interval_s = interval_s
        self.latest: HeatingStatus | None = None
        self._last_error: str | None = None
        self._task: asyncio.Task[None] | None = None
        self._stop = asyncio.Event()
        self._lock = asyncio.Lock()

    async def start(self) -> None:
        self._stop.clear()
        self._task = asyncio.create_task(self._loop(), name="heating")
        log.info("[heating] controller started (interval=%ss)", self.interval_s)

    async def stop(self) -> None:
        self._stop.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass

    async def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("[heating] tick failed")
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self.interval_s)
            except TimeoutError:
                pass

    def _evaluate(self, session: Session, now: datetime) -> tuple[HeatingDecision, ThermostatState, Override | None, HeatingState]:
        cfg = load_config()
        settings = get_settings()
        readings = _build_sensor_source(session, self.ha_client, settings).latest()
        thermostat = read_thermostat(self.ha_client, settings.ha_heating_entity)
        override = get_override(session, now)
        state = _state_row(session)
        prior = PriorState(heat_on=bool(state.heat_on), changed_at=_aware(state.changed_at))
        decision = decide_heating(
            cfg.heating, cfg.location.timezone, now, readings, thermostat, override, prior
        )
        return decision, thermostat, override, state

    def _needs_write(
        self, decision: HeatingDecision, thermostat: ThermostatState, state: HeatingState, now: datetime
    ) -> bool:
        if decision.mode != "control" or not thermostat.available:
            return False
        if (
            thermostat.setpoint_c is not None
            and abs(thermostat.setpoint_c - decision.desired_setpoint_c) < 0.05
        ):
            return False
        cfg = load_config()
        last = _aware(state.last_write_at)
        interval = timedelta(minutes=cfg.heating.min_write_interval_minutes)
        return last is None or now - last >= interval

    def peek(self, session: Session, now: datetime | None = None) -> HeatingStatus:
        """Evaluate without persisting state or writing to HA."""
        now = now or datetime.now(tz=UTC)
        decision, thermostat, override, state = self._evaluate(session, now)
        status = HeatingStatus(
            decision=decision,
            thermostat=thermostat,
            entity_id=get_settings().ha_heating_entity,
            override=override,
            last_write_at=_aware(state.last_write_at),
            last_written_setpoint_c=state.last_written_setpoint_c,
            last_error=self._last_error,
            would_write=self._needs_write(decision, thermostat, state, now),
        )
        session.rollback()  # discard the implicit state row if it was new
        return status

    async def tick(self, now: datetime | None = None) -> HeatingStatus:
        async with self._lock:
            now = now or datetime.now(tz=UTC)
            with session_scope() as session:
                decision, thermostat, override, state = self._evaluate(session, now)

                # Remember on/off transitions (advise mode too, so its
                # min-run-time behaviour matches what control would do).
                if decision.heat_on is not None and decision.heat_on != bool(state.heat_on):
                    state.heat_on = decision.heat_on
                    state.changed_at = now
                elif state.changed_at is None and decision.heat_on is not None:
                    state.changed_at = now

                would_write = self._needs_write(decision, thermostat, state, now)
                if would_write:
                    entity = get_settings().ha_heating_entity
                    try:
                        await self.ha_client.call_service(
                            "climate",
                            "set_temperature",
                            {"entity_id": entity, "temperature": decision.desired_setpoint_c},
                        )
                        state.last_write_at = now
                        state.last_written_setpoint_c = decision.desired_setpoint_c
                        self._last_error = None
                        log.info(
                            "[heating] set %s to %.1f°C (%s)",
                            entity,
                            decision.desired_setpoint_c,
                            "heat" if decision.heat_on else "failsafe" if decision.heat_on is None else "idle",
                        )
                    except Exception as e:
                        # Still stamp the attempt so a failing cloud isn't retried every tick.
                        state.last_write_at = now
                        self._last_error = f"{type(e).__name__}: {e}"
                        log.warning("[heating] set_temperature failed: %s", self._last_error)
                session.commit()

                self.latest = HeatingStatus(
                    decision=decision,
                    thermostat=thermostat,
                    entity_id=get_settings().ha_heating_entity,
                    override=override,
                    last_write_at=_aware(state.last_write_at),
                    last_written_setpoint_c=state.last_written_setpoint_c,
                    last_error=self._last_error,
                    would_write=would_write,
                )
                return self.latest
