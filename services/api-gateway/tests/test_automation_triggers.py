"""公开自动化 API 触发入口:不要求会话 Cookie,原样透传 trigger token 与幂等键。"""

from __future__ import annotations

import httpx
from api_gateway.main import create_app
from fastapi.testclient import TestClient

from tests.conftest import settings


def _client(handler, **overrides) -> TestClient:
    app = create_app(
        settings(runtime_base_url="http://runtime", **overrides),
        transport=httpx.MockTransport(handler),
    )
    return TestClient(app)


def test_fire_is_public_and_forwards_authorization_and_idempotency_key() -> None:
    seen: list[tuple[str, str, str, bytes]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(
            (
                str(request.url),
                request.headers.get("authorization", ""),
                request.headers.get("idempotency-key", ""),
                request.content,
            )
        )
        return httpx.Response(202, json={"event_id": "e1", "duplicate": False})

    with _client(handler) as client:
        response = client.post(
            "/api/v1/automation-triggers/tr1/fire",
            content=b'{"task":"x"}',
            headers={
                "Authorization": "Bearer atr_secret",
                "Idempotency-Key": "k1",
                "Content-Type": "application/json",
            },
        )

    assert response.status_code == 202
    assert response.json() == {"event_id": "e1", "duplicate": False}
    assert seen == [
        (
            "http://runtime/api/v1/automation-triggers/tr1/fire",
            "Bearer atr_secret",
            "k1",
            b'{"task":"x"}',
        )
    ]


def test_fire_passes_upstream_error_through() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            409,
            json={"code": "automation.idempotency_conflict", "message": "冲突"},
        )

    with _client(handler) as client:
        response = client.post(
            "/api/v1/automation-triggers/tr1/fire",
            json={"task": "x"},
            headers={
                "Authorization": "Bearer atr_secret",
                "Idempotency-Key": "k1",
            },
        )

    assert response.status_code == 409
    assert response.json()["code"] == "automation.idempotency_conflict"
