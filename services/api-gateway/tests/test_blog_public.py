"""博客公开只读代理:/api/blog/* 匿名转发到 blog-service。

覆盖点:匿名可读、只转发 GET/HEAD、admin/穿越路径 404、304/ETag/Cache-Control
透传、图片/预览链接、以及独立限流桶(博客流量不占登录用户额度)。
"""

from __future__ import annotations

import httpx
import pytest
import structlog
from api_gateway.api.blog_public import resolve_blog_upstream
from api_gateway.api.blog_routes import blog_route_template
from api_gateway.main import create_app
from common.metrics import http_requests_total, http_upstream_requests_total
from fastapi.testclient import TestClient
from structlog.testing import capture_logs

from tests.conftest import handler, login, settings


class DenyAll:
    def __init__(self) -> None:
        self.keys: list[str] = []
        self.closed = False

    async def allow(self, key: str) -> bool:
        self.keys.append(key)
        return False

    async def aclose(self) -> None:
        self.closed = True


class AllowAll:
    def __init__(self) -> None:
        self.keys: list[str] = []

    async def allow(self, key: str) -> bool:
        self.keys.append(key)
        return True

    async def aclose(self) -> None:
        pass


def blog_settings() -> dict:
    return {"blog_base_url": "http://blog"}


@pytest.mark.parametrize("client", [blog_settings()], indirect=True)
def test_anonymous_read_without_authorization(client: TestClient) -> None:
    response = client.get("/api/blog/posts")
    assert response.status_code == 200
    assert response.json() == {"items": [{"slug": "hello"}], "query": {}}
    assert "authorization" not in {k.lower() for k in response.request.headers}


@pytest.mark.parametrize("client", [blog_settings()], indirect=True)
def test_query_params_and_cache_headers_pass_through(client: TestClient) -> None:
    response = client.get("/api/blog/posts?tag=ts&limit=5")
    assert response.status_code == 200
    assert response.json()["query"] == {"tag": "ts", "limit": "5"}
    assert response.headers["etag"] == '"v1"'
    assert response.headers["cache-control"] == "public, max-age=60"


@pytest.mark.parametrize("client", [blog_settings()], indirect=True)
def test_detail_and_conditional_304(client: TestClient) -> None:
    assert client.get("/api/blog/posts/hello").json() == {"slug": "hello"}
    conditional = client.get("/api/blog/posts/hello", headers={"If-None-Match": '"v1"'})
    assert conditional.status_code == 304
    assert conditional.content == b""


@pytest.mark.parametrize("client", [blog_settings()], indirect=True)
def test_head_is_allowed(client: TestClient) -> None:
    response = client.head("/api/blog/posts")
    assert response.status_code == 200
    assert response.content == b""


@pytest.mark.parametrize("client", [blog_settings()], indirect=True)
@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE", "OPTIONS"])
def test_write_methods_are_405(client: TestClient, method: str) -> None:
    response = client.request(method, "/api/blog/posts", json={})
    assert response.status_code == 405
    assert response.headers["allow"] == "GET, HEAD"
    assert response.json()["code"] == "api_gateway.method_not_allowed"


@pytest.mark.parametrize("client", [blog_settings()], indirect=True)
@pytest.mark.parametrize(
    "path",
    [
        "/api/blog/admin/posts",
        "/api/blog/posts/admin/x",
        "/api/blog/unknown",
        "/api/blog/posts/admin",
    ],
)
def test_admin_and_unknown_paths_are_404(client: TestClient, path: str) -> None:
    response = client.get(path)
    assert response.status_code == 404
    assert response.json()["code"] == "api_gateway.route_not_found"


@pytest.mark.parametrize("client", [blog_settings()], indirect=True)
def test_feed_is_forwarded_as_rss(client: TestClient) -> None:
    response = client.get("/api/blog/feed.xml")
    assert response.status_code == 200
    assert response.text == "<rss/>"
    assert response.headers["content-type"].startswith("application/rss+xml")


@pytest.mark.parametrize("client", [blog_settings()], indirect=True)
def test_media_and_preview_are_forwarded(client: TestClient) -> None:
    key = "media/" + "a" * 32 + ".png"
    image = client.get("/api/blog/media/" + key)
    assert image.status_code == 200
    assert image.content == b"\x89PNG\r\n\x1a\n"
    assert image.headers["content-type"] == "image/png"
    assert image.headers["cache-control"] == "public, max-age=31536000, immutable"

    anonymous_preview = client.get("/api/blog/preview/posts/hello?token=1.abc")
    assert anonymous_preview.status_code == 401
    assert anonymous_preview.json()["code"] == "auth.session_missing"

    login(client)
    preview = client.get("/api/blog/preview/posts/hello?token=1.abc")
    assert preview.status_code == 200
    assert preview.json()["query"] == {"token": "1.abc"}


