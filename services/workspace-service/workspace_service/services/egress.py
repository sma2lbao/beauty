"""沙箱出网策略求值:纯规则匹配 + 可选的解析后地址校验。

单一职责:给定 network 模式、归一化策略、目标 host/port,返回 allow/deny 与原因。
真正的流量拦截在 sandboxd 侧 egress proxy;跨节点部署默认在创建时把完整策略下发,
由 sandboxd 本地按同一语义求值(不强制反向回调);这里同时服务:

- 内部判定端点 `/internal/egress/check`(同内网或测试/排障时的可选判定入口);
- 业务层创建沙箱前的 fail-closed 能力检查。

私网/回环/链路本地/保留/组播/CGNAT/元数据地址的判定与 agent-orchestrator 的
`net_guard` 保持同一语义;两个服务不能互相 import,故在此保留一份最小实现
(后续可抽到 common)。sandboxd 侧本地判定需使用同一套语义与测试向量。
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from dataclasses import dataclass
from typing import Any

from workspace_service.services.sandbox_provider.protocols import (
    EgressPolicySpec,
    EgressRuleSpec,
)

#: 与 net_guard 对齐:运营商级 NAT 共享地址段
CGNAT_NETWORK = ipaddress.ip_network("100.64.0.0/10")
#: 本机主机名(无需 DNS 即可判定)
LOCALHOST_NAMES = frozenset({"localhost", "localhost.localdomain"})
LOCAL_HOST_SUFFIXES = (".localhost", ".local", ".internal")


@dataclass(frozen=True)
class EgressDecision:
    """一次出网判定结果;rule_index 指向策略里的规则下标(默认拒绝时为 None)。"""

    allowed: bool
    reason: str
    rule_index: int | None = None
    rule_host: str | None = None
    blocked_addresses: tuple[str, ...] = ()


def normalize_host(host: str) -> str:
    """lowercase + 去掉尾部根点;空值原样返回空串。"""
    return str(host or "").strip().lower().rstrip(".")


def is_blocked_address(address: str) -> bool:
    """私网/回环/链路本地/保留/组播/未指定/CGNAT → True;解析不到也拒绝。"""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return True
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return bool(
        ip.is_private
        or ip in CGNAT_NETWORK
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
    )


def is_blocked_host(host: str) -> bool:
    """本机名/内网域名/IP 字面量命中拦截段 → True(域名不做 DNS)。"""
    text = normalize_host(host)
    if not text:
        return True
    if text in LOCALHOST_NAMES or text.endswith(LOCAL_HOST_SUFFIXES):
        return True
    try:
        ipaddress.ip_address(text)
    except ValueError:
        return False
    return is_blocked_address(text)


def host_matches(rule_host: str, host: str) -> bool:
    """精确匹配,或 `*.suffix` 匹配任意层级子域(不匹配 apex)。"""
    rule = normalize_host(rule_host)
    target = normalize_host(host)
    if rule.startswith("*."):
        base = rule[2:]
        return target != base and target.endswith(f".{base}")
    return target == rule


def _matching_rule(
    policy: EgressPolicySpec, host: str, port: int, decision: str
) -> tuple[int, EgressRuleSpec] | None:
    for index, rule in enumerate(policy.rules):
        if rule.decision != decision:
            continue
        if port in rule.ports and host_matches(rule.host, host):
            return index, rule
    return None


def evaluate_egress(
    network: str,
    policy: EgressPolicySpec | None,
    host: str,
    port: int,
) -> EgressDecision:
    """按 network + 策略判定;显式 deny 优先,未命中 allowlist 即拒绝。"""
    target = normalize_host(host)
    if is_blocked_host(target):
        return EgressDecision(False, "egress.blocked_address")
    if network == "deny":
        return EgressDecision(False, "egress.network_deny")
    if network == "public":
        return EgressDecision(True, "egress.network_public")
    if network != "allowlist":
        return EgressDecision(False, "egress.network_unknown")
    if policy is None:
        return EgressDecision(False, "egress.policy_missing")
    denied = _matching_rule(policy, target, port, "deny")
    if denied is not None:
        index, rule = denied
        return EgressDecision(False, "egress.policy_deny", index, rule.host)
    allowed = _matching_rule(policy, target, port, "allow")
    if allowed is not None:
        index, rule = allowed
        return EgressDecision(True, "egress.policy_allow", index, rule.host)
    return EgressDecision(False, "egress.policy_default_deny")


async def resolve_blocked_addresses(
    host: str, *, timeout_seconds: float = 2.0
) -> tuple[str, ...]:
    """解析 host 并返回命中的拦截地址;解析失败抛 OSError。"""
    text = normalize_host(host)
    try:
        ipaddress.ip_address(text)
    except ValueError:
        pass
    else:
        return (text,) if is_blocked_address(text) else ()
    loop = asyncio.get_running_loop()
    infos = await asyncio.wait_for(
        loop.getaddrinfo(text, None, type=socket.SOCK_STREAM),
        timeout=timeout_seconds,
    )
    addresses = {str(info[4][0]) for info in infos}
    return tuple(
        sorted(address for address in addresses if is_blocked_address(address))
    )


def policy_spec_from_payload(payload: Any) -> EgressPolicySpec | None:
    """把 DB 里的归一化 JSON 还原成 provider 规格;形状不对视为无策略。"""
    if not isinstance(payload, dict):
        return None
    raw_rules = payload.get("rules")
    if not isinstance(raw_rules, list):
        return None
    rules: list[EgressRuleSpec] = []
    for item in raw_rules:
        if not isinstance(item, dict):
            continue
        host = normalize_host(str(item.get("host") or ""))
        ports = item.get("ports")
        decision = str(item.get("decision") or "allow")
        if not host or not isinstance(ports, list) or decision not in ("allow", "deny"):
            continue
        normalized_ports = tuple(
            sorted({int(port) for port in ports if isinstance(port, int)})
        )
        if not normalized_ports:
            continue
        rules.append(EgressRuleSpec(host, normalized_ports, decision))
    if not rules:
        return None
    return EgressPolicySpec(
        default=str(payload.get("default") or "deny"), rules=tuple(rules)
    )


def policy_payload(policy: EgressPolicySpec) -> dict[str, Any]:
    """provider 下发用的 JSON 形状(与 DB 持久化一致)。"""
    return {
        "default": policy.default,
        "rules": [
            {"host": rule.host, "ports": list(rule.ports), "decision": rule.decision}
            for rule in policy.rules
        ],
    }
