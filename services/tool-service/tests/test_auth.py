"""鉴权契约(characterization):严格账号 / 可选账号两条路径。

- `/v1/tool-calls` 严格:关闭鉴权缺头 401;开启鉴权缺 token 401、伪造头无效;
- `/v1/tools` 可选:无凭据匿名可读,带坏 Bearer 仍 401(不静默降级)。
"""

from __future__ import annotations

from pathlib import Path

from common.service_testkit import app_client
from tool_service.main import create_app

from tests.conftest import ACCOUNT, _settings, verifier


def test_auth_disabled_requires_account_header(tmp_path: Path) -> None:
    app = create_app(_settings(tmp_path, auth_enabled=False))
    with app_client(app) as client:
        missing = client.get("/v1/tool-calls")
        assert missing.status_code == 401
        assert missing.json()["code"] == "auth.account_missing"

        ok = client.get("/v1/tool-calls", headers={"X-Account-Id": "t-1"})
        assert ok.status_code == 200


def test_auth_enabled_requires_bearer_and_ignores_header(tmp_path: Path) -> None:
    app = create_app(_settings(tmp_path, auth_enabled=True), token_verifier=verifier())
    with app_client(app) as client:
        missing = client.get("/v1/tool-calls")
        assert missing.status_code == 401
        assert missing.json()["code"] == "auth.token_missing"

        spoofed = client.get("/v1/tool-calls", headers={"X-Account-Id": "t-1"})
        assert spoofed.status_code == 401
        assert spoofed.json()["code"] == "auth.token_missing"

        ok = client.get("/v1/tool-calls", headers=ACCOUNT)
        assert ok.status_code == 200


def test_optional_account_allows_anonymous_catalog(tmp_path: Path) -> None:
    app = create_app(_settings(tmp_path, auth_enabled=True), token_verifier=verifier())
    with app_client(app) as client:
        anonymous = client.get("/v1/tools")
        assert anonymous.status_code == 200

        # 无 token 时伪造账号头不改变「匿名」语义
        spoofed = client.get("/v1/tools", headers={"X-Account-Id": "t-1"})
        assert spoofed.status_code == 200

        bad_token = client.get("/v1/tools", headers={"Authorization": "Bearer garbage"})
        assert bad_token.status_code == 401
