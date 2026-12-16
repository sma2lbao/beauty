# mcp-service

通用 MCP 接入服务：协议、Streamable HTTP、OAuth 资源服务、provider 注册和观测都在这一层。
`blog` 是其中一个 provider，工具实现只负责调用领域服务。

## 运行

```sh
npx nx run mcp-service:serve
```

默认监听 `:8011`。公网入口仍是 `https://api.beautymoon.cn/api/mcp/blog`，由
`api-gateway` 转发到本服务的 `/mcp/blog`。

## 配置

环境变量前缀 `MCP_SERVICE__`：

- `ACCOUNT_BASE_URL`：account-service 内部地址
- `ACCOUNT_INTERNAL_SECRET`：调用 API Key 校验 / OAuth introspect 的内部密钥
- `ACCOUNT_ISSUER_URL`：OAuth 授权服务器 issuer
- `BLOG_BASE_URL`：blog-service 内部地址
- `BLOG_INTERNAL_SECRET`：调用 blog-service 管理面的内部密钥
- `PUBLIC_MCP_BASE_URL`：每个 provider 的公网 resource 基地址，默认
  `http://127.0.0.1:8007/api/mcp`

## Provider

新增业务域时，在 `mcp_service/providers/<slug>/` 实现 provider 并在
`providers/registry.py` 登记；通用层不需要修改。
