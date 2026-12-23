import type { ContextRefInput, SendMode } from '@/lib/conversations-api';

/**
 * 发消息的结构化请求(streamMessage / postMessage 共用)。
 *
 * 技能、MCP、模型是「能力绑定」;正文里的 @token 只是可读回声,
 * 服务端只信这里的 id,不从正文解析。
 */
export type SendMessageRequest = {
  content: string;
  mode: SendMode;
  attachmentIds?: string[];
  skillId?: string;
  mcpServerIds?: string[];
  model?: string;
  /** 内容引用:知识库文档 / 交付物 / 沙箱文件(最多 10 条) */
  contextRefs?: ContextRefInput[];
  /** 能力引用:连接器 provider(最多 10 个) */
  connectorProviders?: string[];
};

export function messageBody(request: SendMessageRequest) {
  return {
    content: request.content,
    mode: request.mode,
    attachment_ids: request.attachmentIds ?? [],
    skill_id: request.skillId,
    // 空数组不落进 body:后端默认就是 [],旧契约测试也保持原样
    mcp_server_ids: request.mcpServerIds?.length
      ? request.mcpServerIds
      : undefined,
    // 未选模型时不落键,沿用会话默认/网关默认(§6.3 优先级)
    model: request.model || undefined,
    context_refs: request.contextRefs?.length
      ? request.contextRefs.map((ref) => ({ kind: ref.kind, id: ref.id }))
      : undefined,
    connector_providers: request.connectorProviders?.length
      ? request.connectorProviders
      : undefined,
  };
}
