from __future__ import annotations

from blog_service.main import create_app
from blog_service.services import preview
from common.service_testkit import app_client

from tests.conftest import INTERNAL, _settings, create_post


def test_preview_link_returns_draft(client):
    create_post(client)  # 默认 draft

    link = client.post(
        "/v1/blog/admin/posts/hello-world/preview-link", headers=INTERNAL
    )
    assert link.status_code == 200, link.text
    body = link.json()
    assert body["slug"] == "hello-world"
    assert body["url"].startswith(
        "https://blog.beautymoon.cn/posts/hello-world?preview="
    )
    assert body["token"] in body["url"]

    token = body["token"]
    response = client.get("/v1/blog/preview/posts/hello-world", params={"token": token})
    assert response.status_code == 200, response.text
    assert response.json()["frontmatter"]["draft"] is True
    assert "一些内容" in response.json()["content"]

    # 公开详情仍然看不到草稿
    assert client.get("/v1/blog/posts/hello-world").status_code == 404


def test_preview_token_is_bound_to_slug(client):
    create_post(client)
    create_post(client, slug="second-post")
    token = client.post(
        "/v1/blog/admin/posts/hello-world/preview-link", headers=INTERNAL
    ).json()["token"]

    response = client.get("/v1/blog/preview/posts/second-post", params={"token": token})
    assert response.status_code == 403
    assert response.json()["code"] == "blog.preview_token_invalid"


def test_preview_token_expires(client, tmp_path):
    create_post(client)
    settings = _settings(tmp_path)
    token, expires_at = preview.issue_preview_token(settings, "hello-world", now=1_000)
    assert expires_at == 1_000 + settings.preview_ttl_seconds

    response = client.get("/v1/blog/preview/posts/hello-world", params={"token": token})
    assert response.status_code == 403
    assert response.json()["details"]["expired"] is True


def test_preview_rejects_malformed_token(client):
    create_post(client)
    for token in ("", "abc", "123", "123.", ".abc", "123.not-a-signature"):
        response = client.get(
            "/v1/blog/preview/posts/hello-world", params={"token": token}
        )
        assert response.status_code in {403, 422}


def test_preview_disabled_is_fail_closed(tmp_path):
    settings = _settings(tmp_path, preview_secret="")
    with app_client(create_app(settings)) as client:
        create_post(client)
        link = client.post(
            "/v1/blog/admin/posts/hello-world/preview-link", headers=INTERNAL
        )
        assert link.status_code == 503
        assert link.json()["code"] == "blog.preview_disabled"

        page = client.get("/v1/blog/preview/posts/hello-world", params={"token": "1.2"})
        assert page.status_code == 503


def test_preview_link_for_missing_post(client):
    response = client.post("/v1/blog/admin/posts/nope/preview-link", headers=INTERNAL)
    assert response.status_code == 404
    assert response.json()["code"] == "blog.post_not_found"


def test_preview_link_requires_internal_secret(client):
    create_post(client)
    response = client.post("/v1/blog/admin/posts/hello-world/preview-link")
    assert response.status_code == 401


def test_preview_after_soft_delete_is_gone(client):
    created = create_post(client)
    deleted = client.post(
        "/v1/blog/admin/posts/hello-world/delete",
        json={"expected_version": created["version"]},
        headers=INTERNAL,
    )
    assert deleted.status_code == 200
    response = client.post(
        "/v1/blog/admin/posts/hello-world/preview-link", headers=INTERNAL
    )
    assert response.status_code == 404
