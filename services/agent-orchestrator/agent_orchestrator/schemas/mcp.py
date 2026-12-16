"""MCP Client(stdio)契约。

HTTP MCP 连接已归 connector-service,本服务只管理 stdio 型 MCP(命令在
workspace-service 沙箱中拉起)。读端**永不返回** env 值:只回 has_env/env_keys。
读端仍保留 token/OAuth 字段以便前端共用同一份 MCPServer 类型,stdio 恒为
false/null/空列表。

`auto_approve`(免确认执行,默认 False)是账号对该 server 的信任声明:对话路径
(chat)不产生审批流,只有置 True 的工具才会被真正执行(§6.4 策略配置化)。
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

#: stdio 命令:只允许可执行名 + 相对路径,禁止空格/引号/管道等 shell 元字符
COMMAND_PATTERN = r"^[A-Za-z0-9._/-]+$"
#: env 变量名(POSIX):非法名字会被下游 shell/进程静默丢弃,这里直接拒
ENV_KEY_PATTERN = r"^[A-Za-z_][A-Za-z0-9_]*$"
MAX_ARGS = 50
MAX_ARG_LENGTH = 500
MAX_ENV_ITEMS = 50
MAX_ENV_VALUE_LENGTH = 2000

Runtime = Literal["python", "node"]


class MCPToolRead(BaseModel):
    name: str
    description: str = ""
    input_schema: dict[str, Any] = Field(default_factory=dict)
    #: MCP 工具注解(readOnlyHint/destructiveHint 等),原样透传;风险分级依赖它
    annotations: dict[str, Any] = Field(default_factory=dict)


class MCPServerCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9._-]+$")
    transport: Literal["stdio"] = "stdio"
    command: str = Field(min_length=1, max_length=200)
    args: list[str] = Field(default_factory=list, max_length=MAX_ARGS)
    env: dict[str, str] = Field(default_factory=dict)
    runtime: Runtime = "python"
    image: str | None = Field(default=None, max_length=120)
    enabled: bool = True
    # 免确认执行:信任该 server(默认关,写操作仍在任务里逐次确认)
    auto_approve: bool = False
    tools_allowlist: list[str] = Field(default_factory=list, max_length=100)
    timeout_seconds: int = Field(default=10, ge=1, le=120)

    @field_validator("command")
    @classmethod
    def _check_command(cls, value: str) -> str:
        if not re.fullmatch(COMMAND_PATTERN, value):
            raise ValueError("command 只允许字母数字与 . _ / -")
        return value

    @field_validator("args")
    @classmethod
    def _check_args(cls, value: list[str]) -> list[str]:
        for arg in value:
            if len(arg) > MAX_ARG_LENGTH:
                raise ValueError(f"args 单项不能超过 {MAX_ARG_LENGTH} 字符")
        return value

    @field_validator("env")
    @classmethod
    def _check_env(cls, value: dict[str, str]) -> dict[str, str]:
        if len(value) > MAX_ENV_ITEMS:
            raise ValueError(f"env 最多 {MAX_ENV_ITEMS} 项")
        for key, item in value.items():
            if not re.fullmatch(ENV_KEY_PATTERN, key):
                raise ValueError(f"env 变量名非法:{key}")
            if len(item) > MAX_ENV_VALUE_LENGTH:
                raise ValueError(
                    f"env 变量 {key} 的值不能超过 {MAX_ENV_VALUE_LENGTH} 字符"
                )
        return value


class MCPServerUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    """PATCH 载荷:字段全可选;跨字段约束由服务层合并现有值后统一校验。"""

    name: str | None = Field(
        default=None, min_length=1, max_length=80, pattern=r"^[A-Za-z0-9._-]+$"
    )
    command: str | None = Field(default=None, max_length=200)
    args: list[str] | None = Field(default=None, max_length=MAX_ARGS)
    env: dict[str, str] | None = None
    runtime: Runtime | None = None
    image: str | None = Field(default=None, max_length=120)
    enabled: bool | None = None
    auto_approve: bool | None = None
    tools_allowlist: list[str] | None = Field(default=None, max_length=100)
    timeout_seconds: int | None = Field(default=None, ge=1, le=120)


class MCPServerRead(BaseModel):
    id: str
    name: str
    transport: str
    url: str  # stdio 恒为空字符串
    command: str | None
    args: list[str]
    runtime: str
    image: str | None
    enabled: bool
    auto_approve: bool
    has_token: bool
    token_hint: str | None
    has_env: bool
    env_keys: list[str]  # 只有 key 名,绝不含值
    tools_allowlist: list[str]
    tools: list[MCPToolRead]
    timeout_seconds: int
    #: ok | error(最后一次测试时的状态)
    last_status: str | None
    last_checked_at: datetime | None
    last_error: str | None
    created_at: datetime
    #: HTTP MCP 的浏览器 OAuth 状态;stdio 恒为 false/null/空列表(前端共用类型)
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
    #: HTTP MCP 的重新授权提示;stdio 恒为 False(前端共用类型)
    auth_required: bool = False
