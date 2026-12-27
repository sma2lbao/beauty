"""只读 shell 命令判定:避免把只读排查命令送进危险操作确认闸。

exec 工具在目录里是 destructive(可执行任意 shell),但模型排查工作区时
经常只需要 ``pwd``/``ls``/``git status``/``git remote -v``/``git ls-remote``
这类只读命令。逐条让用户确认会把确认额度耗在排查上,真正的写操作反而被
「确认次数已达上限」挡掉。

这里的判定必须是**保守**的:能证明只读才降级为 ``read``(auto),任何
重定向、命令替换、写文件参数、未知子命令一律维持原风险等级;判定不改变
工具目录本身的风险声明。
"""

from __future__ import annotations

import json
import posixpath
import shlex
from collections.abc import Mapping
from typing import Any

from agent_orchestrator.services.tool_runtime.decision import RISK_DANGER

#: 只支持对 shell 执行类工具做只读降级。
READONLY_SHELL_TOOLS = frozenset({"exec"})

_SIMPLE_READONLY = frozenset(
    {
        "pwd",
        "ls",
        "cat",
        "head",
        "tail",
        "wc",
        "echo",
        "printf",
        "stat",
        "file",
        "du",
        "df",
        "tree",
        "uname",
        "whoami",
        "id",
        "date",
        "grep",
        "egrep",
        "fgrep",
        "rg",
        "which",
        "whereis",
        "true",
        "false",
        "basename",
        "dirname",
        "realpath",
        "readlink",
        "sort",
        "uniq",
        "cut",
        "tr",
        "column",
        "nl",
        "less",
        "more",
        "od",
        "xxd",
        "hexdump",
        "cmp",
        "diff",
        "comm",
        "md5sum",
        "sha1sum",
        "sha256sum",
        "printenv",
        "ps",
        "uptime",
        "arch",
        "type",
        "test",
        "expr",
    }
)

_GIT_READONLY_SUBCOMMANDS = frozenset(
    {
        "status",
        "log",
        "show",
        "diff",
        "fetch",
        "ls-remote",
        "ls-files",
        "ls-tree",
        "rev-parse",
        "rev-list",
        "describe",
        "blame",
        "shortlog",
        "cat-file",
        "show-ref",
        "for-each-ref",
        "name-rev",
        "merge-base",
        "grep",
        "count-objects",
        "whatchanged",
    }
)

_GIT_GLOBAL_FLAGS = frozenset(
    {
        "--no-pager",
        "-P",
        "--bare",
        "--no-replace-objects",
        "--literal-pathspecs",
        "--glob-pathspecs",
        "--noglob-pathspecs",
        "--icase-pathspecs",
        "--version",
        "--help",
        "-h",
    }
)

_GIT_BRANCH_FORBIDDEN_PREFIXES = (
    "-d",
    "-D",
    "-m",
    "-M",
    "-c",
    "-C",
    "-f",
    "--delete",
    "--move",
    "--copy",
    "--edit-description",
    "--set-upstream-to",
    "--unset-upstream",
    "--force",
)

_GIT_TAG_SAFE_FLAGS = frozenset(
    {
        "-l",
        "--list",
        "-n",
        "--contains",
        "--points-at",
        "--merged",
        "--no-merged",
        "--sort",
        "--format",
        "--column",
        "--no-column",
    }
)

_GIT_CONFIG_READ_FLAGS = frozenset(
    {
        "-l",
        "--list",
        "--get",
        "--get-all",
        "--get-regexp",
        "--get-urlmatch",
        "--show-origin",
        "--show-scope",
        "--name-only",
        "--null",
        "-z",
    }
)

_GIT_CONFIG_WRITE_FLAGS = (
    "--add",
    "--replace-all",
    "--unset",
    "--unset-all",
    "--rename-section",
    "--remove-section",
    "-e",
    "--edit",
)

_FIND_FORBIDDEN = (
    "-delete",
    "-exec",
    "-execdir",
    "-ok",
    "-okdir",
    "-fprint",
    "-fprint0",
    "-fprintf",
    "-fls",
)


def effective_tool_risk(name: str, arguments: Any, risk: str) -> str:
    """工具调用的实际风险:只读 exec 命令降级为 read,其余原样返回。"""
    if risk != RISK_DANGER:
        return risk
    if name not in READONLY_SHELL_TOOLS:
        return risk
    if is_readonly_shell_command(_exec_command(arguments)):
        return "read"
    return risk


def _exec_command(arguments: Any) -> str | None:
    payload: Any = arguments
    if isinstance(arguments, str):
        try:
            payload = json.loads(arguments or "{}")
        except (TypeError, ValueError):
            return None
    if not isinstance(payload, Mapping):
        return None
    command = payload.get("command")
    return command if isinstance(command, str) and command.strip() else None


def is_readonly_shell_command(command: str | None) -> bool:
    """孔 command 是否由若干只读命令组成(允许 &&/||/;/| 串联)。"""
    if not isinstance(command, str):
        return False
    segments = _split_segments(command.strip())
    if not segments:
        return False
    for segment in segments:
        try:
            argv = shlex.split(segment)
        except ValueError:
            return False
        if not argv:
            return False
        if not _argv_is_readonly(argv):
            return False
    return True


