"""沙箱契约:创建/读取/执行/文件读写/幂等 ensure。

上限在这里做**请求侧**硬校验;服务层还会按配置(sandbox_max_ttl_seconds 等)
再收紧一次,配置可以比这里的硬上限更保守。
"""

from __future__ import annotations

import ipaddress
import re
from datetime import datetime
from typing import Any, Literal

from common.errors import AppError
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

WORKSPACE_ROOT = "/workspace"
DEFAULT_CWD = WORKSPACE_ROOT
MAX_TTL_SECONDS = 7200
MAX_CPUS = 4.0
MAX_MEMORY_MB = 4096
MAX_ARGV = 64
MAX_EXEC_TIMEOUT_SECONDS = 600
MAX_PATH_LENGTH = 512
MAX_ENV_ITEMS = 64
MAX_STDIN_CHARS = 1_000_000
MAX_BASE64_CHARS = 16_000_000
# 文件树列举:深度与条目数硬上限(服务层按这两个值再截断一次)
MAX_TREE_DEPTH = 4
MAX_TREE_ENTRIES = 500
# 工作区清单(交付物回收/快照基线用):比交互式文件树更深、条目更多
MAX_MANIFEST_DEPTH = 8
MAX_MANIFEST_ENTRIES = 2000
# ensure 幂等键(设计 §11.2):conversation:<conversation_id> / run:<run_id>,最长 96
MAX_SCOPE_KEY_LENGTH = 96
SCOPE_KEY_PATTERN = r"^[a-z0-9:_-]+$"
# 出网策略:单沙箱规则/端口上限,防止一条策略把匹配面撑得过大
MAX_EGRESS_RULES = 64
MAX_EGRESS_PORTS = 8
MAX_EGRESS_HOST_LENGTH = 253
# 永远不允许作为 allow 目标的域名后缀(本机/内网语义,与 net guard 对齐)
BLOCKED_HOST_SUFFIXES = (".localhost", ".local", ".internal")
_HOST_LABEL = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")

SandboxKind = Literal["skill", "mcp", "generic"]
SandboxNetwork = Literal["deny", "allowlist", "public"]


def _validate_domain(host: str) -> None:
    """校验域名形态:至少两段、每段是合法 label,不接受空段/下划线。"""
    labels = host.split(".")
    if len(labels) < 2:
        raise ValueError("host 必须是完整域名(不能是单段主机名或 IP 字面量)")
    if any(not label or not _HOST_LABEL.match(label) for label in labels):
        raise ValueError("host 含有非法字符或空 label")


class EgressRule(BaseModel):
    """一条出网规则:host 精确匹配或 `*.suffix` 子域匹配。"""

    host: str = Field(min_length=1, max_length=MAX_EGRESS_HOST_LENGTH)
    ports: list[int] = Field(
        default_factory=lambda: [443], min_length=1, max_length=MAX_EGRESS_PORTS
    )
    decision: Literal["allow", "deny"] = "allow"

    @field_validator("host")
    @classmethod
    def _check_host(cls, value: str) -> str:
        text = value.strip().lower().rstrip(".")
        if not text:
            raise ValueError("host 不能为空")
        if text == "*" or ("*" in text and not text.startswith("*.")):
            raise ValueError("host 只支持精确域名或 *.example.com 通配")
        if any(char in text for char in "/:@?# \t"):
            raise ValueError("host 不能带协议、端口、路径或空白")
        base = text[2:] if text.startswith("*.") else text
        if "*" in base:
            raise ValueError("host 只允许一个前导通配符")
        if base in {"localhost"} or base.endswith(BLOCKED_HOST_SUFFIXES):
            raise ValueError("host 不能指向本机或内网域名")
        try:
            ipaddress.ip_address(base)
        except ValueError:
            pass
        else:
            raise ValueError("host 不能是 IP 字面量,请写域名")
        _validate_domain(base)
        return text

    @field_validator("ports")
    @classmethod
    def _check_ports(cls, value: list[int]) -> list[int]:
        if any(port < 1 or port > 65535 for port in value):
            raise ValueError("port 必须在 1..65535")
        return sorted(set(value))


