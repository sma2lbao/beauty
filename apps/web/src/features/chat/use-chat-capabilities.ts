/**
 * 能力目录:MCP server 与连接器 provider。
 *
 * 输入区的 @ 菜单、历史消息芯片、顶栏都用同一份缓存;
 * 失败不阻塞对话(退化成空清单),所以不进 queryError。
 */
import { useQuery } from '@tanstack/react-query';
import { useCallback, useMemo } from 'react';

import { connectorApi } from '@/lib/connector-api';
import { mcpApi } from '@/lib/mcp-api';
import { queryKeys } from '@/lib/query-keys';

export function useChatCapabilities() {
  const mcpQuery = useQuery({
    queryKey: queryKeys.mcpServers,
    queryFn: mcpApi.list,
    retry: false,
  });
  const connectorsQuery = useQuery({
    queryKey: queryKeys.connectorProviders,
    queryFn: connectorApi.listProviders,
    retry: false,
    staleTime: 60_000,
  });
  // 选择器只列启用的 server;历史消息/URL 里可能引用已停用的 id,用全量列表展示名字
  const mcpServers = useMemo(() => mcpQuery.data ?? [], [mcpQuery.data]);
  const enabledMcpServers = useMemo(
    () => mcpServers.filter((server) => server.enabled),
    [mcpServers],
  );
  const mcpServerName = useCallback(
    (id: string) => mcpServers.find((server) => server.id === id)?.name ?? id,
    [mcpServers],
  );
  // 引用稳定:历史消息列表按 prop 引用做渲染边界,函数/数组每次新建就会击穿
  const mcpCatalog = useMemo(
    () => mcpServers.map((server) => ({ id: server.id, name: server.name })),
    [mcpServers],
  );
  const connectorProviders = useMemo(
    () => connectorsQuery.data ?? [],
    [connectorsQuery.data],
  );
  const connectorName = useCallback(
    (provider: string) =>
      connectorProviders.find((item) => item.provider === provider)
        ?.display_name || provider,
    [connectorProviders],
  );
  return {
    mcpServers,
    enabledMcpServers,
    mcpServerName,
    mcpCatalog,
    connectorProviders,
    connectorName,
  };
}
