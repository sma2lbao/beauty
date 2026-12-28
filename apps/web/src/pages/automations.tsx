import { Alert } from '@beauty/design';
import { Plus } from 'lucide-react';
import { useEffect } from 'react';
import { Link, useSearchParams } from 'react-router';

import { PageHeader, ConsoleButton } from '@/components/console/ui';
import { AutomationDrawer } from '@/features/automations/automation-drawer';
import { AutomationForm } from '@/features/automations/automation-form';
import { AutomationList } from '@/features/automations/automation-list';
import { useAutomationsModel } from '@/features/automations/use-automations-model';

export function AutomationsPage() {
  const model = useAutomationsModel();
  const [searchParams] = useSearchParams();
  const urlAutomationId = searchParams.get('automation');
  const { setSelectedId } = model;

  useEffect(() => {
    if (urlAutomationId) setSelectedId(urlAutomationId);
  }, [urlAutomationId, setSelectedId]);

  return (
    <div className="flex min-h-0 flex-1">
      <div className="flex min-w-0 flex-1 flex-col">
        <PageHeader
          title="自动化"
          subtitle="定时(cron/单次)、域事件与 API 触发;每次触发按预算与限流派发一个任务"
          actions={
            <ConsoleButton variant="primary" onClick={model.openCreate}>
              <Plus className="h-3.5 w-3.5" />
              新建自动化
            </ConsoleButton>
          }
        />
        <div className="min-h-0 flex-1 overflow-y-auto px-6 pb-8 sm:px-8">
          {model.unauthorized ? (
            <Alert variant="danger" className="mb-3">
              未登录或令牌失效:请先
              <Link className="mx-1 underline" to="/login">
                登录
              </Link>
              再重新加载。
            </Alert>
          ) : null}
          <AutomationList model={model} />
        </div>
      </div>

      {model.selectedId ? (
        <div className="fixed inset-0 z-30 flex bg-black/40 sm:static sm:z-auto sm:bg-transparent">
          <div className="ml-auto flex h-full w-full max-w-[560px] sm:max-w-none">
            <AutomationDrawer key={model.selectedId} model={model} />
          </div>
        </div>
      ) : null}

      <AutomationForm model={model} />
    </div>
  );
}
