"""blog-service 入口。

内容存库、渲染留给 Next(apps/blog),本服务只做:

- 公开只读 API(/v1/blog/*,经 api-gateway 的 /api/blog/* 暴露);
- 管理写 API(/v1/blog/admin/*,内部密钥 + 账号头);
- outbox 事件 + 发布后按 tag 失效 Next 的 ISR 缓存。
"""

from __future__ import annotations

import asyncio

from common.service_kit import build_lifespan, create_service_app, install_database
from events.bus import InMemoryEventBus
from events.outbox import OutboxDispatcher
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from blog_service.api.health import health_router
from blog_service.api.v1.router import api_router
from blog_service.core.config import Settings
from blog_service.core.storage import build_store
from blog_service.services.revalidate import RevalidateConsumer


def _build_startup(settings: Settings, event_bus: InMemoryEventBus | None):
    async def startup(app: FastAPI) -> None:
        await install_database(app)
        factory: async_sessionmaker[AsyncSession] = app.state.session_factory
        # 图片对象存储必须在 outbox 的 early return 之前装配:即使关掉 outbox,
        # 上传/读取接口也要能工作。配置非法(未知后端/COS 缺字段)在此快速失败。
        app.state.artifact_store = build_store(settings)
        app.state.outbox_dispatcher = None
        app.state.outbox_stop = None
        app.state.revalidate_consumer = None
        if not settings.outbox_enabled:
            return
        bus = event_bus or InMemoryEventBus()
        app.state.event_bus = bus
        if settings.revalidate_url:
            consumer = RevalidateConsumer(
                settings.revalidate_url,
                settings.revalidate_secret,
                timeout_seconds=settings.revalidate_timeout_seconds,
            )
            app.state.revalidate_consumer = consumer
            bus.subscribe("blog.post", consumer)
        dispatcher = OutboxDispatcher(
            factory,
            bus,
            batch_size=settings.outbox_batch_size,
            max_attempts=settings.outbox_max_attempts,
        )
        stop = asyncio.Event()
        app.state.outbox_dispatcher = dispatcher
        app.state.outbox_stop = stop
        app.state.outbox_task = asyncio.create_task(
            dispatcher.run_forever(
                interval_seconds=settings.outbox_dispatch_interval_seconds,
                stop=stop,
            )
        )

    return startup


def _build_shutdown():
    async def shutdown(app: FastAPI) -> None:
        stop: asyncio.Event | None = getattr(app.state, "outbox_stop", None)
        task: asyncio.Task | None = getattr(app.state, "outbox_task", None)
        if stop is not None:
            stop.set()
        if task is not None:
            try:
                await asyncio.wait_for(task, timeout=5)
            except (TimeoutError, asyncio.CancelledError):
                task.cancel()
        consumer: RevalidateConsumer | None = getattr(
            app.state, "revalidate_consumer", None
        )
        if consumer is not None:
            await consumer.aclose()

    return shutdown


def create_app(
    settings: Settings | None = None,
    *,
    token_verifier=None,
    event_bus: InMemoryEventBus | None = None,
) -> FastAPI:
    resolved = settings or Settings()
    app = create_service_app(
        name="blog-service",
        settings=resolved,
        lifespan=build_lifespan(
            startup=_build_startup(resolved, event_bus),
            shutdown=_build_shutdown(),
        ),
        routers=[(health_router, ""), (api_router, "/v1")],
        state={"token_verifier": token_verifier},
    )
    return app


app = create_app()
