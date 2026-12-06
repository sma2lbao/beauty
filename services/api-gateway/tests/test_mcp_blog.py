"""博客 MCP:/api/mcp/blog 的 JSON-RPC 协议、工具面与鉴权。

覆盖点:双栈版本分流、account-service 认证(API Key/OAuth)、scope 校验、
管理员角色鉴权 fail closed、15 个工具目录(含 `guide` 操作指引)、工具参数透传与
业务错误的 isError 语义、资源读取、GET/DELETE 语义、8MB 请求体上限与单帧 SSE。
"""

from __future__ import annotations

import json

import httpx
import pytest
from api_gateway.main import create_app
from fastapi.testclient import TestClient

from tests.conftest import settings

PROTOCOL_HEADER = "MCP-Protocol-Version"
STATELESS = "2026-07-28"
LEGACY = "2025-03-26"

POST = {
    "slug": "hello",
    "frontmatter": {
        "title": "你好",
        "description": "第一篇",
        "date": "2026-01-01",
        "updated": None,
        "tags": ["ts"],
        "series": None,
        "seriesOrder": None,
        "draft": False,
        "lang": "mixed",
        "demo": None,
    },
    "readingMinutes": 3,
}

SCOPES = ["mcp:tools:read", "mcp:tools:call", "artifacts:read"]
API_KEYS = {
    "bm_live_writer": ("writer-account", SCOPES, "admin"),
    "bm_live_reader": ("reader-account", SCOPES, "user"),
    "bm_live_noscope": ("reader-account", [], "user"),
}


def mcp_handler(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if path == "/v1/api-keys/verify":
        body = json.loads(request.content)
        entry = API_KEYS.get(body.get("key"))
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
    if path == "/v1/oauth/introspect":
        body = json.loads(request.content)
        if body.get("token") != "oauth-writer":
            return httpx.Response(200, json={"active": False})
        return httpx.Response(
            200,
            json={
                "active": True,
                "account_id": "writer-account",
                "client_id": "oauth-client",
                "scope": " ".join(SCOPES),
                "role": "admin",
            },
        )
    if path == "/v1/blog/posts":
        return httpx.Response(200, json=[POST])
    if path == "/v1/blog/posts/hello":
        return httpx.Response(200, json={**POST, "content": "# hello"})
    if path == "/v1/blog/posts/missing":
        return httpx.Response(
            404, json={"code": "blog.post_not_found", "message": "文章不存在"}
        )
    if path == "/v1/blog/tags":
        return httpx.Response(200, json=[{"tag": "ts", "count": 1}])
    if path == "/v1/blog/series":
        return httpx.Response(200, json=[])
    if path == "/v1/blog/archive":
        return httpx.Response(200, json=[{"year": "2026", "posts": [POST]}])
    if path.startswith("/v1/blog/admin/"):
        if request.headers.get("x-internal-secret") != "blog-secret":
            return httpx.Response(401, json={"code": "blog.admin_forbidden"})
        body = json.loads(request.content) if request.content else {}
        return httpx.Response(
            200,
            json={
                "path": path,
                "method": request.method,
                "body": body,
                "account_id": request.headers.get("x-account-id"),
                "api_key_id": request.headers.get("x-api-key-id"),
            },
        )
    return httpx.Response(404, json={"code": "not_found"})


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
    version: str | None = None,
    request_id: int | None = 1,
) -> httpx.Response:
    headers = {}
    if key:
        headers["X-API-Key"] = key
    if version:
        headers[PROTOCOL_HEADER] = version
    payload = {"jsonrpc": "2.0", "method": method, "params": params or {}}
    if request_id is not None:
        payload["id"] = request_id
    return client.post("/api/mcp/blog", json=payload, headers=headers)


def result(response: httpx.Response) -> dict:
    assert response.status_code == 200, response.text
    return response.json()["result"]


def tool_text(response: httpx.Response) -> str:
    payload = result(response)
    return payload["content"][0]["text"]


