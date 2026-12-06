from __future__ import annotations

from blog_service.main import create_app
from fastapi.testclient import TestClient

from tests.conftest import _settings


def test_outbox_dispatcher_starts_and_stops(tmp_path):
    settings = _settings(tmp_path, outbox_enabled=True)
    with TestClient(create_app(settings)) as client:
        assert client.get("/healthz").status_code == 200
        assert client.get("/v1/blog/posts").json() == []


def test_revalidate_consumer_wired(tmp_path):
    settings = _settings(
        tmp_path,
        outbox_enabled=True,
        revalidate_url="http://127.0.0.1:9/api/revalidate",
        revalidate_secret="s",
    )
    with TestClient(create_app(settings)) as client:
        assert client.get("/healthz").status_code == 200
