"""测试装配:每用例独立 sqlite 库、outbox 关闭、零网络。

管理接口的固定头放这里,供各测试复用;公开接口不需要任何头。
"""

from __future__ import annotations

import pytest
from blog_service.core.config import Settings
from blog_service.main import create_app  # noqa: F401  注册全部模型与 outbox 表
from common.service_testkit import client_fixture, settings_factory
from database.base import Base
from database.session import create_session_factory, session_scope
from fastapi.testclient import TestClient

_settings = settings_factory(
    Settings,
    defaults={
        "internal_secret": "test-secret",
        "revalidate_url": None,
        "outbox_enabled": False,
        # Nx 会把项目 .env 注入任务环境(优先级高于 settings 默认值);
        # 固定站点地址,避免测试断言随本地 .env 的 BLOG__SITE_URL 漂移。
        "site_url": "https://blog.beautymoon.cn",
        # 预览与图片默认开启,但都限制在临时目录/固定测试密钥内
        "preview_secret": "test-preview-secret",
        "artifact_store": "filesystem",
        "artifact_root": lambda tmp: str(tmp / "artifacts"),
    },
)

client = client_fixture(create_app, _settings)


@pytest.fixture
async def db_session(tmp_path):
    """直连数据库的会话:服务层单测绕过 HTTP,覆盖分支更完整。"""
    settings = _settings(tmp_path)
    factory = create_session_factory(settings.database_url)
    async with factory.engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with session_scope(factory) as session:
        yield session
    await factory.engine.dispose()


INTERNAL = {
    "X-Internal-Secret": "test-secret",
    "X-Account-Id": "acc-1",
    "X-Api-Key-Id": "key-1",
}

BASE_PAYLOAD = {
    "title": "第一篇笔记",
    "description": "记录 TypeScript 的类型体操。",
    "date": "2026-01-02",
    "tags": ["typescript"],
    "lang": "ts",
    "content": "# 正文\n\n一些内容。",
}


def create_post(client: TestClient, slug: str = "hello-world", **overrides) -> dict:
    payload = {**BASE_PAYLOAD, "slug": slug, **overrides}
    response = client.post("/v1/blog/admin/posts", json=payload, headers=INTERNAL)
    assert response.status_code == 201, response.text
    return response.json()