def test_resolve_blog_upstream_whitelist_and_encoding() -> None:
    s = settings(**blog_settings())
    assert resolve_blog_upstream(s, "feed.xml").url == "http://blog/v1/blog/feed.xml"
    assert resolve_blog_upstream(s, "posts").url == "http://blog/v1/blog/posts"
    assert (
        resolve_blog_upstream(s, "posts/hello").url == "http://blog/v1/blog/posts/hello"
    )
    assert (
        resolve_blog_upstream(s, "tags/中文").url
        == "http://blog/v1/blog/tags/%E4%B8%AD%E6%96%87"
    )
    assert resolve_blog_upstream(s, "admin/posts") is None
    assert resolve_blog_upstream(s, "posts/admin") is None
    assert (
        resolve_blog_upstream(s, "media/media/" + "a" * 32 + ".png").url
        == "http://blog/v1/blog/media/media/" + "a" * 32 + ".png"
    )
    assert (
        resolve_blog_upstream(s, "preview/posts/hello").url
        == "http://blog/v1/blog/preview/posts/hello"
    )
    assert resolve_blog_upstream(s, "topics").url == "http://blog/v1/blog/topics"
    assert (
        resolve_blog_upstream(s, "topics/fastapi").url
        == "http://blog/v1/blog/topics/fastapi"
    )
    assert resolve_blog_upstream(s, "posts/../admin") is None
    assert resolve_blog_upstream(s, "posts//hello") is None
    assert resolve_blog_upstream(s, "unknown") is None


def test_blog_has_separate_rate_limit_bucket() -> None:
    user_limiter = DenyAll()
    blog_limiter = AllowAll()
    app = create_app(
        settings(**blog_settings()),
        transport=httpx.MockTransport(handler),
        rate_limiter=user_limiter,
        blog_rate_limiter=blog_limiter,
    )
    with TestClient(app) as client:
        assert client.get("/api/blog/posts").status_code == 200
        limited = client.get("/api/v1/runs")
        assert limited.status_code == 429
    assert blog_limiter.keys == ["testclient:blog"]
    assert user_limiter.keys == ["testclient:/api/v1/runs"]


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("feed.xml", "/api/blog/feed.xml"),
        ("posts", "/api/blog/posts"),
        ("posts/advanced-async-tests", "/api/blog/posts/{slug}"),
        (
            "posts/advanced-additional-responses/adjacent",
            "/api/blog/posts/{slug}/adjacent",
        ),
        ("tags", "/api/blog/tags"),
        ("tags/认证/posts", "/api/blog/tags/{tag}/posts"),
        ("series", "/api/blog/series"),
        ("series/学习笔记/posts", "/api/blog/series/{name}/posts"),
        ("topics", "/api/blog/topics"),
        ("topics/langgraph", "/api/blog/topics/{slug}"),
        ("topics/langgraph/posts", "/api/blog/topics/{slug}/posts"),
        ("archive", "/api/blog/archive"),
        ("media/media/" + "a" * 32 + ".png", "/api/blog/media/{key}"),
        ("media/2026/01/cover.png", "/api/blog/media/{key}"),
        ("preview/posts/draft-one", "/api/blog/preview/posts/{slug}"),
        ("posts/hello/extra", "/api/blog/_unmatched"),
        ("posts/hello/adjacent/extra", "/api/blog/_unmatched"),
        ("tags/认证", "/api/blog/_unmatched"),
        ("series/学习笔记", "/api/blog/_unmatched"),
        ("topics/langgraph/extra", "/api/blog/_unmatched"),
        ("unknown", "/api/blog/_unmatched"),
        ("posts/../admin", "/api/blog/_unmatched"),
    ],
)
def test_blog_route_template_is_low_cardinality(path: str, expected: str) -> None:
    assert blog_route_template(path) == expected


@pytest.mark.parametrize("client", [blog_settings()], indirect=True)
def test_blog_route_metrics_and_logs_use_template_not_slug(
    client: TestClient,
) -> None:
    route = "/api/blog/posts/{slug}"
    raw_route = "/api/blog/posts/advanced-async-tests"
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
def test_blog_chinese_tag_route_is_normalized(client: TestClient) -> None:
    with capture_logs(processors=[structlog.contextvars.merge_contextvars]) as logs:
        response = client.get("/api/blog/tags/%E8%AE%A4%E8%AF%81/posts")
    assert response.status_code == 404
    access = [entry for entry in logs if entry["event"] == "http_request"]
    assert access[-1]["route"] == "/api/blog/tags/{tag}/posts"
    assert all(entry.get("route") != "/api/blog/tags/认证/posts" for entry in logs)
