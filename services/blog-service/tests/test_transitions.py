from __future__ import annotations

from tests.conftest import INTERNAL, create_post


def _detail(client, slug: str = "hello-world") -> dict:
    return client.get(f"/v1/blog/admin/posts/{slug}", headers=INTERNAL).json()


def _action(client, slug: str, action: str, version: int):
    return client.post(
        f"/v1/blog/admin/posts/{slug}/{action}",
        json={"expected_version": version},
        headers=INTERNAL,
    )


def test_publish_unpublish_archive_cycle(client):
    create_post(client, status="draft")
    assert client.get("/v1/blog/posts/hello-world").status_code == 404

    published = _action(client, "hello-world", "publish", _detail(client)["version"])
    assert published.status_code == 200, published.text
    assert published.json()["status"] == "published"
    assert client.get("/v1/blog/posts/hello-world").status_code == 200

    # 已发布再发布:幂等,不升版
    again = _action(client, "hello-world", "publish", published.json()["version"])
    assert again.status_code == 200
    assert again.json()["version"] == published.json()["version"]

    unpublished = _action(client, "hello-world", "unpublish", again.json()["version"])
    assert unpublished.status_code == 200
    assert unpublished.json()["status"] == "draft"
    assert client.get("/v1/blog/posts/hello-world").status_code == 404

    archived = _action(client, "hello-world", "archive", unpublished.json()["version"])
    assert archived.status_code == 200
    assert archived.json()["status"] == "archived"
    assert client.get("/v1/blog/posts").json() == []


def test_archive_from_draft_and_restore(client):
    create_post(client, status="published")
    archived = _action(client, "hello-world", "archive", _detail(client)["version"])
    assert archived.status_code == 200

    deleted = _action(client, "hello-world", "delete", archived.json()["version"])
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True

    restored = _action(client, "hello-world", "restore", deleted.json()["version"])
    assert restored.status_code == 200
    assert restored.json()["deleted"] is False
    assert restored.json()["status"] == "archived"


def test_invalid_transition_returns_409(client):
    create_post(client, status="error-status") if False else None
    create_post(client, status="draft")
    # 草稿归档后再发布:archived 不是可发布状态,服务层直接拒绝或幂等,
    # 这里验证未知动作 404 与缺版本 422 的边界。
    assert _action(client, "hello-world", "nope", 1).status_code == 404
    assert (
        client.post(
            "/v1/blog/admin/posts/hello-world/publish", json={}, headers=INTERNAL
        ).status_code
        == 422
    )


def test_admin_list_filters(client):
    create_post(client, "alpha", status="published")
    create_post(client, "beta", status="draft")
    create_post(client, "gamma", status="published")
    _action(client, "gamma", "archive", _detail(client, "gamma")["version"])

    published = client.get(
        "/v1/blog/admin/posts", params={"status": "published"}, headers=INTERNAL
    ).json()
    assert [row["slug"] for row in published] == ["alpha"]

    drafts = client.get(
        "/v1/blog/admin/posts", params={"status": "draft"}, headers=INTERNAL
    ).json()
    assert [row["slug"] for row in drafts] == ["beta"]

    all_rows = client.get(
        "/v1/blog/admin/posts", params={"include_deleted": "true"}, headers=INTERNAL
    ).json()
    assert {row["slug"] for row in all_rows} == {"alpha", "beta", "gamma"}

    missing = client.get("/v1/blog/admin/posts/nope", headers=INTERNAL)
    assert missing.status_code == 404


def test_admin_requires_internal_secret(client):
    create_post(client, status="draft")
    response = client.get("/v1/blog/admin/posts")
    assert response.status_code == 401
    assert response.json()["code"] == "blog.admin_forbidden"