class EgressPolicy(BaseModel):
    """allowlist 模式下的规则集:显式 deny 优先,未命中按 default 拒绝。"""

    default: Literal["deny"] = "deny"
    rules: list[EgressRule] = Field(default_factory=list, max_length=MAX_EGRESS_RULES)


class SandboxCreate(BaseModel):
    """创建沙箱请求;不传 image/ttl/资源时用服务配置的默认值。"""

    kind: SandboxKind = "generic"
    image: str | None = Field(default=None, min_length=1, max_length=120)
    ttl_seconds: int | None = Field(default=None, ge=1, le=MAX_TTL_SECONDS)
    # 不传则用服务配置的 sandbox_default_*(配置可整体调整,这里只做硬上限)
    cpus: float | None = Field(default=None, gt=0, le=MAX_CPUS)
    memory_mb: int | None = Field(default=None, ge=64, le=MAX_MEMORY_MB)
    network: SandboxNetwork | None = None
    # 只有 network=allowlist 时才有意义;必须显式给出,避免"默认配置悄悄放行"
    egress_policy: EgressPolicy | None = None
    workspace_id: str | None = Field(default=None, max_length=32)
    run_id: str | None = Field(default=None, max_length=32)

    @model_validator(mode="after")
    def _check_egress(self) -> SandboxCreate:
        if self.egress_policy is None:
            if self.network == "allowlist":
                raise ValueError("network=allowlist 时必须提供 egress_policy.rules")
            return self
        if self.network != "allowlist":
            raise ValueError("egress_policy 只能与 network=allowlist 一起使用")
        if not any(rule.decision == "allow" for rule in self.egress_policy.rules):
            raise ValueError("egress_policy 至少需要一条 allow 规则")
        return self


class SandboxEnsure(SandboxCreate):
    """幂等 ensure 请求:scope_key 是账号内幂等键(P0-05)。

    tool-service 每次工具调用都带同一个 scope_key(conversation:<id> / run:<id>),
    服务端按 (account_id, scope_key) get-or-create,多副本并发也只保留一行。
    """

    scope_key: str = Field(
        min_length=1,
        max_length=MAX_SCOPE_KEY_LENGTH,
        pattern=SCOPE_KEY_PATTERN,
    )


class SandboxRead(BaseModel):
    """沙箱实例(生命周期与配额元数据)。"""

    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    kind: str
    provider: str
    image: str
    cpus: float
    memory_mb: int
    network: str
    # 归一化后的 allowlist 规则(仅 network=allowlist 时非空);只读回显,不下发客户端执行
    egress_policy: dict[str, Any] | None = None
    workspace_id: str | None
    run_id: str | None
    scope_key: str | None = None
    status: str
    created_at: datetime
    last_used_at: datetime
    expires_at: datetime
    last_error: str | None


class SandboxEnsureRead(BaseModel):
    """ensure 响应:sandbox 是复用的实例,created 表示本次是否新建了运行时。"""

    sandbox: SandboxRead
    created: bool


class SandboxExecRequest(BaseModel):
    """在沙箱里执行一条命令(argv[0] 为可执行文件,不经过 shell)。"""

    argv: list[str] = Field(min_length=1, max_length=MAX_ARGV)
    cwd: str = Field(default=DEFAULT_CWD, max_length=MAX_PATH_LENGTH)
    env: dict[str, str] = Field(default_factory=dict, max_length=MAX_ENV_ITEMS)
    stdin: str | None = Field(default=None, max_length=MAX_STDIN_CHARS)
    # 服务端再与 sandbox_exec_timeout_seconds 取较小值,防止单请求长时间占用
    timeout_seconds: int | None = Field(default=None, ge=1, le=MAX_EXEC_TIMEOUT_SECONDS)

    @field_validator("argv")
    @classmethod
    def _check_argv(cls, value: list[str]) -> list[str]:
        if any(not item for item in value):
            raise ValueError("argv 不能包含空字符串")
        return value

    @field_validator("cwd")
    @classmethod
    def _check_cwd(cls, value: str) -> str:
        if not value.startswith("/") or ".." in value.split("/"):
            raise ValueError("cwd 必须是以 / 开头的绝对路径,且不能包含 ..")
        return value


