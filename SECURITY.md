# 安全策略

## 报告漏洞

请**不要**在公开 Issue 中披露安全问题。优先使用 GitHub 仓库的
"Security -> Report a vulnerability"(Private Vulnerability Reporting)提交;
若该入口不可用,请联系仓库维护者并附上复现步骤、影响面与建议修复。

我们会在 3 个工作日内确认收到,并在修复发布后致谢(如你希望匿名请注明)。

## 范围

- 认证/会话/令牌签发与校验(account-service、api-gateway)
- 多租户数据隔离(所有服务的 account_id 边界)
- 工具执行与沙箱逃逸(tool-service、workspace-service)
- 连接器凭证托管与 OAuth 流程(connector-service)
- 依赖供应链(`npm audit` / `pip-audit` 门禁与 `security/audit-allowlist.json`)

## 约定

- 仓库不提交任何密钥;各服务 `.env` 仅存在于本地/部署环境。
- 安全豁免必须登记 owner 与到期日(`security/audit-allowlist.json`),
  到期由 CI 强制复核。
- 部署侧安全基线见 `docs/operations/security.md`。
