from __future__ import annotations

from tests.conftest import INTERNAL, create_post

TOPIC_PAYLOAD = {
    "slug": "fastapi",
    "title": "FastAPI 精读",
    "subtitle": "从入门到进阶",
    "description": "逐章精读 FastAPI 官方文档,附中文注解。",
    "kind": "translation",
    "lang": "python",
    "status": "ongoing",
    "intro": "## 怎么读\n\n先读教程,再看进阶。",
    "sortOrder": 5,
    "source": {
        "title": "FastAPI Documentation",
        "url": "https://fastapi.tiangolo.com/",
        "author": "Sebastián Ramírez",
        "license": "MIT",
        "licenseUrl": "https://github.com/fastapi/fastapi/blob/master/LICENSE",
        "repo": "https://github.com/fastapi/fastapi",
    },
}


def create_topic(client, **overrides) -> dict:
    response = client.post(
        "/v1/blog/admin/topics",
        json={**TOPIC_PAYLOAD, **overrides},
        headers=INTERNAL,
    )
    assert response.status_code == 201, response.text
    return response.json()


def patch_topic(client, slug: str, version: int, **fields):
    return client.patch(
        f"/v1/blog/admin/topics/{slug}",
        json={"expected_version": version, **fields},
        headers=INTERNAL,
    )


def test_topic_crud_and_version_conflict(client):
    created = create_topic(client)
    assert created["slug"] == "fastapi"
    assert created["status"] == "ongoing"
    assert created["kind"] == "translation"
    assert created["version"] == 1
    assert created["postCount"] == 0
    assert created["coverUrl"] is None
    assert created["source"]["licenseUrl"].endswith("LICENSE")
    assert created["parts"] == []

    detail = client.get("/v1/blog/admin/topics/fastapi", headers=INTERNAL).json()
    assert detail["intro"].startswith("## 怎么读")

    updated = patch_topic(client, "fastapi", 1, title="FastAPI 官方文档精读")
    assert updated.status_code == 200, updated.text
    assert updated.json()["title"] == "FastAPI 官方文档精读"
    assert updated.json()["version"] == 2

    stale = patch_topic(client, "fastapi", 1, subtitle="旧版本")
    assert stale.status_code == 409
    assert stale.json()["code"] == "blog.version_conflict"

    # 字段没变化:不升版、不落事件
    same = patch_topic(client, "fastapi", 2, title="FastAPI 官方文档精读")
    assert same.status_code == 200
    assert same.json()["version"] == 2

    archived = patch_topic(client, "fastapi", 2, status="archived")
    assert archived.status_code == 200
    assert archived.json()["status"] == "archived"
    assert client.get("/v1/blog/topics").json() == []
    assert client.get("/v1/blog/topics/fastapi").status_code == 404


