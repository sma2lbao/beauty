"""sandboxd 创建请求的 egress 字段编码。

独立小模块,避免 `sandboxd.py` 继续变长(体量 ratchet 基线 950 行)。
策略语义见 `docs/contracts/sandbox-egress.md`。
"""

from __future__ import annotations

from typing import Any

from common.errors import UpstreamError

from .protocols import SandboxSpec


def egress_payload(spec: SandboxSpec, *, supported: bool) -> dict[str, Any]:
    """返回要合并进创建 body 的字段;无策略返回空 dict。

    allowlist 时沙箱自身保持 `network=false`,只允许 egress proxy 转发;
    provider 未声明支持时直接拒绝,避免静默退化成 public。
    """
    if spec.egress is None:
        return {}
    if not supported:
        raise UpstreamError(
            "sandbox.egress_unsupported",
            "sandboxd 未启用 egress proxy,不能执行 allowlist",
            details={"provider": "sandboxd"},
        )
    return {
        "egress": {
            "mode": "allowlist",
            "default": spec.egress.default,
            "rules": [
                {
                    "host": rule.host,
                    "ports": list(rule.ports),
                    "decision": rule.decision,
                }
                for rule in spec.egress.rules
            ],
        }
    }


def egress_fields(spec: SandboxSpec, *, supported: bool) -> dict[str, Any]:
    """构造创建 body 的出网字段:策略 + 升级后 sandboxd 关联用的 sandbox_id。

    sandbox_id 仅在已声明支持的 sandboxd 上携带,避免旧控制面拒收未知字段。
    """
    fields = egress_payload(spec, supported=supported)
    if supported and spec.sandbox_id:
        fields["sandbox_id"] = spec.sandbox_id
    return fields
