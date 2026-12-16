"""连接器服务出站 MCP runtime 契约。"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

COMMAND_PATTERN = r"^[A-Za-z0-9._/-]+$"
HTTP_URL_PATTERN = re.compile(r"^https?://\S+$")
Transport = Literal["http"]
ProtocolVersion = Literal["auto", "2025-03-26", "2026-07-28"]


class MCPToolRead(BaseModel):
    name: str
    title: str = ""
    description: str = ""
    input_schema: dict[str, Any] = Field(default_factory=dict)
    output_schema: dict[str, Any] | None = None
    annotations: dict[str, Any] = Field(default_factory=dict)


class MCPConnectionCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9._-]+$")
    transport: Transport = "http"
    url: str = Field(min_length=1, max_length=500)
    token: str | None = Field(default=None, max_length=4096)
    enabled: bool = True
    auto_approve: bool = False
    tools_allowlist: list[str] = Field(default_factory=list, max_length=100)
    timeout_seconds: int = Field(default=10, ge=1, le=120)
    protocol_version: ProtocolVersion = "auto"

    @field_validator("url")
    @classmethod
    def _check_url(cls, value: str) -> str:
        if not HTTP_URL_PATTERN.match(value.strip()):
            raise ValueError("url 必须是 http(s):// 开头的地址")
        return value

    def check(self) -> None:
        if not HTTP_URL_PATTERN.match(self.url.strip()):
            raise ValueError("url 必须是 http(s):// 开头的地址")


class MCPConnectionUpdate(BaseModel):
    name: str | None = Field(
        default=None, min_length=1, max_length=80, pattern=r"^[A-Za-z0-9._-]+$"
    )
    url: str | None = Field(default=None, max_length=500)
    token: str | None = Field(default=None, max_length=4096)
    enabled: bool | None = None
    auto_approve: bool | None = None
    tools_allowlist: list[str] | None = Field(default=None, max_length=100)
    timeout_seconds: int | None = Field(default=None, ge=1, le=120)
    protocol_version: ProtocolVersion | None = None

    @field_validator("url")
    @classmethod
    def _check_url(cls, value: str | None) -> str | None:
        if value is not None and not HTTP_URL_PATTERN.match(value.strip()):
            raise ValueError("url 必须是 http(s):// 开头的地址")
        return value


class MCPConnectionRead(BaseModel):
    id: str
    name: str
    transport: str = "http"
    url: str
    command: str | None = None
    args: list[str] = Field(default_factory=list)
    runtime: str = "python"
    image: str | None = None
    enabled: bool
    auto_approve: bool
    has_token: bool
    token_hint: str | None
    has_env: bool = False
    env_keys: list[str] = Field(default_factory=list)
    tools_allowlist: list[str]
    tools: list[MCPToolRead]
    timeout_seconds: int
    protocol_version: str
    last_status: str | None
    last_checked_at: datetime | None
    last_error: str | None
    created_at: datetime
    has_oauth: bool = False
    oauth_authorized: bool = False
    oauth_scopes: list[str] = Field(default_factory=list)
    oauth_expires_at: datetime | None = None
    oauth_authorization_server: str | None = None
    oauth_error: str | None = None


class MCPTestRead(BaseModel):
    ok: bool
    detail: str
    tools: list[MCPToolRead]
    auth_required: bool = False


class MCPOAuthStartRequest(BaseModel):
    next: str | None = None


class MCPOAuthStartRead(BaseModel):
    authorize_url: str
    expires_in: int


class MCPOAuthCallbackRequest(BaseModel):
    state: str = Field(min_length=1, max_length=8192)
    code: str = Field(min_length=1, max_length=8192)


class MCPOAuthCallbackRead(BaseModel):
    ok: bool
    redirect_path: str
    error: str | None = None


class MCPPresetRead(BaseModel):
    key: str
    name: str
    url: str
    description: str
    docs_url: str | None = None


class MCPPresetListRead(BaseModel):
    presets: list[MCPPresetRead]


class MCPRuntimeTarget(BaseModel):
    """一次出站 MCP 请求所需的连接描述;凭证只随内部请求传输。"""

    url: str = Field(min_length=1, max_length=500)
    token: str | None = Field(default=None, max_length=4096)
    protocol_version: str = "auto"
    timeout_seconds: float = Field(default=10.0, ge=1, le=120)


class MCPRuntimeListToolsRequest(BaseModel):
    target: MCPRuntimeTarget


class MCPRuntimeTool(BaseModel):
    name: str
    title: str = ""
    description: str = ""
    input_schema: dict[str, Any] = Field(default_factory=dict)
    output_schema: dict[str, Any] | None = None
    annotations: dict[str, Any] = Field(default_factory=dict)


class MCPRuntimeListToolsRead(BaseModel):
    tools: list[MCPRuntimeTool]


class MCPRuntimeCallRequest(BaseModel):
    target: MCPRuntimeTarget
    tool: str = Field(min_length=1, max_length=200)
    arguments: dict[str, Any] = Field(default_factory=dict)


class MCPRuntimeCallRead(BaseModel):
    is_error: bool = False
    text: str = ""
    structured_content: Any = None
    content_blocks: list[dict[str, Any]] = Field(default_factory=list)
