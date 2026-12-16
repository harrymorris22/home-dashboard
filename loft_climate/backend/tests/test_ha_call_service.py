from __future__ import annotations

import json

import httpx
import pytest
import respx

from app.sensors.homeassistant import HAClient


@pytest.mark.asyncio
async def test_call_service_posts_json_with_bearer():
    client = HAClient("http://ha.test:8123/", "tok")
    seen = {}

    def _handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("authorization")
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json=[])

    with respx.mock:
        respx.post("http://ha.test:8123/api/services/climate/set_temperature").mock(
            side_effect=_handler
        )
        await client.call_service(
            "climate", "set_temperature", {"entity_id": "climate.x", "temperature": 28.0}
        )

    assert seen["url"] == "http://ha.test:8123/api/services/climate/set_temperature"
    assert seen["auth"] == "Bearer tok"
    assert seen["body"] == {"entity_id": "climate.x", "temperature": 28.0}


@pytest.mark.asyncio
async def test_call_service_raises_on_error_status():
    client = HAClient("http://ha.test:8123", "tok")
    with respx.mock:
        respx.post("http://ha.test:8123/api/services/climate/set_temperature").mock(
            return_value=httpx.Response(400)
        )
        with pytest.raises(httpx.HTTPStatusError):
            await client.call_service("climate", "set_temperature", {})
