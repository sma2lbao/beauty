"""Docker network setup, per-sandbox iptables isolation and helpers."""

from __future__ import annotations

import os
import shutil
import socket as socketlib
import subprocess
import time
from typing import Any

from docker.errors import NotFound
from docker.types import IPAMConfig, IPAMPool

from lab_sandboxd.config import (
    BRIDGE,
    DEFAULT_RESOLV_CONF,
    EGRESS_BRIDGE,
    EGRESS_GATEWAY,
    EGRESS_NETWORK,
    EGRESS_PROXY_ENABLED,
    EGRESS_SUBNET,
    EXTRA_BLOCK,
    GATEWAY,
    LOG,
    NETWORK,
    PROXY_PORT,
    RESOLV_CONF,
    SUBNET,
)
from lab_sandboxd.docker_client import client
from lab_sandboxd.state import _lock, _sandboxes


def _drop_dest_rules(iface: str) -> list[list[str]]:
    cidrs = [
        "10.0.0.0/8",  # host private network (includes the host itself)
        "172.16.0.0/12",  # bridge gateway + other docker networks
        "192.168.0.0/16",
        "100.64.0.0/10",
        "127.0.0.0/8",
        "169.254.0.0/16",  # link-local / cloud metadata
        *EXTRA_BLOCK,
    ]
    return [["-i", iface, "-d", cidr, "-j", "DROP"] for cidr in cidrs]


def _forward_rules(iface: str) -> list[list[str]]:
    return [
        # sandbox <-> sandbox on the same bridge
        ["-i", iface, "-o", iface, "-j", "DROP"],
        *_drop_dest_rules(iface),
    ]


def _egress_bridges() -> list[str]:
    return [BRIDGE] + ([EGRESS_BRIDGE] if EGRESS_PROXY_ENABLED else [])


def _iptables(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["iptables", *args],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )


def _ipt_ensure(chain: str, rule: list[str], insert_pos: int = 1) -> bool:
    if _iptables(["-C", chain, *rule]).returncode == 0:
        return True
    result = _iptables(["-I", chain, str(insert_pos), *rule])
    if result.returncode != 0:
        LOG.warning(
            "failed to add iptables rule %s %s: %s", chain, rule, result.stderr.strip()
        )
        return False
    return True


def apply_netfilter() -> bool:
    if not shutil.which("iptables"):
        LOG.warning("iptables not found; egress isolation not applied")
        return False
    ok = True
    # Packets to the host's own addresses are routed to INPUT, not FORWARD,
    # so the same destination blocks must exist in both chains.
    for iface in _egress_bridges():
        chains = {
            "DOCKER-USER": _forward_rules(iface),
            "INPUT": _drop_dest_rules(iface),
        }
        for chain, rules in chains.items():
            for rule in rules:
                if not _ipt_ensure(chain, rule):
                    ok = False
    with _lock:
        records = list(_sandboxes.values())
    for rec in records:
        if rec.get("egress_mode") in ("public", "allowlist") and rec.get("proxy_ip"):
            try:
                _apply_sbx_netfilter(rec)
            except Exception as exc:  # noqa: BLE001
                ok = False
                LOG.warning(
                    "failed to reapply netfilter for %s: %s", rec.get("id"), exc
                )
    return ok


def ensure_network() -> None:
    try:
        client.networks.get(NETWORK)
        return
    except NotFound:
        pass
    ipam = IPAMConfig(pool_configs=[IPAMPool(subnet=SUBNET, gateway=GATEWAY)])
    client.networks.create(
        NETWORK,
        driver="bridge",
        ipam=ipam,
        options={"com.docker.network.bridge.name": BRIDGE},
        labels={"sandboxd.managed": "true"},
    )
    LOG.info("created docker network %s (%s, bridge %s)", NETWORK, SUBNET, BRIDGE)


def ensure_egress_network() -> None:
    if not EGRESS_PROXY_ENABLED:
        return
    try:
        client.networks.get(EGRESS_NETWORK)
        return
    except NotFound:
        pass
    ipam = IPAMConfig(
        pool_configs=[IPAMPool(subnet=EGRESS_SUBNET, gateway=EGRESS_GATEWAY)]
    )
    client.networks.create(
        EGRESS_NETWORK,
        driver="bridge",
        ipam=ipam,
        options={"com.docker.network.bridge.name": EGRESS_BRIDGE},
        labels={"sandboxd.managed": "true", "sandboxd.role": "egress-network"},
    )
    LOG.info(
        "created egress network %s (%s, bridge %s)",
        EGRESS_NETWORK,
        EGRESS_SUBNET,
        EGRESS_BRIDGE,
    )


