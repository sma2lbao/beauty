"""GitHub 内置 provider(GitHub App,user-to-server token)。

设计约束见 docs/contracts/connector.md §8.5 C4.1。三个 provider 特有的取舍:

- 授权时带 scope=offline_access:即使 App 没开「Expire user authorization tokens」,
  GitHub 也会返回 8h access token + refresh token,平台才能统一走刷新链路。
- refresh token 是轮换的:refresh() 返回的新 refresh token 由服务层同事务写回,
  provider 内不做缓存/重试。
- 静态令牌(PAT)没有 refresh token:refresh() 原样返回,避免 24h 巡检把它置过期;
  fetch_identity 也不对 PAT 调 /user/installations(该端点只接受 GitHub App token)。
"""

from __future__ import annotations

import re
from datetime import timedelta
from typing import Any, ClassVar
from urllib.parse import quote, urlencode

import httpx

from connector_service.core.clock import utcnow
from connector_service.providers.base import (
    BaseProvider,
    Credentials,
    Identity,
    ToolSpec,
)
from connector_service.providers.errors import ProviderError
from connector_service.providers.github_api import (
    API_BASE,
    AUTH_BASE,
    _HttpMixin,
)
from connector_service.providers.github_tools import TOOLS, _ToolsMixin

#: GitHub 官方文档:refresh_token_expires_in 恒为 6 个月(秒)。
REFRESH_TOKEN_TTL_SECONDS = 15_897_600


