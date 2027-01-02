"""模型列表(M0-11):静态配置起步,前端 chip/模型选择据此显示真实模型名。

账号 BYOK 自定义模型也并入列表(`owned_by="byok"`),让前端模型选择器
可见;平台列表在前、自定义追加去重,`default_model` 不变。

`/v1/models` 是公开端点,所以合并有前置条件(见 `_can_read_custom_models`):
必须带 X-Account-Id,且配置了内部密钥时还要有匹配的 X-Internal-Secret——
否则任何人传一个账号头就能枚举别家的模型清单。
"""

from __future__ import annotations

import secrets
from functools import lru_cache
from typing import Annotated

from common.security import ACCOUNT_HEADER, SECRET_HEADER
from fastapi import APIRouter, Header, Request

from llm_gateway.api.deps import resolve_custom_models
from llm_gateway.core.config import Settings

router = APIRouter(prefix="/models", tags=["models"])

AccountHeader = Annotated[str | None, Header(alias=ACCOUNT_HEADER)]
SecretHeader = Annotated[str | None, Header(alias=SECRET_HEADER)]


@lru_cache(maxsize=256)
def _context_window(model: str) -> int | None:
    """模型上下文窗口(token):来自 litellm 元数据,未知模型返回 None。

    只读 ``max_input_tokens``(输入上下文上限);litellm 的 ``max_tokens`` 在部分
    条目里表示输出上限,不能当作上下文窗口。结果按模型 id 缓存,元数据不常变。
    """
    try:
        import litellm

        info = litellm.get_model_info(model)
    except Exception:  # noqa: BLE001 - 未知/BYOK 自定义模型没有元数据,降级为 None
        return None
    if not isinstance(info, dict):
        return None
    value = info.get("max_input_tokens")
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        return None
    return value


def _can_read_custom_models(
    settings: Settings, account_id: str | None, internal_secret: str | None
) -> bool:
    """能否合并账号自定义模型:有账号 + (未配内部密钥 或 密钥常量时间匹配)。"""
    if not account_id:
        return False
    expected = settings.internal_secret
    if not expected:
        return True
    return bool(internal_secret) and secrets.compare_digest(internal_secret, expected)


def _model_item(model: str, owned_by: str) -> dict:
    """模型条目的对外形状(与平台模型保持一致,只换归属方)。"""
    return {
        "id": model,
        "object": "model",
        "owned_by": owned_by,
        "context_window": _context_window(model),
    }


@router.get("")
async def list_models(
    request: Request,
    x_account_id: AccountHeader = None,
    x_internal_secret: SecretHeader = None,
) -> dict:
    settings: Settings = request.app.state.settings
    ids = list(
        settings.available_models
        or ([settings.default_model] if settings.default_model else [])
    )
    data = [_model_item(model, "beauty-moon") for model in ids]
    if _can_read_custom_models(settings, x_account_id, x_internal_secret):
        seen = set(ids)
        for model in await resolve_custom_models(request, x_account_id):
            if model in seen:  # 平台已列出的模型不重复追加
                continue
            seen.add(model)
            data.append(_model_item(model, "byok"))
    return {"object": "list", "default_model": settings.default_model, "data": data}
