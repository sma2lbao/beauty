"""fetch 凭据注入:向 connector-service 取短时访问令牌,按白名单主机附加。

模型传 connection_id,本模块向 connector-service 的内部端点
`POST /v1/internal/connections/{connection_id}/fetch-token` 取回:

- access_token:用户授权连接对应的短时令牌(由 connector-service 惰性刷新);
- hosts:provider 声明的可携带凭据目标主机(精确或子域匹配);
- expires_at:令牌过期时间(仅参考;刷新由 connector-service 负责)。

安全约束:
- 令牌只放进本次出站请求的 Authorization 头,**不进工具结果、不进日志**;
- 只有目标 host 命中白名单才附加;重定向到白名单外的主机自动不带凭据;
- 错误只暴露工具错误码,不把上游令牌/凭据服务响应体塞进 hint;
- 账号由调用方传入(X-Account-Id),connector-service 侧再做账号隔离。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol
from urllib.parse import quote

import httpx
from common.security import ACCOUNT_HEADER, SECRET_HEADER

#: 连接器内部凭据签发端点。
FETCH_TOKEN_PATH = "/v1/internal/connections/{connection_id}/fetch-token"
#: 上游错误体进 hint 的截断长度。
ERROR_BODY_CHARS = 200


class CredentialError(Exception):
    """凭据解析失败;code 直接映射为工具错误码。"""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        hint: str = "",
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint
        self.retryable = retryable


@dataclass(frozen=True, slots=True)
class FetchCredential:
    """一次 fetch 的凭据:令牌 + 允许携带它的主机白名单。"""

    connection_id: str
    access_token: str
    token_type: str
    hosts: tuple[str, ...]

    def authorization_for(self, host: str) -> str | None:
        """目标 host 命中白名单(精确或子域)时返回 Authorization 值,否则 None。"""

        if not self.access_token:
            return None
        normalized = host.strip().lower().rstrip(".")
        for raw in self.hosts:
            allowed = raw.strip().lower().lstrip(".").rstrip(".")
            if not allowed:
                continue
            if normalized == allowed or normalized.endswith("." + allowed):
                return f"{self.token_type or 'Bearer'} {self.access_token}"
        return None


class CredentialResolver(Protocol):
    """凭据解析抽象(测试可注入假实现)。"""

    async def resolve(self, account_id: str, connection_id: str) -> FetchCredential:
        """按账号与连接 id 取短时凭据。"""

    async def aclose(self) -> None:
        """释放底层客户端。"""


class ConnectorCredentialClient:
    """经 connector-service 内部端点解析 fetch 凭据的 HTTP 客户端。"""

    def __init__(
        self,
        base_url: str,
        *,
        internal_secret: str = "",
        timeout_seconds: float = 10.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            timeout=timeout_seconds,
            transport=transport,
        )
        self._internal_secret = internal_secret

    async def resolve(self, account_id: str, connection_id: str) -> FetchCredential:
        """取凭据;非 200/超时/非法响应映射为 CredentialError。"""

        path = FETCH_TOKEN_PATH.format(connection_id=quote(connection_id, safe=""))
        headers = {
            ACCOUNT_HEADER: account_id,
            SECRET_HEADER: self._internal_secret,
        }
        try:
            response = await self._client.post(path, headers=headers)
        except httpx.TimeoutException as exc:
            raise CredentialError(
                "tool.timeout", "连接器凭据服务超时", hint=str(exc), retryable=True
            ) from exc
        except httpx.HTTPError as exc:
            raise CredentialError(
                "tool.upstream_unavailable",
                "连接器凭据服务不可达",
                hint=str(exc),
                retryable=True,
            ) from exc
        if response.status_code == 404:
            raise CredentialError(
                "tool.invalid_args",
                "连接不存在或不属于当前账号",
                hint="确认 connection_id 来自当前账号的有效连接",
            )
        if response.status_code == 409:
            raise CredentialError(
                "tool.fetch_blocked",
                "连接不可用(已撤销/过期/停用)",
                hint="请用户重新连接后再试",
            )
        if response.status_code != 200:
            detail = " ".join(response.text[:ERROR_BODY_CHARS].split())
            code = (
                "tool.upstream_unavailable"
                if response.status_code >= 500
                else "tool.fetch_failed"
            )
            raise CredentialError(
                code,
                f"连接器凭据服务返回 {response.status_code}",
                hint=detail,
                retryable=response.status_code >= 500,
            )
        try:
            data: Any = response.json()
        except ValueError as exc:
            raise CredentialError(
                "tool.fetch_failed", "连接器凭据响应不是合法 JSON"
            ) from exc
        if not isinstance(data, dict):
            raise CredentialError("tool.fetch_failed", "连接器凭据响应不是 JSON 对象")
        token = data.get("access_token")
        hosts_raw = data.get("hosts")
        if not isinstance(token, str) or not token.strip():
            raise CredentialError("tool.fetch_failed", "连接器凭据缺少 access_token")
        hosts = (
            tuple(str(item) for item in hosts_raw if isinstance(item, str))
            if isinstance(hosts_raw, list)
            else ()
        )
        return FetchCredential(
            connection_id=str(data.get("connection_id") or connection_id),
            access_token=token,
            token_type=str(data.get("token_type") or "Bearer"),
            hosts=hosts,
        )

    async def aclose(self) -> None:
        await self._client.aclose()
