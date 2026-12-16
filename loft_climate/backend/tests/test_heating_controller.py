"""HeatingController: advise never writes; control writes only on change and
respects the write rate-limit; state survives across ticks via the DB."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app.config.loader import load_config, save_config
from app.db.models import HeatingState, Reading
from app.db.session import session_scope
from app.heating.controller import HeatingController
from app.settings import get_settings

ENTITY = "climate.salus_it500"
# Wednesday 23:00 London → default config's Night block (bedroom, 19°C).
NOW = datetime(2026, 12, 16, 23, 0, tzinfo=UTC)


class FakeHA:
    def __init__(self, setpoint=7.0, current=18.0, fail=False):
        self.calls: list[tuple[str, str, dict]] = []
        self.setpoint = setpoint
        self.current = current
        self.fail = fail

    def get_state(self, entity_id):
        if entity_id != ENTITY:
            return None
        return {
            "entity_id": ENTITY,
            "state": "heat",
            "attributes": {"current_temperature": self.current, "temperature": self.setpoint},
        }

    async def call_service(self, domain, service, data):
        if self.fail:
            raise httpx.ConnectError("salus down")
        self.calls.append((domain, service, data))
        self.setpoint = data["temperature"]


@pytest.fixture(autouse=True)
def _entity(monkeypatch):
    monkeypatch.setattr(get_settings(), "ha_heating_entity", ENTITY)
    monkeypatch.setattr(get_settings(), "ha_entity_map", {})


def _mode(mode: str):
    cfg = load_config()
    cfg.heating.mode = mode
    save_config(cfg)


def _bedroom(temp: float, at: datetime = NOW):
    with session_scope() as s:
        s.add(Reading(ts=at - timedelta(minutes=1), zone="bedroom", temp_c=temp, source="ha"))
        s.commit()


@pytest.mark.asyncio
async def test_advise_mode_never_writes():
    _mode("advise")
    _bedroom(17.0)
    ha = FakeHA()
    status = await HeatingController(ha).tick(NOW)
    assert status.decision.heat_on is True
    assert status.decision.sources_used == ["bedroom"]
    assert status.would_write is False
    assert ha.calls == []
    # On/off memory is still tracked in advise mode.
    with session_scope() as s:
        assert s.get(HeatingState, 1).heat_on is True


@pytest.mark.asyncio
async def test_control_writes_once_then_not_again_while_unchanged():
    _mode("control")
    _bedroom(17.0)
    ha = FakeHA(setpoint=7.0)
    c = HeatingController(ha)
    await c.tick(NOW)
    assert ha.calls == [("climate", "set_temperature", {"entity_id": ENTITY, "temperature": 28.0})]
    await c.tick(NOW + timedelta(minutes=1))
    assert len(ha.calls) == 1  # iT500 already at 28


@pytest.mark.asyncio
async def test_control_respects_min_write_interval():
    _mode("control")
    _bedroom(17.0)
    ha = FakeHA(setpoint=7.0)
    c = HeatingController(ha)
    await c.tick(NOW)
    # Someone changes the iT500 by hand; we want it back at 28 but must wait.
    ha.setpoint = 15.0
    await c.tick(NOW + timedelta(minutes=2))
    assert len(ha.calls) == 1
    await c.tick(NOW + timedelta(minutes=6))
    assert len(ha.calls) == 2


@pytest.mark.asyncio
async def test_write_failure_recorded_and_not_retried_immediately():
    _mode("control")
    _bedroom(17.0)
    ha = FakeHA(fail=True)
    c = HeatingController(ha)
    status = await c.tick(NOW)
    assert status.last_error and "salus down" in status.last_error
    ha.fail = False
    await c.tick(NOW + timedelta(minutes=1))
    assert ha.calls == []
    await c.tick(NOW + timedelta(minutes=6))
    assert len(ha.calls) == 1


@pytest.mark.asyncio
async def test_unavailable_thermostat_never_written():
    _mode("control")
    _bedroom(17.0)
    ha = FakeHA()
    ha.get_state = lambda _eid: {"state": "unavailable", "attributes": {}}
    status = await HeatingController(ha).tick(NOW)
    assert status.thermostat.available is False
    assert ha.calls == []


@pytest.mark.asyncio
async def test_min_run_time_survives_restart():
    _mode("control")
    _bedroom(17.0)
    await HeatingController(FakeHA()).tick(NOW)
    # New controller (restart) 3 min later, room now warm: must hold on.
    _bedroom(22.0, at=NOW + timedelta(minutes=3))
    status = await HeatingController(FakeHA(setpoint=28.0)).tick(NOW + timedelta(minutes=3))
    assert status.decision.heat_on is True
