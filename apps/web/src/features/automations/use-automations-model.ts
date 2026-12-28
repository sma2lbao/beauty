/**
 * 自动化页的数据与交互模型:列表/详情/触发历史查询 + CRUD/暂停/恢复/手动触发。
 * 一次性 token(创建 API trigger 或轮换时)只存在组件内存,刷新后不再显示。
 */
import {
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query';
import { useState } from 'react';

import {
  ApiError,
  automationsApi,
  isUnauthorized,
  type Automation,
  type AutomationInput,
  type AutomationPatch,
  type TriggerInput,
  type TriggerPatch,
} from '@/lib/automations-api';
import { queryKeys } from '@/lib/query-keys';

export type OneTimeToken = { triggerId: string; token: string };

export function useAutomationsModel() {
  const queryClient = useQueryClient();
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [formOpen, setFormOpen] = useState(false);
  const [editing, setEditing] = useState<Automation | null>(null);
  const [oneTimeToken, setOneTimeToken] = useState<OneTimeToken | null>(null);

  const listQuery = useQuery({
    queryKey: queryKeys.automations,
    queryFn: () => automationsApi.list({ limit: 50 }),
    refetchInterval: 15_000,
  });

  const detailQuery = useQuery({
    queryKey: queryKeys.automation(selectedId ?? ''),
    queryFn: () => automationsApi.get(selectedId as string),
    enabled: Boolean(selectedId),
    refetchInterval: selectedId ? 10_000 : false,
  });

  const occurrencesQuery = useInfiniteQuery({
    queryKey: queryKeys.automationOccurrences(selectedId ?? ''),
    queryFn: ({ pageParam }) =>
      automationsApi.occurrences(selectedId as string, {
        limit: 20,
        cursor: pageParam ?? undefined,
      }),
    initialPageParam: null as string | null,
    getNextPageParam: (last) => last.next_cursor,
    enabled: Boolean(selectedId),
    refetchInterval: selectedId ? 10_000 : false,
  });

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: queryKeys.automations });
    if (selectedId) {
      void queryClient.invalidateQueries({
        queryKey: queryKeys.automation(selectedId),
      });
      void queryClient.invalidateQueries({
        queryKey: queryKeys.automationOccurrences(selectedId),
      });
    }
  };

  const takeToken = (triggerId: string, token?: string | null) => {
    if (token) setOneTimeToken({ triggerId, token });
  };

  const createMutation = useMutation({
    mutationFn: (body: AutomationInput) => automationsApi.create(body),
    onSuccess: (created) => {
      const first = Object.entries(created.trigger_tokens)[0];
      if (first) setOneTimeToken({ triggerId: first[0], token: first[1] });
      setFormOpen(false);
      setEditing(null);
      setSelectedId(created.id);
      void queryClient.invalidateQueries({ queryKey: queryKeys.automations });
    },
  });

  const updateMutation = useMutation({
    mutationFn: ({ id, body }: { id: string; body: AutomationPatch }) =>
      automationsApi.update(id, body),
    onSuccess: () => {
      setFormOpen(false);
      setEditing(null);
      invalidate();
    },
  });

  const pauseMutation = useMutation({
    mutationFn: (id: string) => automationsApi.pause(id),
    onSuccess: invalidate,
  });
  const resumeMutation = useMutation({
    mutationFn: (id: string) => automationsApi.resume(id),
    onSuccess: invalidate,
  });
  const runNowMutation = useMutation({
    mutationFn: (id: string) => automationsApi.runNow(id),
    onSuccess: invalidate,
  });
  const archiveMutation = useMutation({
    mutationFn: (id: string) => automationsApi.archive(id),
    onSuccess: (_data, id) => {
      if (selectedId === id) setSelectedId(null);
      invalidate();
    },
  });

  const addTriggerMutation = useMutation({
    mutationFn: ({ id, body }: { id: string; body: TriggerInput }) =>
      automationsApi.addTrigger(id, body),
    onSuccess: (created) => {
      takeToken(created.id, created.token);
      invalidate();
    },
  });
  const updateTriggerMutation = useMutation({
    mutationFn: ({
      id,
      triggerId,
      body,
    }: {
      id: string;
      triggerId: string;
      body: TriggerPatch;
    }) => automationsApi.updateTrigger(id, triggerId, body),
    onSuccess: invalidate,
  });
  const deleteTriggerMutation = useMutation({
    mutationFn: ({ id, triggerId }: { id: string; triggerId: string }) =>
      automationsApi.deleteTrigger(id, triggerId),
    onSuccess: invalidate,
  });
  const rotateTokenMutation = useMutation({
    mutationFn: ({ id, triggerId }: { id: string; triggerId: string }) =>
      automationsApi.rotateToken(id, triggerId),
    onSuccess: (created) => {
      takeToken(created.id, created.token);
      invalidate();
    },
  });

  const errors = [
    listQuery.error,
    detailQuery.error,
    occurrencesQuery.error,
    createMutation.error,
    updateMutation.error,
    pauseMutation.error,
    resumeMutation.error,
    runNowMutation.error,
    archiveMutation.error,
    addTriggerMutation.error,
    updateTriggerMutation.error,
    deleteTriggerMutation.error,
    rotateTokenMutation.error,
  ].filter(Boolean);
  const unauthorized = errors.some(isUnauthorized);
  const disabled = errors.some(
    (error) =>
      error instanceof ApiError && error.code === 'automation.disabled',
  );
  const items = listQuery.data?.items ?? [];
  const selectedAutomation =
    detailQuery.data ?? items.find((item) => item.id === selectedId) ?? null;
  const occurrences =
    occurrencesQuery.data?.pages.flatMap((page) => page.items) ?? [];

  return {
    items,
    listQuery,
    detailQuery,
    selectedId,
    setSelectedId,
    selectedAutomation,
    occurrences,
    occurrencesQuery,
    formOpen,
    setFormOpen,
    editing,
    setEditing,
    openCreate: () => {
      setEditing(null);
      setFormOpen(true);
    },
    openEdit: (automation: Automation) => {
      setEditing(automation);
      setFormOpen(true);
    },
    closeForm: () => {
      setFormOpen(false);
      setEditing(null);
    },
    oneTimeToken,
    dismissToken: () => setOneTimeToken(null),
    createMutation,
    updateMutation,
    pauseMutation,
    resumeMutation,
    runNowMutation,
    archiveMutation,
    addTriggerMutation,
    updateTriggerMutation,
    deleteTriggerMutation,
    rotateTokenMutation,
    unauthorized,
    disabled,
    refresh: invalidate,
  };
}

export type AutomationsModel = ReturnType<typeof useAutomationsModel>;
