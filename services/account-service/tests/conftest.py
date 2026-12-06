"""测试装配:每用例独立 sqlite 库;鉴权开,TestIdP 真签 token(架构 §10)。

账号即隔离边界:token 的 account claim 就是 account_id(= users.id)。
库/客户端样板来自 common.service_testkit(见 AGENTS.md「测试编排」)。
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager

import httpx
from account_service.core.config import Settings
from account_service.main import create_app
from common.auth import JwtVerifier
from common.service_testkit import client_fixture, settings_factory
from common.testing import TestIdP
from fastapi.testclient import TestClient

_IDP = TestIdP()
# 以 account_id 直接签 token:不关心账号行的用例无需先注册
ACCOUNT_ID = "a" * 32
OTHER_ACCOUNT_ID = "b" * 32
ACCOUNT = _IDP.bearer(ACCOUNT_ID)
OTHER_ACCOUNT = _IDP.bearer(OTHER_ACCOUNT_ID)


def verifier():
    """与 _IDP 配套的校验器——自建 app 的测试用它注入 create_app。"""
    return _IDP.verifier()


_settings = settings_factory(Settings)


@contextmanager
def self_verified_client(tmp_path, **overrides) -> Iterator[TestClient]:
    """本 app 签发 + 本 app JWKS 验签:需要登录态账号的用例用它。

    `_IDP` verifier 只认 TestIdP 直接签的 token,注册流程拿到的
    access_token 必须由服务自己的 verifier 校验(经 ASGITransport,零网络)。
    """
    settings = _settings(tmp_path, **overrides)
    app = create_app(settings)
    verifier = JwtVerifier(
        issuer=settings.auth_issuer,
        audience=settings.auth_audience,
        transport=httpx.ASGITransport(app=app),
    )
    app.state.token_verifier = verifier
    with TestClient(app) as test_client:
        yield test_client
    asyncio.run(verifier.aclose())


client = client_fixture(
    create_app,
    _settings,
    app_kwargs=lambda: {"token_verifier": _IDP.verifier()},
)


def _register_account(
    client: TestClient, email: str = "alice@example.com", password: str = "hunter2ok"
) -> dict:
    """注册一个账号,返回 TokenResponse(account_id = users.id)。"""
    response = client.post(
        "/v1/auth/register", json={"email": email, "password": password}
    )
    assert response.status_code == 201, response.text
    return response.json()