class GithubProvider(_ToolsMixin, _HttpMixin, BaseProvider):
    name = "github"
    prefix = "Github"
    display_name = "GitHub"
    description = (
        "GitHub App 授权:读写仓库、issue 与 pull request;"
        "也支持粘贴个人访问令牌(PAT)快速连接。"
    )
    auth_kind = "user"
    token_connectable = True
    docs_url = (
        "https://docs.github.com/en/apps/creating-github-apps/"
        "authenticating-with-a-github-app/refreshing-user-access-tokens"
    )
    tools: ClassVar[tuple[ToolSpec, ...]] = TOOLS
    credential_hosts: ClassVar[tuple[str, ...]] = (
        "github.com",
        "api.github.com",
        "raw.githubusercontent.com",
    )

    @property
    def configured(self) -> bool:
        return bool(
            self.settings.github_client_id and self.settings.github_client_secret
        )

    def scopes(self) -> tuple[str, ...]:
        return ("offline_access",)

    def authorize_url(
        self, *, state: str, code_challenge: str, redirect_uri: str
    ) -> str:
        query = urlencode(
            {
                "client_id": self.settings.github_client_id,
                "redirect_uri": redirect_uri,
                "state": state,
                "code_challenge": code_challenge,
                "code_challenge_method": "S256",
                "scope": "offline_access",
            }
        )
        return f"{AUTH_BASE}/login/oauth/authorize?{query}"

    async def exchange_code(
        self,
        *,
        code: str,
        code_verifier: str,
        redirect_uri: str,
        client: httpx.AsyncClient,
    ) -> Credentials:
        payload = await self._token_request(
            client,
            {
                "client_id": self.settings.github_client_id,
                "client_secret": self.settings.github_client_secret,
                "code": code,
                "redirect_uri": redirect_uri,
                "code_verifier": code_verifier,
            },
            refresh=False,
        )
        return _credentials_from(payload)

    async def refresh(
        self,
        credentials: Credentials,
        client: httpx.AsyncClient,
    ) -> Credentials:
        if credentials.refresh_token is None:
            # PAT/静态令牌没有可轮换的 refresh token;巡检不应因此销毁连接。
            return credentials
        payload = await self._token_request(
            client,
            {
                "client_id": self.settings.github_client_id,
                "client_secret": self.settings.github_client_secret,
                "grant_type": "refresh_token",
                "refresh_token": credentials.refresh_token,
            },
            refresh=True,
        )
        return _credentials_from(payload)

    async def fetch_identity(
        self,
        credentials: Credentials,
        client: httpx.AsyncClient,
    ) -> Identity:
        user = await self._get_json(client, f"{API_BASE}/user", credentials)
        login = user.get("login") if isinstance(user, dict) else None
        user_id = user.get("id") if isinstance(user, dict) else None
        if not isinstance(login, str) or not login or user_id is None:
            raise ProviderError("connector.upstream_error", "GitHub 用户信息不完整")
        metadata: dict[str, Any] = {}
        if credentials.refresh_token is not None:
            metadata = await self._installations(client, credentials)
        return Identity(
            account=login,
            display_name=(
                user.get("name") if isinstance(user.get("name"), str) else None
            )
            or login,
            provider_account_id=str(user_id),
            metadata=metadata,
        )

    async def _installations(
        self,
        client: httpx.AsyncClient,
        credentials: Credentials,
    ) -> dict[str, Any]:
        try:
            data = await self._get_json(
                client,
                f"{API_BASE}/user/installations",
                credentials,
                params={"per_page": 100},
            )
        except ProviderError as exc:
            # 授权成功但 App 未安装时 GitHub 仍可能返回空列表;真正的 403
            # 不应阻断连接创建,只把「无法判断安装状态」写进 metadata。
            return {
                "installations": [],
                "has_installation": None,
                "installations_error": exc.code,
            }
        items = data.get("installations") if isinstance(data, dict) else None
        installations: list[dict[str, Any]] = []
        for item in items if isinstance(items, list) else []:
            if not isinstance(item, dict):
                continue
            account = (
                item.get("account") if isinstance(item.get("account"), dict) else {}
            )
            installations.append(
                {
                    "login": account.get("login"),
                    "id": item.get("id"),
                }
            )
        total = data.get("total_count") if isinstance(data, dict) else None
        if not isinstance(total, int):
            total = len(installations)
        return {
            "installations": installations,
            "has_installation": total > 0,
            "installations_total": total,
        }

    async def resolve_git_ref(
        self,
        credentials: Credentials,
        repository: str,
        ref: str | None,
        client: httpx.AsyncClient,
    ) -> dict[str, Any]:
        owner, repo = _repository_parts(repository)
        base = f"{API_BASE}/repos/{quote(owner)}/{quote(repo)}"
        try:
            meta = await self._get_json(client, base, credentials)
        except ProviderError as exc:
            if exc.code == "connector.invalid_arguments":
                raise ProviderError(
                    "connector.repository_not_found",
                    "GitHub 仓库不存在或无权访问",
                ) from exc
            raise
        full_name = str(meta.get("full_name") or f"{owner}/{repo}")
        default = str(meta.get("default_branch") or "main")
        clone_url = str(meta.get("clone_url") or f"https://github.com/{full_name}.git")
        requested = _valid_ref(ref or default)
        branch: str | None = None
        base_commit: str | None = None
        fetch_refs: list[str]
        pr = re.fullmatch(r"(?:pull|pr):(\d+)", requested)
        if pr:
            number = int(pr.group(1))
            pull = await self._get_json(client, f"{base}/pulls/{number}", credentials)
            head = pull.get("head") if isinstance(pull, dict) else None
            base_ref = pull.get("base") if isinstance(pull, dict) else None
            commit = str(head.get("sha") or "") if isinstance(head, dict) else ""
            if not commit:
                raise ProviderError(
                    "connector.ref_not_found", "GitHub PR 缺少 head 提交"
                )
            branch = f"pull/{number}"
            if isinstance(base_ref, dict) and base_ref.get("sha"):
                base_commit = str(base_ref["sha"])
            fetch_refs = [f"+refs/pull/{number}/head:refs/remotes/origin/pr/{number}"]
        elif re.fullmatch(r"[0-9a-fA-F]{40}", requested):
            commit = requested.lower()
            base_commit = commit
            fetch_refs = [commit]
        else:
            try:
                data = await self._get_json(
                    client,
                    f"{base}/commits/{quote(requested, safe='')}",
                    credentials,
                )
            except ProviderError as exc:
                if exc.code == "connector.invalid_arguments":
                    raise ProviderError(
                        "connector.ref_not_found",
                        "GitHub 分支、标签或提交不存在",
                    ) from exc
                raise
            commit = str(data.get("sha") or "") if isinstance(data, dict) else ""
            if not commit:
                raise ProviderError(
                    "connector.ref_not_found", "GitHub ref 未解析到提交"
                )
            branch = requested
            base_commit = commit
            fetch_refs = [
                f"+refs/heads/{requested}:refs/remotes/origin/{requested}",
                f"+refs/tags/{requested}:refs/tags/{requested}",
                commit,
            ]
        return {
            "provider": self.name,
            "repository": full_name,
            "remote_url": clone_url,
            "resolved_commit": commit,
            "branch": branch,
            "base_commit": base_commit or commit,
            "fetch_refs": fetch_refs,
            "private": bool(meta.get("private")),
        }

    async def list_git_repositories(
        self,
        credentials: Credentials,
        query: str | None,
        client: httpx.AsyncClient,
    ) -> list[dict[str, Any]]:
        """GET /user/repos:按最近更新列出当前连接可访问的仓库。"""
        try:
            data = await self._get_json(
                client,
                f"{API_BASE}/user/repos",
                credentials,
                params={
                    "per_page": 100,
                    "sort": "updated",
                    "affiliation": "owner,collaborator,organization_member",
                    "visibility": "all",
                },
            )
        except ProviderError as exc:
            if exc.code == "connector.invalid_arguments":
                raise ProviderError(
                    "connector.repository_not_found",
                    "无法读取 GitHub 仓库列表",
                ) from exc
            raise
        keyword = (query or "").strip().lower()
        repositories: list[dict[str, Any]] = []
        for item in data if isinstance(data, list) else []:
            if not isinstance(item, dict):
                continue
            full_name = item.get("full_name")
            if not isinstance(full_name, str) or not full_name:
                continue
            description = (
                item.get("description")
                if isinstance(item.get("description"), str)
                else None
            )
            if (
                keyword
                and keyword not in full_name.lower()
                and (not description or keyword not in description.lower())
            ):
                continue
            default_branch = item.get("default_branch")
            repositories.append(
                {
                    "full_name": full_name,
                    "default_branch": (
                        default_branch
                        if isinstance(default_branch, str) and default_branch
                        else "main"
                    ),
                    "private": bool(item.get("private")),
                    "description": description,
                }
            )
        return repositories

    async def list_git_branches(
        self,
        credentials: Credentials,
        repository: str,
        query: str | None,
        client: httpx.AsyncClient,
    ) -> list[dict[str, Any]]:
        """GET /repos/{owner}/{repo}/branches:返回分支名与提交。"""
        owner, repo = _repository_parts(repository)
        base = f"{API_BASE}/repos/{quote(owner)}/{quote(repo)}/branches"
        try:
            data = await self._get_json(
                client,
                base,
                credentials,
                params={"per_page": 100},
            )
        except ProviderError as exc:
            if exc.code == "connector.invalid_arguments":
                raise ProviderError(
                    "connector.repository_not_found",
                    "GitHub 仓库不存在或无权访问",
                ) from exc
            raise
        keyword = (query or "").strip().lower()
        branches: list[dict[str, Any]] = []
        for item in data if isinstance(data, list) else []:
            if not isinstance(item, dict):
                continue
            name = item.get("name")
            if not isinstance(name, str) or not name:
                continue
            if keyword and keyword not in name.lower():
                continue
            commit = item.get("commit") if isinstance(item.get("commit"), dict) else {}
            sha = commit.get("sha")
            branches.append(
                {"name": name, "commit": sha if isinstance(sha, str) else None}
            )
        return branches

    async def connect_with_token(
        self, token: str, client: httpx.AsyncClient
    ) -> tuple[Credentials, Identity]:
        if not isinstance(token, str) or not token.strip():
            raise ProviderError("connector.invalid_credentials", "令牌不能为空")
        access_token = token.strip()
        credentials = Credentials(access_token=access_token)
        try:
            user = await self._get_json(client, f"{API_BASE}/user", credentials)
        except ProviderError as exc:
            if exc.code in {
                "connector.auth_expired",
                "connector.invalid_credentials",
            }:
                raise ProviderError(
                    "connector.invalid_credentials",
                    "GitHub 令牌无效",
                    hint="确认 PAT 未过期且具备所需权限",
                ) from exc
            raise
        login = user.get("login") if isinstance(user, dict) else None
        user_id = user.get("id") if isinstance(user, dict) else None
        if not isinstance(login, str) or not login:
            raise ProviderError("connector.invalid_credentials", "GitHub 令牌无效")
        return Credentials(
            access_token=access_token,
            token_type="Bearer",
            expires_at=None,
        ), Identity(
            account=login,
            display_name=(
                user.get("name") if isinstance(user.get("name"), str) else None
            )
            or login,
            provider_account_id=(str(user_id) if user_id is not None else None),
            metadata={"connect": "token"},
        )


