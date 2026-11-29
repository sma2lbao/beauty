from __future__ import annotations

from tests.conftest import create_post


def _publish(client, slug: str, **overrides) -> dict:
    return create_post(client, slug, status="published", **overrides)


def test_filters_and_taxonomy(client):
    _publish(
        client,
        "ts-post",
        tags=["typescript", "tooling"],
        series="agent",
        seriesOrder=1,
        date="2026-01-02",
    )
    _publish(
        client,
        "py-post",
        tags=["python"],
        series="agent",
        seriesOrder=2,
        date="2026-02-03",
        lang="python",
        title="Python 笔记",
    )

    by_tag = client.get("/v1/blog/posts", params={"tag": "typescript"}).json()
    assert [row["slug"] for row in by_tag] == ["ts-post"]

    by_series = client.get("/v1/blog/posts", params={"series": "agent"}).json()
    assert [row["slug"] for row in by_series] == ["py-post", "ts-post"]

    by_year = client.get("/v1/blog/posts", params={"year": 2026}).json()
    assert len(by_year) == 2
    assert client.get("/v1/blog/posts", params={"year": 2025}).json() == []

    by_lang = client.get("/v1/blog/posts", params={"lang": "python"}).json()
    assert [row["slug"] for row in by_lang] == ["py-post"]

    by_q = client.get("/v1/blog/posts", params={"q": "类型体操"}).json()
    assert [row["slug"] for row in by_q] == ["py-post", "ts-post"]

    tags = client.get("/v1/blog/tags").json()
    assert {row["tag"] for row in tags} == {"typescript", "tooling", "python"}
    assert client.get("/v1/blog/tags/python/posts").json()[0]["slug"] == "py-post"

    series = client.get("/v1/blog/series").json()
    assert series[0]["name"] == "agent"
    assert series[0]["posts"][0]["slug"] == "ts-post"
    assert series[0]["latestDate"] == "2026-02-03"
    assert [
        row["slug"] for row in client.get("/v1/blog/series/agent/posts").json()
    ] == ["ts-post", "py-post"]

    archive = client.get("/v1/blog/archive").json()
    assert archive[0]["year"] == "2026"
    assert len(archive[0]["posts"]) == 2


def test_adjacent_and_not_found(client):
    _publish(client, "older", date="2026-01-01")
    _publish(client, "middle", date="2026-01-02")
    _publish(client, "newer", date="2026-01-03")

    adjacent = client.get("/v1/blog/posts/middle/adjacent").json()
    assert adjacent["newer"]["slug"] == "newer"
    assert adjacent["older"]["slug"] == "older"

    ends = client.get("/v1/blog/posts/newer/adjacent").json()
    assert ends["newer"] is None
    assert ends["older"]["slug"] == "middle"

    for path in (
        "/v1/blog/posts/nope",
        "/v1/blog/posts/nope/adjacent",
    ):
        response = client.get(path)
        assert response.status_code == 404
        assert response.json()["code"] == "blog.post_not_found"


def test_feed_endpoint(client):
    _publish(client, "feed-post", title="Feed 测试")
    response = client.get("/v1/blog/feed.xml")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/rss+xml")
    assert "Feed 测试" in response.text
    assert "/posts/feed-post" in response.text