def test_requires_credentials_and_rejects_unknown_version(client: TestClient) -> None:
    missing = client.post("/api/mcp/blog", json={"jsonrpc": "2.0", "id": 1})
    assert missing.status_code == 401
    assert missing.json()["error"] == "unauthorized"
    assert "resource_metadata=" in missing.headers["www-authenticate"]

    unknown = rpc(client, "ping", version="2024-01-01")
    assert unknown.status_code == 400
    assert unknown.json()["error"]["data"]["supported_versions"] == [
        STATELESS,
        LEGACY,
    ]


def test_initialize_and_discover_follow_protocol_stack(client: TestClient) -> None:
    legacy = result(rpc(client, "initialize"))["protocolVersion"]
    assert legacy == LEGACY

    stateless = rpc(client, "initialize", version=STATELESS)
    assert stateless.headers[PROTOCOL_HEADER] == STATELESS
    assert stateless.json()["result"]["protocolVersion"] == STATELESS

    discover = result(rpc(client, "server/discover", version=STATELESS))
    assert discover["protocolVersions"] == [STATELESS, LEGACY]
    assert discover["serverInfo"]["name"] == "blog"


def test_tools_list_requires_scope_and_lists_nineteen_tools(
    client: TestClient,
) -> None:
    names = [tool["name"] for tool in result(rpc(client, "tools/list"))["tools"]]
    assert len(names) == 19
    assert "mcp__blog__guide" in names
    assert "mcp__blog__list_topics" in names
    assert "mcp__blog__create_topic" in names
    assert "mcp__blog__create_post" in names
    assert "mcp__blog__rollback_post" in names
    assert "mcp__blog__create_preview_link" in names
    assert "mcp__blog__upload_image" in names

    denied = rpc(client, "tools/list", key="bm_live_noscope")
    assert denied.status_code == 200
    assert denied.json()["error"]["code"] == -32000
    assert "缺少 scope" in denied.json()["error"]["message"]


def test_read_tools_use_public_api(client: TestClient) -> None:
    listing = json.loads(
        tool_text(
            rpc(
                client,
                "tools/call",
                {
                    "name": "mcp__blog__list_posts",
                    "arguments": {"tag": "ts", "limit": 5},
                },
            )
        )
    )
    assert listing[0]["slug"] == "hello"

    post = json.loads(
        tool_text(
            rpc(
                client,
                "tools/call",
                {
                    "name": "mcp__blog__get_post",
                    "arguments": {"slug": "hello"},
                },
            )
        )
    )
    assert post["content"] == "# hello"

    taxonomy = json.loads(
        tool_text(
            rpc(
                client,
                "tools/call",
                {
                    "name": "mcp__blog__list_taxonomy",
                    "arguments": {},
                },
            )
        )
    )
    assert taxonomy["tags"] == [{"tag": "ts", "count": 1}]
    assert taxonomy["archive"][0]["year"] == "2026"


def test_missing_post_becomes_tool_error(client: TestClient) -> None:
    payload = result(
        rpc(
            client,
            "tools/call",
            {
                "name": "mcp__blog__get_post",
                "arguments": {"slug": "missing"},
            },
        )
    )
    assert payload["isError"] is True
    assert "文章不存在" in payload["content"][0]["text"]


def test_writer_creates_post_with_internal_secret(client: TestClient) -> None:
    payload = json.loads(
        tool_text(
            rpc(
                client,
                "tools/call",
                {
                    "name": "mcp__blog__create_post",
                    "arguments": {
                        "slug": "new-post",
                        "title": "新文章",
                        "description": "描述",
                        "date": "2026-02-01",
                        "tags": ["ts"],
                        "content": "# 正文",
                        "status": "published",
                        "series": "系列",
                        "seriesOrder": 2,
                    },
                },
                key="bm_live_writer",
            )
        )
    )
    assert payload["path"] == "/v1/blog/admin/posts"
    assert payload["method"] == "POST"
    assert payload["body"]["content"] == "# 正文"
    assert payload["body"]["series_order"] == 2
    assert payload["body"]["status"] == "published"
    assert payload["account_id"] == "writer-account"
    assert payload["api_key_id"] == "key-1"


