# 工作区持久化与交付物契约

> 状态：**已落地（2026-12-15）**。已落地：计划解析与验收标准/预期交付物持久化、确定性验收门禁、execute 防空转、工作区变更回收与正文代码块兜底、会话工作区快照（`archive` / `git_overlay`）及沙箱重建自动恢复、快照保留期清理与工作区删除级联、`git_overlay` 的宿主机 bare mirror / 对象存储 bundle 恢复（本地提交与无远端仓库可离线恢复）、对话内成品卡片自动展开（run 刚完成自动展开并预览主交付物，用户手动收起后不回弹）。残余风险见 §9。

关联：[architecture.md](../architecture.md)、[tool-execution.md](./tool-execution.md)、[turn-execution.md](./turn-execution.md)、[recovery.md](./recovery.md)、[event-taxonomy.md](./event-taxonomy.md)、[sandbox-egress.md](./sandbox-egress.md)。

## 1. 目标与非目标

**目标**：

- 交付物由**工作区事实**决定：本轮在沙箱 `/workspace` 中新增或修改的文件、工具外链抓取结果、显式报告件；不依赖模型自称“已完成”或用户文案里的“文件/文档”关键词。
- 计划阶段的验收标准与预期交付物可被解析、持久化、继承，并驱动执行重试与验收判定；验收不再因对话路径 `acceptance_criteria` 为空而空转。
- 执行阶段能识别“只更新待办/只读、不产出文件”的空转并纠正；仍不产出时诚实失败而非伪装完成。
- 沙箱可回收：会话工作区有独立于沙箱运行时的持久化快照，沙箱过期/重建后下一轮可恢复文件继续修改。
- 大仓克隆不整仓打包：Git 仓库采用 `git_overlay` 增量快照（基准提交 + 补丁 + 未跟踪文件），非 Git 小工作区才用整目录归档。
- 交付物在多文件、多版本场景下可预览、下载、镜像到工作区产物。

**非目标**：

- 不引入无头浏览器/截图级功能验收（留作后续扩展点）。
- 不把依赖缓存（`node_modules`、`.venv`、`dist` 等）纳入快照；恢复后允许重装或由 provider 持久卷优化。
- 不承诺跨 provider 的整机磁盘快照；provider 的卷/快照能力只作为可选加速层。
- 不改变“普通问答默认不落 Markdown 报告件”的既有语义。
- 不保存任何远程仓库凭据到快照、对象存储或日志。

## 2. 概念模型

| 概念                                    | 语义                                                                                                                                           |
| --------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------- |
| 沙箱工作区                              | 沙箱内 `/workspace`，按 `scope_key` 归属（对话优先 `conversation:<id>`，其次 `run:`、`account:`）。沙箱运行时是可回收的临时执行环境。          |
| 本轮工作区变更（workspace changes）     | 相对本轮基线快照，本轮新增/修改/删除的文件集合。它是交付物回收的主输入。                                                                       |
| 交付物（artifact）                      | 持久化到 `run_artifacts` 并镜像到工作区产物的文件或报告。来源 `source` 区分 `report` / `skill` / `mcp` / `sandbox` / `reply`（正文提取兜底）。 |
| 计划预期交付物（expected deliverables） | 计划阶段声明的期望文件（文件名/类型/描述/必选性），用于驱动 execute 与 verify。                                                                |
| 会话工作区快照（workspace snapshot）    | 按 `(account_id, scope_key)` 保存的工作区持久状态，独立于沙箱运行时生命周期；模式分 `archive` 与 `git_overlay`。                               |
| 基线快照（baseline）                    | 本轮执行前记录的工作区状态（非 Git 为文件清单，Git 为仓库 HEAD + 当前 dirty/untracked 哈希集合），用于计算本轮变更。                           |

## 3. 计划与验收契约

### 3.1 计划解析

`plan` 阶段产出的 Markdown 计划包含「## 验收标准」与「## 预期交付物」两段。解析器从 Markdown 提取：

