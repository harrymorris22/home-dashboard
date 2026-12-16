"""Heating status + manual boost.

The schedule itself is part of the config and is edited via PUT /api/config.
"""
from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from app.db.session import session_scope
from app.heating.controller import (
    HeatingController,
    HeatingStatus,
    clear_override,
    set_override,
)

router = APIRouter(prefix="/api/heating", tags=["heating"])


class OverrideIn(BaseModel):
    target_c: float = Field(ge=5.0, le=30.0)
    hours: float = Field(ge=0.5, le=12.0)


def _iso(d: datetime | None) -> str | None:
    return d.isoformat() if d is not None else None


def serialise_status(s: HeatingStatus) -> dict:
    d = s.decision
    t = s.thermostat
    return {
        "ts": _iso(d.ts),
        "mode": d.mode,
        "heat_on": d.heat_on,
        "desired_setpoint_c": d.desired_setpoint_c,
        "target_c": d.target_c,
        "measured_c": d.measured_c,
        "sources_used": d.sources_used,
        "used_fallback": d.used_fallback,
        "failsafe": d.failsafe,
        "block": (
            {
                "label": d.block_label,
                "sensors": d.block_sensors,
                "started_at": _iso(d.block_started_at),
            }
            if d.block_label is not None
            else None
        ),
        "next_change": (
            {
                "at": _iso(d.next_change_at),
                "label": d.next_change_label,
                "target_c": d.next_change_target_c,
            }
            if d.next_change_at is not None
            else None
        ),
        "override": (
            {"target_c": s.override.target_c, "expires_at": _iso(s.override.expires_at)}
            if s.override is not None
            else None
        ),
        "reasons": d.reasons,
        "thermostat": {
            "entity_id": s.entity_id or None,
            "configured": t.configured,
            "available": t.available,
            "current_c": t.current_c,
            "setpoint_c": t.setpoint_c,
            "hvac_mode": t.hvac_mode,
        },
        "would_write": s.would_write,
        "last_write_at": _iso(s.last_write_at),
        "last_written_setpoint_c": s.last_written_setpoint_c,
        "last_error": s.last_error,
    }


def _controller(request: Request) -> tuple[HeatingController, bool]:
    """The running controller, or a throwaway one (dry) when the lifespan
    didn't start it (tests, or a bare TestClient)."""
    c = getattr(request.app.state, "heating_controller", None)
    if c is not None:
        return c, True
    return HeatingController(getattr(request.app.state, "ha_client", None)), False


async def _fresh_status(request: Request) -> dict:
    controller, running = _controller(request)
    if running:
        return serialise_status(await controller.tick())
    with session_scope() as session:
        return serialise_status(controller.peek(session))


@router.get("")
async def get_heating(request: Request):
    controller, running = _controller(request)
    if running and controller.latest is not None:
        return serialise_status(controller.latest)
    with session_scope() as session:
        return serialise_status(controller.peek(session))


@router.post("/override")
async def post_override(payload: OverrideIn, request: Request):
    with session_scope() as session:
        set_override(session, payload.target_c, payload.hours, datetime.now(tz=UTC))
    return await _fresh_status(request)


@router.delete("/override")
async def delete_override(request: Request):
    with session_scope() as session:
        clear_override(session)
    return await _fresh_status(request)
