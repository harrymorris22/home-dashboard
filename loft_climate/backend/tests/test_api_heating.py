from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import create_app


def _client() -> TestClient:
    return TestClient(create_app())


def test_get_heating_shape_without_ha():
    body = _client().get("/api/heating").json()
    assert body["mode"] == "advise"
    assert body["thermostat"]["configured"] is False
    assert body["would_write"] is False
    assert body["block"]["label"] in ("Day", "Night")
    assert body["next_change"]["label"] in ("Day", "Night")
    # No readings in a fresh DB and no thermostat → fail-safe.
    assert body["failsafe"] is True
    assert isinstance(body["reasons"], list) and body["reasons"]


def test_override_create_and_cancel():
    c = _client()
    r = c.post("/api/heating/override", json={"target_c": 22.0, "hours": 1})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["override"]["target_c"] == 22.0
    assert body["target_c"] == 22.0
    assert c.get("/api/heating").json()["override"]["target_c"] == 22.0

    r = c.delete("/api/heating/override")
    assert r.status_code == 200
    assert r.json()["override"] is None


def test_override_validation():
    c = _client()
    assert c.post("/api/heating/override", json={"target_c": 40, "hours": 1}).status_code == 422
    assert c.post("/api/heating/override", json={"target_c": 20, "hours": 24}).status_code == 422


def test_schedule_edits_via_config_round_trip():
    c = _client()
    cfg = c.get("/api/config").json()
    cfg["heating"]["blocks"].append(
        {"label": "Lunch", "days": ["sat"], "start_local": "12:00", "target_c": 21,
         "sensors": ["mezzanine", "downstairs"], "combine": "coldest", "fallback": None}
    )
    r = c.put("/api/config", json=cfg)
    assert r.status_code == 200, r.text
    assert c.get("/api/config").json()["heating"]["blocks"][-1]["label"] == "Lunch"

    # Duplicate (day, start) rejected.
    cfg["heating"]["blocks"].append(dict(cfg["heating"]["blocks"][-1], label="Dup"))
    assert c.put("/api/config", json=cfg).status_code == 422
