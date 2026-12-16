"""连接器服务的 MCP 浏览器 OAuth:发现、注册、回调和刷新。"""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import httpx2
import pytest
from common.errors import AppError
from connector_service.mcp import oauth as mcp_oauth
from connector_service.mcp.crypto import decrypt_token, encrypt_token
from connector_service.models.mcp import MCPConnectionAuth
from connector_service.repositories import MCPConnectionAuthRepository
from database.session import session_scope

from tests.mcp_oauth_support import (
    AUTHORIZE_ENDPOINT,
    ISSUER,
    REDIRECT_URI,
    RESOURCE_URL,
    TOKEN_ENDPOINT,
    FakeAuthServer,
    FakeMissingMetadata,
    database,
    seed_connection,
    settings,
)
from tests.test_mcp_runtime import modern_handler


def test_discovery_uses_hint_and_falls_back_to_well_known() -> None:
    async def scenario() -> None:
        server = FakeAuthServer()
        prm = await mcp_oauth.discover_protected_resource(
            RESOURCE_URL,
            hint=f"{ISSUER}/custom-prm",
            transport=server.transport,
        )
        assert prm["authorization_servers"] == [ISSUER]
        assert any("/custom-prm" in url for url in server.seen)

        origin_server = FakeAuthServer()
        async with httpx.AsyncClient(transport=origin_server.transport):
            prm = await mcp_oauth.discover_protected_resource(
                "http://resource.local/some/path",
                transport=origin_server.transport,
            )
        assert prm["resource"] == RESOURCE_URL
        assert any(
            url.startswith("http://resource.local/.well-known/oauth-protected-resource")
            for url in origin_server.seen
        )

    asyncio.run(scenario())


def test_discovery_failure_codes_are_classified() -> None:
    async def scenario() -> None:
        missing = FakeMissingMetadata()
        with pytest.raises(AppError) as exc:
            await mcp_oauth.discover_protected_resource(
                RESOURCE_URL, transport=missing.transport
            )
        assert exc.value.code == "mcp.oauth_discovery_failed"

        transport = httpx.MockTransport(
            lambda request: httpx.Response(200, json={"not": "valid"})
        )
        with pytest.raises(AppError) as bad:
            await mcp_oauth.discover_protected_resource(
                RESOURCE_URL, transport=transport
            )
        assert bad.value.code == "mcp.oauth_discovery_invalid"

    asyncio.run(scenario())


def test_authorization_server_metadata_and_registration(tmp_path: Path) -> None:
    async def scenario() -> None:
        server = FakeAuthServer()
        metadata = await mcp_oauth.discover_authorization_server(
            ISSUER, transport=server.transport
        )
        assert metadata["token_endpoint"] == TOKEN_ENDPOINT
        registration = await mcp_oauth.register_client(
            metadata,
            REDIRECT_URI,
            client_name="beauty-moon test",
            transport=server.transport,
        )
        assert registration["client_id"] == "client-1"

        no_reg = dict(metadata)
        no_reg.pop("registration_endpoint")
        with pytest.raises(AppError) as exc:
            await mcp_oauth.register_client(
                no_reg,
                REDIRECT_URI,
                client_name="beauty-moon test",
                transport=server.transport,
            )
        assert exc.value.code == "mcp.oauth_registration_unsupported"

    asyncio.run(scenario())


def test_state_sign_verify_and_expiry(tmp_path: Path) -> None:
    settings_obj = settings(tmp_path)
    state = mcp_oauth.sign_state(
        settings_obj,
        {
            "account_id": "t-1",
            "connection_id": "c-1",
            "ts": int(time.time()),
        },
    )
    payload = mcp_oauth.verify_state(settings_obj, state)
    assert payload["connection_id"] == "c-1"
    with pytest.raises(AppError):
        mcp_oauth.verify_state(settings_obj, state + "x")
    expired = mcp_oauth.sign_state(
        settings_obj,
        {"account_id": "t-1", "ts": 1},
    )
    with pytest.raises(AppError):
        mcp_oauth.verify_state(settings_obj, expired)


def test_start_authorization_builds_pkce_url_and_registers_client(
    tmp_path: Path,
) -> None:
    settings_obj = settings(tmp_path)
    auth_server = FakeAuthServer()

    async def scenario() -> tuple[str, dict[str, Any]]:
        factory = await database(settings_obj)
        try:
            connection_id = await seed_connection(factory)
            async with session_scope(factory) as session:
                url = await mcp_oauth.start_authorization(
                    session,
                    "t-1",
                    connection_id,
                    settings=settings_obj,
                    secret="mcp-secret",
                    transport=auth_server.transport,
                )
            async with session_scope(factory) as session:
                row = await MCPConnectionAuthRepository(session).get_for_connection(
                    "t-1", connection_id
                )
                assert row is not None
                return url, {
                    "client_id": row.client_id,
                    "client_secret": decrypt_token(
                        "mcp-secret", row.encrypted_client_secret
                    ),
                    "token_endpoint": row.token_endpoint,
                    "authorization_server": row.authorization_server,
                    "scopes": list(row.scopes or []),
                }
        finally:
            await factory.engine.dispose()

    url, snapshot = asyncio.run(scenario())
    assert snapshot == {
        "client_id": "client-1",
        "client_secret": "client-secret-1",
        "token_endpoint": TOKEN_ENDPOINT,
        "authorization_server": ISSUER,
        "scopes": ["mcp.read"],
    }
    parsed = urlsplit(url)
    assert f"{parsed.scheme}://{parsed.netloc}{parsed.path}" == AUTHORIZE_ENDPOINT
    query = parse_qs(parsed.query)
    assert query["response_type"] == ["code"]
    assert query["client_id"] == ["client-1"]
    assert query["redirect_uri"] == [REDIRECT_URI]
    assert query["code_challenge_method"] == ["S256"]
    assert query["scope"] == ["mcp.read"]
    assert query["resource"] == [RESOURCE_URL]
    assert query["state"]