def _credentials_from(payload: dict[str, Any]) -> Credentials:
    access_token = payload.get("access_token")
    refresh_token = payload.get("refresh_token")
    expires_in = payload.get("expires_in")
    if (
        not isinstance(access_token, str)
        or not access_token
        or not isinstance(refresh_token, str)
        or not refresh_token
        or not isinstance(expires_in, int)
        or expires_in <= 0
    ):
        raise ProviderError(
            "connector.oauth_failed",
            "GitHub App 未返回可刷新的令牌",
            hint="GitHub App 未开启 Expire user authorization tokens",
        )
    now = utcnow()
    refresh_expires_in = payload.get("refresh_token_expires_in")
    if not isinstance(refresh_expires_in, int) or refresh_expires_in <= 0:
        refresh_expires_in = REFRESH_TOKEN_TTL_SECONDS
    scope = payload.get("scope")
    token_type = payload.get("token_type")
    return Credentials(
        access_token=access_token,
        refresh_token=refresh_token,
        token_type=(
            token_type if isinstance(token_type, str) and token_type else "Bearer"
        ),
        scope=scope if isinstance(scope, str) else "",
        expires_at=now + timedelta(seconds=expires_in),
        refresh_expires_at=now + timedelta(seconds=refresh_expires_in),
    )


_OWNER_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9_.-]*[A-Za-z0-9])?$")
_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+$")


def _repository_parts(raw: str) -> tuple[str, str]:
    text = str(raw or "").strip()
    if text.count("/") != 1:
        raise ProviderError(
            "connector.invalid_arguments", "repository 格式应为 owner/name"
        )
    owner, repo = text.split("/")
    if not _OWNER_RE.match(owner) or not _REPO_RE.match(repo):
        raise ProviderError(
            "connector.invalid_arguments", "repository 格式应为 owner/name"
        )
    return owner, repo


def _valid_ref(raw: str) -> str:
    text = str(raw or "").strip()
    if (
        not text
        or len(text) > 200
        or text.startswith("-")
        or any(char in text for char in "\x00\r\n\t ")
    ):
        raise ProviderError("connector.invalid_arguments", "ref 不合法")
    return text
