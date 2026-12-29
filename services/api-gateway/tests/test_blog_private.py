"""登录后博客只读代理:未登录 401、登录转发、强制私有缓存头。"""

from __future__ import annotations

import pytest
import structlog
from api_gateway.api.blog_private import resolve_blog_private_upstream
from api_gateway.api.blog_routes import blog_route_template
from common.metrics import http_requests_total, http_upstream_requests_total
from fastapi.testclient import TestClient
from structlog.testing import capture_logs

from tests.conftest import login, settings


def blog_settings() -> dict:
    return {"blog_base_url": "http://blog"}


@pytest.mark.parametrize("client", [blog_settings()], indirect=True)
def test_private_posts_require_login(client: TestClient) -> None:
    response = client.get("/api/blog/private/posts")
    assert response.status_code == 401
    assert response.json()["code"] == "auth.session_missing"


@pytest.mark.parametrize("client", [blog_settings()], indirect=True)
def test_private_posts_forward_internal_identity_and_private_cache(
    client: TestClient,
) -> None:
    login(client)
    response = client.get("/api/blog/private/posts")
    assert response.status_code == 200
    assert response.json() == [{"slug": "private-hello"}]
    assert response.headers["cache-control"] == "private, no-store"
    assert response.headers["x-robots-tag"] == "noindex"
    # 上游的公共缓存头不得透传到登录后响应
    assert "etag" not in response.headers


@pytest.mark.parametrize("client", [blog_settings()], indirect=True)
def test_private_media_and_feed(client: TestClient) -> None:
    login(client)
    key = "media/" + "a" * 32 + ".png"
    image = client.get("/api/blog/private/media/" + key)
    assert image.status_code == 200
    assert image.headers["content-type"] == "image/png"
    assert image.headers["cache-control"] == "private, no-store"
    feed = client.get("/api/blog/private/feed.xml")
    assert feed.status_code == 200
    assert feed.headers["cache-control"] == "private, no-store"


@pytest.mark.parametrize("client", [blog_settings()], indirect=True)
def test_private_rejects_admin_and_unknown_paths(client: TestClient) -> None:
    login(client)
    for path in (
        "/api/blog/private/admin/posts",
        "/api/blog/private/unknown",
        "/api/blog/private/posts/../admin",
    ):
        response = client.get(path)
        assert response.status_code == 404
        assert response.json()["code"] == "api_gateway.route_not_found"


@pytest.mark.parametrize("client", [blog_settings()], indirect=True)
def test_private_write_methods_are_405_after_login(client: TestClient) -> None:
    login(client)
    response = client.post("/api/blog/private/posts", json={})
    assert response.status_code == 405
    assert response.headers["allow"] == "GET, HEAD"


def test_resolve_private_upstream_whitelist() -> None:
    s = settings(**blog_settings())
    assert (
        resolve_blog_private_upstream(s, "posts").url
        == "http://blog/v1/blog/private/posts"
    )
    assert (
        resolve_blog_private_upstream(s, "topics/中文").url
        == "http://blog/v1/blog/private/topics/%E4%B8%AD%E6%96%87"
    )
    assert (
        resolve_blog_private_upstream(s, "feed.xml").url
        == "http://blog/v1/blog/private/feed.xml"
    )
    assert resolve_blog_private_upstream(s, "admin/posts") is None
    assert resolve_blog_private_upstream(s, "posts/admin") is None
    assert resolve_blog_private_upstream(s, "unknown") is None


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("feed.xml", "/api/blog/private/feed.xml"),
        ("posts", "/api/blog/private/posts"),
        ("posts/advanced-async-tests", "/api/blog/private/posts/{slug}"),
        (
            "posts/advanced-additional-responses/adjacent",
            "/api/blog/private/posts/{slug}/adjacent",
        ),
        ("tags", "/api/blog/private/tags"),
        ("tags/认证/posts", "/api/blog/private/tags/{tag}/posts"),
        ("series", "/api/blog/private/series"),
        ("series/学习笔记/posts", "/api/blog/private/series/{name}/posts"),
        ("topics", "/api/blog/private/topics"),
        ("topics/langgraph", "/api/blog/private/topics/{slug}"),
        ("topics/langgraph/posts", "/api/blog/private/topics/{slug}/posts"),
        ("archive", "/api/blog/private/archive"),
        ("media/media/" + "a" * 32 + ".png", "/api/blog/private/media/{key}"),
        ("media/2026/01/cover.png", "/api/blog/private/media/{key}"),
        ("preview/posts/draft-one", "/api/blog/private/_unmatched"),
        ("posts/hello/extra", "/api/blog/private/_unmatched"),
        ("tags/认证", "/api/blog/private/_unmatched"),
        ("unknown", "/api/blog/private/_unmatched"),
        ("posts/../admin", "/api/blog/private/_unmatched"),
    ],
)
def test_private_blog_route_template_is_low_cardinality(
    path: str, expected: str
) -> None:
    assert blog_route_template(path, private=True) == expected


@pytest.mark.parametrize("client", [blog_settings()], indirect=True)
def test_private_route_metrics_and_logs_use_template_not_slug(
    client: TestClient,
) -> None:
    login(client)
    route = "/api/blog/private/posts/{slug}"
    raw_route = "/api/blog/private/posts/advanced-async-tests"
    before_request = http_requests_total.labels(
        service="api-gateway", method="GET", route=route, status="404"
    )._value.get()  # type: ignore[attr-defined]
    before_upstream = http_upstream_requests_total.labels(
        service="api-gateway", upstream="blog", route=route, status="404"
    )._value.get()  # type: ignore[attr-defined]
    with capture_logs(processors=[structlog.contextvars.merge_contextvars]) as logs:
        response = client.get(raw_route)
    assert response.status_code == 404
    assert (
        http_requests_total.labels(
            service="api-gateway", method="GET", route=route, status="404"
        )._value.get()
        == before_request + 1
    )  # type: ignore[attr-defined]
    assert (
        http_upstream_requests_total.labels(
            service="api-gateway", upstream="blog", route=route, status="404"
        )._value.get()
        == before_upstream + 1
    )  # type: ignore[attr-defined]
    access = [entry for entry in logs if entry["event"] == "http_request"]
    calls = [entry for entry in logs if entry["event"] == "proxy_call"]
    assert access[-1]["route"] == route
    assert calls[-1]["route"] == route
    assert all(entry.get("route") != raw_route for entry in logs)


@pytest.mark.parametrize("client", [blog_settings()], indirect=True)
def test_private_chinese_tag_route_is_normalized(client: TestClient) -> None:
    login(client)
    with capture_logs(processors=[structlog.contextvars.merge_contextvars]) as logs:
        response = client.get("/api/blog/private/tags/%E8%AE%A4%E8%AF%81/posts")
    assert response.status_code == 404
    access = [entry for entry in logs if entry["event"] == "http_request"]
    assert access[-1]["route"] == "/api/blog/private/tags/{tag}/posts"
    assert all(
        entry.get("route") != "/api/blog/private/tags/认证/posts" for entry in logs
    )
