"""鉴权契约(characterization):只读端点(viewer)的开/关鉴权语义。

关闭鉴权:匿名可读,带账号头仍按该账号读;开启鉴权:必须 Bearer,
伪造账号头不生效(只读端点也不降级)。
"""

from __future__ import annotations

from pathlib import Path

from common.service_testkit import app_client
from eval_service.main import create_app

from tests.conftest import _IDP, AUTH, _settings


def test_viewer_allows_anonymous_when_auth_disabled(tmp_path: Path) -> None:
    app = create_app(_settings(tmp_path, auth_enabled=False))
    with app_client(app) as client:
        anonymous = client.get("/v1/baselines")
        assert anonymous.status_code == 200
        assert anonymous.json() == {"items": []}

        with_account = client.get("/v1/baselines", headers={"X-Account-Id": "t-1"})
        assert with_account.status_code == 200


def test_viewer_requires_bearer_when_auth_enabled(tmp_path: Path) -> None:
    app = create_app(
        _settings(tmp_path, auth_enabled=True), token_verifier=_IDP.verifier()
    )
    with app_client(app) as client:
        missing = client.get("/v1/baselines")
        assert missing.status_code == 401
        assert missing.json()["code"] == "auth.token_missing"

        spoofed = client.get("/v1/baselines", headers={"X-Account-Id": "t-1"})
        assert spoofed.status_code == 401
        assert spoofed.json()["code"] == "auth.token_missing"

        ok = client.get("/v1/baselines", headers=AUTH)
        assert ok.status_code == 200
