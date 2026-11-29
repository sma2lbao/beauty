from __future__ import annotations

from tests.conftest import INTERNAL, create_post


def _admin_detail(client, slug: str = "hello-world") -> dict:
    response = client.get(f"/v1/blog/admin/posts/{slug}", headers=INTERNAL)
    assert response.status_code == 200, response.text
    return response.json()


def test_version_conflict(client):
    create_post(client, status="draft")
    response = client.patch(
        "/v1/blog/admin/posts/hello-world",
        json={"expected_version": 99, "title": "改标题"},
        headers=INTERNAL,
    )
    assert response.status_code == 409
    assert response.json()["code"] == "blog.version_conflict"


def test_update_bumps_version_and_records_revision(client):
    create_post(client, status="draft")
    detail = _admin_detail(client)
    response = client.patch(
        "/v1/blog/admin/posts/hello-world",
        json={"expected_version": detail["version"], "title": "新标题"},
        headers=INTERNAL,
    )
    assert response.status_code == 200
    bumped = response.json()
    assert bumped["frontmatter"]["title"] == "新标题"
    assert bumped["version"] == detail["version"] + 1

    revisions = client.get(
        "/v1/blog/admin/posts/hello-world/revisions", headers=INTERNAL
    ).json()
    assert [row["version"] for row in revisions] == [2, 1]
    assert revisions[1]["snapshot"]["title"] == "第一篇笔记"


def test_rollback_restores_snapshot(client):
    create_post(client, status="draft")
    first = _admin_detail(client)
    client.patch(
        "/v1/blog/admin/posts/hello-world",
        json={"expected_version": first["version"], "title": "改坏了"},
        headers=INTERNAL,
    )
    revisions = client.get(
        "/v1/blog/admin/posts/hello-world/revisions", headers=INTERNAL
    ).json()
    original = revisions[-1]
    current = _admin_detail(client)
    response = client.post(
        "/v1/blog/admin/posts/hello-world/rollback",
        json={"revision_id": original["id"], "expected_version": current["version"]},
        headers=INTERNAL,
    )
    assert response.status_code == 200
    assert response.json()["frontmatter"]["title"] == "第一篇笔记"
    assert response.json()["status"] == "draft"


def test_soft_delete_and_restore(client):
    create_post(client, status="published")
    detail = _admin_detail(client)
    deleted = client.post(
        "/v1/blog/admin/posts/hello-world/delete",
        json={"expected_version": detail["version"]},
        headers=INTERNAL,
    )
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True
    assert client.get("/v1/blog/posts/hello-world").status_code == 404

    restored = client.post(
        "/v1/blog/admin/posts/hello-world/restore",
        json={"expected_version": deleted.json()["version"]},
        headers=INTERNAL,
    )
    assert restored.status_code == 200
    assert restored.json()["deleted"] is False
    assert client.get("/v1/blog/posts/hello-world").status_code == 200


def test_admin_requires_secret_and_account(client):
    payload = {
        "slug": "x",
        "title": "t",
        "description": "d",
        "date": "2026-01-01",
        "tags": ["a"],
        "content": "# x",
    }
    no_secret = client.post("/v1/blog/admin/posts", json=payload)
    assert no_secret.status_code == 401

    no_account = client.post(
        "/v1/blog/admin/posts",
        json=payload,
        headers={"X-Internal-Secret": "test-secret"},
    )
    assert no_account.status_code == 401
    assert no_account.json()["code"] == "auth.account_missing"


def test_slug_conflict(client):
    create_post(client, status="draft")
    response = client.post(
        "/v1/blog/admin/posts",
        json={
            "slug": "hello-world",
            "title": "另一篇",
            "description": "重复 slug",
            "date": "2026-02-01",
            "tags": ["x"],
            "content": "# x",
        },
        headers=INTERNAL,
    )
    assert response.status_code == 409
    assert response.json()["code"] == "blog.slug_conflict"


def test_archived_not_public(client):
    create_post(client, status="draft")
    detail = _admin_detail(client)
    archived = client.post(
        "/v1/blog/admin/posts/hello-world/archive",
        json={"expected_version": detail["version"]},
        headers=INTERNAL,
    )
    assert archived.status_code == 200
    assert archived.json()["status"] == "archived"
    assert client.get("/v1/blog/posts").json() == []
