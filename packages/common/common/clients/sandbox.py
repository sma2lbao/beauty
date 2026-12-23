"""workspace-service 沙箱的共享 HTTP 客户端。

沙箱引擎(microsandbox)在 workspace-service 侧实现,调用方(orchestrator /
tool-service)只依赖本模块的 Sandbox 协议;阶段 B 换 mTLS 或常驻连接时
注入点(token_provider)不变。

服务间调用沿用 TokenBroker 签发的内部 JWT:账号在 claim 里,请求只带
Authorization: Bearer,不发账号头。失败统一映射 UpstreamError(不可达 =
sandbox.unreachable,下游非 2xx / 响应非法 = sandbox.upstream_error)。
测试用 httpx.MockTransport 打桩,零网络。
"""

from __future__ import annotations

import base64
from collections.abc import Awaitable, Callable, Sequence
from typing import Any, Protocol

import httpx

from common.clients.sandbox_models import (
    ERROR_BODY_LIMIT,
    UNREACHABLE_CODE,
    UPSTREAM_ERROR_CODE,
    SandboxExecResult,
    SandboxInfo,
    SandboxManifest,
)
from common.clients.sandbox_models import (
    SandboxManifestEntry as SandboxManifestEntry,
)
from common.errors import UpstreamError
from common.middleware import inject_request_headers


class Sandbox(Protocol):
    """沙箱接口:生命周期 + 文件 + 命令执行。

    与 workspace-service 内部 API 一一对应;测试可注入 duck typing 的假实现。
    """

    async def create(
        self,
        account_id: str,
        *,
        kind: str = "generic",
        image: str | None = None,
        ttl_seconds: int | None = None,
        cpus: float | None = None,
        memory_mb: int | None = None,
        network: str | None = None,
        workspace_id: str | None = None,
        run_id: str | None = None,
    ) -> SandboxInfo: ...

    async def ensure(
        self,
        account_id: str,
        *,
        scope_key: str,
        kind: str = "generic",
        image: str | None = None,
        ttl_seconds: int | None = None,
        cpus: float | None = None,
        memory_mb: int | None = None,
        network: str | None = None,
        workspace_id: str | None = None,
        run_id: str | None = None,
    ) -> tuple[SandboxInfo, bool]: ...

    async def get(self, account_id: str, sandbox_id: str) -> SandboxInfo: ...

    async def exec(
        self,
        account_id: str,
        sandbox_id: str,
        argv: Sequence[str],
        *,
        cwd: str = "/workspace",
        env: dict[str, str] | None = None,
        stdin: str | None = None,
        timeout_seconds: int | None = None,
    ) -> SandboxExecResult: ...

    async def write_file(
        self, account_id: str, sandbox_id: str, path: str, data: bytes
    ) -> None: ...

    async def read_file(self, account_id: str, sandbox_id: str, path: str) -> bytes: ...

    async def manifest(
        self,
        account_id: str,
        sandbox_id: str,
        *,
        path: str = "/workspace",
        depth: int = 8,
        max_entries: int = 2000,
    ) -> SandboxManifest: ...

    async def checkpoint(
        self,
        account_id: str,
        *,
        scope_key: str,
        run_id: str | None = None,
        workspace_id: str | None = None,
    ) -> dict[str, Any]: ...

    async def put_git_repo(
        self,
        account_id: str,
        *,
        scope_key: str,
        repository: str,
        provider: str = "github",
        ref: str | None = None,
        path: str = "/workspace",
        workspace_id: str | None = None,
    ) -> dict[str, Any]: ...

    async def sync_git_repo(
        self,
        account_id: str,
        *,
        scope_key: str,
        path: str = "/workspace",
        ref: str | None = None,
    ) -> dict[str, Any]: ...

    async def list_git_repos(
        self, account_id: str, *, scope_key: str
    ) -> list[dict[str, Any]]: ...

    async def touch(self, account_id: str, sandbox_id: str) -> SandboxInfo: ...

    async def destroy(self, account_id: str, sandbox_id: str) -> None: ...

    async def aclose(self) -> None: ...


