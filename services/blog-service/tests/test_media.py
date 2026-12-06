from __future__ import annotations

import base64
import hashlib
import re

from blog_service.main import create_app
from common.service_testkit import app_client

from tests.conftest import INTERNAL, _settings, create_post

PNG_BASE64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGA"
    "hKmMIQAAAABJRU5ErkJggg=="
)
PNG_BYTES = base64.b64decode(PNG_BASE64)
KEY_RE = re.compile(r"^media/[a-f0-9]{32}\.png$")


def upload(client, **overrides):
    payload = {
        "filename": "cover.png",
        "content_type": "image/png",
        "content_base64": PNG_BASE64,
        **overrides,
    }
    return client.post("/v1/blog/admin/media", json=payload, headers=INTERNAL)


def test_upload_then_serve(client):
    response = upload(client)
    assert response.status_code == 201, response.text
    body = response.json()
    assert KEY_RE.match(body["key"]), body["key"]
    assert body["filename"] == "cover.png"
    assert body["content_type"] == "image/png"
    assert body["size_bytes"] == len(PNG_BYTES)
    assert body["sha256"] == hashlib.sha256(PNG_BYTES).hexdigest()
    assert body["url"].endswith(body["key"])
    assert body["alt"] == "cover.png"
    assert body["markdown"] == f"![cover.png]({body['url']})"

    served = client.get(f"/v1/blog/media/{body['key']}")
    assert served.status_code == 200
    assert served.content == PNG_BYTES
    assert served.headers["content-type"] == "image/png"
    assert served.headers["cache-control"] == "public, max-age=31536000, immutable"
    assert served.headers["x-content-type-options"] == "nosniff"
    etag = served.headers["etag"]
    assert etag == f'"{body["sha256"]}"'

    cached = client.get(
        f"/v1/blog/media/{body['key']}", headers={"If-None-Match": etag}
    )
    assert cached.status_code == 304
    assert cached.content == b""


def test_upload_returns_markdown_with_escaped_alt(client):
    response = upload(client, alt="封面 [草稿]\\ v1")
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["alt"] == "封面 [草稿]\\ v1"
    assert body["markdown"] == f"![封面 \\[草稿\\]\\\\ v1]({body['url']})"


def test_upload_normalizes_content_type_and_filename(client):
    response = upload(
        client,
        filename="../../evil name.PNG",
        content_type="IMAGE/PNG; charset=binary",
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["filename"] == "evil name.PNG"
    assert body["content_type"] == "image/png"


def test_upload_rejects_bad_base64(client):
    response = upload(client, content_base64="!!!!")
    assert response.status_code == 400
    assert response.json()["code"] == "blog.media_content_invalid"


def test_upload_rejects_unsupported_type(client):
    response = upload(client, content_type="image/svg+xml")
    assert response.status_code == 400
    assert response.json()["code"] == "blog.media_type_unsupported"


def test_upload_rejects_magic_mismatch(client):
    gif = base64.b64encode(b"GIF89a" + b"\x00" * 16).decode()
    response = upload(client, content_base64=gif)
    assert response.status_code == 400
    assert response.json()["code"] == "blog.media_content_invalid"


def test_upload_too_large(tmp_path):
    settings = _settings(tmp_path, media_max_bytes=1024)
    big = base64.b64encode(PNG_BYTES + b"\x00" * 2048).decode()
    with app_client(create_app(settings)) as client:
        response = upload(client, content_base64=big)
        assert response.status_code == 413
        body = response.json()
        assert body["code"] == "blog.media_too_large"
        assert body["details"]["max_bytes"] == 1024


def test_media_unknown_or_invalid_key(client):
    assert client.get("/v1/blog/media/media/" + "0" * 32 + ".png").status_code == 404
    assert client.get("/v1/blog/media/not-a-key.png").status_code == 404


def test_upload_requires_internal_secret(client):
    response = client.post(
        "/v1/blog/admin/media",
        json={
            "filename": "cover.png",
            "content_type": "image/png",
            "content_base64": PNG_BASE64,
        },
    )
    assert response.status_code == 401


def test_media_disabled_without_store(tmp_path):
    """artifact_store=database 时没有存储后端,上传/读取都 503。"""
    settings = _settings(tmp_path, artifact_store="database")
    with app_client(create_app(settings)) as client:
        response = upload(client)
        assert response.status_code == 503
        assert response.json()["code"] == "blog.media_unavailable"


def test_preview_and_media_routes_do_not_require_auth(client):
    create_post(client, status="published")
    assert client.get("/v1/blog/posts/hello-world").status_code == 200
