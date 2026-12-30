# 新增一个内置工具

> 工具的 schema 是真源，`docs/reference/tool-catalog.md` 由它生成。相关契约见 [tool-service.md](../contracts/tool-service.md)。

## 1. 选分类

工具目录在 `services/tool-service/tool_service/services/catalog/`：

- `file_tools.py`：在沙箱里读写文件（`read`/`write`/`edit`/`glob`/`grep`/`list_dir`/`exec`/`run_code`）；
- `doc_tools.py`：文档生成（`docx_create`/`xlsx_create`/`pptx_create`/`pdf_create`）；
- `remote_tools.py`：走 HTTP 或经由其他服务的工具（`search_knowledge`/`fetch`/`web_search`/`job_*`/`ask_question`）。

放进对应文件，然后在 `registry.py` 的 `TOOLS` 元组里登记——**漏了登记等于没加**。

## 2. 写描述符

```python
MY_TOOL = ToolDescriptor(
    name="my_tool",
    description="给模型看的一句话：做什么、什么时候用、有什么限制。",
    input_schema={
        "type": "object",
        "properties": {"query": {"type": "string", "minLength": 1}},
        "required": ["query"],
        "additionalProperties": False,
    },
    risk=ToolRisk.READ,  # READ / WRITE / DESTRUCTIVE
    kind=ToolKind.FUNCTION,
    executor=ExecutorKind.SANDBOX,  # SANDBOX / HTTP / CONNECTOR
    timeout_seconds=20.0,
    enabled=False,  # 默认关：新工具先关着，按部署开启
)
```

**风险档决定审批链**：`READ` 直接执行；`WRITE` 走审批；`DESTRUCTIVE` 逐次确认。选错等于开了个后门。

## 3. 写执行器

按 `executor` 分派，实现放在 `services/execution/`：

- `SANDBOX`：写沙箱内的 argv 脚本，经 `JobExecutionMixin` 或直接走 sandbox 执行；
- `HTTP`：在 `executors/` 下写客户端，出站必须过 `net_guard`（SSRF 校验）；
- 连接器工具：走 connector-service 的执行面。

## 4. 升 catalog 版本

`catalog/file_tools.py` 的 `CATALOG_VERSION` 必须升（形如 `2026-11-10.p8` → `.p9`）。它是 `/v1/tools` 响应的版本号，客户端据此判断目录是否变化。

## 5. 审计与限额

执行、审计、幂等、账号隔离**都由 tool-service 统一处理**，工具实现里不要自己写。若要额外审计字段，扩展 `tool_calls` 的 payload，不要新建表。

## 6. 测试（零网络）

在 `services/tool-service/tests/` 加用例：

- catalog 断言：`len(TOOLS)` 的数量与你的工具名；
- 执行用例：用 `FakeSandboxClient` / `FakeToolClient` 打桩，不发真实请求；
- 风险档用例：`DESTRUCTIVE` 工具必须断言「未审批时不执行」。

## 7. 刷新生成物与文档

```sh
python scripts/gen-docs.py      # reference/tool-catalog.md 自动更新
npx nx test tool-service
```

如果这个工具引入了新的机制（不是单纯的执行器），在 `docs/contracts/` 下补一份契约；否则写进 [tool-service.md](../contracts/tool-service.md) 即可。