- 验收标准列表：保留顺序、去重、裁剪空白；
- 预期交付物列表：`filename`、`kind`（`html` / `image` / `pdf` / `markdown` / `document` / `spreadsheet` / `presentation` / `code` / `file`）、`description`、`required`。

规则：

- 用户/接口显式传入的 `acceptance_criteria` 优先保留；计划解析结果去重后追加。
- 对话创建的 run 初始 `acceptance_criteria=[]`，计划生成后解析结果必须回填并持久化到 `runs`，供审批、恢复、重试、fork 与前端读取。
- 用户编辑计划后重新解析；显式 criteria 不与编辑后计划冲突时保留，计划部分更新。
- 无验收标准且无预期交付物时保持旧的“纯文本回复”行为。

### 3.2 预期交付物格式

约定每行一条：

```markdown
- [必选] snake.html | html | 可直接用浏览器打开的贪吃蛇游戏
- [可选] README.md | markdown | 使用说明
```

解析失败的行按纯文本降级为 `file` 类型，不使整次计划失败。

### 3.3 验收判定

验收 = **确定性检查** + **模型评审**，两者都通过才算 `verification_passed=true`。

确定性检查（不依赖模型）：

1. 必选预期交付物必须出现在本轮工作区变更中（按 filename/glob 匹配，且非 deleted）。
2. 文件基础校验：
   - HTML：非空、含 `<html` 或 `<!doctype html`、含 `</html>`；
   - SVG：含 `<svg` 与 `</svg>`；
   - 图片/PDF：魔数匹配（PNG/JPEG/GIF/WebP/PDF）；
   - 文本/Markdown：非空且可 UTF-8 解码。
3. 若存在必选交付物但工作区无任何新增/修改变更，判定失败并反馈“未产生工作区变更”。

模型评审：

- 仅当存在验收标准（或由必选交付物合成的“预期交付物已生成”标准）时调用；
- 提示中提供工作区变更清单与每件文件的内容摘要（有总预算上限）；
- 缺失标准保守判 false；评审解析失败按现有边界转为失败。

路由语义：

- `verification_passed=true` → `deliver`；
- 未通过且返工轮次未达上限 → 回 `execute`，并把失败项与缺失文件作为返工反馈；
- 返工耗尽 → `fail`，`status_reason` 列出失败标准与缺失交付物，不得标 `completed`。

### 3.4 执行防空转

执行阶段对每轮工具调用分类：

- **进展调用**：成功且产生工作区修改的工具（`write`/`edit`/`exec`/`run_code`/`job_start` 等，或审计记录含路径/哈希变化）。
- **非进展调用**：`todo_write` 与只读工具（`read`/`glob`/`grep`/`list_dir`/搜索等）。

当存在必选预期交付物时：

- 连续非进展轮次达到阈值，向消息流注入纠正提示，列出缺失文件名，并在下一轮工具列表中临时禁用 `todo_write`；
- 模型准备无工具收尾但尚无任何进展调用时，不立即结束，先注入纠正并继续（受纠正次数上限约束）；
- 纠正次数用尽仍无产出时允许收尾，由验收判定失败，不允许伪装 completed；
- 无预期交付物的普通问答不触发防空转逻辑。

## 4. 交付物回收与交付语义

### 4.1 回收顺序与优先级

一次成功 run 的交付物来源按以下顺序处理，同一路径去重：

1. 显式报告件（`deliver` 产出且满足报告件条件）；
2. 工具/MCP 外链抓取（保持既有 `source=mcp`）；
3. 本轮工作区变更回收（主路径，`source=sandbox`）；
4. 旧审计路径回收（仅在快照能力未启用/失败时兜底：从成功 `write`/`edit` 审计记录的 `paths` 取文件）；
5. 正文代码块提取（兜底，`source=reply`）。

