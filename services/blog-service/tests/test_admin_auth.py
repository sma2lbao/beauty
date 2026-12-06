"""管理面鉴权契约(characterization):内部密钥 + 账号头双重门槛。

blog-service 不校验用户 JWT(网关已完成认证),管理写路由必须同时带
正确 X-Internal-Secret 与 X-Account-Id;任一缺失都 fail closed。
"""

from __future__ import annotations

from pathlib import Path

from blog_service.main import create_app
from common.service_testkit import app_client

from tests.conftest import BASE_PAYLOAD, _settings


def _post(client, headers: dict[str, str]):
    return client.post("/v1/blog/admin/posts", json=BASE_PAYLOAD, headers=headers)


def test_missing_internal_secret_fails_closed(tmp_path: Path) -> None:
    app = create_app(_settings(tmp_path, internal_secret=""))
    with app_client(app) as client:
        resp = _post(
            client,
            {"X-Internal-Secret": "anything", "X-Account-Id": "acc-1"},
        )
        assert resp.status_code == 401
        assert resp.json()["code"] == "blog.admin_forbidden"


def test_missing_account_header_fails_closed(tmp_path: Path) -> None:
    app = create_app(_settings(tmp_path, internal_secret="test-secret"))
    with app_client(app) as client:
        resp = _post(client, {"X-Internal-Secret": "test-secret"})
        assert resp.status_code == 401
        assert resp.json()["code"] == "auth.account_missing"
