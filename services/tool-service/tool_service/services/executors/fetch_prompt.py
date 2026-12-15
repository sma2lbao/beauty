"""fetch 的 prompt 定向抽取:把正文交给 llm-gateway 按问题抽取答案。

对齐 Anthropic WebFetch 的 prompt 语义:模型传 url + prompt,工具先抓正文
(HTML→Markdown),再用便宜模型按 prompt 从正文里抽取/回答,返回 answer
而不是整页正文,节省上下文。本服务只做「调用网关」这一件事,模型选择与
计费走 llm-gateway 的默认路由(配置了 fetch_prompt_model 则按该模型)。

边界:
- 只把已抓取抽取后的正文(≤20,000 字符)送进模型,不再做网络抓取;
- 账号头 X-Account-Id 让网关按账号解析 BYOK 密钥;X-Internal-Secret 走
  tool-service 的 internal_secret(与 account-service 共享);
- 失败映射成工具错误码(数据类错误),不把上游异常裸抛给编排层。
"""

from __future__ import annotations

from typing import Any, Protocol

import httpx
from common.security import ACCOUNT_HEADER, SECRET_HEADER

#: llm-gateway 补全端点(唯一模型出口)。
COMPLETIONS_PATH = "/v1/completions"
#: 系统提示:只根据给定正文回答,不编造。
SYSTEM_PROMPT = (
    "你是网页正文抽取助手。只根据用户提供的网页正文回答;"
    "正文里没有的信息明确说「正文未提及」,不要编造。"
    "回答保持简洁,使用与提问相同的语言。"
)
#: 单次 prompt 与正文的字符上限(正文已在 fetch 层截断到 20,000)。
MAX_PROMPT_CHARS = 2000
#: 请求体里正文的字符上限(再保险)。
MAX_CONTENT_CHARS = 20_000
#: 上游错误体进 hint 的截断长度。
ERROR_BODY_CHARS = 200


class PromptError(Exception):
    """抽取失败;code 直接作为工具错误码。"""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        hint: str = "",
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint
        self.retryable = retryable


class PromptExtractor(Protocol):
    """按问题抽取正文的抽象(测试可注入假实现)。"""

    async def extract(
        self, account_id: str, *, prompt: str, url: str, text: str
    ) -> str:
        """返回抽取后的答案文本。"""

    async def aclose(self) -> None:
        """释放底层客户端。"""


class GatewayPromptExtractor:
    """经 llm-gateway 的 /v1/completions 做定向抽取。"""

    def __init__(
        self,
        base_url: str,
        *,
        internal_secret: str = "",
        model: str = "",
        timeout_seconds: float = 20.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            timeout=timeout_seconds,
            transport=transport,
        )
        self._internal_secret = internal_secret
        self._model = model

    @staticmethod
    def _messages(prompt: str, url: str, text: str) -> list[dict[str, str]]:
        user_content = (
            f"网页 URL:{url}\n"
            f"问题:{prompt.strip()[:MAX_PROMPT_CHARS]}\n\n"
            f"网页正文:\n{text[:MAX_CONTENT_CHARS]}"
        )
        return [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_content},
        ]

    async def extract(
        self, account_id: str, *, prompt: str, url: str, text: str
    ) -> str:
        """调用网关补全;非 200/超时/非法响应映射为 PromptError。"""

        payload: dict[str, Any] = {
            "messages": self._messages(prompt, url, text),
        }
        if self._model:
            payload["model"] = self._model
        headers = {
            ACCOUNT_HEADER: account_id,
            SECRET_HEADER: self._internal_secret,
        }
        try:
            response = await self._client.post(
                COMPLETIONS_PATH, json=payload, headers=headers
            )
        except httpx.TimeoutException as exc:
            raise PromptError(
                "tool.timeout", "prompt 抽取超时", hint=str(exc), retryable=True
            ) from exc
        except httpx.HTTPError as exc:
            raise PromptError(
                "tool.upstream_unavailable",
                "模型网关不可达",
                hint=str(exc),
                retryable=True,
            ) from exc
        if response.status_code != 200:
            detail = " ".join(response.text[:ERROR_BODY_CHARS].split())
            code = (
                "tool.upstream_unavailable"
                if response.status_code >= 500
                else "tool.fetch_failed"
            )
            raise PromptError(
                code,
                f"模型网关返回 {response.status_code}",
                hint=detail,
                retryable=response.status_code >= 500,
            )
        try:
            data = response.json()
        except ValueError as exc:
            raise PromptError("tool.fetch_failed", "模型网关响应不是合法 JSON") from exc
        content = data.get("content") if isinstance(data, dict) else None
        if not isinstance(content, str) or not content.strip():
            raise PromptError("tool.fetch_failed", "模型网关返回空内容")
        return content.strip()

    async def aclose(self) -> None:
        await self._client.aclose()
