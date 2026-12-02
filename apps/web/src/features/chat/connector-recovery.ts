/** 连接器恢复卡的纯函数:错误码判定与展示名推导(与组件分文件以满足 HMR 约束)。 */

type RecoveryTone = 'warning' | 'danger';

type RecoveryCopy = {
  title: (label: string) => string;
  body: (label: string) => string;
  tone: RecoveryTone;
};

/** 错误码 → 文案;不在表里的错误码不渲染恢复卡。 */
export const RECOVERY_COPY: Record<string, RecoveryCopy> = {
  'connector.connection_missing': {
    title: (label) => '尚未连接' + label,
    body: (label) =>
      '这次调用的工具需要 ' +
      label +
      ' 授权,当前还没有可用连接。连接后回到会话重新发送即可。',
    tone: 'warning',
  },
  'connector.auth_expired': {
    title: (label) => label + ' 连接已失效',
    body: (label) =>
      label +
      ' 的授权令牌已过期或被撤销,需要重新授权。重连后回到会话重新发送即可,本次任务不会自动继续。',
    tone: 'danger',
  },
  'connector.scope_missing': {
    title: (label) => label + ' 授权缺少权限',
    body: (label) =>
      '当前授权缺少该工具需要的 scope,重新授权并在' +
      label +
      '侧勾选对应权限后重试。',
    tone: 'warning',
  },
};

/** 工具全名形如 Provider__read_document,前缀即 provider key;取不到时返回 null。 */
export function connectorProviderFromToolName(toolName: string): string | null {
  const index = toolName.indexOf('__');
  return index > 0 ? toolName.slice(0, index).toLowerCase() : null;
}

/** 展示名只由 provider key 推导:首字母大写(demo → Demo);无 key 用通用「连接器」。 */
export function connectorProviderLabel(provider: string | null): string {
  if (!provider) return '连接器';
  return provider.charAt(0).toUpperCase() + provider.slice(1);
}

export function isConnectorRecoveryCode(
  errorCode: string | undefined,
): boolean {
  return errorCode !== undefined && errorCode in RECOVERY_COPY;
}
