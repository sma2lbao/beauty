"""common.security 账号依赖:严格/可选/只读/内部四种语义(characterization 下沉后)。

矩阵要点:
- 无 verifier(鉴权关闭)才认 X-Account-Id,缺失时严格依赖 401;
- 有 verifier 时只认 Bearer,伪造账号头无效;
- 可选/只读变体只在明确允许匿名的场景返回 None。
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Annotated, Any

import pytest
from common.middleware import install_app_error_handler
from common.security import (
    get_account_id,
    get_internal_account_id,
    get_optional_account_id,
    get_principal,
    get_viewer_account_id,
    make_internal_account_dependency,
)
from common.testing import TestIdP
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

_IDP = TestIdP()
_VERIFIER = _IDP.verifier()
TOKEN = _IDP.bearer("t-1")
OTHER = _IDP.bearer("t-2")
_CUSTOM_INTERNAL = make_internal_account_dependency(error_message="自定义缺失文案")


def _app(*, verifier: Any = None) -> FastAPI:
    """最小应用:每个变体一个端点,只暴露解析结果。"""
    app = FastAPI()
    install_app_error_handler(app)
    if verifier is not None:
        app.state.token_verifier = verifier

    @app.get("/strict")
    async def strict(account_id: Annotated[str, Depends(get_account_id)]) -> dict:
        return {"account_id": account_id}

    @app.get("/principal")
    async def principal_endpoint(
        principal: Annotated[Any, Depends(get_principal)],
    ) -> dict:
        return {
            "account_id": principal.account_id,
            "subject": principal.subject,
            "scopes": list(principal.scopes),
        }

    @app.get("/optional")
    async def optional(
        account_id: Annotated[str | None, Depends(get_optional_account_id)],
    ) -> dict:
        return {"account_id": account_id}

    @app.get("/viewer")
    async def viewer(
        account_id: Annotated[str | None, Depends(get_viewer_account_id)],
    ) -> dict:
        return {"account_id": account_id}

    @app.get("/internal")
    async def internal(
        account_id: Annotated[str, Depends(get_internal_account_id)],
    ) -> dict:
        return {"account_id": account_id}

    @app.get("/internal-custom")
    async def internal_custom(
        account_id: Annotated[str, Depends(_CUSTOM_INTERNAL)],
    ) -> dict:
        return {"account_id": account_id}

    return app


@pytest.fixture
def disabled() -> Iterator[TestClient]:
    with TestClient(_app()) as client:
        yield client


@pytest.fixture
def enabled() -> Iterator[TestClient]:
    with TestClient(_app(verifier=_VERIFIER)) as client:
        yield client


def test_strict_falls_back_to_header_only_when_auth_disabled(
    disabled: TestClient,
) -> None:
    missing = disabled.get("/strict")
    assert missing.status_code == 401
    assert missing.json()["code"] == "auth.account_missing"

    ok = disabled.get("/strict", headers={"X-Account-Id": "t-9"})
    assert ok.status_code == 200
    assert ok.json() == {"account_id": "t-9"}


def test_strict_rejects_missing_or_spoofed_token(enabled: TestClient) -> None:
    missing = enabled.get("/strict")
    assert missing.status_code == 401
    assert missing.json()["code"] == "auth.token_missing"

    spoofed = enabled.get("/strict", headers={"X-Account-Id": "t-1"})
    assert spoofed.status_code == 401
    assert spoofed.json()["code"] == "auth.token_missing"

    garbage = enabled.get("/strict", headers={"Authorization": "Bearer nope"})
    assert garbage.status_code == 401
    assert garbage.json()["code"] == "auth.token_invalid"


def test_strict_account_comes_from_token_claim(enabled: TestClient) -> None:
    resp = enabled.get(
        "/strict",
        headers={**TOKEN, "X-Account-Id": "t-9"},  # 请求头必须被忽略
    )
    assert resp.status_code == 200
    assert resp.json() == {"account_id": "t-1"}


def test_principal_header_mode_has_no_subject(disabled: TestClient) -> None:
    resp = disabled.get("/principal", headers={"X-Account-Id": "t-9"})
    assert resp.status_code == 200
    assert resp.json() == {"account_id": "t-9", "subject": "", "scopes": []}


def test_principal_token_mode_keeps_subject(enabled: TestClient) -> None:
    resp = enabled.get("/principal", headers=TOKEN)
    assert resp.status_code == 200
    assert resp.json() == {"account_id": "t-1", "subject": "u1", "scopes": []}


def test_optional_allows_anonymous_in_both_modes(
    disabled: TestClient, enabled: TestClient
) -> None:
    assert disabled.get("/optional").json() == {"account_id": None}
    assert enabled.get("/optional").json() == {"account_id": None}
    # 开启鉴权时账号头不参与解析
    assert enabled.get("/optional", headers={"X-Account-Id": "t-1"}).json() == {
        "account_id": None
    }


def test_optional_still_validates_presented_bearer(enabled: TestClient) -> None:
    garbage = enabled.get("/optional", headers={"Authorization": "Bearer nope"})
    assert garbage.status_code == 401
    assert garbage.json()["code"] == "auth.token_invalid"

    ok = enabled.get("/optional", headers=OTHER)
    assert ok.json() == {"account_id": "t-2"}


def test_viewer_is_anonymous_only_when_auth_disabled(
    disabled: TestClient, enabled: TestClient
) -> None:
    assert disabled.get("/viewer").json() == {"account_id": None}
    assert disabled.get("/viewer", headers={"X-Account-Id": "t-9"}).json() == {
        "account_id": "t-9"
    }

    missing = enabled.get("/viewer")
    assert missing.status_code == 401
    assert missing.json()["code"] == "auth.token_missing"

    ok = enabled.get("/viewer", headers=TOKEN)
    assert ok.json() == {"account_id": "t-1"}


def test_internal_dependency_requires_account_header(disabled: TestClient) -> None:
    missing = disabled.get("/internal")
    assert missing.status_code == 401
    assert missing.json()["code"] == "auth.account_missing"
    assert "内部调用" in missing.json()["message"]

    ok = disabled.get("/internal", headers={"X-Account-Id": "t-9"})
    assert ok.json() == {"account_id": "t-9"}


def test_internal_dependency_message_is_configurable(disabled: TestClient) -> None:
    missing = disabled.get("/internal-custom")
    assert missing.status_code == 401
    assert missing.json()["message"] == "自定义缺失文案"