同一 run 重放或返工后同一路径内容变化时更新已有记录而非堆重复件；内容相同则跳过。跨 run 修改同一文件生成各自 run 的版本记录。

### 4.2 回收筛选规则

- 工作区变更中，满足以下任一条件的文件成为交付物：
  - 扩展名属于可预览/文档类型白名单（HTML/SVG/图片/PDF/Markdown/常见文本/代码归档等）；
  - 命中预期交付物的文件名（支持 glob）——保证 `main.py`、`snake.js` 等非预览类型也能回收。
- 忽略目录（`.git`、`node_modules`、`.venv`、`__pycache__`、`.cache`、`dist`、`build`、`.next`、`target` 等）与锁文件、临时文件默认不回收；忽略规则可配置。
- 单文件大小、单 run 文件数、总归档大小均有上限；超限记入交付事件告警，不静默丢。

### 4.3 报告件判定

- 用户明确要求文件/文档/报告类成果，或计划预期交付物包含文档类且工作区无对应产物时，才把 `deliver` 正文登记为 Markdown 报告件；
- 工作区已有成品文件时，`deliver` 正文应是“是什么/怎么打开/怎么改”的说明，不重复贴完整源码；不再额外落 Markdown 报告件。

### 4.4 正文代码块兜底提取

仅当配置开启、当前无任何交付物、正文中存在**恰好一个**完整围栏代码块，且满足以下条件之一时触发：

- 计划存在预期交付物或用户明确要文件型成果；
- 代码块是完整独立 HTML（`<!DOCTYPE html`/`<html` 开头且含 `</html>`）或完整 SVG。

提取结果以 `source=reply` 登记并镜像，记录兜底告警；它是兜底而非主路径，不替代验收失败判定。

### 4.5 事件与镜像语义

- `run.delivered.v1` 在无文件分支保留 `artifact_ids: []` 与 `artifacts: []`；
- 有交付物分支包含主交付物、全部 `artifacts` 元数据、`workspace_artifact_id(s)`、工作区镜像错误、沙箱读取错误与快照/恢复告警；
- 可附加本轮 `workspace_changes`（新增/修改/删除元数据）与 `verification` 摘要（是否通过、失败项）；
- 交付物镜像到工作区产物失败不回滚已持久化的 run 交付物，只记录原因。

## 5. 会话工作区持久化

### 5.1 作用域与存储

- 快照按 `(account_id, scope_key)` 唯一保存最新版本，`scope_key` 与沙箱复用键一致；`scope_key` 非空时才启用持久化。
- 快照元数据表记录：`scope_key`、`workspace_id`、最后 `run_id`、`version`、`storage`、`object_key`、`size_bytes`、`sha256`、`entry_count`、`truncated`、`mode`、`repos`、`manifest`、`warnings`、时间戳。
- 快照内容存入对象存储（或等价持久存储），文件内容使用内容寻址 `sha256` 去重；仓库 bundle 按 `(account_id, remote_hash, commit)` 复用。
- 账号隔离与 `scope_key` 校验沿用沙箱现有规则；删除工作区/超过保留期时清理快照记录与对象。

### 5.2 两种快照模式

#### 5.2.1 `archive`（非 Git 小工作区）

- 整个 `/workspace` 打 `tar.gz`，跳过忽略目录；
- 受条目数、单文件大小、总归档大小上限约束，超限截断并标记 `truncated` 与 `warnings`；
- 解包必须具备路径安全校验：拒绝 `..`、绝对路径、symlink 逃逸。

#### 5.2.2 `git_overlay`（检测到 Git 仓库）

工作区存在一个或多个 Git 仓库时，不保存仓库文件本体与 `.git` 目录，快照记录：

- 每个仓库的 `root`、无凭据 `remote`、`base_commit`、`head_commit`、`branch`；
- 工作区未提交变更的二进制 patch（tracked 修改/删除）；
- 未跟踪且未忽略文件的 blob 引用（`path`、`sha256`、`size`、mode）；
- HEAD 不在远端可获取范围时的本地提交 bundle；
- submodule 的 `path`/`commit` 与是否含 LFS 指针；
- 仓库外的小文件按 blob 或小归档保存。

