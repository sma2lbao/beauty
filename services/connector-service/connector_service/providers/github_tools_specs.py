"""GitHub 工具的 ToolSpec 声明:名称、入参与风险分级。"""

from __future__ import annotations

from typing import Any

from connector_service.providers.base import ToolRisk, ToolSpec

_REPO_PROP = {
    "type": "string",
    "description": "仓库,格式 owner/name,例如 octocat/Hello-World",
}
_PAGE_PROPS = {
    "page": {"type": "integer", "minimum": 1, "default": 1},
    "per_page": {
        "type": "integer",
        "minimum": 1,
        "maximum": 100,
        "default": 30,
    },
}
_READ = ToolRisk.READ
_WRITE = ToolRisk.WRITE


def _object(properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }


_TOOLS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name="list_repositories",
        title="列出仓库",
        description=(
            "列出当前 GitHub 用户可访问的仓库。可按 visibility/affiliation 过滤,"
            "按 created/updated/pushed/full_name 排序;分页 per_page 最大 100。"
        ),
        input_schema=_object(
            {
                "visibility": {
                    "type": "string",
                    "enum": ["all", "public", "private"],
                    "default": "all",
                },
                "affiliation": {
                    "type": "string",
                    "description": "逗号分隔:owner,collaborator,organization_member",
                },
                "sort": {
                    "type": "string",
                    "enum": ["created", "updated", "pushed", "full_name"],
                    "default": "full_name",
                },
                "direction": {
                    "type": "string",
                    "enum": ["asc", "desc"],
                    "default": "asc",
                },
                **_PAGE_PROPS,
            },
            [],
        ),
        risk=_READ,
    ),
    ToolSpec(
        name="get_repository",
        title="读取仓库",
        description=(
            "读取单个仓库的元数据(README 可选)。repo 格式 owner/name;"
            "include_readme=true 时额外返回 README 正文。"
        ),
        input_schema=_object(
            {
                "repo": _REPO_PROP,
                "include_readme": {
                    "type": "boolean",
                    "default": False,
                    "description": "是否返回 README 内容",
                },
            },
            ["repo"],
        ),
        risk=_READ,
    ),
    ToolSpec(
        name="get_file_contents",
        title="读取文件或目录",
        description=(
            "读取仓库中的文件内容或目录条目。repo 格式 owner/name;path 为仓库内路径,"
            "ref 为空时使用默认分支。文件以 base64 解码返回,"
            "超过 256KB 会截断并标记 truncated。"
        ),
        input_schema=_object(
            {
                "repo": _REPO_PROP,
                "path": {
                    "type": "string",
                    "description": "仓库内路径;空字符串表示仓库根目录",
                },
                "ref": {
                    "type": "string",
                    "description": "分支、标签或 commit SHA;缺省用默认分支",
                },
            },
            ["repo", "path"],
        ),
        risk=_READ,
    ),
    ToolSpec(
        name="search_code",
        title="搜索代码",
        description=(
            "使用 GitHub Search API 在代码中搜索。q 支持 GitHub 搜索语法,最长 256 字符;"
            "page/per_page 分页,per_page 最大 100。Search API 有独立且更紧的限流。"
        ),
        input_schema=_object(
            {
                "q": {"type": "string", "maxLength": 256},
                **_PAGE_PROPS,
            },
            ["q"],
        ),
        risk=_READ,
    ),
    ToolSpec(
        name="list_issues",
        title="列出 issue",
        description=(
            "列出仓库 issue。repo 格式 owner/name;state 为 open/closed/all;"
            "结果会过滤掉 GitHub 混入的 pull request。"
            "page/per_page 分页,per_page 最大 100。"
        ),
        input_schema=_object(
            {
                "repo": _REPO_PROP,
                "state": {
                    "type": "string",
                    "enum": ["open", "closed", "all"],
                    "default": "open",
                },
                **_PAGE_PROPS,
            },
            ["repo"],
        ),
        risk=_READ,
    ),
    ToolSpec(
        name="get_issue",
        title="读取 issue",
        description=(
            "读取单个 issue 及其评论。repo 格式 owner/name;number 为 issue 编号;"
            "comment_limit 控制评论条数(1-100,默认 50)。"
        ),
        input_schema=_object(
            {
                "repo": _REPO_PROP,
                "number": {"type": "integer", "minimum": 1},
                "comment_limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 100,
                    "default": 50,
                },
            },
            ["repo", "number"],
        ),
        risk=_READ,
    ),
    ToolSpec(
        name="list_pull_requests",
        title="列出 pull request",
        description=(
            "列出仓库 pull request。repo 格式 owner/name;state 为 open/closed/all;"
            "page/per_page 分页,per_page 最大 100。"
        ),
        input_schema=_object(
            {
                "repo": _REPO_PROP,
                "state": {
                    "type": "string",
                    "enum": ["open", "closed", "all"],
                    "default": "open",
                },
                **_PAGE_PROPS,
            },
            ["repo"],
        ),
        risk=_READ,
    ),
    ToolSpec(
        name="get_pull_request",
        title="读取 pull request",
        description=(
            "读取单个 pull request。repo 格式 owner/name;number 为 PR 编号;"
            "include_diff=true 时返回 diff 文本(超过 256KB 截断)。"
        ),
        input_schema=_object(
            {
                "repo": _REPO_PROP,
                "number": {"type": "integer", "minimum": 1},
                "include_diff": {"type": "boolean", "default": False},
            },
            ["repo", "number"],
        ),
        risk=_READ,
    ),
    ToolSpec(
        name="create_issue",
        title="创建 issue",
        description=(
            "在仓库创建 issue。repo 格式 owner/name;title 必填;body 为正文;"
            "labels 为标签名数组。写操作不幂等,同参数重放会重复创建。"
        ),
        input_schema=_object(
            {
                "repo": _REPO_PROP,
                "title": {"type": "string", "maxLength": 256},
                "body": {"type": "string"},
                "labels": {"type": "array", "items": {"type": "string"}},
            },
            ["repo", "title"],
        ),
        risk=_WRITE,
    ),
    ToolSpec(
        name="create_issue_comment",
        title="评论 issue",
        description=(
            "在 issue 或 pull request 下发表评论。repo 格式 owner/name;"
            "number 为 issue/PR 编号;body 必填。写操作不幂等。"
        ),
        input_schema=_object(
            {
                "repo": _REPO_PROP,
                "number": {"type": "integer", "minimum": 1},
                "body": {"type": "string"},
            },
            ["repo", "number", "body"],
        ),
        risk=_WRITE,
    ),
    ToolSpec(
        name="create_pull_request",
        title="创建 pull request",
        description=(
            "创建 pull request。repo 格式 owner/name;head 为源分支(或 owner:branch),"
            "base 为目标分支,二者必填;head 分支必须已存在。写操作不幂等。"
        ),
        input_schema=_object(
            {
                "repo": _REPO_PROP,
                "title": {"type": "string", "maxLength": 256},
                "head": {"type": "string"},
                "base": {"type": "string"},
                "body": {"type": "string"},
            },
            ["repo", "title", "head", "base"],
        ),
        risk=_WRITE,
    ),
)
