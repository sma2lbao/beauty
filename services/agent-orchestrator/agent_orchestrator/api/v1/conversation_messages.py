"""conversation 发消息端点:一次全文 + SSE 流式(共用同一套分流与上下文口径)。

从 conversations.py 拆出(R-29):会话 CRUD/附件留在原模块,消息发送单独成组,
两个入口的差异只在"怎么把回复交给调用方",分流、技能/MCP 解析与账号校验只有一份。
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Annotated, Any

from common.artifacts import ArtifactStore
from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import StreamingResponse
from langgraph.graph.state import CompiledStateGraph
from sqlalchemy.ext.asyncio import AsyncSession

from agent_orchestrator.api.deps import (
    get_account_id,
    get_artifact_store,
    get_container,
    get_context_pipeline,
    get_file_downloader,
    get_knowledge_client,
    get_llm_client,
    get_run_graph,
    get_sandbox_client,
    get_session,
    get_settings,
    get_skills,
    get_tool_client,
    get_tool_extras_factory,
    get_toolkit_factory,
    get_workspace_client,
)
from agent_orchestrator.context.pipeline import ContextPipeline
from agent_orchestrator.core.sse import named_event_frame
from agent_orchestrator.schemas.conversations import (
    MessageCreate,
    MessagePostResult,
    MessageRead,
    RewriteMessage,
)
from agent_orchestrator.schemas.runs import RunRead
from agent_orchestrator.services import context_refs as context_refs_service
from agent_orchestrator.services import conversations as conversations_service
from agent_orchestrator.services import models as models_service
from agent_orchestrator.services import run_quota, triage
from agent_orchestrator.services.file_capture import FileDownloader
from agent_orchestrator.services.knowledge import KnowledgeClient
from agent_orchestrator.services.llm import LLMClient
from agent_orchestrator.services.sandbox import Sandbox
from agent_orchestrator.services.skills import SkillRegistry
from agent_orchestrator.services.tool_client import ToolClient
from agent_orchestrator.services.workspace import Workspace

router = APIRouter(prefix="/conversations", tags=["conversations"])

DBSession = Annotated[AsyncSession, Depends(get_session)]
AccountId = Annotated[str, Depends(get_account_id)]
RunGraph = Annotated[CompiledStateGraph, Depends(get_run_graph)]
LLM = Annotated[LLMClient | None, Depends(get_llm_client)]
SettingsDep = Annotated[Any, Depends(get_settings)]
SkillsDep = Annotated[SkillRegistry, Depends(get_skills)]
ToolkitFactory = Annotated[Any, Depends(get_toolkit_factory)]
ToolExtrasFactory = Annotated[Any, Depends(get_tool_extras_factory)]
ArtifactStoreDep = Annotated[ArtifactStore | None, Depends(get_artifact_store)]
WorkspaceDep = Annotated[Workspace | None, Depends(get_workspace_client)]
KnowledgeDep = Annotated[KnowledgeClient | None, Depends(get_knowledge_client)]
SandboxDep = Annotated[Sandbox | None, Depends(get_sandbox_client)]
ToolClientDep = Annotated[ToolClient | None, Depends(get_tool_client)]
FileDownloaderDep = Annotated[FileDownloader | None, Depends(get_file_downloader)]
ContextPipelineDep = Annotated[ContextPipeline | None, Depends(get_context_pipeline)]

#: SSE 标准头:不缓存、禁代理缓冲(否则增量会被攒成一坨)
SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}


@router.post(
    "/{conversation_id}/messages",
    response_model=MessagePostResult,
    status_code=status.HTTP_201_CREATED,
)
async def post_message(
    body: MessageCreate,
    conversation_id: str,
    session: DBSession,
    account_id: AccountId,
    graph: RunGraph,
    llm: LLM,
    settings: SettingsDep,
    skills: SkillsDep,
    toolkit_factory: ToolkitFactory,
    tool_extras_factory: ToolExtrasFactory,
    store: ArtifactStoreDep,
    workspace: WorkspaceDep,
    knowledge: KnowledgeDep,
    sandbox: SandboxDep,
    tool_client: ToolClientDep,
    downloader: FileDownloaderDep,
    context_pipeline: ContextPipelineDep,
) -> MessagePostResult:
    """发消息:先分流(§6.7)——简单对话直接答;复杂任务建 run 或并入当前 run。"""
    await models_service.validate_model(body.model, llm=llm, settings=settings)
    # P0-2 配额闸:直答不建 run 但同样烧 token,必须在调模型之前拦(429)。
    await run_quota.enforce_monthly_quota(account_id)
    target = await conversations_service.resolve_message_target(
        session,
        account_id,
        skills=skills,
        settings=settings,
        skill_id=body.skill_id,
        mcp_server_ids=body.mcp_server_ids,
        connector_providers=body.connector_providers,
        tool_client=tool_client,
    )
    # 引用解析在同事务内完成:404/400/409 在写消息与调模型之前就返回,
    # 不会留下"消息落库了但资料取不到"的半截状态
    refs = await context_refs_service.resolve_context_refs(
        account_id,
        conversation_id,
        body.context_refs,
        knowledge=knowledge,
        workspace=workspace,
        sandbox=sandbox,
        settings=settings,
        session=session,
    )
    message, run, reply, mode = await conversations_service.post_message(
        session,
        graph,
        llm,
        account_id,
        conversation_id,
        body.content,
        mode=body.mode,
        attachment_ids=body.attachment_ids,
        jobs_enabled=settings.jobs_enabled,
        skill=target.skill,
        mcp_server_ids=target.mcp_server_ids,
        mcp_reference_note=target.mcp_reference_note,
        connector_providers=target.connector_providers,
        connector_reference_note=target.connector_reference_note,
        context_refs=refs.snapshot,
        reference_context=refs.block,
        toolkit_factory=toolkit_factory,
        extras_factory=tool_extras_factory,
        store=store,
        workspace=workspace,
        downloader=downloader,
        max_download_files=settings.artifact_download_max_files,
        settings=settings,
        context_pipeline=context_pipeline,
        model=body.model,
    )
    return MessagePostResult(
        message=MessageRead.model_validate(message),
        run=RunRead.model_validate(run) if run is not None else None,
        reply=MessageRead.model_validate(reply) if reply is not None else None,
        mode=mode,
    )


def _message_frames(
    events: AsyncIterator[tuple[str, dict[str, Any]]],
) -> AsyncIterator[str]:
    """service 事件 → SSE 帧(ORM/schema 的转换只在这一层做)。"""

    async def _gen() -> AsyncIterator[str]:
        async for name, payload in events:
            if name == "meta":
                run = payload.get("run")
                data: dict[str, Any] = {
                    "mode": payload["mode"],
                    "message": MessageRead.model_validate(
                        payload["message"]
                    ).model_dump(mode="json"),
                    "run": (
                        RunRead.model_validate(run).model_dump(mode="json")
                        if run is not None
                        else None
                    ),
                }
            elif name == "delta":
                data = {"text": payload["text"]}
            elif name == "thinking":
                # 思考帧:默认只带状态(kind=status, active),原文仅 raw 档位;
                # 旧客户端只读 text,status 帧的 text 为空因此天然无害。
                data = {
                    "kind": payload.get("kind", "raw"),
                    "text": payload.get("text", ""),
                }
                if "active" in payload:
                    data["active"] = bool(payload["active"])
            elif name == "tool":
                data = {
                    "name": payload["name"],
                    "arguments": payload["arguments"],
                    "ok": payload["ok"],
                }
                # P1 审计字段 + 写操作确认(可选):有则带,没有则省略键,
                # 旧客户端不受影响(不认确认字段就只是展示一条失败的 tool 帧)。
                for key in (
                    "risk",
                    "decision",
                    "error_code",
                    "duration_ms",
                    "result_chars",
                    "truncated",
                    "confirmation_id",
                    "expires_at",
                ):
                    value = payload.get(key)
                    if value is not None:
                        data[key] = value
            elif name == "done":
                reply = payload.get("reply")
                data = {
                    "mode": payload["mode"],
                    "reply": (
                        MessageRead.model_validate(reply).model_dump(mode="json")
                        if reply is not None
                        else None
                    ),
                }
            elif name == "stats":
                # 轮级统计快照:在 done/error 之前发一次,旧客户端忽略未知帧
                data = dict(payload)
            else:  # error
                data = {"code": payload["code"], "message": payload["message"]}
            yield named_event_frame(name, data)

    return _gen()


@router.post("/{conversation_id}/messages/stream")
async def stream_message(
    body: MessageCreate,
    conversation_id: str,
    request: Request,
    account_id: AccountId,
    graph: RunGraph,
    llm: LLM,
    settings: SettingsDep,
    skills: SkillsDep,
    toolkit_factory: ToolkitFactory,
    tool_extras_factory: ToolExtrasFactory,
    store: ArtifactStoreDep,
    workspace: WorkspaceDep,
    knowledge: KnowledgeDep,
    sandbox: SandboxDep,
    tool_client: ToolClientDep,
    downloader: FileDownloaderDep,
    context_pipeline: ContextPipelineDep,
) -> StreamingResponse:
    """SSE 流式发消息:meta(分流结果)→ delta/tool(增量/工具调用)→ done;
    失败以 error 帧收尾。

    模型没开且显式要 chat 时在开流前就 409(否则只能发一帧错误,状态码已是 200)。
    """
    triage.require_available(body.mode, llm)
    # 非法模型在开流前 400(与 require_available 同理:开流后只能发错误帧)
    await models_service.validate_model(body.model, llm=llm, settings=settings)
    # P0-2 配额闸必须在开流前:SSE 一旦 200 就不能再改状态码,只能发错误帧。
    await run_quota.enforce_monthly_quota(account_id)
    container = get_container(request)
    assert container.session_factory is not None
    factory = container.session_factory
    # 图片/模式预检放在开流前:任务路径不注入图片,带图任务 → 409(只能开流前判)
    await conversations_service.precheck_image_mode(
        factory,
        account_id,
        mode=body.mode,
        attachment_ids=body.attachment_ids,
        llm=llm,
    )
    # 会话存在性/技能/MCP 解析放在开流前:未知 id 直接 404,而不是开流后只能发错误帧
    target = await conversations_service.resolve_stream_target(
        factory,
        account_id,
        conversation_id,
        skills=skills,
        settings=settings,
        skill_id=body.skill_id,
        mcp_server_ids=body.mcp_server_ids,
        connector_providers=body.connector_providers,
        tool_client=tool_client,
    )
    # 引用解析必须在开流前:SSE 一旦 200 就只能发错误帧,取不到资料要当场 4xx
    # 流式端点没有请求级 session(事务在 stream_message 内部自己开),这里单开
    # 一个短会话做消息引用的校验与读取,结果(content)随 refs 带进流。
    async with factory() as ref_session:
        refs = await context_refs_service.resolve_context_refs(
            account_id,
            conversation_id,
            body.context_refs,
            knowledge=knowledge,
            workspace=workspace,
            sandbox=sandbox,
            settings=settings,
            session=ref_session,
        )
    return StreamingResponse(
        _message_frames(
            conversations_service.stream_message(
                factory,
                graph,
                llm,
                account_id,
                conversation_id,
                body.content,
                mode=body.mode,
                attachment_ids=body.attachment_ids,
                jobs_enabled=settings.jobs_enabled,
                skill=target.skill,
                mcp_server_ids=target.mcp_server_ids,
                mcp_reference_note=target.mcp_reference_note,
                connector_providers=target.connector_providers,
                connector_reference_note=target.connector_reference_note,
                context_refs=refs.snapshot,
                reference_context=refs.block,
                toolkit_factory=toolkit_factory,
                extras_factory=tool_extras_factory,
                store=store,
                workspace=workspace,
                downloader=downloader,
                max_download_files=settings.artifact_download_max_files,
                settings=settings,
                context_pipeline=context_pipeline,
                model=body.model,
            )
        ),
        media_type="text/event-stream",
        headers=SSE_HEADERS,
    )


@router.post("/{conversation_id}/messages/{message_id}/rewrite")
async def rewrite_message(
    body: RewriteMessage,
    conversation_id: str,
    message_id: str,
    request: Request,
    account_id: AccountId,
    graph: RunGraph,
    llm: LLM,
    settings: SettingsDep,
    skills: SkillsDep,
    toolkit_factory: ToolkitFactory,
    tool_extras_factory: ToolExtrasFactory,
    store: ArtifactStoreDep,
    workspace: WorkspaceDep,
    knowledge: KnowledgeDep,
    sandbox: SandboxDep,
    tool_client: ToolClientDep,
    downloader: FileDownloaderDep,
    context_pipeline: ContextPipelineDep,
) -> StreamingResponse:
    """编辑重发 / 重新生成最后一轮(interaction-closure §2.1)。

    帧序列与 /messages/stream 完全一致(meta → delta/tool → done/error);
    校验(404/409/422)与配额闸(429)都在开流前完成——SSE 一旦 200 就只能发
    错误帧,所以"最后一轮 / 活跃 run / content 规则"必须先判掉。
    """
    # P0-2 配额闸必须在开流前:超限只能 429,不能开流后再发错误帧
    await run_quota.enforce_monthly_quota(account_id)
    container = get_container(request)
    assert container.session_factory is not None
    factory = container.session_factory
    # 只读预检与 stream_rewrite 复用同一份判定,不会出现两套口径
    await conversations_service.precheck_rewrite(
        factory,
        account_id,
        conversation_id,
        message_id,
        body.content,
        skills=skills,
        settings=settings,
        tool_client=tool_client,
    )
    return StreamingResponse(
        _message_frames(
            conversations_service.stream_rewrite(
                factory,
                graph,
                llm,
                account_id,
                conversation_id,
                message_id,
                body.content,
                skills=skills,
                jobs_enabled=settings.jobs_enabled,
                knowledge=knowledge,
                sandbox=sandbox,
                tool_client=tool_client,
                toolkit_factory=toolkit_factory,
                extras_factory=tool_extras_factory,
                store=store,
                workspace=workspace,
                downloader=downloader,
                max_download_files=settings.artifact_download_max_files,
                settings=settings,
                context_pipeline=context_pipeline,
            )
        ),
        media_type="text/event-stream",
        headers=SSE_HEADERS,
    )