def _split_segments(command: str) -> list[str] | None:
    """保守切分 shell 链:只接受 && || ; |,拒绝重定向/替换/后台/换行。"""
    if not command or any(ch in command for ch in "`$(){}<>\\\n\r"):
        return None
    segments: list[str] = []
    buf: list[str] = []
    quote: str | None = None
    index = 0
    length = len(command)
    pending_operator = False
    while index < length:
        ch = command[index]
        if quote is not None:
            buf.append(ch)
            if ch == quote:
                quote = None
            elif ch == "\\" and quote == '"' and index + 1 < length:
                index += 1
                buf.append(command[index])
            index += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            buf.append(ch)
        elif ch == ";":
            if not _flush_segment(segments, buf):
                return None
            pending_operator = True
        elif ch == "|":
            if not _flush_segment(segments, buf):
                return None
            if index + 1 < length and command[index + 1] == "|":
                index += 1
            pending_operator = True
        elif ch == "&":
            if index + 1 >= length or command[index + 1] != "&":
                return None
            if not _flush_segment(segments, buf):
                return None
            index += 1
            pending_operator = True
        else:
            buf.append(ch)
            pending_operator = False
        index += 1
    if quote is not None or pending_operator:
        return None
    if not _flush_segment(segments, buf):
        return None
    return segments or None


def _flush_segment(segments: list[str], buf: list[str]) -> bool:
    segment = "".join(buf).strip()
    buf.clear()
    if not segment:
        return False
    segments.append(segment)
    return True


def _argv_is_readonly(argv: list[str]) -> bool:
    cmd = posixpath.basename(argv[0])
    args = argv[1:]
    if cmd in _SIMPLE_READONLY:
        return _simple_command_readonly(cmd, args)
    if cmd == "git":
        return _git_readonly(args)
    if cmd == "find":
        return _find_readonly(args)
    if cmd == "env":
        return not args or all(item in ("-0", "--null") for item in args)
    if cmd == "command":
        return bool(args) and args[0] in ("-v", "-V")
    return False


def _simple_command_readonly(cmd: str, args: list[str]) -> bool:
    if cmd == "date":
        return not any(item == "-s" or item.startswith("--set") for item in args)
    if cmd in ("grep", "egrep", "fgrep", "rg"):
        return not any(
            item in ("--pre", "--pre-glob") or item.startswith("--pre=")
            for item in args
        )
    if cmd == "sort":
        return not any(
            item == "-o" or item.startswith("-o") or item.startswith("--output")
            for item in args
        )
    if cmd in ("uniq", "xxd"):
        positional = [item for item in args if not item.startswith("-")]
        return len(positional) <= 1
    if cmd == "file":
        return not any(item in ("-C", "--compile") for item in args)
    return True


def _find_readonly(args: list[str]) -> bool:
    return not any(
        item == flag or item.startswith(flag + "=")
        for item in args
        for flag in _FIND_FORBIDDEN
    )


def _git_readonly(args: list[str]) -> bool:
    index = 0
    while index < len(args):
        item = args[index]
        if not item.startswith("-"):
            break
        if item in _GIT_GLOBAL_FLAGS:
            index += 1
            continue
        if item in ("-C", "--git-dir", "--work-tree"):
            if index + 1 >= len(args):
                return False
            index += 2
            continue
        if item.startswith(("--git-dir=", "--work-tree=")):
            index += 1
            continue
        if item.startswith("-C") and len(item) > 2:
            index += 1
            continue
        return False
    if index >= len(args):
        return False
    subcommand = args[index]
    rest = args[index + 1 :]
    if any(item == "--output" or item.startswith("--output=") for item in rest):
        return False
    if subcommand in _GIT_READONLY_SUBCOMMANDS:
        return not (
            subcommand == "fetch"
            and any(
                item.startswith(("--upload-pack", "--receive-pack")) for item in rest
            )
        )
    if subcommand == "remote":
        return _git_remote_readonly(rest)
    if subcommand == "branch":
        return _git_branch_readonly(rest)
    if subcommand == "tag":
        return _git_tag_readonly(rest)
    if subcommand == "reflog":
        return not rest or rest[0] == "show"
    if subcommand == "config":
        return _git_config_readonly(rest)
    return False


def _git_remote_readonly(args: list[str]) -> bool:
    if not args:
        return True
    return args[0] in ("-v", "--verbose", "show", "get-url")


def _git_branch_readonly(args: list[str]) -> bool:
    if not args:
        return True
    if any(item.startswith(_GIT_BRANCH_FORBIDDEN_PREFIXES) for item in args):
        return False
    if any(item in ("-l", "--list") for item in args):
        return all(not item.startswith("--edit") for item in args)
    return all(item.startswith("-") for item in args)


def _git_tag_readonly(args: list[str]) -> bool:
    if not args:
        return True
    if not any(item in ("-l", "--list") for item in args) and not all(
        item.startswith("-") for item in args
    ):
        return False
    for item in args:
        if item in ("-a", "-s", "-d", "-f", "-m", "-u", "-F", "--annotate"):
            return False
        if item.startswith(
            ("--delete", "--force", "--message", "--file", "--local-user")
        ):
            return False
        if item.startswith("-") and item not in _GIT_TAG_SAFE_FLAGS:
            return False
    return True


def _git_config_readonly(args: list[str]) -> bool:
    if not args:
        return False
    if any(item.startswith(_GIT_CONFIG_WRITE_FLAGS) for item in args):
        return False
    return any(item in _GIT_CONFIG_READ_FLAGS for item in args)
