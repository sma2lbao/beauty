"""仓库预检出状态与验收上下文(plan/execute/verify/deliver 共用)。

repo_ref 指向的仓库由 prepare 节点在 execute 前检出到 ``repo_ref.path``
(默认 ``/workspace`` 根)。当检出路径就是工作区根时,验收对象是 ``/workspace``
本身(有效 Git 仓库、当前分支与 commit 匹配),不能再要求 ``/workspace/<repo>``
子目录——那会逼模型重复 clone,既浪费确认额度也会把已就绪的工作区判成失败。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from agent_orchestrator.graph.plan_parse import merge_acceptance_criteria

WORKSPACE_ROOT = "/workspace"


def resolve_repo_checkout(state: Mapping[str, Any]) -> dict[str, Any] | None:
    """归一 repo_ref 与实际检出结果;没有仓库绑定时返回 None。"""
    repo_ref = state.get("repo_ref")
    if not isinstance(repo_ref, Mapping) or not repo_ref:
        return None
    raw = state.get("repo_checkout")
    checkout = raw if isinstance(raw, Mapping) else {}
    provider = str(checkout.get("provider") or repo_ref.get("provider") or "github")
    repository = str(checkout.get("repository") or repo_ref.get("repository") or "")
    path = str(checkout.get("path") or repo_ref.get("path") or WORKSPACE_ROOT)
    if path != "/":
        path = path.rstrip("/") or "/"
    requested_ref = checkout.get("requested_ref") or repo_ref.get("ref")
    branch = checkout.get("branch") or requested_ref or "main"
    commit = checkout.get("resolved_commit") or checkout.get("commit") or ""
    status = str(checkout.get("status") or ("ready" if checkout else "pending"))
    checked_out = bool(checkout) and status == "ready"
    return {
        "provider": provider,
        "repository": repository,
        "path": path,
        "branch": str(branch),
        "requested_ref": str(requested_ref) if requested_ref else None,
        "resolved_commit": str(commit),
        "status": status,
        "checked_out": checked_out,
    }


def normalize_repo_checkout(
    repo_ref: Mapping[str, Any], checkout: Mapping[str, Any] | None
) -> dict[str, Any]:
    """把 workspace 返回的绑定记录合并 repo_ref,写入 state.repo_checkout。"""
    merged = dict(checkout or {})
    merged.setdefault("path", repo_ref.get("path") or WORKSPACE_ROOT)
    return merged


def repo_block(state: Mapping[str, Any]) -> str:
    """注入各阶段提示词的仓库预检出说明;没有 repo_ref 时返回空串。"""
    info = resolve_repo_checkout(state)
    if info is None:
        return ""
    path = info["path"]
    branch = info["branch"]
    commit = info["resolved_commit"]
    repository = info["repository"]
    provider = info["provider"]
    checked = info["checked_out"]
    lines = [
        "\n\n仓库预检出状态(必须遵循):",
        f"- 仓库:{provider}/{repository}",
        f"- 检出路径:{path}",
        f"- 当前分支:{branch}",
    ]
    if commit:
        lines.append(f"- 检出 commit:{commit}")
    lines.append(
        "- 状态:已预检出就绪" if checked else "- 状态:准备阶段将检出到上述路径"
    )
    if path == WORKSPACE_ROOT:
        name = repository.split("/")[-1] if repository else "仓库"
        lines.append(
            "- 仓库已检出到工作区根目录 /workspace 本身,不要再 clone 到 "
            f"/workspace/{name} 等子目录,也不要重复 clone。"
        )
        target = f"/workspace 本身是有效的 Git 仓库,当前分支为 {branch}" + (
            f",HEAD 提交为 {commit}" if commit else ""
        )
        lines.append(
            f"- 验收对象是 /workspace 本身({target}),不要要求存在名为 {name} 的子目录。"
        )
    else:
        lines.append(f"- 仓库检出在 {path};不要 clone 到其它路径或重复 clone。")
    return "\n".join(lines)


def repo_acceptance_criteria(
    criteria: list[str] | None, state: Mapping[str, Any]
) -> list[str]:
    """把仓库验收标准收敛到真实检出位置(根目录检出时替换子目录要求)。"""
    items = list(criteria or [])
    info = resolve_repo_checkout(state)
    if info is None:
        return items
    path = info["path"]
    branch = info["branch"]
    commit = info["resolved_commit"]
    repository = info["repository"]
    name = repository.split("/")[-1] if repository else ""
    filtered: list[str] = []
    for item in items:
        if path == WORKSPACE_ROOT and _conflicts_with_root_checkout(item, name):
            continue
        filtered.append(item)
    target = f"工作区 {path} 本身是有效 Git 仓库,当前分支为 {branch}"
    if commit:
        target += f",HEAD 提交为 {commit}"
    if path == WORKSPACE_ROOT:
        target += f",不要求存在 /workspace/{name} 子目录"
    return merge_acceptance_criteria(filtered, [target])


def _conflicts_with_root_checkout(text: str, repo_name: str) -> bool:
    """判断验收项是否在要求已检出到根目录的仓库再出现一个同名子目录。"""
    if not repo_name:
        return False
    lowered = text.lower()
    name = repo_name.lower()
    if f"/workspace/{name}" in lowered:
        return True
    if name not in lowered:
        return False
    directory_words = ("目录", "文件夹", "directory", "folder")
    if not any(word in lowered for word in directory_words):
        return False
    markers = ("存在", "名为", "名称为", "创建", "clone", "克隆", "检出")
    return any(word in text for word in markers)