def test_non_admin_is_forbidden(client: TestClient) -> None:
    response = rpc(
        client,
        "tools/call",
        {
            "name": "mcp__blog__create_post",
            "arguments": {
                "slug": "new-post",
                "title": "新文章",
                "description": "描述",
                "date": "2026-02-01",
                "tags": ["ts"],
                "content": "# 正文",
            },
        },
    )
    assert response.status_code == 200
    assert response.json()["error"]["code"] == -32000
    assert "仅管理员" in response.json()["error"]["message"]


def test_non_admin_cannot_read_revisions(client: TestClient) -> None:
    response = rpc(
        client,
        "tools/call",
        {
            "name": "mcp__blog__list_revisions",
            "arguments": {"slug": "hello"},
        },
    )
    assert response.status_code == 200
    assert response.json()["error"]["code"] == -32000
    assert "仅管理员" in response.json()["error"]["message"]


def test_write_tools_validate_arguments_and_confirm_slug(client: TestClient) -> None:
    missing_version = result(
        rpc(
            client,
            "tools/call",
            {
                "name": "mcp__blog__publish_post",
                "arguments": {"slug": "hello"},
            },
            key="bm_live_writer",
        )
    )
    assert missing_version["isError"] is True
    assert "expected_version" in missing_version["content"][0]["text"]

    mismatch = result(
        rpc(
            client,
            "tools/call",
            {
                "name": "mcp__blog__delete_post",
                "arguments": {
                    "slug": "hello",
                    "expected_version": 1,
                    "confirm_slug": "other",
                },
            },
            key="bm_live_writer",
        )
    )
    assert mismatch["isError"] is True
    assert "confirm_slug" in mismatch["content"][0]["text"]

    deleted = json.loads(
        tool_text(
            rpc(
                client,
                "tools/call",
                {
                    "name": "mcp__blog__delete_post",
                    "arguments": {
                        "slug": "hello",
                        "expected_version": 1,
                        "confirm_slug": "hello",
                    },
                },
                key="bm_live_writer",
            )
        )
    )
    assert deleted["path"] == "/v1/blog/admin/posts/hello/delete"
    assert deleted["body"] == {"expected_version": 1}


def test_transitions_revisions_and_rollback(client: TestClient) -> None:
    published = json.loads(
        tool_text(
            rpc(
                client,
                "tools/call",
                {
                    "name": "mcp__blog__publish_post",
                    "arguments": {"slug": "hello", "expected_version": 2},
                },
                key="bm_live_writer",
            )
        )
    )
    assert published["path"] == "/v1/blog/admin/posts/hello/publish"

    revisions = json.loads(
        tool_text(
            rpc(
                client,
                "tools/call",
                {
                    "name": "mcp__blog__list_revisions",
                    "arguments": {"slug": "hello"},
                },
                key="bm_live_writer",
            )
        )
    )
    assert revisions["path"] == "/v1/blog/admin/posts/hello/revisions"
    assert revisions["method"] == "GET"

    rolled = json.loads(
        tool_text(
            rpc(
                client,
                "tools/call",
                {
                    "name": "mcp__blog__rollback_post",
                    "arguments": {
                        "slug": "hello",
                        "expected_version": 3,
                        "revision_id": "rev-1",
                    },
                },
                key="bm_live_writer",
            )
        )
    )
    assert rolled["body"] == {"expected_version": 3, "revision_id": "rev-1"}