# --------------------------------------------------------------------------
# per-sandbox isolation and proxy helpers
# --------------------------------------------------------------------------
def _sbx_chain_name(sid: str) -> str:
    return "SDX-" + sid[:8]


def _sbx_bridge_name(sid: str) -> str:
    return "brs" + sid[:10]


def _sbx_network_name(sid: str) -> str:
    return "sandboxd-sbx-" + sid[:12]


def _apply_sbx_netfilter(rec: dict[str, Any]) -> None:
    bridge = rec["bridge"]
    proxy_ip = rec["proxy_ip"]
    chain = rec["iptables_chain"]
    rules = [
        [
            "-i",
            bridge,
            "-m",
            "conntrack",
            "--ctstate",
            "ESTABLISHED,RELATED",
            "-j",
            "ACCEPT",
        ],
        [
            "-i",
            bridge,
            "-o",
            bridge,
            "-d",
            proxy_ip,
            "-p",
            "tcp",
            "--dport",
            str(PROXY_PORT),
            "-j",
            "ACCEPT",
        ],
        ["-i", bridge, "-j", "DROP"],
    ]
    chain_ok = False
    listing = _iptables(["-S", chain])
    if listing.returncode == 0:
        chain_lines = [
            line
            for line in listing.stdout.splitlines()
            if line.startswith(f"-A {chain} ")
        ]
        if len(chain_lines) == len(rules) and all(
            _iptables(["-C", chain, *rule]).returncode == 0 for rule in rules
        ):
            chain_ok = True
    if not chain_ok:
        if _iptables(["-L", chain]).returncode != 0:
            result = _iptables(["-N", chain])
            if result.returncode != 0:
                raise RuntimeError(
                    f"cannot create iptables chain {chain}: {result.stderr.strip()}"
                )
        result = _iptables(["-F", chain])
        if result.returncode != 0:
            raise RuntimeError(
                f"cannot flush iptables chain {chain}: {result.stderr.strip()}"
            )
        for rule in rules:
            result = _iptables(["-A", chain, *rule])
            if result.returncode != 0:
                raise RuntimeError(
                    f"cannot populate iptables chain {chain}: {result.stderr.strip()}"
                )
    for parent in ("FORWARD", "INPUT"):
        jump = ["-i", bridge, "-j", chain]
        if _iptables(["-C", parent, *jump]).returncode != 0:
            result = _iptables(["-I", parent, "1", *jump])
            if result.returncode != 0:
                raise RuntimeError(
                    f"cannot hook {chain} into {parent}: {result.stderr.strip()}"
                )


def _remove_sbx_netfilter(rec: dict[str, Any]) -> None:
    bridge = rec.get("bridge")
    chain = rec.get("iptables_chain")
    if not bridge or not chain or not shutil.which("iptables"):
        return
    for parent in ("FORWARD", "INPUT"):
        jump = ["-i", bridge, "-j", chain]
        for _ in range(8):
            if _iptables(["-C", parent, *jump]).returncode != 0:
                break
            if _iptables(["-D", parent, *jump]).returncode != 0:
                break
    _iptables(["-F", chain])
    _iptables(["-X", chain])


def ensure_resolv_conf() -> None:
    os.makedirs(os.path.dirname(RESOLV_CONF), exist_ok=True)
    if not os.path.exists(RESOLV_CONF):
        with open(RESOLV_CONF, "w", encoding="utf-8") as f:
            f.write(DEFAULT_RESOLV_CONF)
        LOG.info("wrote default resolv.conf to %s", RESOLV_CONF)


def _create_sbx_network(sid: str):
    name = _sbx_network_name(sid)
    bridge = _sbx_bridge_name(sid)
    net = client.networks.create(
        name,
        driver="bridge",
        internal=True,
        options={"com.docker.network.bridge.name": bridge},
        labels={
            "sandboxd.managed": "true",
            "sandboxd.role": "sandbox-network",
            "sandboxd.id": sid,
        },
    )
    return net, name, bridge


def _wait_tcp(host: str, port: int, timeout: float = 10.0) -> bool:
    deadline = time.time() + timeout
    last_error: BaseException | None = None
    while time.time() < deadline:
        try:
            with socketlib.create_connection((host, port), timeout=0.5):
                return True
        except OSError as exc:
            last_error = exc
            time.sleep(0.1)
    LOG.warning("proxy %s:%s not ready: %s", host, port, last_error)
    return False
