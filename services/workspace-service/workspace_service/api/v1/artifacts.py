"""交付物端点:登记/列表/读取/下载/删除(§7)。"""

from __future__ import annotations

from typing import Annotated
from urllib.parse import quote

from common.artifacts import ArtifactStore
from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from workspace_service.api.deps import (
    get_account_id,
    get_artifact_store,
    get_session,
    get_settings,
)
from workspace_service.core.config import Settings
from workspace_service.models.workspace import WorkspaceArtifact
from workspace_service.schemas.workspace import (
    ArtifactCreate,
    ArtifactMeta,
    ArtifactPackageRequest,
    ArtifactRead,
)
from workspace_service.services import artifacts as artifacts_service

router = APIRouter(tags=["artifacts"])

DBSession = Annotated[AsyncSession, Depends(get_session)]
AccountId = Annotated[str, Depends(get_account_id)]
SettingsDep = Annotated[Settings, Depends(get_settings)]
StoreDep = Annotated[ArtifactStore | None, Depends(get_artifact_store)]


@router.post(
    "/artifacts", response_model=ArtifactRead, status_code=status.HTTP_201_CREATED
)
async def create_artifact(
    body: ArtifactCreate,
    session: DBSession,
    account_id: AccountId,
    settings: SettingsDep,
    store: StoreDep,
) -> ArtifactRead:
    """登记交付物:文本走 content,二进制走 content_base64;缺省落默认工作区。"""
    record = await artifacts_service.create_artifact(
        session, account_id, body, store, settings.default_workspace_name
    )
    content = await artifacts_service.load_content(record, store)
    return _to_read(record, content)


@router.get("/workspaces/{workspace_id}/artifacts", response_model=list[ArtifactMeta])
async def list_artifacts(
    workspace_id: str, session: DBSession, account_id: AccountId
) -> list[ArtifactMeta]:
    """工作区内的交付物元数据(倒序,不含正文;含 filename/content_type)。"""
    records = await artifacts_service.list_artifacts(session, account_id, workspace_id)
    return [ArtifactMeta.model_validate(record) for record in records]


@router.get("/artifacts/{artifact_id}", response_model=ArtifactRead)
async def get_artifact(
    artifact_id: str, session: DBSession, account_id: AccountId, store: StoreDep
) -> ArtifactRead:
    """读交付物:元数据 + 正文(按存储后端装载);二进制交付物 content 为 null。"""
    record = await artifacts_service.require_artifact(session, account_id, artifact_id)
    content = await artifacts_service.load_content(record, store)
    return _to_read(record, content)


@router.get("/artifacts/{artifact_id}/download")
async def download_artifact(
    artifact_id: str, session: DBSession, account_id: AccountId, store: StoreDep
) -> Response:
    """下载交付物原始字节(二进制原样,文本按 UTF-8),带附件文件名与私有缓存头。"""
    record = await artifacts_service.require_artifact(session, account_id, artifact_id)
    data = await artifacts_service.load_bytes(record, store)
    filename = artifacts_service.artifact_filename(record)
    media_type = record.content_type or artifacts_service.BINARY_CONTENT_TYPE
    return Response(
        content=data,
        media_type=media_type,
        headers={
            # RFC 5987 编码:中文/空格等非 ASCII 文件名也能安全出现在头里
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}",
            "Cache-Control": "private, no-store",
        },
    )


@router.get("/artifacts/{artifact_id}/preview")
async def preview_artifact(
    artifact_id: str, session: DBSession, account_id: AccountId, store: StoreDep
) -> Response:
    """服务端预览:PDF 原样返回(inline),Office 转成无脚本 HTML。"""
    preview = await artifacts_service.preview_artifact(
        session, account_id, artifact_id, store
    )
    is_html = preview.media_type.startswith("text/html")
    return Response(
        content=preview.body,
        media_type=preview.media_type,
        headers={
            "Content-Disposition": "inline",
            "Cache-Control": "private, no-store",
            # 预览内容只由服务端生成/原样 PDF;禁止脚本执行与外部资源加载
            "Content-Security-Policy": (
                ("sandbox; " if is_html else "")
                + "default-src 'none'; style-src 'unsafe-inline'; "
                "img-src data:; object-src 'none'; frame-ancestors 'self'"
            ),
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/artifacts:package")
async def package_artifacts(
    body: ArtifactPackageRequest,
    session: DBSession,
    account_id: AccountId,
    settings: SettingsDep,
    store: StoreDep,
) -> Response:
    """多产物打包:返回 zip(含 manifest.json),跨账号/缺失 id 统一 404。"""
    data = await artifacts_service.package_artifacts(
        session,
        account_id,
        body.ids,
        store,
        max_bytes=settings.artifact_package_max_bytes,
    )
    return Response(
        content=data,
        media_type="application/zip",
        headers={
            "Content-Disposition": "attachment; filename*=UTF-8''artifacts.zip",
            "Cache-Control": "private, no-store",
        },
    )


@router.delete("/artifacts/{artifact_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_artifact(
    artifact_id: str, session: DBSession, account_id: AccountId, store: StoreDep
) -> Response:
    """删除交付物:对象与元数据一起清理。"""
    await artifacts_service.delete_artifact(session, account_id, artifact_id, store)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _to_read(record: WorkspaceArtifact, content: str | None) -> ArtifactRead:
    return ArtifactRead(
        id=record.id,
        workspace_id=record.workspace_id,
        run_id=record.run_id,
        kind=record.kind,
        title=record.title,
        filename=record.filename,
        content_type=record.content_type,
        source=record.source,
        storage=record.storage,
        size_bytes=record.size_bytes,
        created_at=record.created_at,
        content=content,
    )
