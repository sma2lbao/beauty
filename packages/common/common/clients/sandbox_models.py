"""workspace-service 沙箱客户端的数据模型与错误常量。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from common.errors import UpstreamError

#: 下游错误响应体截断长度(避免把整段 HTML/堆栈塞进 details)
ERROR_BODY_LIMIT = 200
#: 下游不可达(连接/超时等传输层失败)
UNREACHABLE_CODE = "sandbox.unreachable"
#: 下游返回非 2xx 或响应体无法解析
UPSTREAM_ERROR_CODE = "sandbox.upstream_error"


def _optional_str(value: Any) -> str | None:
    """可空字符串字段:None 原样返回,其余转 str。"""
    return None if value is None else str(value)


def _optional_datetime(payload: dict[str, Any], key: str) -> datetime | None:
    """可空时间字段:ISO 8601 解析;缺失返回 None,非法值映射 UpstreamError。"""
    raw = payload.get(key)
    if raw is None:
        return None
    try:
        return datetime.fromisoformat(str(raw))
    except ValueError as exc:
        raise UpstreamError(
            UPSTREAM_ERROR_CODE,
            f"沙箱服务响应字段 {key} 不是合法时间",
            details={"value": str(raw)[:ERROR_BODY_LIMIT]},
        ) from exc


@dataclass(frozen=True, slots=True)
class SandboxInfo:
    """沙箱描述(字段对齐 workspace-service 的 SandboxRead)。"""

    id: str
    name: str
    status: str
    kind: str = "generic"
    provider: str = ""
    image: str | None = None
    cpus: float = 0.0
    memory_mb: int = 0
    network: str = "deny"
    workspace_id: str | None = None
    run_id: str | None = None
    created_at: datetime | None = None
    last_used_at: datetime | None = None
    expires_at: datetime | None = None
    last_error: str | None = None

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> SandboxInfo:
        """从下游 JSON 构造;缺必填字段/类型不符时映射 UpstreamError。"""
        try:
            return cls(
                id=str(payload["id"]),
                name=str(payload["name"]),
                status=str(payload["status"]),
                kind=str(payload.get("kind", "generic")),
                provider=str(payload.get("provider", "")),
                image=_optional_str(payload.get("image")),
                cpus=float(payload.get("cpus", 0.0)),
                memory_mb=int(payload.get("memory_mb", 0)),
                network=str(payload.get("network") or "deny"),
                workspace_id=_optional_str(payload.get("workspace_id")),
                run_id=_optional_str(payload.get("run_id")),
                created_at=_optional_datetime(payload, "created_at"),
                last_used_at=_optional_datetime(payload, "last_used_at"),
                expires_at=_optional_datetime(payload, "expires_at"),
                last_error=_optional_str(payload.get("last_error")),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise UpstreamError(
                UPSTREAM_ERROR_CODE,
                "沙箱服务响应格式非法",
                details={"body": str(payload)[:ERROR_BODY_LIMIT]},
            ) from exc


@dataclass(frozen=True, slots=True)
class SandboxManifestEntry:
    """工作区清单条目(对齐 workspace-service 的 SandboxFileEntry)。"""

    path: str
    name: str
    kind: str
    size_bytes: int | None = None
    modified: float | None = None

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> SandboxManifestEntry:
        try:
            path = str(payload["path"])
            return cls(
                path=path,
                name=str(payload.get("name") or path.rsplit("/", 1)[-1]),
                kind=str(payload.get("kind") or "other"),
                size_bytes=(
                    None
                    if payload.get("size_bytes") is None
                    else int(payload["size_bytes"])
                ),
                modified=(
                    None
                    if payload.get("modified") is None
                    else float(payload["modified"])
                ),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise UpstreamError(
                UPSTREAM_ERROR_CODE,
                "沙箱清单条目格式非法",
                details={"body": str(payload)[:ERROR_BODY_LIMIT]},
            ) from exc


@dataclass(frozen=True, slots=True)
class SandboxManifest:
    """工作区清单(供快照基线与变更 diff)。"""

    path: str
    entries: tuple[SandboxManifestEntry, ...]
    truncated: bool

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> SandboxManifest:
        raw_entries = payload.get("entries")
        if not isinstance(raw_entries, list):
            raise UpstreamError(
                UPSTREAM_ERROR_CODE,
                "沙箱清单响应缺少 entries",
                details={"body": str(payload)[:ERROR_BODY_LIMIT]},
            )
        return cls(
            path=str(payload.get("path") or "/workspace"),
            entries=tuple(
                SandboxManifestEntry.from_payload(dict(entry))
                for entry in raw_entries
                if isinstance(entry, dict)
            ),
            truncated=bool(payload.get("truncated", False)),
        )


@dataclass(frozen=True, slots=True)
class SandboxExecResult:
    """沙箱内一次命令执行的结果(字段对齐 SandboxExecRead)。"""

    exit_code: int
    stdout: str
    stderr: str
    duration_ms: int
    truncated: bool

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> SandboxExecResult:
        """从下游 JSON 构造;缺必填字段/类型不符时映射 UpstreamError。"""
        try:
            return cls(
                exit_code=int(payload["exit_code"]),
                stdout=str(payload.get("stdout", "")),
                stderr=str(payload.get("stderr", "")),
                duration_ms=int(payload.get("duration_ms", 0)),
                truncated=bool(payload.get("truncated", False)),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise UpstreamError(
                UPSTREAM_ERROR_CODE,
                "沙箱服务响应格式非法",
                details={"body": str(payload)[:ERROR_BODY_LIMIT]},
            ) from exc