约束：

- `.git` 不进入快照/对象存储；remote URL 中的凭据必须剥离；token 永不落盘。
- clean 的已跟踪文件通过基准提交重建，不重复上传文件内容。
- 本地提交保留为 bundle 或等价 commit 对象，不丢失提交历史。
- 依赖/构建忽略目录不进入快照。

### 5.3 恢复策略与顺序

`ensure_sandbox` 新建或重建 runtime 时、沙箱返回前执行恢复；复用运行中的沙箱时**不得**恢复覆盖现有文件。

恢复单个 Git 仓库按以下优先级选择仓库基础来源：

1. 宿主机按账号隔离的 bare mirror 缓存（可用时本地 fetch/checkout，最快）；
2. 对象存储中的 git bundle（无需外网与凭据）；
3. 远端浅克隆（仅在前两者不可用且可取得连接器短时凭据时；失败如实告警）。

随后依次：

1. checkout `head_commit`（或 base + 本地提交 bundle）；
2. 应用 dirty patch（`git apply --binary`）；
3. 写入 untracked/loose blob、处理删除路径、恢复可执行位；
4. 校验归档/blob 路径安全与校验和。

恢复失败语义：

- 恢复失败不阻塞沙箱创建，沙箱仍可运行；失败原因、未恢复仓库/文件写入审计、`meta` 与快照 `warnings`；
- 恢复不完整（截断、bundle 超限、submodule/LFS 未拉取、凭据缺失）必须在告警中明示；
- 不保留依赖目录，恢复后可提示或由执行器按需重装依赖。

### 5.4 检查点触发时机

在 run 的执行图边界 best-effort checkpoint，不因 checkpoint 失败改变 run 状态：

- run 完成、失败、取消；
- 等待审批/确认/提问/子代理等中断返回前（避免用户长时间未响应期间沙箱过期）；
- 可选在中间步骤（如 collect 后）周期性 checkpoint，降低长任务中途丢失风险。

同一 run 重放/恢复时 checkpoint 幂等；无变更时跳过内容写入或仅更新时间。

## 6. 基线、变更检测与重入不变量

1. **基线必须在恢复之后采集**：顺序固定为 `ensure → restore → baseline → execute`。恢复出的旧文件属于基线，不得被当成本轮新增交付物。
2. **旧 dirty 状态不重复交付**：基线记录当前 dirty/untracked 文件的哈希；下一轮 collect 仅把哈希变化、新出现或删除的路径视为本轮变更，避免“只问一句”就重复回收上一轮产物。
3. **Git 仓库不整仓扫描**：检测到 Git 仓库时用 git status/diff 与本轮基线比对获取变更；非 Git 工作区才做文件清单 diff。clean 克隆完成不产生交付物。
4. **本地提交可追踪**：本轮发生本地 commit 时，比较基线 HEAD 与当前 HEAD，并将本地提交纳入快照恢复；交付物仍依据本轮实际改动文件判定。
5. **恢复后的可继续编辑**：多文件项目文件（HTML/CSS/JS/配置等）完整恢复；模型可重新 `read`、`edit` 并进入下一轮验收与交付。
6. **跨对话隔离**：不同 `scope_key`（如新对话）不自动恢复旧对话工作区；跨对话继续修改依赖工作区产物/上下文引用等显式能力。

## 7. 错误码与降级