def test_complete_authorization_stores_tokens_and_refreshes_tools(
    tmp_path: Path,
) -> None:
    settings_obj = settings(tmp_path)
    auth_server = FakeAuthServer()

    async def scenario() -> dict[str, Any]:
        factory = await database(settings_obj)
        try:
            connection_id = await seed_connection(factory, status="auth_required")
            async with session_scope(factory) as session:
                url = await mcp_oauth.start_authorization(
                    session,
                    "t-1",
                    connection_id,
                    settings=settings_obj,
                    secret="mcp-secret",
                    transport=auth_server.transport,
                    next_path="/connectors",
                )
            state = parse_qs(urlsplit(url).query)["state"][0]
            async with session_scope(factory) as session:
                result = await mcp_oauth.complete_authorization(
                    session,
                    state=state,
                    code="code-1",
                    settings=settings_obj,
                    secret="mcp-secret",
                    transport=auth_server.transport,
                    mcp_transport=httpx2.MockTransport(modern_handler),
                )
            async with session_scope(factory) as session:
                row = await MCPConnectionAuthRepository(session).get_for_connection(
                    "t-1", connection_id
                )
                assert row is not None
                return {
                    "result": result.model_dump(),
                    "access": decrypt_token("mcp-secret", row.encrypted_access_token),
                    "refresh": decrypt_token("mcp-secret", row.encrypted_refresh_token),
                    "scopes": list(row.scopes or []),
                }
        finally:
            await factory.engine.dispose()

    snapshot = asyncio.run(scenario())
    assert snapshot["result"]["ok"] is True
    assert snapshot["result"]["redirect_path"].startswith("/connectors?")
    assert snapshot["access"] == "access-1"
    assert snapshot["refresh"] == "refresh-1"
    assert snapshot["scopes"] == ["mcp.read"]
    assert auth_server.token_forms[0]["grant_type"] == ["authorization_code"]
    assert auth_server.token_forms[0]["code_verifier"]
    assert auth_server.token_forms[0]["resource"] == [RESOURCE_URL]


def test_complete_authorization_rejects_tampered_state(tmp_path: Path) -> None:
    settings_obj = settings(tmp_path)

    async def scenario() -> None:
        factory = await database(settings_obj)
        try:
            async with session_scope(factory) as session:
                with pytest.raises(AppError) as exc:
                    await mcp_oauth.complete_authorization(
                        session,
                        state="bad-state",
                        code="code-1",
                        settings=settings_obj,
                        secret="mcp-secret",
                    )
                assert exc.value.code == "mcp.oauth_state_invalid"
        finally:
            await factory.engine.dispose()

    asyncio.run(scenario())


def test_access_token_refreshes_expired_token(tmp_path: Path) -> None:
    settings_obj = settings(tmp_path)
    auth_server = FakeAuthServer()

    async def scenario() -> str | None:
        factory = await database(settings_obj)
        try:
            connection_id = await seed_connection(factory)
            async with session_scope(factory) as session:
                session.add(
                    MCPConnectionAuth(
                        account_id="t-1",
                        connection_id=connection_id,
                        authorization_server=ISSUER,
                        token_endpoint=TOKEN_ENDPOINT,
                        client_id="client-1",
                        encrypted_client_secret=encrypt_token(
                            "mcp-secret", "client-secret-1"
                        ),
                        redirect_uri=REDIRECT_URI,
                        encrypted_access_token=encrypt_token(
                            "mcp-secret", "old-access"
                        ),
                        encrypted_refresh_token=encrypt_token(
                            "mcp-secret", "refresh-1"
                        ),
                        expires_at=datetime.now(UTC) - timedelta(minutes=5),
                    )
                )
            async with session_scope(factory) as session:
                token = await mcp_oauth.access_token(
                    session,
                    "t-1",
                    connection_id,
                    settings=settings_obj,
                    secret="mcp-secret",
                    transport=auth_server.transport,
                )
            return token
        finally:
            await factory.engine.dispose()

    token = asyncio.run(scenario())
    assert token == "access-1"
    assert auth_server.token_forms[0]["grant_type"] == ["refresh_token"]
    assert auth_server.token_forms[0]["resource"] == [RESOURCE_URL]


def test_access_token_is_none_when_oauth_disabled(tmp_path: Path) -> None:
    settings_obj = settings(tmp_path, mcp_oauth_enabled=False)

    async def scenario() -> None:
        factory = await database(settings_obj)
        try:
            async with session_scope(factory) as session:
                assert (
                    await mcp_oauth.access_token(
                        session,
                        "t-1",
                        "missing",
                        settings=settings_obj,
                        secret="mcp-secret",
                    )
                    is None
                )
        finally:
            await factory.engine.dispose()

    asyncio.run(scenario())