class SandboxExecRead(BaseModel):
    """命令执行结果;输出超限时 truncated=true。"""

    exit_code: int
    stdout: str
    stderr: str
    duration_ms: int
    truncated: bool


class SandboxFileWrite(BaseModel):
    """写文件请求:内容用 Base64,避免 JSON 里出现二进制/换行问题。"""

    path: str = Field(min_length=1, max_length=MAX_PATH_LENGTH)
    content_base64: str = Field(max_length=MAX_BASE64_CHARS)


class SandboxFileRead(BaseModel):
    """读文件响应:内容用 Base64,size_bytes 是解码后的字节数。"""

    path: str
    content_base64: str
    size_bytes: int


SandboxFileKind = Literal["file", "dir", "symlink", "other"]


class SandboxFileEntry(BaseModel):
    """文件树里的一个条目;path 是沙箱内绝对路径(如 /workspace/src/a.ts)。"""

    path: str
    name: str
    kind: SandboxFileKind
    size_bytes: int | None = None
    modified: float | None = None


class SandboxTreeRead(BaseModel):
    """列目录响应:entries 是扁平列表(含各级嵌套项),超上限时 truncated=true。"""

    path: str
    entries: list[SandboxFileEntry]
    truncated: bool


class SandboxManifestRead(BaseModel):
    """工作区清单响应:供 orchestrator 做快照基线与变更 diff。"""

    path: str
    entries: list[SandboxFileEntry]
    truncated: bool


MAX_SHELL_INPUT_CHARS = 8 * 1024
MAX_SHELL_COLS = 500
MAX_SHELL_ROWS = 200


class SandboxSessionCreate(BaseModel):
    """开一个持久 shell 会话;不传 cwd 时落在 /workspace。"""

    cwd: str | None = Field(default=None, max_length=MAX_PATH_LENGTH)
    cols: int = Field(default=120, ge=1, le=MAX_SHELL_COLS)
    rows: int = Field(default=32, ge=1, le=MAX_SHELL_ROWS)

    @field_validator("cwd")
    @classmethod
    def _check_cwd(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not value.startswith("/") or ".." in value.split("/"):
            raise ValueError("cwd 必须是以 / 开头的绝对路径,且不能包含 ..")
        return value


class SandboxSessionRead(BaseModel):
    """会话句柄:session_id 用于后续 input/stream/delete。"""

    session_id: str
    sandbox_id: str
    cwd: str
    created_at: datetime


class SandboxSessionInput(BaseModel):
    """向 shell 写输入(原样写入,不自动补换行);上限 8KB 字符。"""

    data: str = Field(max_length=MAX_SHELL_INPUT_CHARS)


def ensure_workspace_path(path: str) -> str:
    """校验沙箱文件路径:必须落在 /workspace 下、不得含 .. 或 NUL。

    由服务层调用(HTTP 请求先过这里再传给 provider),失败统一 400
    `sandbox.path_invalid`——路径穿越不该表现为 500。
    """
    if "\x00" in path:
        raise AppError("sandbox.path_invalid", "文件路径不能包含 NUL 字符")
    if path != WORKSPACE_ROOT and not path.startswith(f"{WORKSPACE_ROOT}/"):
        raise AppError("sandbox.path_invalid", f"文件路径必须以 {WORKSPACE_ROOT} 开头")
    if ".." in path.split("/"):
        raise AppError("sandbox.path_invalid", "文件路径不能包含 ..")
    return path
