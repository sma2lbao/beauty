# 知识库设计（knowledge-service）

> 状态：**部分落地**——向量索引、混合检索、可选重排已落；结构化分块/解析与增量、异步、引用定位、检索评测、配额未做，见 [roadmap.md](../roadmap.md) 的「知识库文档链路」。
> 定位：本文是**文档知识库**的单一真源；服务边界与存储见 [architecture.md](../architecture.md) §3/§6。对话记忆是另一个机制，见 [memory.md](memory.md)（D1：记忆留在 orchestrator，knowledge-service 只做文档）。
> 与生成物的关系：端点清单、配置项与迁移清单以 [reference/](../reference/) 为准，本文只写语义、不变量与边界。

## 1. 边界与消费面

- 知识库只沉淀**文档**：登记 → 分块 → 嵌入 → 检索。不做对话记忆，不做知识图谱，不做文档生成。
- 对外两条消费面：
  - `search_knowledge` 工具（tool-service 目录，`risk=READ`，无需审批）：只暴露 `query` 与 `limit`，不暴露检索模式与重排开关。
  - chat 的 `context_refs` 显式引用（`knowledge_document`）：按 id 取正文拼进上下文（上限 10 条 / 20k 字符），语义见 [composer-context-and-commands.md](composer-context-and-commands.md)。
- **没有基于用户问题的自动检索**：模型不调工具、用户不 @ 文档时，知识库不参与对话。

## 2. 数据模型

| 表                    | 一行是什么            | 关键约束                                                                             |
| --------------------- | --------------------- | ------------------------------------------------------------------------------------ |
| `knowledge_documents` | 一篇被登记的文档      | 账号隔离；`title`/`source`/`size_bytes`/`chunk_count`/`embedding_model` 是登记时快照 |
| `document_chunks`     | 文档的一个分块 + 向量 | `(document_id, ordinal)` 唯一；`ordinal` 从 0 递增                                   |

- **正文只存在分块里**：文档表没有 content 列；分块按 `ordinal` 拼回即正文。
- `embedding` 是 `vector(1024)`（Postgres）且**允许为 NULL**：换嵌入模型/维度后旧向量无法复用，迁移会把它们置空；NULL 表示「待重嵌入」，正文端点不受影响，向量检索跳过。
- 维度是代码常量（`knowledge_service.core.vectors` 的 `EMBEDDING_DIM`），不是环境变量：改维度必须同时做列类型迁移和全量重嵌入，做成配置只会让「配置改了、库里还是旧维度」在运行时才炸。
- 账号隔离由仓储的 `AccountRepository` 统一施加；跨账号访问一律 404（不泄漏存在性）。

## 3. 写入与生命周期

- **同步 ingest**：一次请求内完成分块 → 嵌入 → 落库，返回 201；没有 `processing` 中间态。
- 分块嵌入**一次提交全部块**，由 llm-gateway 按提供方的行数上限切批；本服务不再二次分批。
- 文档行记 `size_bytes`（UTF-8 字节数）、`chunk_count` 与 `embedding_model`，都是登记时快照，不随后续配置变化回填。
- **没有更新/幂等 API**：改一篇文档 = 删除后重新登记；同样内容重复登记会产生新文档（无 `content_hash` 去重）。
- 删除文档时显式删除其分块（不依赖外键级联），返回 204。
- 分块参数与嵌入模型都是部署配置：改参数只影响之后的 ingest，已有分块不会重建。

## 4. 分块

- 段落优先：按空行切段，能合并进同一块（≤ size）就合并；单段超长时按滑动窗口硬切，相邻窗口保留重叠。
- 末尾窗口若不长于重叠长度，说明内容已被前一块完整覆盖，直接丢弃——避免产生一两个字符的碎片块污染检索。
- 连续空行归一为两行；纯空白分块被丢弃。
- **只有这一种策略**：没有标题层级、表格、页码感知（markdown/html/pdf/docx 解析也未做），因此标题与正文可能被切开、表格可能被切断。这是当前检索质量的上限，排期见 roadmap。

## 5. 嵌入提供方

| 提供方    | 行为                                                             | 适用               |
| --------- | ---------------------------------------------------------------- | ------------------ |
| `local`   | 确定性词法近似：token 哈希到 1024 维并 L2 归一化，零依赖、零网络 | 本地开发/测试/离线 |
| `gateway` | `POST` llm-gateway `/v1/embeddings`（litellm 路由，默认 bge-m3） | 生产               |

