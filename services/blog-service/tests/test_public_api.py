from __future__ import annotations

from tests.conftest import INTERNAL, create_post


def test_list_and_detail(client):
    created = create_post(client, status="published")
    assert created["status"] == "published"

    listing = client.get("/v1/blog/posts")
    assert listing.status_code == 200
    items = listing.json()
    assert [item["slug"] for item in items] == ["hello-world"]
    assert items[0]["readingMinutes"] >= 1
    assert items[0]["frontmatter"]["tags"] == ["typescript"]

    detail = client.get("/v1/blog/posts/hello-world")
    assert detail.status_code == 200
    assert "一些内容" in detail.json()["content"]


def test_frontmatter_drops_null_demo_fields(client):
    created = create_post(
        client,
        status="published",
        demo={
            "repo": "beauty",
            "commit": None,
            "live": None,
            "status": "runnable",
        },
    )
    assert created["frontmatter"]["demo"] == {
        "repo": "beauty",
        "status": "runnable",
    }

    detail = client.get("/v1/blog/posts/hello-world").json()
    assert detail["frontmatter"]["demo"] == {
        "repo": "beauty",
        "status": "runnable",
    }


def test_draft_is_hidden_from_public(client):
    create_post(client, slug="draft-note", status="draft")

    assert client.get("/v1/blog/posts").json() == []
    response = client.get("/v1/blog/posts/draft-note")
    assert response.status_code == 404
    assert response.json()["code"] == "blog.post_not_found"

    admin = client.get("/v1/blog/admin/posts/draft-note", headers=INTERNAL)
    assert admin.status_code == 200
    assert admin.json()["status"] == "draft"


def test_unpublish_hides_post(client):
    create_post(client, status="published")
    admin = client.get("/v1/blog/admin/posts/hello-world", headers=INTERNAL).json()
    response = client.post(
        "/v1/blog/admin/posts/hello-world/unpublish",
        json={"expected_version": admin["version"]},
        headers=INTERNAL,
    )
    assert response.status_code == 200
    assert client.get("/v1/blog/posts").json() == []
    assert client.get("/v1/blog/posts/hello-world").status_code == 404


def test_tags_series_archive(client):
    create_post(
        client,
        slug="part-1",
        status="published",
        date="2025-12-31",
        series="agent-notes",
        seriesOrder=1,
        tags=["agent", "python"],
    )
    create_post(
        client,
        slug="part-2",
        status="published",
        date="2026-01-02",
        series="agent-notes",
        seriesOrder=2,
        tags=["agent"],
    )

    tags = {row["tag"]: row["count"] for row in client.get("/v1/blog/tags").json()}
    assert tags == {"agent": 2, "python": 1}

    by_tag = client.get("/v1/blog/tags/agent/posts").json()
    assert {item["slug"] for item in by_tag} == {"part-1", "part-2"}

    series = client.get("/v1/blog/series").json()
    assert series[0]["name"] == "agent-notes"
    assert series[0]["latestDate"] == "2026-01-02"
    assert [item["slug"] for item in series[0]["posts"]] == ["part-1", "part-2"]

    archive = client.get("/v1/blog/archive").json()
    assert [row["year"] for row in archive] == ["2026", "2025"]


def test_adjacent(client):
    for index, day in enumerate(("2026-01-01", "2026-01-03", "2026-01-05")):
        create_post(
            client,
            slug=f"post-{index}",
            status="published",
            date=day,
            title=f"第 {index} 篇",
        )
    adjacent = client.get("/v1/blog/posts/post-1/adjacent").json()
    assert adjacent["newer"]["slug"] == "post-2"
    assert adjacent["older"]["slug"] == "post-0"

    edge = client.get("/v1/blog/posts/post-2/adjacent").json()
    assert edge["newer"] is None
    assert edge["older"]["slug"] == "post-1"


def test_feed(client):
    create_post(client, status="published")
    response = client.get("/v1/blog/feed.xml")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/rss+xml")
    body = response.text
    assert '<rss version="2.0"' in body
    assert "https://blog.beautymoon.cn/posts/hello-world" in body
    assert "<category>typescript</category>" in body


def test_filter_by_lang_and_query(client):
    create_post(client, slug="ts-note", status="published", lang="ts")
    create_post(
        client,
        slug="py-note",
        status="published",
        lang="python",
        title="Python 生成器",
        tags=["python"],
    )
    assert [item["slug"] for item in client.get("/v1/blog/posts?lang=ts").json()] == [
        "ts-note"
    ]
    assert [item["slug"] for item in client.get("/v1/blog/posts?q=生成器").json()] == [
        "py-note"
    ]
    assert client.get("/v1/blog/posts?limit=0").status_code == 422
