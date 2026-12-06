"""鉴权契约(characterization):X-Account-Id 只在关闭鉴权时生效。

迁移共享账号依赖前先钉住当前行为:关闭鉴权时缺头 401、带头放行;
开启鉴权时缺 token 401,且伪造账号头不生效。
"""

from __future__ import annotations

from pathlib import Path

from common.service_testkit import app_client
from workspace_service.main import create_app

from tests.conftest import ACCOUNT, _settings, verifier


def test_auth_disabled_requires_account_header(tmp_path: Path) -> None:
    app = create_app(_settings(tmp_path, auth_enabled=False))
    with app_client(app) as client:
        missing = client.get("/v1/workspaces")
        assert missing.status_code == 401
        assert missing.json()["code"] == "auth.account_missing"

        ok = client.get("/v1/workspaces", headers={"X-Account-Id": "t-1"})
        assert ok.status_code == 200


def test_auth_enabled_requires_bearer_and_ignores_header(tmp_path: Path) -> None:
    app = create_app(_settings(tmp_path, auth_enabled=True), token_verifier=verifier())
    with app_client(app) as client:
        missing = client.get("/v1/workspaces")
        assert missing.status_code == 401
        assert missing.json()["code"] == "auth.token_missing"

        spoofed = client.get("/v1/workspaces", headers={"X-Account-Id": "t-1"})
        assert spoofed.status_code == 401
        assert spoofed.json()["code"] == "auth.token_missing"

        ok = client.get("/v1/workspaces", headers=ACCOUNT)
        assert ok.status_code == 200