- `local` **不是语义嵌入**：近义词不会靠近，中文按单字切分；默认配置下检索质量主要由关键词路承担。生产必须用 `gateway`。
- `gateway` 出站带 `X-Account-Id` 与 `X-Internal-Secret`（`setdefault`，不覆盖上游显式头；同时透传 request_id/traceparent），网关据此解析该账号的 BYOK 密钥；密钥留空时只走平台默认密钥。
- 网关不可达或非 200：`knowledge.embedding_unavailable`（502），网关返回的错误码原样透传；返回条数与输入不一致：`knowledge.embedding_mismatch`（502，带期望/实际条数）。
- 未知提供方在**启动时**报错，不带病上线。

## 6. 检索

### 6.1 模式与分数语义

| `mode`    | 候选来源            | `score` 含义                     | 可比较性                       |
| --------- | ------------------- | -------------------------------- | ------------------------------ |
| `vector`  | 向量近邻            | 余弦相似度（0~1，≤0 丢弃）       | 同模型同查询内可比较           |
| `keyword` | 关键词字面命中      | 词法覆盖率（命中词/查询词，0~1） | 同查询内可比较                 |
| `hybrid`  | 两路候选 → RRF 融合 | RRF 融合分（通常 0~0.03）        | **只用于排序，不可跨查询比较** |

- 请求不传 `mode` 时取服务端默认（`hybrid`）；未知模式在启动时即失败，而不是等首个请求报 500。
- 调用方必须把 `mode` 与 `score` 一起解释；重排生效时 `score` 改为 0~1 的重排相关性分数。

### 6.2 候选生成

- **向量路**：Postgres 用 `<=>` 排序 + LIMIT 走 HNSW 索引，相似度 = `1 - 余弦距离`；非正相似度的块不参与融合（本地哈希下常见，留着会平白挤进结果）。SQLite（测试/离线）没有向量索引，退化为取本账号全部块在进程内算余弦，排序口径与 Postgres 一致。
- **关键词路**：查询切成拉丁词/数字整体 + 中文二元组（单字回退），去重后最多 32 个匹配单元；Postgres 用 `ILIKE` 走 `pg_trgm` 索引做「任一词字面出现」的粗筛，精确排序在进程内。不用 `tsvector('simple')`：它把连续中文当一个 token，不装 zhparser 基本不可用。
- 词法分 = 0.9 × 覆盖率 + 0.1 × 词频密度；覆盖率决定「这条块到底讲没讲这件事」，词频只在覆盖率相同时区分。
- 两条 SQL 都恒定带账号过滤，向量路只取非 NULL 向量；关键词路对无向量的块仍可命中。

### 6.3 融合与排序

- 混合模式用加权 RRF：`vector_weight / (k + rank)` + `(1 - vector_weight) / (k + rank)`，按 chunk id 去重；只用排名、不用原始分数，两路尺度不可比也能融合。
- 候选池按「先取每路 N 条再融合」控制成本；候选数不小于请求 `limit`。
- 排序确定性：分数降序，同分按 `ordinal`、`chunk_id` 兜底——同一查询在 Postgres 与 SQLite 上都可复现。

## 7. 重排

- 提供方 `none`（默认，行为与没有重排逐字一致）与 `gateway`（经 llm-gateway `POST /v1/rerank`）。
- 先粗排 `max(limit, 候选池)` 条，再按重排分数截到 `limit`；候选只有 1 条时不做重排（没有信息量，还多一次外部调用）。
- **降级是设计的一部分**：网关不可达、超时、非 200、返回空结果、条数不符或下标越界，都记 warn 并退回原顺序，响应 `rerank="skipped"`，HTTP 仍 200——重排是增益，不能成为检索的单点故障。
- 状态只有三种：`null`（未启用）、`applied`（顺序与分数都来自重排）、`skipped`（启用了但已降级）。
- 重排模型按 index 回报分数，未命中的候选补 0，排在命中之后；下标越界视为契约破坏，不静默丢结果。

## 8. API 语义

