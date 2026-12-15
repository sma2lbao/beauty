"""内容可见性:公共接口只返回公开内容;登录后的私有接口返回公开+私有。"""

from __future__ import annotations

import base64

from tests.conftest import INTERNAL, create_post

PNG_BASE64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGA"
    "hKmMIQAAAABJRU5ErkJggg=="
)


def create_topic(client, slug: str = "private-topic", **overrides) -> dict:
    payload = {
        "slug": slug,
        "title": "私有专题",
        "description": "登录后可见的专题。",
        **overrides,
    }
    response = client.post("/v1/blog/admin/topics", json=payload, headers=INTERNAL)
    assert response.status_code == 201, response.text
    return response.json()


def test_private_post_hidden_from_public_and_visible_after_login(client):
    create_post(client, slug="public-post", status="published")
    create_post(
        client,
        slug="private-post",
        status="published",
        visibility="private",
        title="私有文章",
    )

    public_slugs = [item["slug"] for item in client.get("/v1/blog/posts").json()]
    assert public_slugs == ["public-post"]
    assert client.get("/v1/blog/posts/private-post").status_code == 404
    assert client.get("/v1/blog/posts/private-post/adjacent").status_code == 404
    feed = client.get("/v1/blog/feed.xml").text
    assert "public-post" in feed
    assert "private-post" not in feed

    private_list = client.get("/v1/blog/private/posts", headers=INTERNAL)
    assert private_list.status_code == 200
    assert {item["slug"] for item in private_list.json()} == {
        "public-post",
        "private-post",
    }
    detail = client.get("/v1/blog/private/posts/private-post", headers=INTERNAL)
    assert detail.status_code == 200
    assert detail.json()["frontmatter"]["visibility"] == "private"
    assert (
        "private-post" in client.get("/v1/blog/private/feed.xml", headers=INTERNAL).text
    )


def test_private_topic_hides_all_chapters_from_public(client):
    create_topic(client, visibility="private")
    create_post(
        client,
        slug="chapter-public-field",
        status="published",
        topic="private-topic",
        topicOrder=1,
    )

    assert client.get("/v1/blog/topics").json() == []
    assert client.get("/v1/blog/topics/private-topic").status_code == 404
    assert client.get("/v1/blog/posts").json() == []
    assert client.get("/v1/blog/posts/chapter-public-field").status_code == 404

    private_topics = client.get("/v1/blog/private/topics", headers=INTERNAL).json()
    assert [item["slug"] for item in private_topics] == ["private-topic"]
    assert private_topics[0]["visibility"] == "private"
    private_posts = client.get("/v1/blog/private/posts", headers=INTERNAL).json()
    assert [item["slug"] for item in private_posts] == ["chapter-public-field"]
    topic = client.get("/v1/blog/private/topics/private-topic", headers=INTERNAL)
    assert topic.status_code == 200
    assert topic.json()["postCount"] == 1


def test_private_chapter_in_public_topic_hidden_and_counted_only_after_login(client):
    create_topic(client)
    create_post(
        client,
        slug="public-chapter",
        status="published",
        topic="private-topic",
        topicOrder=1,
    )
    create_post(
        client,
        slug="private-chapter",
        status="published",
        visibility="private",
        topic="private-topic",
        topicOrder=2,
    )

    public_topic = client.get("/v1/blog/topics/private-topic").json()
    assert public_topic["postCount"] == 1
    chapters = [
        post["slug"] for part in public_topic["parts"] for post in part["posts"]
    ]
    assert chapters == ["public-chapter"]
    assert client.get("/v1/blog/posts/private-chapter").status_code == 404

    private_topic = client.get(
        "/v1/blog/private/topics/private-topic", headers=INTERNAL
    ).json()
    assert private_topic["postCount"] == 2


def test_visibility_update_changes_public_visibility(client):
    created = create_post(client, slug="toggle", status="published")
    assert created["frontmatter"]["visibility"] == "public"
    version = created["version"]
    response = client.patch(
        "/v1/blog/admin/posts/toggle",
        json={"expected_version": version, "visibility": "private"},
        headers=INTERNAL,
    )
    assert response.status_code == 200, response.text
    assert response.json()["frontmatter"]["visibility"] == "private"
    assert client.get("/v1/blog/posts").json() == []
    assert (
        client.get("/v1/blog/private/posts", headers=INTERNAL).json()[0]["slug"]
        == "toggle"
    )


def test_private_media_requires_private_endpoint(client):
    response = client.post(
        "/v1/blog/admin/media",
        json={
            "filename": "private.png",
            "content_type": "image/png",
            "content_base64": PNG_BASE64,
            "visibility": "private",
        },
        headers=INTERNAL,
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["visibility"] == "private"
    assert body["url"] == f"https://blog.beautymoon.cn/api/media/{body['key']}"
    assert client.get(f"/v1/blog/media/{body['key']}").status_code == 404
    served = client.get(f"/v1/blog/private/media/{body['key']}", headers=INTERNAL)
    assert served.status_code == 200
    assert served.content == base64.b64decode(PNG_BASE64)
    assert served.headers["cache-control"] == "private, no-store"


def test_private_api_requires_internal_secret_and_account(client):
    assert client.get("/v1/blog/private/posts").status_code == 401
    only_secret = {"X-Internal-Secret": "test-secret"}
    assert client.get("/v1/blog/private/posts", headers=only_secret).status_code == 401
