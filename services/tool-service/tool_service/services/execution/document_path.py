"""文档生成工具的执行路径:进程内生成字节 → 沙箱 write_file 落盘。

与 sandbox helper 路径的区别:docx/xlsx/pptx/pdf 的渲染依赖 Python 文档库,
在 tool-service 进程内完成(纯内存,不碰宿主文件系统);写盘仍走 workspace-service
的沙箱文件 API(``/workspace`` 内的路径),与 write/edit 的工具语义一致。
"""

from __future__ import annotations

import asyncio
import posixpath
from typing import Any

from common.errors import UpstreamError
from common.tools import ToolDescriptor, ToolExecuteResponse

from tool_service.constants import DENY_WRITE_PARTS, MAX_PATH_BYTES
from tool_service.services.documents import (
    DOCUMENT_TOOLS,
    DocumentError,
    build_document,
)
from tool_service.services.execution import limits
from tool_service.services.execution.models import (
    ExecutionContext,
    ExecutionOutcome,
    _elapsed_ms,
)
from tool_service.services.helpers import WORKSPACE_ROOT
from tool_service.services.sandbox import SandboxProvider, scope_key_for

#: 工具名 → 要求的扩展名
_EXPECTED_SUFFIX = {
    "docx_create": ".docx",
    "xlsx_create": ".xlsx",
    "pptx_create": ".pptx",
    "pdf_create": ".pdf",
}


def resolve_document_path(raw: Any, suffix: str) -> tuple[str, str]:
    """把用户路径归一成 (沙箱绝对路径, 相对路径);越界/非法抛 DocumentError。"""
    if not isinstance(raw, str) or not raw.strip():
        raise DocumentError("tool.invalid_args", "path 必须是非空字符串")
    if "\x00" in raw or any(ord(char) < 32 for char in raw):
        raise DocumentError("tool.invalid_path", "path 不能包含控制字符")
    if len(raw.encode("utf-8")) > MAX_PATH_BYTES:
        raise DocumentError("tool.path_too_long", "path 超过长度上限")
    if raw.startswith("/"):
        prefix = WORKSPACE_ROOT.rstrip("/") + "/"
        if not raw.startswith(prefix):
            raise DocumentError(
                "tool.invalid_path",
                "path 必须是工作区内的路径",
                f"用相对路径,或以 {WORKSPACE_ROOT}/ 开头",
            )
        relative = raw[len(prefix) :]
    else:
        relative = raw
    normalized = posixpath.normpath(relative)
    if (
        normalized in ("", ".", "..")
        or normalized.startswith("../")
        or normalized.startswith("/")
    ):
        raise DocumentError(
            "tool.invalid_path",
            "path 不能越出工作区",
            "用工作区内的相对路径",
        )
    parts = normalized.split("/")
    denied = {part.casefold() for part in DENY_WRITE_PARTS}
    if any(part.casefold() in denied for part in parts):
        raise DocumentError("tool.invalid_path", "path 命中写入拒绝名单")
    if not normalized.lower().endswith(suffix):
        raise DocumentError(
            "tool.invalid_args",
            f"path 必须以 {suffix} 结尾",
            "扩展名决定生成格式",
        )
    return f"{WORKSPACE_ROOT}/{normalized}", normalized


class DocumentExecutionMixin:
    """文档生成工具的执行路径。"""

    _sandbox: SandboxProvider

    async def _run_document(
        self,
        context: ExecutionContext,
        descriptor: ToolDescriptor,
        arguments: dict[str, Any],
        started: float,
    ) -> ExecutionOutcome:
        spec = DOCUMENT_TOOLS.get(descriptor.name)
        if spec is None:
            return self._failure(
                context,
                descriptor,
                "tool.not_supported",
                f"工具 {descriptor.name} 不是文档生成工具",
                duration_ms=_elapsed_ms(started),
            )
        _fmt, content_type, kind = spec
        suffix = _EXPECTED_SUFFIX[descriptor.name]
        try:
            absolute_path, relative_path = resolve_document_path(
                arguments.get("path"), suffix
            )
            # 文档渲染是同步 CPU/内存操作,放到线程里避免阻塞事件循环。
            generated = await asyncio.to_thread(
                build_document, descriptor.name, arguments
            )
        except DocumentError as exc:
            return self._failure(
                context,
                descriptor,
                exc.code,
                exc.message,
                hint=exc.hint,
                duration_ms=_elapsed_ms(started),
            )
        except Exception as exc:  # noqa: BLE001 - 渲染库异常转模型可见错误
            return self._failure(
                context,
                descriptor,
                "tool.render_failed",
                "文档渲染失败",
                hint=f"{type(exc).__name__}: {exc}"[: limits.ERROR_DETAIL_CHARS],
                retryable=False,
                duration_ms=_elapsed_ms(started),
            )

        timeout = self._timeout_seconds(context, descriptor)
        scope_key = scope_key_for(
            context.account_id,
            sandbox_scope=context.sandbox_scope,
            conversation_id=context.conversation_id,
            run_id=context.run_id,
        )
        try:
            sandbox_id = await asyncio.wait_for(
                self._sandbox.ensure(
                    context.account_id, scope_key=scope_key, run_id=context.run_id
                ),
                timeout + limits.SANDBOX_CALL_GRACE_SECONDS,
            )
        except TimeoutError:
            return self._failure(
                context,
                descriptor,
                "tool.timeout",
                "获取沙箱超时",
                hint="稍后重试;持续超时请检查 workspace-service",
                retryable=True,
                duration_ms=_elapsed_ms(started),
            )
        except UpstreamError as exc:
            return self._upstream_failure(context, descriptor, exc, started)
        try:
            await asyncio.wait_for(
                self._sandbox.write_file(
                    context.account_id, sandbox_id, absolute_path, generated.data
                ),
                timeout + limits.SANDBOX_CALL_GRACE_SECONDS,
            )
        except TimeoutError:
            return self._failure(
                context,
                descriptor,
                "tool.timeout",
                f"写入文档超时({int(timeout)} 秒)",
                hint="稍后重试;或减少文档体积",
                retryable=True,
                duration_ms=_elapsed_ms(started),
                sandbox_id=sandbox_id,
            )
        except UpstreamError as exc:
            return self._upstream_failure(
                context, descriptor, exc, started, sandbox_id=sandbox_id
            )
        finally:
            await self._touch(context, sandbox_id)

        result: dict[str, Any] = {
            "ok": True,
            "path": relative_path,
            "filename": relative_path.rsplit("/", 1)[-1],
            "bytes": len(generated.data),
            "content_type": content_type,
            "kind": kind,
            "sha256": generated.sha256,
            "notes": [],
        }
        return ExecutionOutcome(
            descriptor=descriptor,
            response=ToolExecuteResponse(
                ok=True,
                result=result,
                duration_ms=_elapsed_ms(started),
                tool_call_id=context.tool_call_id,
            ),
            sandbox_id=sandbox_id,
        )