def test_duplicate_topic_slug(client):
    create_topic(client)
    duplicate = client.post(
        "/v1/blog/admin/topics", json=TOPIC_PAYLOAD, headers=INTERNAL
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["code"] == "blog.topic_slug_conflict"


def test_public_topic_outline_and_stats(client):
    create_topic(client)
    create_post(
        client,
        "chapter-2",
        date="2026-12-02",
        status="published",
        topic="fastapi",
        topicOrder=2,
        topicPart="教程",
        sourceUrl="https://fastapi.tiangolo.com/tutorial/query-params/",
    )
    create_post(
        client,
        "chapter-1",
        date="2026-12-01",
        status="published",
        topic="fastapi",
        topicOrder=1,
        topicPart="教程",
    )
    create_post(
        client,
        "chapter-3",
        date="2026-12-03",
        status="published",
        topic="fastapi",
        topicOrder=3,
        topicPart="进阶",
    )
    # 草稿章节不计入统计与目录
    create_post(
        client,
        "chapter-draft",
        date="2026-12-04",
        status="draft",
        topic="fastapi",
        topicOrder=4,
    )

    listing = client.get("/v1/blog/topics").json()
    assert len(listing) == 1
    assert listing[0]["postCount"] == 3
    assert listing[0]["latestDate"] == "2026-12-03"

    topic = client.get("/v1/blog/topics/fastapi").json()
    parts = topic["parts"]
    assert [part["name"] for part in parts] == ["教程", "进阶"]
    assert [post["slug"] for post in parts[0]["posts"]] == [
        "chapter-1",
        "chapter-2",
    ]
    assert parts[0]["posts"][1]["frontmatter"]["topic"] == "fastapi"
    assert parts[0]["posts"][1]["frontmatter"]["topicTitle"] == "FastAPI 精读"
    assert parts[0]["posts"][1]["frontmatter"]["topicOrder"] == 2
    assert parts[0]["posts"][1]["frontmatter"]["topicPart"] == "教程"
    assert parts[0]["posts"][1]["frontmatter"]["sourceUrl"].startswith(
        "https://fastapi.tiangolo.com/"
    )

    flat = client.get("/v1/blog/topics/fastapi/posts").json()
    assert [post["slug"] for post in flat] == [
        "chapter-1",
        "chapter-2",
        "chapter-3",
    ]


def test_topic_reference_validation(client):
    create_topic(client)

    missing = client.post(
        "/v1/blog/admin/posts",
        json={
            "slug": "bad-topic",
            "title": "标题",
            "description": "摘要",
            "date": "2026-12-01",
            "tags": ["x"],
            "content": "正文",
            "topic": "nope",
            "topicOrder": 1,
        },
        headers=INTERNAL,
    )
    assert missing.status_code == 409
    assert missing.json()["code"] == "blog.topic_not_found"

    unpaired = client.post(
        "/v1/blog/admin/posts",
        json={
            "slug": "unpaired",
            "title": "标题",
            "description": "摘要",
            "date": "2026-12-01",
            "tags": ["x"],
            "content": "正文",
            "topic": "fastapi",
        },
        headers=INTERNAL,
    )
    assert unpaired.status_code == 422

    create_post(client, "plain", status="draft")
    version = client.get("/v1/blog/admin/posts/plain", headers=INTERNAL).json()[
        "version"
    ]
    orphan_order = client.patch(
        "/v1/blog/admin/posts/plain",
        json={"expected_version": version, "topic_order": 2},
        headers=INTERNAL,
    )
    assert orphan_order.status_code == 409
    assert orphan_order.json()["code"] == "blog.topic_fields_invalid"


def test_clearing_topic_clears_order_and_part(client):
    create_topic(client)
    create_post(
        client,
        "chapter",
        status="published",
        topic="fastapi",
        topicOrder=1,
        topicPart="教程",
    )
    current = client.get("/v1/blog/admin/posts/chapter", headers=INTERNAL).json()
    cleared = client.patch(
        "/v1/blog/admin/posts/chapter",
        json={"expected_version": current["version"], "topic": None},
        headers=INTERNAL,
    )
    assert cleared.status_code == 200, cleared.text
    frontmatter = cleared.json()["frontmatter"]
    assert frontmatter["topic"] is None
    assert frontmatter["topicOrder"] is None
    assert frontmatter["topicPart"] is None


def test_cover_url_uses_media_base(client):
    created = create_topic(client, cover_key="media/" + "a" * 32 + ".png")
    assert created["coverUrl"] == (
        "http://127.0.0.1:8007/api/blog/media/media/" + "a" * 32 + ".png"
    )


def test_archived_topic_context_is_hidden_publicly(client):
    create_topic(client)
    create_post(
        client,
        "chapter",
        status="published",
        topic="fastapi",
        topicOrder=1,
        topicPart="教程",
        sourceUrl="https://fastapi.tiangolo.com/tutorial/",
    )
    topic = client.get("/v1/blog/admin/topics/fastapi", headers=INTERNAL).json()
    archived = patch_topic(client, "fastapi", topic["version"], status="archived")
    assert archived.status_code == 200

    public = client.get("/v1/blog/posts/chapter").json()["frontmatter"]
    assert public["topic"] is None
    assert public["topicTitle"] is None
    assert public["topicOrder"] is None
    assert public["topicPart"] is None
    # 章节自己的原文链接不属于专题上下文,仍保留
    assert public["sourceUrl"].startswith("https://fastapi.tiangolo.com/")

    admin = client.get("/v1/blog/admin/posts/chapter", headers=INTERNAL).json()
    assert admin["frontmatter"]["topic"] == "fastapi"
    assert admin["frontmatter"]["topicOrder"] == 1
