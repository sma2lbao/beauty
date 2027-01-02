"""模型目录 DTO(P1-G,见 docs/contracts/model-routing.md §6.3)。"""

from __future__ import annotations

from pydantic import BaseModel, Field


class ModelOptionRead(BaseModel):
    """可选模型:前端只用来展示/选择,语义由网关决定。"""

    id: str
    owned_by: str
    #: 模型上下文窗口(token);未知/网关未提供时为 null(前端据此隐藏百分比)。
    context_window: int | None = None


class ModelsRead(BaseModel):
    """GET /api/v1/models:默认模型 + 可用模型(网关不可达时为配置回退)。"""

    default_model: str | None = None
    models: list[ModelOptionRead] = Field(default_factory=list)
