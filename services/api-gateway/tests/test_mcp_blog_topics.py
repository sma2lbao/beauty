"""博客 MCP 专题工具:list/get/create/update 与文章 topic 字段透传。"""

from __future__ import annotations

import json

import httpx
import pytest
from api_gateway.main import create_app
from fastapi.testclient import TestClient

from tests.conftest import settings

PROTOCOL_HEADER = "MCP-Protocol-Version"
STATELESS = "2026-07-28"
SCOPES = ["mcp:tools:read", "mcp:tools:call", "artifacts:read"]
API_KEYS = {
    "bm_live_writer": ("writer-account", SCOPES, "admin"),
    "bm_live_reader": ("reader-account", SCOPES, "user"),
}

TOPIC = {
    "slug": "fastapi",
    "title": "FastAPI 精读",
    "subtitle": "从入门到进阶",
    "description": "逐章精读 FastAPI 官方文档。",
    "status": "ongoing",
    "kind": "translation",
    "lang": "python",
    "coverUrl": None,
    "postCount": 2,
    "latestDate": "2026-12-01",
    "source": {
        "title": "FastAPI Documentation",
        "url": "https://fastapi.tiangolo.com/",
        "license": "MIT",
        "licenseUrl": "https://github.com/fastapi/fastapi/blob/master/LICENSE",
    },
    "intro": "## 导读",
    "parts": [{"name": "教程", "posts": []}],
}

CALLS: list[dict] = []


def mcp_handler(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if path == "/v1/api-keys/verify":
        entry = API_KEYS.get(json.loads(request.content).get("key"))
        if entry is None:
            return httpx.Response(401, json={"code": "account.key_invalid"})
        account_id, scopes, role = entry
        return httpx.Response(
            200,
            json={
                "account_id": account_id,
                "api_key_id": "key-1",
                "scopes": scopes,
                "role": role,
            },
        )
    if path == "/v1/blog/topics":
        CALLS.append({"path": path, "query": dict(request.url.params)})
        return httpx.Response(200, json=[TOPIC])
    if path == "/v1/blog/topics/fastapi":
        return httpx.Response(200, json=TOPIC)
    if path == "/v1/blog/posts":
        CALLS.append({"path": path, "query": dict(request.url.params)})
        return httpx.Response(200, json=[])
    if path.startswith("/v1/blog/admin/"):
        if request.headers.get("x-internal-secret") != "blog-secret":
            return httpx.Response(401, json={"code": "blog.admin_forbidden"})
        body = json.loads(request.content) if request.content else {}
        CALLS.append({"path": path, "method": request.method, "body": body})
        return httpx.Response(
            200,
            json={
                "path": path,
                "method": request.method,
                "body": body,
                "account_id": request.headers.get("x-account-id"),
            },
        )
    return httpx.Response(404, json={"code": "not_found"})


@pytest.fixture(autouse=True)
def _reset_calls() -> None:
    CALLS.clear()


@pytest.fixture()
def client() -> TestClient:
    app = create_app(
        settings(
            blog_base_url="http://blog",
            blog_internal_secret="blog-secret",
        ),
        transport=httpx.MockTransport(mcp_handler),
    )
    with TestClient(app) as test_client:
        yield test_client


def rpc(
    client: TestClient,
    method: str,
    params: dict | None = None,
    *,
    key: str | None = "bm_live_reader",
) -> httpx.Response:
    headers = {"X-API-Key": key} if key else {}
    headers[PROTOCOL_HEADER] = STATELESS
    return client.post(
        "/api/mcp/blog",
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": method,
            "params": params or {},
        },
        headers=headers,
    )


def call(client: TestClient, name: str, key: str = "bm_live_reader", **arguments):
    return rpc(
        client,
        "tools/call",
        {"name": f"mcp__blog__{name}", "arguments": arguments},
        key=key,
    )


def payload(response: httpx.Response) -> dict:
    assert response.status_code == 200, response.text
    return response.json()["result"]


def text(response: httpx.Response) -> str:
    return payload(response)["content"][0]["text"]


def test_read_topic_tools(client: TestClient) -> None:
    listing = json.loads(text(call(client, "list_topics")))
    assert listing[0]["slug"] == "fastapi"
    assert listing[0]["postCount"] == 2

    topic = json.loads(text(call(client, "get_topic", slug="fastapi")))
    assert topic["intro"] == "## 导读"
    assert topic["parts"][0]["name"] == "教程"

    json.loads(text(call(client, "list_posts", topic="fastapi", limit=5)))
    assert CALLS[-1]["query"]["topic"] == "fastapi"


def test_create_topic_requires_admin(client: TestClient) -> None:
    denied = call(
        client,
        "create_topic",
        key="bm_live_reader",
        slug="fastapi",
        title="FastAPI 精读",
        description="逐章精读。",
    )
    assert denied.status_code == 200
    assert denied.json()["error"]["code"] == -32000
    assert "仅管理员" in denied.json()["error"]["message"]

    created = call(
        client,
        "create_topic",
        key="bm_live_writer",
        slug="fastapi",
        title="FastAPI 精读",
        description="逐章精读。",
        kind="translation",
        lang="python",
        cover_key="media/" + "a" * 32 + ".png",
        source={"title": "FastAPI", "license": "MIT"},
    )
    assert created.status_code == 200
    body = json.loads(text(created))["body"]
    assert body["slug"] == "fastapi"
    assert body["kind"] == "translation"
    assert body["cover_key"].startswith("media/")
    assert body["source"]["license"] == "MIT"


def test_update_topic_requires_expected_version(client: TestClient) -> None:
    missing = call(
        client, "update_topic", key="bm_live_writer", slug="fastapi", title="新标题"
    )
    assert payload(missing)["isError"] is True
    assert "expected_version" in text(missing)

    updated = call(
        client,
        "update_topic",
        key="bm_live_writer",
        slug="fastapi",
        expected_version=2,
        status="completed",
    )
    assert updated.status_code == 200
    result = json.loads(text(updated))
    assert result["method"] == "PATCH"
    assert result["path"] == "/v1/blog/admin/topics/fastapi"
    assert result["body"]["expected_version"] == 2
    assert result["body"]["status"] == "completed"


def test_create_post_maps_topic_fields(client: TestClient) -> None:
    response = call(
        client,
        "create_post",
        key="bm_live_writer",
        slug="chapter-1",
        title="路径参数",
        description="从 URL 取变量。",
        date="2026-12-01",
        tags=["fastapi"],
        content="# 正文",
        topic="fastapi",
        topicOrder=1,
        topicPart="教程",
        sourceUrl="https://fastapi.tiangolo.com/tutorial/path-params/",
    )
    assert response.status_code == 200
    body = json.loads(text(response))["body"]
    assert body["topic"] == "fastapi"
    assert body["topic_order"] == 1
    assert body["topic_part"] == "教程"
    assert body["source_url"].startswith("https://fastapi.tiangolo.com/")


def test_guide_covers_topics(client: TestClient) -> None:
    guide = text(call(client, "guide"))
    assert "专题" in guide
    assert "topic_order" in guide
    assert "import-topic" in guide