class SandboxClient:
    """workspace-service 沙箱 HTTP 客户端:服务间 Bearer,账号在 token claim 里。"""

    def __init__(
        self,
        base_url: str,
        timeout_seconds: float = 60.0,
        transport: httpx.AsyncBaseTransport | None = None,
        *,
        token_provider: Callable[[str], Awaitable[str]],
    ) -> None:
        self._client = httpx.AsyncClient(
            base_url=base_url,
            timeout=timeout_seconds,
            transport=transport,
            event_hooks={"request": [inject_request_headers]},
        )
        self._token_provider = token_provider

    async def create(
        self,
        account_id: str,
        *,
        kind: str = "generic",
        image: str | None = None,
        ttl_seconds: int | None = None,
        cpus: float | None = None,
        memory_mb: int | None = None,
        network: str | None = None,
        workspace_id: str | None = None,
        run_id: str | None = None,
    ) -> SandboxInfo:
        """创建沙箱:只传非 None 字段,让下游用自己的默认值。"""
        payload: dict[str, Any] = {"kind": kind}
        if image is not None:
            payload["image"] = image
        if ttl_seconds is not None:
            payload["ttl_seconds"] = ttl_seconds
        if cpus is not None:
            payload["cpus"] = cpus
        if memory_mb is not None:
            payload["memory_mb"] = memory_mb
        if network is not None:
            payload["network"] = network
        if workspace_id is not None:
            payload["workspace_id"] = workspace_id
        if run_id is not None:
            payload["run_id"] = run_id
        response = await self._request(
            "POST", "/v1/sandboxes", account_id, json=payload, expected=201
        )
        return SandboxInfo.from_payload(self._decode(response))

    async def ensure(
        self,
        account_id: str,
        *,
        scope_key: str,
        kind: str = "generic",
        image: str | None = None,
        ttl_seconds: int | None = None,
        cpus: float | None = None,
        memory_mb: int | None = None,
        network: str | None = None,
        workspace_id: str | None = None,
        run_id: str | None = None,
    ) -> tuple[SandboxInfo, bool]:
        """幂等 get-or-create:同一 (account_id, scope_key) 只有一个沙箱。

        下游新建返回 201、复用返回 200,调用方不感知差异;created 只用于
        日志/指标。多副本并发由下游 (account_id, scope_key) 唯一约束兜底。
        """
        payload: dict[str, Any] = {"kind": kind, "scope_key": scope_key}
        if image is not None:
            payload["image"] = image
        if ttl_seconds is not None:
            payload["ttl_seconds"] = ttl_seconds
        if cpus is not None:
            payload["cpus"] = cpus
        if memory_mb is not None:
            payload["memory_mb"] = memory_mb
        if network is not None:
            payload["network"] = network
        if workspace_id is not None:
            payload["workspace_id"] = workspace_id
        if run_id is not None:
            payload["run_id"] = run_id
        response = await self._request(
            "POST",
            "/v1/sandboxes:ensure",
            account_id,
            json=payload,
            expected=(200, 201),
        )
        body = self._decode(response)
        sandbox_payload = body.get("sandbox")
        if not isinstance(sandbox_payload, dict):
            raise UpstreamError(
                UPSTREAM_ERROR_CODE,
                "沙箱服务 ensure 响应缺少 sandbox",
                details={"status": response.status_code},
            )
        try:
            created = bool(body["created"])
        except KeyError as exc:
            raise UpstreamError(
                UPSTREAM_ERROR_CODE,
                "沙箱服务 ensure 响应缺少 created",
                details={"status": response.status_code},
            ) from exc
        return SandboxInfo.from_payload(dict(sandbox_payload)), created

    async def get(self, account_id: str, sandbox_id: str) -> SandboxInfo:
        """按 id 读沙箱(账号由 token claim 决定,越权一律 404)。"""
        response = await self._request(
            "GET", f"/v1/sandboxes/{sandbox_id}", account_id, expected=200
        )
        return SandboxInfo.from_payload(self._decode(response))

    async def exec(
        self,
        account_id: str,
        sandbox_id: str,
        argv: Sequence[str],
        *,
        cwd: str = "/workspace",
        env: dict[str, str] | None = None,
        stdin: str | None = None,
        timeout_seconds: int | None = None,
    ) -> SandboxExecResult:
        """在沙箱内执行命令;timeout_seconds 交给下游做服务端 cap。"""
        payload: dict[str, Any] = {"argv": list(argv), "cwd": cwd}
        if env is not None:
            payload["env"] = dict(env)
        if stdin is not None:
            payload["stdin"] = stdin
        if timeout_seconds is not None:
            payload["timeout_seconds"] = timeout_seconds
        response = await self._request(
            "POST",
            f"/v1/sandboxes/{sandbox_id}/exec",
            account_id,
            json=payload,
            expected=200,
        )
        return SandboxExecResult.from_payload(self._decode(response))

    async def write_file(
        self, account_id: str, sandbox_id: str, path: str, data: bytes
    ) -> None:
        """写文件:正文 base64 编码后走 JSON(204 即成功)。"""
        payload = {
            "path": path,
            "content_base64": base64.b64encode(data).decode("ascii"),
        }
        await self._request(
            "PUT",
            f"/v1/sandboxes/{sandbox_id}/files",
            account_id,
            json=payload,
            expected=204,
        )

    async def read_file(self, account_id: str, sandbox_id: str, path: str) -> bytes:
        """读文件:base64 解码回原始字节。"""
        response = await self._request(
            "GET",
            f"/v1/sandboxes/{sandbox_id}/files",
            account_id,
            params={"path": path},
            expected=200,
        )
        payload = self._decode(response)
        try:
            return base64.b64decode(str(payload["content_base64"]), validate=True)
        except (KeyError, TypeError, ValueError) as exc:
            raise UpstreamError(
                UPSTREAM_ERROR_CODE,
                "沙箱文件响应不是合法 base64",
                details={"path": path},
            ) from exc

    async def manifest(
        self,
        account_id: str,
        sandbox_id: str,
        *,
        path: str = "/workspace",
        depth: int = 8,
        max_entries: int = 2000,
    ) -> SandboxManifest:
        """读工作区清单:跳过依赖/构建目录,返回文件元数据与截断标记。"""
        response = await self._request(
            "GET",
            f"/v1/sandboxes/{sandbox_id}/manifest",
            account_id,
            params={
                "path": path,
                "depth": str(depth),
                "max_entries": str(max_entries),
            },
            expected=200,
        )
        return SandboxManifest.from_payload(self._decode(response))

    async def checkpoint(
        self,
        account_id: str,
        *,
        scope_key: str,
        run_id: str | None = None,
        workspace_id: str | None = None,
    ) -> dict[str, Any]:
        """触发会话工作区快照 checkpoint,返回快照元数据。"""
        payload: dict[str, Any] = {"scope_key": scope_key}
        if run_id is not None:
            payload["run_id"] = run_id
        if workspace_id is not None:
            payload["workspace_id"] = workspace_id
        response = await self._request(
            "POST",
            "/v1/workspace-snapshots:checkpoint",
            account_id,
            json=payload,
            expected=200,
        )
        return self._decode(response)

    async def put_git_repo(
        self,
        account_id: str,
        *,
        scope_key: str,
        repository: str,
        provider: str = "github",
        ref: str | None = None,
        path: str = "/workspace",
        workspace_id: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "scope_key": scope_key,
            "provider": provider,
            "repository": repository,
            "path": path,
        }
        if ref is not None:
            payload["ref"] = ref
        if workspace_id is not None:
            payload["workspace_id"] = workspace_id
        response = await self._request(
            "PUT", "/v1/git-repos", account_id, json=payload, expected=200
        )
        return self._decode(response)

    async def sync_git_repo(
        self,
        account_id: str,
        *,
        scope_key: str,
        path: str = "/workspace",
        ref: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"scope_key": scope_key, "path": path}
        if ref is not None:
            payload["ref"] = ref
        response = await self._request(
            "POST", "/v1/git-repos:sync", account_id, json=payload, expected=200
        )
        return self._decode(response)

    async def list_git_repos(
        self, account_id: str, *, scope_key: str
    ) -> list[dict[str, Any]]:
        response = await self._request(
            "GET",
            "/v1/git-repos",
            account_id,
            params={"scope_key": scope_key},
            expected=200,
        )
        payload = response.json()
        if not isinstance(payload, list):
            raise UpstreamError(UPSTREAM_ERROR_CODE, "沙箱服务仓库列表响应非法")
        return [dict(item) for item in payload if isinstance(item, dict)]

    async def touch(self, account_id: str, sandbox_id: str) -> SandboxInfo:
        """续期(滑动 TTL):返回更新后的沙箱描述。"""
        response = await self._request(
            "POST", f"/v1/sandboxes/{sandbox_id}/touch", account_id, expected=200
        )
        return SandboxInfo.from_payload(self._decode(response))

    async def destroy(self, account_id: str, sandbox_id: str) -> None:
        """销毁沙箱:204 视为成功(下游幂等)。"""
        await self._request(
            "DELETE", f"/v1/sandboxes/{sandbox_id}", account_id, expected=204
        )

    async def _request(
        self,
        method: str,
        path: str,
        account_id: str,
        *,
        json: dict[str, Any] | None = None,
        params: dict[str, str] | None = None,
        expected: int | tuple[int, ...],
    ) -> httpx.Response:
        """发一次内部请求:带 Bearer,统一映射传输层/非 2xx 失败。"""
        token = await self._token_provider(account_id)
        headers = {"Authorization": f"Bearer {token}"}
        try:
            response = await self._client.request(
                method, path, json=json, params=params, headers=headers
            )
        except httpx.HTTPError as exc:
            raise UpstreamError(UNREACHABLE_CODE, f"沙箱服务不可达:{exc}") from exc
        expected_statuses = (expected,) if isinstance(expected, int) else expected
        if response.status_code not in expected_statuses:
            raise UpstreamError(
                UPSTREAM_ERROR_CODE,
                f"沙箱服务返回 {response.status_code}",
                details={
                    "status": response.status_code,
                    "body": response.text[:ERROR_BODY_LIMIT],
                },
            )
        return response

    def _decode(self, response: httpx.Response) -> dict[str, Any]:
        """解析 JSON 对象响应;非法 JSON 也包 UpstreamError(不裸抛 ValueError)。"""
        try:
            payload = response.json()
        except ValueError as exc:
            raise UpstreamError(
                UPSTREAM_ERROR_CODE,
                "沙箱服务响应不是合法 JSON",
                details={
                    "status": response.status_code,
                    "body": response.text[:ERROR_BODY_LIMIT],
                },
            ) from exc
        if not isinstance(payload, dict):
            raise UpstreamError(
                UPSTREAM_ERROR_CODE,
                "沙箱服务响应不是 JSON 对象",
                details={
                    "status": response.status_code,
                    "body": response.text[:ERROR_BODY_LIMIT],
                },
            )
        return dict(payload)

    async def aclose(self) -> None:
        """关闭底层 HTTP 客户端。"""
        await self._client.aclose()