| 端点                                       | 语义                                                                                          |
| ------------------------------------------ | --------------------------------------------------------------------------------------------- |
| `POST /v1/knowledge/documents`             | 同步登记；`title` ≤200、`content` ≤1,000,000 字符、`source` ≤64                               |
| `GET /v1/knowledge/documents`              | 本账号清单，`created_at` 降序（同刻按 id）                                                    |
| `GET /v1/knowledge/documents/{id}`         | 文档快照；不存在 → 404 `knowledge.document_not_found`                                         |
| `GET /v1/knowledge/documents/{id}/content` | 分块按 `ordinal` 用空行拼接；`max_chars` 500–20,000，默认 8000，超出截断并置 `truncated`      |
| `DELETE /v1/knowledge/documents/{id}`      | 删除文档与分块；204；不存在 → 404                                                             |
| `POST /v1/knowledge/search`                | `query` ≤2000；`limit` 请求上限 50，服务端再按配置截断；`vector_weight` 仅 hybrid 生效（0~1） |

检索响应必须带 `provider`、`model`、`mode`、`elapsed_ms`、`rerank` 与 `rerank_model`：调用方据此知道分数口径与是否降级。

## 9. 错误码

| 错误码                            | HTTP | 触发                                              |
| --------------------------------- | ---- | ------------------------------------------------- |
| `knowledge.document_not_found`    | 404  | 文档不存在或不属于当前账号                        |
| `knowledge.chunk_not_found`       | 404  | 分块级查询未命中（仓储契约保留）                  |
| `knowledge.embedding_unavailable` | 502  | 嵌入网关不可达                                    |
| `knowledge.embedding_mismatch`    | 502  | 嵌入返回条数与输入不一致                          |
| `knowledge.rerank_unavailable`    | 502  | 重排网关不可达（被检索层捕获后降级，不外抛）      |
| `knowledge.rerank_mismatch`       | 502  | 重排返回非法 JSON/空结果/条数或下标不合法（同上） |

- 网关的非 200 错误码（如 `llm.embedding_error`）原样透传，不二次包装。
- 重排两类错误只出现在日志与降级判定里，不会成为检索响应的 HTTP 状态。

## 10. 不变量

1. 所有查询恒带 `account_id` 过滤；跨账号访问统一 404，不返回 403。
2. 文档正文只来自分块，不读、也不存在文档级 content 列。
3. `embedding IS NULL` 的行不参与向量检索，但正文与关键词检索仍可用。
4. 向量维度是单一代码常量；列类型、本地提供方与 HNSW 索引共用它。
5. 检索排序对同一数据与查询确定可复现（分数 → ordinal → chunk id）。
6. 重排失败不改写 HTTP 状态，只改变 `rerank` 状态与顺序。
7. 分块与嵌入参数变更只影响新 ingest，不隐式重建历史数据。

## 11. 残余与未做

- **结构化分块与解析**：无 markdown/html/pdf/docx 解析，分块不感知标题/表格/页码；检索结果也没有 `heading_path`/页码/字符区间可定位原文。
- **生命周期**：无增量更新、无内容去重、无重嵌入端点；换嵌入模型只能新迁移 + 全量重灌。
- **异步入库**：大文档会占住请求；没有 `processing` 状态与轮询。
- **检索面**：无元数据/标签过滤、无 `content_hash`、无集合（collection）与账号级文档数/字节配额。
- **评测**：没有 recall@5/MRR 基线，重排的实际增益尚未量化；调检索参数目前没有回归门禁。
- **默认质量**：`local` 提供方不是语义嵌入，默认配置下语义召回能力有限。
- **SQLite 路径**：无向量索引，检索退化为全量取回进程内打分，只用于测试/离线。
- **自动检索**：chat 不会主动检索知识库，只有工具调用或显式 @ 文档才触发。

未完成项的验收口径与排期以 [roadmap.md](../roadmap.md) 的「知识库文档链路」为准。

## 12. 关联

- 服务边界与数据存储：[architecture.md](../architecture.md) §3/§6
- 对话记忆：[memory.md](memory.md)
- 工具目录与风险分级：[tool-service.md](tool-service.md)
- 输入区 @ 引用：[composer-context-and-commands.md](composer-context-and-commands.md)
- 评测平台（未来检索基线落点）：[agent-eval-platform.md](agent-eval-platform.md)
