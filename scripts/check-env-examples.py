"""校验 Python 服务的环境变量模板与 Settings 字段一致。

规则：
  1. services/<svc>/.env.example 的活跃键必须是该服务 Settings 的字段；
  2. 每个 Settings 字段都必须在 .env.example 中有记录（活跃或注释示例）；
  3. deploy/tencent/.env.example/services/<svc>.env 的活跃键不得是死键，
     且默认值为回环地址（127.0.0.1/localhost）的 Settings 字段必须显式配置
     （Langfuse 可选，豁免），否则容器内会连不到同网服务；
  4. 活跃键不得重复。

用法：python scripts/check-env-examples.py
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SERVICES = json.loads((ROOT / "scripts" / "services.json").read_text(encoding="utf-8"))[
    "services"
]
SENTINEL = "__ENV_EXAMPLES_JSON__"
KEY_RE = re.compile(r"^(?:export\s+)?([A-Z][A-Z0-9_]*)__([A-Z0-9_]+)\s*=")
COMMENT_KEY_RE = re.compile(r"^#\s*([A-Z][A-Z0-9_]*)__([A-Z0-9_]+)\s*=")


def fail(msg: str) -> None:
    print("[env-examples] " + msg, file=sys.stderr)
    raise SystemExit(1)


def settings_fields(service: dict) -> tuple[str, set[str], set[str]]:
    workdir = ROOT / "services" / service["name"]
    code = f"""
import json
from {service["module"]}.core.config import Settings
prefix = Settings.model_config.get("env_prefix", "").rstrip("_")
fields = sorted(Settings.model_fields)
loopback = sorted(
    name
    for name, field in Settings.model_fields.items()
    if isinstance(field.default, str)
    and ("127.0.0.1" in field.default or "localhost" in field.default)
)
print(
    "{SENTINEL}"
    + json.dumps({{"prefix": prefix, "fields": fields, "loopback": loopback}})
)
"""
    env = dict(os.environ)
    env["PYTHONPATH"] = str(workdir)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(workdir),
        env=env,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        fail(f"{service['name']}: 读取 Settings 失败: {proc.stderr.strip()[-500:]}")
    for line in proc.stdout.splitlines():
        if line.startswith(SENTINEL):
            data = json.loads(line[len(SENTINEL) :])
            return data["prefix"], set(data["fields"]), set(data["loopback"])
    fail(f"{service['name']}: Settings 未返回字段")
    return "", set(), set()


def parse_template(path: Path) -> tuple[list[str], set[str]]:
    active: list[str] = []
    documented: set[str] = set()
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line:
            continue
        match = KEY_RE.match(line)
        if match:
            key = f"{match.group(1)}__{match.group(2)}"
            active.append(key)
            documented.add(key)
            continue
        match = COMMENT_KEY_RE.match(line)
        if match:
            documented.add(f"{match.group(1)}__{match.group(2)}")
    return active, documented


def main() -> int:
    errors: list[str] = []
    for service in SERVICES:
        name = service["name"]
        prefix, fields, loopback_fields = settings_fields(service)
        if prefix != service["envPrefix"]:
            errors.append(
                f"{name}: Settings env_prefix={prefix} 与 services.json "
                f"envPrefix={service['envPrefix']} 不一致"
            )
        expected = {f"{prefix}__{field.upper()}" for field in fields}
        own_prefix = f"{prefix}__"

        example = ROOT / "services" / name / ".env.example"
        if not example.exists():
            errors.append(f"{name}: 缺少 {example.relative_to(ROOT)}")
        else:
            active, documented = parse_template(example)
            dups = sorted({key for key in active if active.count(key) > 1})
            if dups:
                errors.append(f"{name}: .env.example 活跃键重复: {', '.join(dups)}")
            dead = sorted(set(active) - expected)
            if dead:
                errors.append(
                    f"{name}: .env.example 含 Settings 不存在的死键: {', '.join(dead)}"
                )
            missing = sorted(
                expected - {key for key in documented if key.startswith(own_prefix)}
            )
            if missing:
                errors.append(
                    f"{name}: .env.example 未记录 Settings 字段: {', '.join(missing)}"
                )

        prod_example = (
            ROOT / "deploy" / "tencent" / ".env.example" / "services" / f"{name}.env"
        )
        if not prod_example.exists():
            errors.append(f"{name}: 缺少 {prod_example.relative_to(ROOT)}")
        else:
            active, _ = parse_template(prod_example)
            dups = sorted({key for key in active if active.count(key) > 1})
            if dups:
                errors.append(f"{name}: 生产模板活跃键重复: {', '.join(dups)}")
            dead = sorted(set(active) - expected)
            if dead:
                errors.append(
                    f"{name}: 生产模板含 Settings 不存在的死键: {', '.join(dead)}"
                )
            loopback = sorted(
                f"{prefix}__{field.upper()}"
                for field in loopback_fields
                if field != "langfuse_host"
            )
            missing_prod = sorted(set(loopback) - set(active))
            if missing_prod:
                errors.append(
                    f"{name}: 生产模板缺少回环默认字段（容器内会连 127.0.0.1）: "
                    f"{', '.join(missing_prod)}"
                )

    if errors:
        for err in errors:
            print("[env-examples] FAIL " + err, file=sys.stderr)
        return 1
    print(
        f"[env-examples] OK ({len(SERVICES)} 个服务的 .env.example "
        "与生产分层模板均与 Settings 对齐)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
