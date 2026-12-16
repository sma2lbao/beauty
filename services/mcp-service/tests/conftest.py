"""mcp-service 测试装配：MockTransport 模拟 account/blog，零网络。"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from mcp_service.core.config import Settings
from mcp_service.main import create_app


def make_settings() -> Settings:
    return Settings(
        _env_file=None,
        account_base_url="http://account",
        account_internal_secret="account-secret",
        account_issuer_url="http://auth",
        blog_base_url="http://blog",
        blog_internal_secret="blog-secret",
        public_mcp_base_url="http://testserver/api/mcp",
    )


class Upstream:
    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if path == "/v1/api-keys/verify":
            key = json.loads(request.content or b"{}").get("key", "")
            if key == "bm_live_reader":
                return _key("reader", ["mcp:tools:read"], "user")
            if key == "bm_live_admin":
                return _key("admin", ["mcp:tools:read", "mcp:tools:call"], "admin")
            if key == "bm_live_writer":
                return _key("writer", ["mcp:tools:call"], "admin")
            return httpx.Response(401, json={"code": "account.invalid_key"})
        if path == "/v1/oauth/introspect":
            token = json.loads(request.content or b"{}").get("token", "")
            if token == "oauth-reader":
                return httpx.Response(
                    200,
                    json={
                        "active": True,
                        "account_id": "a-oauth",
                        "client_id": "client-1",
                        "scope": "mcp:tools:read",
                        "role": "user",
                        "exp": 4102444800,
                    },
                )
            return httpx.Response(200, json={"active": False})
        if path == "/v1/blog/posts":
            return httpx.Response(200, json={"items": [{"slug": "hello"}], "query": {}})
        if path == "/v1/blog/posts/hello":
            return httpx.Response(200, json={"slug": "hello", "content": "# hi"})
        if path == "/v1/blog/posts/missing":
            return httpx.Response(
                404,
                json={
                    "code": "blog.post_not_found",
                    "message": "文章不存在",
                    "details": {},
                },
            )
        if path == "/v1/blog/tags":
            return httpx.Response(200, json=["ts"])
        if path == "/v1/blog/series":
            return httpx.Response(200, json=[{"name": "agent"}])
        if path == "/v1/blog/archive":
            return httpx.Response(200, json=[{"year": 2026}])
        if path == "/v1/blog/topics":
            return httpx.Response(200, json={"items": [{"slug": "topic-1"}]})
        if path == "/v1/blog/admin/posts" and request.method == "POST":
            return httpx.Response(200, json={"slug": "new", "version": 1})
        if path == "/v1/blog/admin/posts/hello" and request.method == "PATCH":
            return httpx.Response(
                409,
                json={
                    "code": "blog.version_conflict",
                    "message": "版本冲突",
                    "details": {"current_version": 7},
                },
            )
        if path == "/v1/blog/admin/posts/hello/revisions":
            return httpx.Response(200, json={"items": [{"version": 7}]})
        if path == "/v1/blog/admin/media" and request.method == "POST":
            return httpx.Response(
                200, json={"url": "https://cdn.example/a.png", "markdown": "![a](a)"}
            )
        if path == "/v1/blog/admin/posts/hello/delete":
            return httpx.Response(200, json={"deleted": True, "version": 8})
        return httpx.Response(404, json={"message": "not found"})


def _key(key_id: str, scopes: list[str], role: str) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "account_id": "a1",
            "api_key_id": key_id,
            "scopes": scopes,
            "role": role,
        },
    )


@pytest.fixture()
def upstream() -> Upstream:
    return Upstream()


@pytest.fixture()
def app(upstream: Upstream) -> Any:
    return create_app(make_settings(), transport=httpx.MockTransport(upstream))