def test_preview_link_and_image_upload(client: TestClient) -> None:
    link = json.loads(
        tool_text(
            rpc(
                client,
                "tools/call",
                {
                    "name": "mcp__blog__create_preview_link",
                    "arguments": {"slug": "hello"},
                },
                key="bm_live_writer",
            )
        )
    )
    assert link["path"] == "/v1/blog/admin/posts/hello/preview-link"
    assert link["method"] == "POST"

    uploaded = json.loads(
        tool_text(
            rpc(
                client,
                "tools/call",
                {
                    "name": "mcp__blog__upload_image",
                    "arguments": {
                        "filename": "cover.png",
                        "content_type": "image/png",
                        "content_base64": "aGk=",
                        "alt": "封面",
                    },
                },
                key="bm_live_writer",
            )
        )
    )
    assert uploaded["path"] == "/v1/blog/admin/media"
    assert uploaded["body"] == {
        "filename": "cover.png",
        "content_type": "image/png",
        "content_base64": "aGk=",
        "alt": "封面",
    }

    missing = result(
        rpc(
            client,
            "tools/call",
            {
                "name": "mcp__blog__upload_image",
                "arguments": {"content_type": "image/png"},
            },
            key="bm_live_writer",
        )
    )
    assert missing["isError"] is True
    assert "content_base64" in missing["content"][0]["text"]


def test_resources_list_and_read(client: TestClient) -> None:
    resources = result(rpc(client, "resources/list"))["resources"]
    assert resources[0]["uri"] == "blog://posts/hello"
    assert resources[0]["title"] == "你好"

    contents = result(
        rpc(
            client,
            "resources/read",
            {
                "uri": "blog://posts/hello",
            },
        )
    )["contents"]
    assert contents[0]["text"] == "# hello"
    assert contents[0]["mimeType"] == "text/markdown"

    invalid = rpc(client, "resources/read", {"uri": "other://posts/hello"})
    assert invalid.json()["error"]["code"] == -32000


def test_oauth_token_is_accepted(client: TestClient) -> None:
    response = rpc(
        client,
        "tools/call",
        {
            "name": "mcp__blog__publish_post",
            "arguments": {"slug": "hello", "expected_version": 1},
        },
        key="oauth-writer",
    )
    assert response.status_code == 200
    assert response.json()["result"]["content"][0]["text"].startswith("{")


def test_get_and_delete_semantics(client: TestClient) -> None:
    assert client.get("/api/mcp/blog").status_code == 405
    legacy_delete = client.delete(
        "/api/mcp/blog", headers={"X-API-Key": "bm_live_reader"}
    )
    assert legacy_delete.status_code == 405
    stateless_delete = client.delete(
        "/api/mcp/blog",
        headers={"X-API-Key": "bm_live_reader", PROTOCOL_HEADER: STATELESS},
    )
    assert stateless_delete.status_code == 204
    assert stateless_delete.headers[PROTOCOL_HEADER] == STATELESS


def test_notifications_json_errors_and_size_limit(client: TestClient) -> None:
    notification = rpc(client, "ping", request_id=None)
    assert notification.status_code == 202

    bad_json = client.post(
        "/api/mcp/blog",
        content=b"{not-json",
        headers={"X-API-Key": "bm_live_reader"},
    )
    assert bad_json.json()["error"]["code"] == -32700

    array = client.post(
        "/api/mcp/blog",
        json=[{"jsonrpc": "2.0", "id": 1}],
        headers={"X-API-Key": "bm_live_reader"},
    )
    assert array.json()["error"]["code"] == -32600

    too_large = client.post(
        "/api/mcp/blog",
        content=b"x" * (8 * 1024 * 1024 + 1),
        headers={"X-API-Key": "bm_live_reader"},
    )
    assert too_large.status_code == 413


def test_sse_single_frame(client: TestClient) -> None:
    response = client.post(
        "/api/mcp/blog",
        json={"jsonrpc": "2.0", "id": 1, "method": "ping", "params": {}},
        headers={
            "X-API-Key": "bm_live_reader",
            PROTOCOL_HEADER: STATELESS,
            "Accept": "text/event-stream",
        },
    )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.text.startswith("data: ")


def test_auth_unavailable_without_internal_secret() -> None:
    app = create_app(
        settings(blog_base_url="http://blog", internal_secret=""),
        transport=httpx.MockTransport(mcp_handler),
    )
    with TestClient(app) as test_client:
        response = rpc(test_client, "ping")
    assert response.status_code == 401