| 错误码/状态                                           | 语义                                              | 行为                                              |
| ----------------------------------------------------- | ------------------------------------------------- | ------------------------------------------------- |
| `sandbox.not_running` / 无可用沙箱                    | checkpoint 时沙箱不存在或已停止                   | 跳过 checkpoint，保留上次快照，记录告警           |
| `workspace.snapshot_unavailable`                      | 快照能力未启用或 provider 不可用                  | 改用审计路径兜底回收，不阻塞 run                  |
| `workspace.snapshot_failed`                           | 打包/写对象存储失败                               | 不改变 run 终态，交付事件带告警                   |
| `workspace.restore_failed`                            | 快照读取/解包/写回失败                            | 沙箱创建继续，记录告警与恢复状态                  |
| `workspace.restore_partial`                           | 截断、bundle 超限、依赖缺失、submodule/LFS 未恢复 | 恢复可得部分，明确告警                            |
| `workspace.snapshot_too_large`                        | 超出归档/对象大小上限                             | 截断或转远端 clone 策略并告警                     |
| `workspace.git_bundle_too_large`                      | 仓库 bundle 超出阈值                              | 不存 bundle，标记远端 clone 兜底                  |
| `workspace.path_invalid`                              | 归档/快照路径越界                                 | 拒绝该条目/恢复失败并告警                         |
| `tool.execute_no_progress`（事件/反馈，非 HTTP 错误） | 连续无进展轮次                                    | 注入纠正、临时禁用 todo_write；耗尽后交验收判失败 |

## 8. 与主流云端 Agent 的对照

| 模式            | 代表产品                                                                                         | 工作区持久化                                             | 本契约取舍                                           |
| --------------- | ------------------------------------------------------------------------------------------------ | -------------------------------------------------------- | ---------------------------------------------------- |
| Git-native 增量 | Claude Code（云端）、Codex Cloud、GitHub Copilot coding agent、Cursor Cloud、OpenHands/SWE-agent | 仓库基准提交 + 变更 patch/branch/PR；依赖由环境/缓存准备 | 采用 `git_overlay`，适配任意大仓且 provider 无关     |
| 持久卷/整机快照 | Devin、Manus、Replit Agent、E2B/Daytona 等                                                       | 持久磁盘或机器快照/COW 层                                | 仅作可选加速（本地 mirror/持久卷），不作为正确性前提 |
| 平台项目存储    | Lovable / Bolt / v0                                                                              | 平台 DB/对象存储文件，沙箱可重建                         | 只对非 Git 小工作区用 `archive`，不把平台当仓库      |

## 9. 残余风险

- **依赖缓存未恢复**：重建沙箱后 `node_modules` / `.venv` 等不存在，下一轮构建/测试可能需重装，耗时不可控；后续可用共享缓存或 provider 持久卷优化。
- **大仓 bundle 阈值**：超过阈值的仓库依赖远端重新克隆，私有仓/无网络时可能恢复失败并降级告警。
- **Git 子模块/LFS**：仅保证记录与尽力恢复；无网络时子模块与 LFS 对象可能缺失。
- **模型能力不足**：防空转与验收可阻止“假完成”，但不保证弱模型生成正确可运行代码；浏览器级冒烟尚未纳入验收。
- **快照截断**：超限时快照不完整，恢复后工作区会缺少未保存文件，需依赖告警与后续提高限额/排除体积。
- **非 Git 大目录**：非 Git 工作区仍受归档上限；超大文件/目录不在快照内。
- **快照内容敏感**：快照保存工作区文件内容与补丁，必须按账号隔离、受保留期与删除策略约束；凭据剥离与密钥扫描是必须项。
- **远端私有仓凭据未接入**：远端 clone 兜底当前不注入连接器短时凭据；私有仓无可用 mirror / bundle 时可能恢复失败，按 `repo_restore_failed` 告警降级。

## 10. 产物生成、预览与打包（P0-4）

**生成（tool-service 文档工具）**：catalog 新增 `docx_create` / `xlsx_create` / `pptx_create` / `pdf_create`，风险档均为 `WRITE`（走审批策略，chat 模式不装配），能力开关 `TOOL__DOCUMENTS_ENABLED`（默认开）。工具在 tool-service 进程内生成字节：docx 用 python-docx、xlsx 用 openpyxl，pptx/pdf 用纯标准库生成（不引入 Pillow 等第三方依赖；PDF 使用 Adobe-GB1 预定义中文 CID 字体 `STSong-Light`），再经 workspace-service 沙箱 `write_file` 写入 `/workspace`；工具服务不直接访问宿主文件系统。

