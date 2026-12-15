"""登录后博客只读代理:未登录 401、登录转发、强制私有缓存头。"""

from __future__ import annotations

import pytest
from api_gateway.api.blog_private import resolve_blog_private_upstream
from fastapi.testclient import TestClient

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