- 参数：`docx_create` / `pdf_create` 接收 `path`、可选 `title` 与 `blocks`（`heading` / `paragraph` / `bullets` / `table`）；`xlsx_create` 接收 `path` 与 `sheets[{name, rows}]`；`pptx_create` 接收 `path`、可选 `title` / `subtitle` 与 `slides[{title, bullets}]`。
- 路径：相对工作区路径或以 `/workspace/` 开头；拒绝 `..`、工作区外绝对路径、写入拒绝名单与控制字符；扩展名必须与工具匹配（`.docx` / `.xlsx` / `.pptx` / `.pdf`）。
- 结果：`{ok, path, filename, bytes, content_type, kind, sha256, notes}`；成功写入计入单 run 写配额（`WRITE_TOOL_NAMES`），进度守卫按 `paths` 记为进展。单件生成上限 5 MiB（与交付物回收/默认写预算一致）；文档工具不走读前置门禁（整文件生成，审批策略与 WRITE 风险下限仍在），chat 路径不装配（产物需走 run 交付回收）。
- 生成失败（渲染库异常、内容不合法）返回工具错误信封（`tool.invalid_args` / `tool.render_failed` / `tool.too_large`），不产生部分文件。

**预览（workspace-service）**：`GET /v1/artifacts/{artifact_id}/preview`。

- PDF：原样返回 `application/pdf`（`Content-Disposition: inline`），前端用 iframe 内嵌。
- Office（docx / xlsx / pptx）：服务端用标准库（`zipfile` + ElementTree）解析为无脚本 HTML（标题 / 段落 / 列表 / 表格、工作表、幻灯片），响应带 `Content-Security-Policy: sandbox` 与 `X-Content-Type-Options: nosniff`，所有文本转义。预览是纯函数，不依赖沙箱存活或 LibreOffice。
- 决策：不采用沙箱内 LibreOffice 转换——预览必须在沙箱回收/离线/多副本下可用，且避免为镜像增加数百 MB 依赖；复杂版式（图表、公式、精确分页）以下载原文件为准。
- 错误：不支持的类型 415 `artifact.preview_unsupported`；文件损坏/缺部件 422 `artifact.preview_failed`；单部件超过 20 MiB 或解压总量超过 100 MiB 413 `artifact.preview_too_large`；跨账号 404。

**打包（workspace-service）**：`POST /v1/artifacts:package`，请求体 `{ids: string[]}`（1–50 个，去重保序）。

- 响应 `application/zip`，逐件写入原始字节，重名文件追加 ` (2)` / ` (3)` 后缀；附 `manifest.json` 记录每件的 `id/name/title/kind/filename/content_type/source/run_id/size_bytes`。
- 任一 id 不存在或属于其它账号 → 404；zip 总字节超过 `WORKSPACE__ARTIFACT_PACKAGE_MAX_BYTES`（默认 100 MiB）→ 413 `artifact.package_too_large`。

**元数据**：`workspace_artifacts` 新增 `source` 列（迁移 `d4a7c2e9f1b3`），`ArtifactCreate` / `ArtifactMeta` / `ArtifactRead` 均带 `source`；编排器镜像交付物时透传 run artifact 的 `source`（report / skill / mcp / sandbox / reply）。`content_type` 仍为 MIME 真源，新增 Office 三种 MIME 的后缀映射。

**Web `/changes`**：列表显示 `source` 与 MIME；选中 PDF/Office 时调用预览端点（Blob + iframe，Office 预览 iframe 带 `sandbox=""`）；列表提供多选复选框与「打包下载」按钮，调用打包端点保存 zip。
