# workspace-service

工作区服务(架构 §3/§7):**工作区 + 交付物元数据 + 对象存储 + 沙箱生命周期**。

§7 数据模型要点把 `artifacts` 归属到本服务(实体文件在对象存储,生产已切腾讯云 COS)。

- `POST /v1/workspaces`、`GET /v1/workspaces`、`GET /v1/workspaces/{id}`:
  工作区(账号资料空间;返回体带 `is_default` 标记);
- `GET /v1/workspaces/default`:当前账号的默认工作区(**幂等建档**),
  agent-orchestrator 交付时往这里推;
- `PATCH /v1/workspaces/{id}`:改名/改描述(部分更新):未传字段不改,
  `description` 显式传 `null` 清空;同账号重名 409 `workspace.exists`,
  未知/跨账号 404 `workspace.not_found`;默认工作区**可以改名**;
- `DELETE /v1/workspaces/{id}`(204):删除工作区并**级联清理其交付物**
  (对象存储里的对象 + `workspace_artifacts` 行);默认工作区不可删,
  返回 409 `workspace.default_protected`;未知/跨账号 404;
- `POST /v1/artifacts`(标题/类型 + 正文或二进制,可带 `run_id`):body 里
  `content`(文本)与 `content_base64`(二进制)**恰好给一个**(都给/都不给 422),
  可带 `filename`/`content_type`;
- `GET /v1/workspaces/{id}/artifacts`(元数据列表)、`GET /v1/artifacts/{id}`
  (元数据 + 文本正文)、`GET /v1/artifacts/{id}/download`(原始字节 + 附件头
  `Content-Disposition: attachment; filename*=UTF-8''…` + `Cache-Control: private, no-store`)、
  `DELETE /v1/artifacts/{id}`;
- `/healthz` `/readyz`:存活/就绪探针。

### 默认工作区与删除语义

- `is_default`:每个账号有且只有一个系统维护的默认工作区。解析顺序是
  `is_default` 标记 → 历史名称兜底(老数据命中后补标记)→ 新建;因此
  **默认工作区被改名后仍然认得出**,不会在下一次交付时重复建档
  (迁移 `b9d4e6f1a2c3` 把既有的「自动创建:账号默认工作区」行置为默认);
- 默认工作区**只可改名、不可删除**:编排/会话默认往它落交付物,删掉会让
  大量弱引用悬空;要换落点请另建工作区;
- 删除非默认工作区是**本服务内的级联**:先删对象存储中的对象(单个失败只记
  warning,不阻塞删除,行仍会删掉),再删 `workspace_artifacts` 行,最后删
  工作区行。跨服务引用(agent-orchestrator 的会话/run、沙箱实例)只有 id、
  没有外键,**本服务不越权清理**:编排侧删除后会话落「未分组」,交付物的
  run 溯源随之失效——这是弱引用有意接受的代价。

| 场景                           | 错误码                        | HTTP |
| ------------------------------ | ----------------------------- | ---- |
| 同账号工作区重名(创建/改名)    | `workspace.exists`            | 409  |
| 删除默认工作区                 | `workspace.default_protected` | 409  |
| 工作区不存在或跨账号(读/改/删) | `workspace.not_found`         | 404  |

交付物内容通过 `common.artifacts.ArtifactStore` 落存储:

- `ARTIFACT_STORE=database`:文本进 `content` 列、二进制进 `content_bytes`
  列,两列即正文(下载端点按 MIME 取原始字节,不假设"交付物一定是 Markdown");
- `ARTIFACT_STORE=cos`(**生产**):字节写腾讯云 COS,key 仍是
  `<账号>/<工作区>/<交付物><安全后缀>`(后缀由 MIME 推导、bin 兜底),
  桶内 key 就是 `object_key`,不额外加 prefix;行里只留
  `object_key`/`size_bytes`/`filename`/`content_type`,且 `storage` 记 `cos`;
- `ARTIFACT_STORE=filesystem`(**仅本地开发/测试**):字节直接写 `ARTIFACT_ROOT`,
  行语义同上、`storage` 记 `filesystem`;
- 读端按启动时注入的 store 读取,**不按行里的 `storage` 分派**。因此从
  filesystem 切到 COS 后,旧的 filesystem 对象读不到(下载返回 500
  `artifact.object_missing`);本期不迁移历史对象,database 行内联正文仍可读;
- 换后端只需实现该协议,读端契约不变。

生产 COS 配置(env 前缀 `WORKSPACE__`;密钥只从环境变量/主机 `.env` 注入,
不写进仓库):

```sh
WORKSPACE__ARTIFACT_STORE=cos
WORKSPACE__ARTIFACT_COS_BUCKET=cos-beauty-moon-1254003975
WORKSPACE__ARTIFACT_COS_REGION=ap-seoul
WORKSPACE__ARTIFACT_COS_SECRET_ID=...
WORKSPACE__ARTIFACT_COS_SECRET_KEY=...
WORKSPACE__ARTIFACT_COS_SCHEME=https
# 默认 cos.<region>.myqcloud.com;仅私有化/加速域名时填 host
WORKSPACE__ARTIFACT_COS_ENDPOINT=
```

## 对象存储 API(P3:skill 包)

通用二进制对象接口,供 agent-orchestrator 存用户上传的 skill 包(zip):内容直接落
`ArtifactStore`,**不登记 `workspace_artifacts` 行**(本 API 没有 DB 表),
因此与交付物元数据互不影响。

- `POST /v1/objects`(201):body `{filename?, content_type?, content_base64}`
  (默认 `application/octet-stream`),返回 `{key, size_bytes, sha256}`。
  `filename` **只用于安全后缀**(`.zip`/`.skill` 等,默认空),不参与路径;
  key 形如 `<账号>/objects/<uuid4hex><后缀>`;
- `GET /v1/objects?key=`:返回 `{key, content_base64, size_bytes, sha256}`;
- `DELETE /v1/objects?key=`(204):幂等,只删对象,不删任何 DB 行。

错误码:

| 场景                                          | 错误码                   | HTTP |
| --------------------------------------------- | ------------------------ | ---- |
| Base64 非法                                   | `object.content_invalid` | 400  |
| 超过 `OBJECT_MAX_BYTES`                       | `object.too_large`       | 400  |
| key 不存在或不属于当前账号                    | `object.not_found`       | 404  |
| 对象存储后端未配置(`ARTIFACT_STORE=database`) | `object.store_missing`   | 503  |

跨账号读取/删除一律 404(与不存在不可区分);`size_bytes`/`sha256` 均对解码后的
原始字节计算。配置:`WORKSPACE__OBJECT_MAX_BYTES`(默认 `20971520`,即 20MB)。

## 沙箱(§7 阶段 B / P1)

执行底座默认是 [microsandbox](https://github.com/superradcompany/microsandbox)
(microVM 隔离),为后续**用户 skill / stdio MCP** 提供执行环境。**P1 已落地**:provider
抽象、沙箱实例生命周期、HTTP API 与过期回收;stdio MCP / skill 打包在 P2/P3。

`WORKSPACE__SANDBOX_PROVIDER` 有五个取值:`microsandbox`(**默认**,生产/多账号
唯一推荐)、`e2b`(外置 microVM 控制面:E2B 官方云或阿里云 Agent Sandbox 极速版,
见下文「E2B provider」)、`sandboxd`(另一台服务器上的 gVisor + Docker 控制面,见下文
「sandboxd provider」)、`local`(宿主目录 + 宿主子进程,**无隔离**,仅本地开发/单账号
可信环境,见下文「local provider」)与 `unavailable`(调用即 502,供没有 runtime 的
dev 显式失败)。

接口:

- `POST /v1/sandboxes`(201):创建沙箱。body 支持 `kind`(skill|mcp|generic)、
  `image`、`ttl_seconds`、`cpus`、`memory_mb`、`network`(deny|allowlist|public)、
  `egress_policy`(仅 `network=allowlist`)、`workspace_id`、`run_id`;不传资源时用服务端默认值。
  `deny` 完全断网;`public` 只放公网(走 microsandbox `NetworkProfile.PUBLIC`),**不包含宿主/私网**;
  `allowlist` 要求 provider 支持并在创建时把规则下发给 sandboxd,本地判定与审计拉取模型见
  [sandbox-egress 契约](../../docs/contracts/sandbox-egress.md);
- `GET /v1/sandboxes?scope_key=`:沙箱列表(仅本账号,新建在前);`scope_key`
  精确过滤到某个会话/run(例如工具调用按 `conv:<id>` 找回执行现场);
- `GET /v1/sandboxes/{id}`:实例详情;
- `POST /v1/sandboxes/{id}/exec`:执行命令(`argv` 不经过 shell),
  返回 `exit_code/stdout/stderr/duration_ms/truncated`,成功后滑动续期
  (单次 TTL 上限 `sandbox_max_ttl_seconds`);
- `PUT /v1/sandboxes/{id}/files`(204)、`GET /v1/sandboxes/{id}/files?path=`:
  文件读写,内容 Base64;路径必须在 `/workspace` 下且不能含 `..`;
- `GET /v1/sandboxes/{id}/tree?path=/workspace&depth=1`:文件树。返回
  `{path, entries, truncated}`,`entries` 是**扁平列表**(含各级嵌套项),
  每项 `{path, name, kind, size_bytes, modified}`:`path` 是沙箱内绝对路径、
  `kind` 取 `file|dir|symlink|other`(符号链接只标记、不递归)、目录
  `size_bytes` 恒为 0、`modified` 是 epoch 秒;路径同样必须在 `/workspace` 下,
  `depth` 1–4(默认 1),超过 500 条截断并置 `truncated=true`;
- `POST /v1/sandboxes/{id}/touch`:显式续期;
- `DELETE /v1/sandboxes/{id}`(204):先销毁运行时,再删记录;同时关闭该沙箱的
  **全部持久 shell 会话**;
- `GET /v1/sandbox-audit?sandbox_id=&action=&limit=&offset=`:本账号沙箱审计
  (创建/执行/销毁,新建在前,返回 `{items, total}`)。成功动作与业务同事务,
  失败动作独立短事务写入(`status=failure`);`detail` 只含 argv 截断、env
  键名与错误码,**不落 env 值/密钥**;执行事件的 `duration_ms` 同时是后续
  `sandboxMs` 计量的数据源;
- `POST /v1/sandboxes/{id}/sessions`(201):开一个**持久 shell 会话**(见下文
  「持久 shell 会话」),body `{cwd?, cols?=120, rows?=32}`,返回
  `{session_id, sandbox_id, cwd, created_at}`;
- `POST /v1/sandboxes/{id}/sessions/{sid}/input`(204):向 shell 的 stdin 写
  UTF-8 文本(单次上限 8KB,超出 422);会话不存在/跨账号 404,已关闭 409;
- `GET /v1/sandboxes/{id}/sessions/{sid}/stream`:`text/event-stream` 输出流
  (先回放环形缓冲,再跟随实时输出;支持 `Last-Event-ID` 续传);
- `DELETE /v1/sandboxes/{id}/sessions/{sid}`(204):关闭会话(幂等)。

实现要点:

- 业务层只依赖 `SandboxProvider` 协议;microsandbox **惰性导入**,
  测试与没有 runtime 的 dev 启动不加载 SDK;
- provider 在 lifespan 由 `build_sandbox_provider` 按 `WORKSPACE__SANDBOX_PROVIDER`
  装配;未知取值**启动即失败** `sandbox.provider_unknown`,不静默降级;
- 创建时**先落库** `status=creating` 再拉起运行时;失败保留
  `status=failed` + `last_error`(可追踪),对外统一 502;
- 过期实例在 exec/文件操作前校验:先销毁运行时,再返回 409 `sandbox.expired`;
- 运行时被外部回收(如运行时停机)导致 DB 仍记 running 时,provider 把
  `SandboxNotRunningError`/非 running 状态映射为 409 `sandbox.stopped`,业务层
  同步把记录落库为 stopped 并结束计量,避免反复按 running 复用死实例;
  后台 reaper(`sandbox_reaper_enabled`/`sandbox_reaper_interval_seconds`)
  周期回收 `expires_at` 已过的实例,单次失败只记录 `last_error`,不阻塞其他实例;
- provider 异常统一收口(不再把 SDK 堆栈泄漏成 500):

| 场景                            | 错误码                                            | HTTP |
| ------------------------------- | ------------------------------------------------- | ---- |
| 运行时未安装/未启用             | `sandbox.provider_unavailable`                    | 502  |
| 运行时操作失败/超时             | `sandbox.provider_error` / `sandbox.exec_timeout` | 502  |
| 沙箱过期                        | `sandbox.expired`                                 | 409  |
| 沙箱运行时已停止(DB 仍 running) | `sandbox.stopped`                                 | 409  |
| 沙箱不存在/跨账号               | `sandbox.not_found`                               | 404  |
| 路径非法(非 /workspace、含 ..)  | `sandbox.path_invalid`                            | 400  |
| 沙箱内文件/目录不存在           | `sandbox.file_not_found`                          | 404  |

配置(env 前缀 `WORKSPACE__`,括号内为默认值):

| 配置项                                                                           | 说明                                                                                                                                                                                                    |
| -------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `SANDBOX_PROVIDER`(microsandbox)                                                 | `microsandbox`(**默认**,生产/多账号唯一推荐)真 microVM;`e2b` 外置 microVM 控制面(官方云/阿里云极速版);`sandboxd` 远端 gVisor + Docker(见下);`local` 宿主执行、**无隔离**(见下);`unavailable` 调用即 502 |
| `SANDBOX_LOCAL_ROOT`(./.sandboxes)                                               | 仅 `provider=local`:宿主根目录,每个沙箱 `<root>/<name>/{workspace,home,tmp}`,相对**服务进程工作目录**                                                                                                   |
| `SANDBOX_DEFAULT_IMAGE`(python)                                                  | microsandbox 镜像别名                                                                                                                                                                                   |
| `SANDBOX_DEFAULT_TTL_SECONDS`(1800) / `SANDBOX_MAX_TTL_SECONDS`(7200)            | 默认/上限 TTL                                                                                                                                                                                           |
| `SANDBOX_DEFAULT_CPUS`(1.0) / `SANDBOX_DEFAULT_MEMORY_MB`(512)                   | 默认配额                                                                                                                                                                                                |
| `SANDBOX_NETWORK`(deny)                                                          | 默认网络策略(`deny`/`public`/`allowlist`;`allowlist` 需请求给 `egress_policy`,否则用 `SANDBOX_DEFAULT_EGRESS_HOSTS`)                                                                                    |
| `SANDBOX_DEFAULT_EGRESS_HOSTS`("")                                               | 默认 allowlist 放行域名(逗号分隔,仅 443);生产设 `github.com,codeload.github.com` 供沙箱内 git 拉取                                                                                                      |
| `SNAPSHOT_MIRROR_ENABLED`(true)                                                  | 宿主机 bare mirror 缓存(需控制面镜像带 git);生产设 `false`,仓库拉取改在沙箱内用沙箱自带 git 执行                                                                                                        |
| `SANDBOX_EXEC_TIMEOUT_SECONDS`(60) / `SANDBOX_MAX_OUTPUT_BYTES`(262144)          | 执行超时与输出截断上限                                                                                                                                                                                  |
| `SANDBOX_MAX_PER_ACCOUNT`(10)                                                    | 账号同时占用(creating/running)的沙箱上限;`0` = 不限制;超限创建/ensure 返回 429 `sandbox.quota_exceeded`                                                                                                 |
| `SANDBOX_REAPER_ENABLED`(true) / `SANDBOX_REAPER_INTERVAL_SECONDS`(60)           | 过期回收开关/间隔                                                                                                                                                                                       |
| `SANDBOX_MSB_HOME`("")                                                           | microsandbox runtime home(空=SDK 默认 `~/.microsandbox`)                                                                                                                                                |
| `SANDBOX_WORKSPACE_ROOT`("")                                                     | 每沙箱私有 `/workspace` 的宿主根目录(空= `<MSB_HOME>/workspaces`);每个沙箱一个 `<root>/<name>/`,destroy/过期回收时删除                                                                                  |
| `SANDBOX_E2B_API_KEY`(None)                                                      | 仅 `provider=e2b`:控制面 Key(留空回退环境变量 `E2B_API_KEY`;不要写进仓库)                                                                                                                               |
| `SANDBOX_E2B_DOMAIN`(None)                                                       | 仅 `provider=e2b`:控制面域名(留空回退 `E2B_DOMAIN`;阿里云极速版填 `<region>.sandbox.aliyuncs.com`)                                                                                                      |
| `SANDBOX_E2B_TEMPLATE`("")                                                       | 仅 `provider=e2b`:默认模板名(空= `base`;`image` 非 `python` 时优先用 `image` 当模板名)                                                                                                                  |
| `SANDBOX_SANDBOXD_URL`("")                                                       | 仅 `provider=sandboxd`:控制面地址(`http://host:port`;留空回退环境变量 `SANDBOXD_URL`;必填)                                                                                                              |
| `SANDBOX_SANDBOXD_TOKEN`(None)                                                   | 仅 `provider=sandboxd`:控制面 Bearer token(留空回退 `SANDBOXD_TOKEN`;不要写进仓库)                                                                                                                      |
| `SANDBOX_SANDBOXD_IMAGE`(python:3.11-slim)                                       | 仅 `provider=sandboxd`:请求 `image` 为 `python` 别名时使用的 Docker 镜像;生产用带 git/Node/Python 工具链的 `beauty/sandbox:1`                                                                           |
| `SANDBOX_SANDBOXD_REQUEST_TIMEOUT_SECONDS`(30)                                   | 仅 `provider=sandboxd`:创建/列目录/续期等普通请求超时(文件与 exec 另放宽)                                                                                                                               |
| `SANDBOX_SANDBOXD_EGRESS_SUPPORTED`(false)                                       | 仅 `provider=sandboxd`:声明 sandboxd 已支持 allowlist 本地判定与审计拉取;false 时 allowlist 创建 400 `sandbox.egress_unsupported`;为 true 时创建请求额外携带 `sandbox_id`,后台开始拉取 `egress-events`  |
| `SANDBOX_EGRESS_PULL_ENABLED`(true) / `SANDBOX_EGRESS_PULL_INTERVAL_SECONDS`(30) | 后台拉取 sandboxd 出网事件写入 `sandbox.egress` 审计的开关/周期;销毁/回收/重建前另会尽力收尾一次                                                                                                        |
| `SANDBOX_EGRESS_PULL_LIMIT`(200)                                                 | 拉取单页条数(1..500);按事件 `seq` 游标持久化在 `sandboxes.meta.egress_cursor`,重复拉取幂等                                                                                                              |
| `INSTANCE_ID`("") / `SANDBOX_SHELL_LEASE_SECONDS`(120)                           | 实例身份(空= 主机名:pid)与 shell 会话租约;跨实例归属/接管见 [design/persistent-shell.md](../../docs/contracts/persistent-shell.md)                                                                      |
| `SANDBOX_SHELL_IDLE_SECONDS`(1800)                                               | 持久 shell 会话空闲回收 TTL(无输入/输出/订阅满该时长即关)                                                                                                                                               |
| `SANDBOX_SHELL_SWEEP_INTERVAL_SECONDS`(30)                                       | 空闲回收 sweeper 周期                                                                                                                                                                                   |
| `SANDBOX_SHELL_CLOSED_RETENTION_SECONDS`(300)                                    | 已关闭会话在内存里保留多久,供断线重连回放(之后按 404 处理)                                                                                                                                              |
| `SANDBOX_SHELL_RING_BYTES`(65536)                                                | 每会话输出环形缓冲上限(最近 64KB,断线回放用)                                                                                                                                                            |
| `SANDBOX_SHELL_HEARTBEAT_SECONDS`(15)                                            | SSE 心跳注释行间隔(也决定 API 网关/代理的读超时下限)                                                                                                                                                    |
| `SANDBOX_SHELL_MAX_PER_SANDBOX`(8)                                               | 单沙箱活跃会话上限,超出 409 `sandbox.session_limit`                                                                                                                                                     |
| `SANDBOX_SHELL_MAX_SUBSCRIBERS`(32)                                              | 单会话 SSE 订阅者上限,超出 409 `sandbox.session_busy`                                                                                                                                                   |

### 持久 shell 会话(#2)

`POST /v1/sandboxes/{id}/exec` 是**一次性 exec**:每条命令一个独立进程,`cd`/`env`/
交互式程序(REPL、`git rebase -i`、`ssh`)**都不成立**。本服务因此提供**持久 shell
会话**:开会话 → 写 stdin → SSE 读 stdout/stderr → 关闭,会话不随 HTTP 请求结束而结束。

契约(全部在 `/v1/sandboxes/{sandbox_id}/sessions` 下):

| 方法与路径             | 语义                                                                               |
| ---------------------- | ---------------------------------------------------------------------------------- |
| `POST ...`             | 201 `{session_id, sandbox_id, cwd, created_at}`;body `{cwd?, cols?=120, rows?=32}` |
| `POST .../{sid}/input` | 204,body `{data: str}`,UTF-8 编码后写入 stdin,**单次上限 8KB**(超出 422)           |
| `GET .../{sid}/stream` | `text/event-stream`:先回放 ring buffer,再跟随实时输出;断开**只取消订阅**,不关会话  |
| `DELETE .../{sid}`     | 204,幂等关闭;重复关闭仍 204                                                        |

`cwd` 只接受沙箱内绝对路径(默认 `/workspace`,不能含 `..`);`cols`/`rows` 上限
500/200。沙箱状态校验与 exec 一致:未知/跨账号 404、过期 409、`stopped/failed` 409。

SSE 事件(JSON data,每帧带 `id` 供 `Last-Event-ID` 续传):

```text
id: 0
event: output
data: {"seq": 0, "data": "$ ls\r\nREADME.md\r\n"}

id: 1
event: exit
data: {"seq": 1, "exit_code": 0}

id: 2
event: error
data: {"seq": 2, "code": "sandbox.session_error", "message": "..."}
```

- `output`:`data` 是增量 UTF-8 **文本**(跨 `read()` 边界的多字节字符由增量解码器拼好;
  非法字节以 U+FFFD 替换),换行/回车原样保留(pty 下是 `\r\n`);
- `exit`:`exit_code` 为 shell 进程退出码;退出码拿不到时填 `-1`;
- `error`:`code`/`message` 描述读循环失败(provider 侧异常等);
- 心跳:空闲超过 `SANDBOX_SHELL_HEARTBEAT_SECONDS`(15s)发一行 SSE 注释(`:\n`)保活;
- 响应头固定 `Cache-Control: no-store`、`X-Accel-Buffering: no`(禁 nginx 缓冲);
- 断线重连:带上 `Last-Event-ID: <最后收到的 seq>` 即可跳过已回放部分;`seq` 单调递增,
  ring buffer 按字节淘汰(只保留最近 `SANDBOX_SHELL_RING_BYTES`)——被淘汰的历史无法回放,
  从当前可用的最早事件继续。

错误码(与沙箱既有契约一致):

| 场景                                                | 错误码                                            | HTTP      |
| --------------------------------------------------- | ------------------------------------------------- | --------- |
| 会话不存在 / 跨账号 / 沙箱未知                      | `sandbox.not_found` / `sandbox.session_not_found` | 404       |
| 向已关闭的会话写输入                                | `sandbox.session_closed`                          | 409       |
| 单沙箱活跃会话超限(`SANDBOX_SHELL_MAX_PER_SANDBOX`) | `sandbox.session_limit`                           | 409       |
| 单会话订阅者超限(`SANDBOX_SHELL_MAX_SUBSCRIBERS`)   | `sandbox.session_busy`                            | 409       |
| `Last-Event-ID` 不是合法整数                        | `sandbox.bad_cursor`                              | 400       |
| `cwd`/`cols`/`rows` 非法 / 输入超 8KB               | —(FastAPI 校验)                                   | 422       |
| 会话被别的实例持有(租约有效)                        | `sandbox.session_elsewhere`                       | 409       |
| 会话登记过但进程已不可接管                          | `sandbox.session_lost`                            | 409       |
| provider 起不来 / 沙箱过期                          | `sandbox.provider_error` / `sandbox.expired`      | 502 / 409 |

### 跨实例归属与接管

会话的**身份**落 `shell_sessions` 表,**输出流**仍在持有实例内存里;设计与取舍见
[design/persistent-shell.md](../../docs/contracts/persistent-shell.md)。

- 每行记 `provider`/`runtime_name`/`provider_pid`/`owner_instance`/`lease_expires_at`,
  以及 `status`(`running`/`closed`/`lost`);`owner_instance` 默认 `主机名:pid`,
  可用 `INSTANCE_ID` 覆盖;
- 持有实例每轮 sweep 续租(租约 `SANDBOX_SHELL_LEASE_SECONDS`,默认 120s = 4 个 30s 周期);
- 别的实例收到请求时,归属者租约有效 → **409 `sandbox.session_elsewhere`**
  (`details` 带 `owner_instance`/`provider`/`resumable`),不再是误报 404;
- 归属者重启或崩溃、租约过期后,新实例先做**原子 UPDATE 认领**(并发只有一个赢家),
  再用 `provider.attach_shell(runtime_name, provider_pid)` 接回输出流并续租。
  认领失败立即返回 409 且**不碰 pty**——避免误杀正在别处运行的会话;
- 只有 `e2b` 支持按 pid 重连(`pty.connect`);`local`/`microsandbox` 做不到接管,
  会得到明确的 409 `sandbox.session_lost`;
- 孤儿回收:sweep 扫过期 `running` 行,能接管就先接上再 `close()`(真的把 provider
  侧进程杀掉),然后标 `lost`;超过保留期的 `closed` 行被清理。每轮最多 50 行。

三路 provider 的实现差异(**TTY 是否成立**):

- `microsandbox`:`Sandbox.exec_stream(cmd, tty=True, stdin=Stdin.pipe())` 起
  `/bin/sh -i`(失败回退 `/bin/bash -i`),**真 TTY**:pty 语义(`echo`/`isatty`/`TERM`)
  成立;stdin 通过 `handle.take_stdin()` 的 sink 写,stdout/stderr 事件合并为输出流,
  `exited` 事件带退出码;`cols/rows` 通过 `handle.resize()` 生效;
- `e2b`:`sandbox.pty.create(size, on_data, timeout=0)` 起远端 pty(真 TTY),
  `on_data` 回调推字节,`pty.send_stdin(pid, data)` 写、`pty.kill(pid)` 关;
  `cols/rows` 通过 `PtySize` 建会话时生效,不支持在线 resize(协议未透出);
- `local`:`pty.openpty()` + `asyncio.create_subprocess_exec`(stdin/stdout/stderr 接
  slave fd、`setsid`、`TIOCSWINSZ` 设窗口大小),POSIX 上**也是真 TTY**;拿不到 pty
  设备(受限容器)/ Windows 时**自动退化为管道 shell**,`tty=False`——读写语义不变,
  但没有行缓冲/回显/终端控制序列,**不是 TTY**。local 无隔离(见下节)。

生命周期与资源回收:

- 会话**身份**落 `shell_sessions` 表(键 `account_id/sandbox_id/session_id`),`owner_instance` + 租约决定谁有权操作 pty;**输出流**(ring buffer、`seq`、订阅者)仍在持有实例内存里,因此接管只是「接着往下走」,不回放接管前的输出;
- 空闲回收:后台 sweeper 每 `SANDBOX_SHELL_SWEEP_INTERVAL_SECONDS` 扫一遍,超过
  `SANDBOX_SHELL_IDLE_SECONDS`(30 分钟)无输入/输出/订阅的会话被关闭;
- 已关闭会话在内存里保留 `SANDBOX_SHELL_CLOSED_RETENTION_SECONDS`(5 分钟)供回放,
  之后再访问按「会话不存在」404;
- 沙箱 `DELETE` / 过期回收时联动关闭它的全部会话;进程关停(lifespan shutdown)兜底
  关闭所有会话。

**限制(务必在部署前确认)**:

- **跨实例边界**:会话归属已落库并有租约,但**输出流**仍只在持有实例内存里。多副本时
  非归属者调用四个端点会得到明确的 409 `sandbox.session_elsewhere`(不再是 404),
  要无缝多副本仍需粘性路由或把输出外置(未实现,见 design §9);归属者崩溃/重启后
  `e2b` 能接管会话(最多等一个租约周期,默认 120s,接管前输出不可回放),
  `local`/`microsandbox` 只能得到 409 `sandbox.session_lost`;
- **长连接**:SSE 是长期占用的 HTTP 连接。API 网关的 httpx 读超时是**两次收数据**的间隔
  (30s),服务端 15s 心跳 < 30s,因此不会被掐断;但任何代理/网关都要关闭响应缓冲
  (`X-Accel-Buffering: no` 只对 nginx 生效,其他网关需自行配置);
- **资源**:每个会话一个 provider 侧进程 + 一个后台读任务 + 最多 32 个订阅队列;
  单沙箱最多 8 个会话。异常路径靠 sweeper 兜底:租约过期后能接管的 provider(e2b)
  由孤儿回收真杀进程;接管不了的 provider(local/microsandbox)仍依赖自己的生命周期
  (microVM TTL / 宿主进程组)清理;
- **回放不是持久化**:ring buffer 只保留最近 64KB,且只存在于存活实例的内存里;
  断线太久或实例重启后不可回放。

### microsandbox:每沙箱私有 `/workspace`

创建 microVM 时先按沙箱名在宿主建一份私有目录(`<SANDBOX_WORKSPACE_ROOT>/<sandbox_name>`;
未配置根时是 `<MSB_HOME>/workspaces/<sandbox_name>`),再以 bind mount 挂到沙箱内
`/workspace`:

- **沙箱之间、账号之间互不可见**:上一轮 run 写下的 `snake.html` 不会出现在下一个沙箱里。
  共享同一目录既会让交付物串味(读到别人的半成品),也会让跨账号读到彼此的文件;
- 挂载源按 `realpath` 传入:msb 拒绝经过符号链接的宿主路径(`/var`、`/tmp` 在 macOS
  上是软链,直接传会报 `InvalidConfigError`);
- 目录由服务自己回收:运行时只管挂载,`Sandbox.remove`/TTL 到期都不会删宿主目录,
  所以 `destroy`(含「运行时已不存在」的幂等分支)与 detach 失败回滚都会 `rmtree` 它,
  回收器的过期清理走同一条路径;
- 目录建不出来时创建沙箱直接 `502 sandbox.provider_error`,不会退化成一个共享
  `/workspace` 的沙箱;
- 部署:根目录所在磁盘按「沙箱数 × 单沙箱体积」预留,并确保服务进程有写权限。

### E2B provider(外置 microVM)

`WORKSPACE__SANDBOX_PROVIDER=e2b` 时,microVM 跑在 E2B 控制面(官方云
[E2B](https://e2b.dev) 或阿里云 **Agent Sandbox 极速版**)。两者 SDK 协议一致,
同一份代码只换控制面地址与 Key:官方云用 `E2B_API_KEY`;阿里云极速版把
`E2B_API_URL` 指到 `https://api.<region>.sandbox.aliyuncs.com`、`E2B_DOMAIN` 指到
`<region>.sandbox.aliyuncs.com`(region 如 `cn-hongkong`、`ap-southeast-1`)。

- 只需要出网访问控制面,**不需要**本机 microsandbox runtime;
- 沙箱生命周期以 `metadata.beauty_sandbox_name` 标记,服务重启后按名字查回
  (控制面 `list` + `connect`),不依赖进程内缓存;`destroy` 在控制面已无该沙箱时幂等;
- 资源(CPU/内存/镜像)由 **E2B 模板**决定,请求里的 `cpus`/`memory_mb` 只是记录;
  `image` 不等于 `python` 时按模板名传给 E2B,否则用 `SANDBOX_E2B_TEMPLATE`
  (默认 `base`);生产建议自建模板并显式配置;
- 网络:`deny` → `allow_internet_access=false`,`public` → `true`;
- `argv` 经 `shlex.join` 拼成一条 `/bin/bash -lc` 命令(`E2B commands.run` 的协议
  限制,不是 shell 注入面);带 `stdin` 的执行走 `background + send_stdin + close_stdin`;
- 持久 shell 用 `pty.create`(真 TTY,`cols/rows` 透传),会话关闭即 `pty.kill`;
- **E2B Hobby 单沙箱寿命上限 1 小时**(官方文档;Pro 24h):默认 TTL 1800s 没问题,
  但 `SANDBOX_MAX_TTL_SECONDS`(默认 7200)在 Hobby 上会超限,按套餐调小;
- 并发/额度按套餐(E2B Hobby:10 并发、$100 一次性额度),429 由 provider 统一
  收成 `sandbox.provider_error` 并带 `RateLimitException` 细节。

配置(env 前缀 `WORKSPACE__`):

```sh
WORKSPACE__SANDBOX_PROVIDER=e2b
# Key 走环境变量注入,不要写进 .env / 仓库;官方云:
E2B_API_KEY=e2b_xxx
# 阿里云极速版(可选):同时设置 api_url 与 domain
# E2B_API_URL=https://api.cn-hongkong.sandbox.aliyuncs.com
# E2B_DOMAIN=cn-hongkong.sandbox.aliyuncs.com
# 也可以只配服务侧字段(优先级:显式字段 > 环境变量)
# WORKSPACE__SANDBOX_E2B_API_KEY=e2b_xxx
# WORKSPACE__SANDBOX_E2B_DOMAIN=cn-hongkong.sandbox.aliyuncs.com
# WORKSPACE__SANDBOX_E2B_TEMPLATE=beauty-python
```

未配置 Key 时创建沙箱返回 `502 sandbox.provider_unavailable`(明确失败,不降级)。

### sandboxd provider(gVisor + Docker,远端)

`WORKSPACE__SANDBOX_PROVIDER=sandboxd` 时,沙箱跑在**另一台云服务器**的 sandboxd 上:
sandboxd 用 gVisor(runsc)+ Docker 提供隔离,本服务通过 REST 控制面管理生命周期、
通过 WebSocket 提供 PTY。
控制面契约:`POST /v1/sandboxes`、`POST /v1/sandboxes/{id}/exec`、
`PUT|GET|DELETE /v1/sandboxes/{id}/files?path=`、`GET .../files/list?path=`、
`GET /v1/sandboxes/{id}/pty?cmd=&cwd=&cols=&rows`(WebSocket,PTY 见下)。

- 本服务只要求能出网访问 sandboxd 的地址与端口,**不需要**本机 Docker/gVisor;
  token 走 `SANDBOXD_TOKEN` 或部署侧密钥管理,不要写进仓库;
- 创建时把沙箱名写进 `owner`(sandboxd 没有 metadata),服务重启后按 `owner` 从
  `GET /v1/sandboxes` 查回 id;`destroy` 在控制面已无该沙箱时幂等;
- 镜像:请求里的 `image` 原样传给 sandboxd;`python` 是 microsandbox 的别名,会被换成
  `SANDBOX_SANDBOXD_IMAGE`(默认 `python:3.11-slim`;生产用带 git/Node/Python 工具链的
  `beauty/sandbox:1`,见 `deploy/docker/sandbox.Dockerfile`)。CPU/内存/TTL 透传;
- 网络:`deny`/`allowlist` → `network=false`,`public` → `true`(与 E2B 的映射一致);
  `allowlist` 在启用 `SANDBOX_SANDBOXD_EGRESS_SUPPORTED` 时把完整 `egress` 策略与
  `sandbox_id` 随创建请求下发,由 sandboxd 本地判定并拦截流量(sandboxd 与应用机内网
  不互通时不依赖反向回调;`/internal/egress/check` 仅作同内网时可选的判定入口);
  出网事件由后台按游标从 `GET /v1/sandboxes/{id}/egress-events` 拉取并写入
  `sandbox.egress` 审计;生命周期结束(销毁/过期/回收/重建)前另拉取 `egress-stats`
  累计 allow/deny/bytes 写入 `sandbox_usage_events`,由 `GET /v1/sandbox-usage` 汇总;
- exec 的 `argv` 以数组透传,不经 shell;`cwd` 默认 `/workspace`。sandboxd 没有
  stdin 字段:带 stdin 的执行(如 `run_code`)会先把内容上传到
  `/tmp/.beauty-stdin-<uuid>`,再用 `/bin/sh -c 'exec "$@" < "$BEAUTY_SANDBOX_STDIN"'`
  包一层,执行结束(含异常)删除临时文件;
- 执行成功后尽力 `POST /extend` 续期 sandboxd 侧 TTL;续期失败只记日志,不改变已拿到的
  结果。长时间任务仍受 sandboxd 自身 TTL 约束,按 `SANDBOX_MAX_TTL_SECONDS` 与 sandboxd
  的回收策略对齐;
- **PTY 走 WebSocket**:`open_shell` 连接 `GET .../pty`(http→ws、https→wss),
  文本帧即 stdin;`cols/rows` 用查询参数建 PTY,当前不发送 resize 控制帧。命令默认
  `/bin/sh -i`,有 env 时用 `env K=V ...` 前缀(shlex 转义)。服务端发
  `{"type":"exit","exit_code":N}` 时结束会话,`exit_code` 透传;没有该帧就按 EOF 处理,
  `exit_code` 保持空。sandboxd 不返回可重连的 session id/pid,所以 **`attach_shell` 仍返回
  `sandbox.provider_unsupported`**;服务重启后既有会话按 `session_lost` 处理,跨重启接管
  继续用 `e2b`;
- 鉴权失败(401/403)收成 `502 sandbox.provider_unavailable`;连接失败/5xx 收成
  `502 sandbox.provider_error`;exec 超时(响应 `timed_out` 或 408/504)是
  `sandbox.exec_timeout`。

配置(env 前缀 `WORKSPACE__`):

```sh
WORKSPACE__SANDBOX_PROVIDER=sandboxd
# 控制面地址与 token(必填);token 建议走环境变量注入
SANDBOXD_URL=http://sandboxd.example.com:8088
SANDBOXD_TOKEN=...
# 也可以只配服务侧字段(优先级:显式字段 > 环境变量)
# WORKSPACE__SANDBOX_SANDBOXD_URL=http://sandboxd.example.com:8088
# WORKSPACE__SANDBOX_SANDBOXD_TOKEN=...
# WORKSPACE__SANDBOX_SANDBOXD_IMAGE=krccr.ccs.tencentyun.com/beauty/sandbox:1
# WORKSPACE__SNAPSHOT_MIRROR_ENABLED=false
# WORKSPACE__SANDBOX_NETWORK=allowlist
# WORKSPACE__SANDBOX_DEFAULT_EGRESS_HOSTS=github.com,codeload.github.com
# WORKSPACE__SANDBOX_SANDBOXD_REQUEST_TIMEOUT_SECONDS=30
```

未配置地址或 token 时创建沙箱返回 `502 sandbox.provider_unavailable`(明确失败,不降级)。

### local provider(宿主执行,无隔离)

`WORKSPACE__SANDBOX_PROVIDER=local` 时,一个沙箱就是**宿主上的一个目录 + 直接拉起的
子进程**:命令以 workspace-service 进程身份在同一台机器上执行,没有 microVM、没有容器。

目录布局(根由 `WORKSPACE__SANDBOX_LOCAL_ROOT` 指定,默认 `./.sandboxes`,相对
**服务进程工作目录**;沙箱名由服务端生成,形如 `bm-` + 20 位 hex):

```text
<root>/
└── bm-1f2e3d4c5b6a79887f6e/   # 一个沙箱 = 一个目录
    ├── workspace/              # 沙箱内 /workspace 映射到这里
    ├── home/                   # 子进程的 HOME
    └── tmp/                    # 子进程的 TMPDIR
```

- exec 默认工作目录是沙箱的 `workspace/`;`cwd` 与文件路径都只接受以 `/` 开头的
  绝对路径,其中 `/workspace/...` 映射进沙箱目录(`/workspace/a` →
  `<root>/<name>/workspace/a`),路径穿越与符号链接逃逸被 400
  `sandbox.path_invalid` 挡住;其他宿主绝对路径(如 `/tmp`)按宿主语义透传——命令
  本来就是宿主进程(见下);
- 文件路径校验与 microsandbox 一致:必须以 `/workspace` 开头、不能含 `..`、防符号
  链接逃逸,违规 400 `sandbox.path_invalid`;沙箱内文件不存在 404
  `sandbox.file_not_found`;
- `DELETE /v1/sandboxes/{id}` 与过期回收 = 幂等删掉整个 `<root>/<name>` 目录
  (workspace/home/tmp 一并清空),目录本来不存在时静默成功。

**没有隔离 —— 这是本 provider 的核心限制**:

- 命令**以 workspace-service 进程身份在宿主执行**:该用户能读写的宿主文件、能访问的
  网络、能起的常驻进程,沙箱内命令同样可以;`argv` 不经 shell,超时按**进程组**
  SIGKILL(仅 POSIX,Windows 退化为单进程),但这些都不构成安全边界;
- 镜像 / CPU / 内存 / 网络策略在 local 下**无法强制执行**:请求里的
  `image`/`cpus`/`memory_mb` 不改变实际执行环境,`sandbox_network=deny` 也挡不住
  出网,它们只留在 DB 行里供审计;
- 启动时 lifespan 会打一条 warning 日志,提示命令直接在宿主执行、无隔离。

适用场景与禁用:

- **适用**:没有 microVM runtime 的本地开发(零运行时依赖跑通 stdio MCP / skill 执行
  链路)、单账号可信环境、桌面应用「本地电脑模式」;
- **禁用**:**多账号 / 生产**。local 下不可信代码等同在宿主机上执行;生产继续用默认的
  `microsandbox`(要求可写 `SANDBOX_MSB_HOME`,且 runtime 能访问 OCI registry)。

服务目录 `.env` 示例(`services/*/.sandboxes/` 已在 `.gitignore` 中):

```sh
WORKSPACE__SANDBOX_PROVIDER=local
# local provider 的宿主根目录:相对服务进程工作目录,也可给绝对路径
WORKSPACE__SANDBOX_LOCAL_ROOT=./.sandboxes
```

错误码沿用上面的表:local 下会出现 `sandbox.path_invalid`(400)、
`sandbox.file_not_found`(404)、`sandbox.exec_timeout`(502)与
`sandbox.provider_error`(502,本地目录已存在、创建/删除目录失败、沙箱名不合法);
`sandbox.provider_unavailable` 只属于 `microsandbox`/`unavailable`,不会出现在 local。

### 无 runtime / 部署注意

- 没有 microsandbox runtime 或 SDK 未安装时,创建沙箱返回明确的
  `502 sandbox.provider_unavailable`,**不提供"看起来能用"的空接口**;需要在没有
  runtime 的机器上跑通执行链路时,改用 `provider=local`(无隔离,见上);
- 部署时 `MSB_HOME`(或 `WORKSPACE__SANDBOX_MSB_HOME`)必须指向**可写目录**
  ——默认的 `~/.microsandbox` 在容器/受限环境里往往不可写;
- 首次创建需要拉 OCI 镜像,runtime 必须能访问 registry(如 index.docker.io);
  网络策略 `deny` 只限制**沙箱内**出网,不影响宿主侧拉镜像;
- `provider=e2b` 不需要本机 runtime/OCI 拉取,但要能出网访问控制面
  (`api.e2b.dev` 或阿里云 `api.<region>.sandbox.aliyuncs.com`);Key 缺失或鉴权失败
  同样返回 `502 sandbox.provider_unavailable`,429/额度问题返回
  `502 sandbox.provider_error`;
- `provider=sandboxd` 不需要本机 Docker/runtime,但要能访问远端 sandboxd;远端需预拉镜像、
  给 `/workspace` 可写,并保证 token 有创建/执行/删除权限。地址或 token 缺失、鉴权失败返回
  `502 sandbox.provider_unavailable`。

测试(零网络、零 runtime):`tests/conftest.py` 的 `FakeSandboxProvider`
注入内存文件表与固定执行输出,`create_app(..., sandbox_provider=fake)` 覆盖
生命周期/隔离/路径校验/过期回收/故障收口,不会启动真实 microVM;
`SandboxdProvider` 用 `httpx.MockTransport` 假控制面、PTY 用注入的 fake WebSocket
connector(`tests/test_sandbox_provider_sandboxd.py`),同样零网络。

命令(仓库根):`npx nx run workspace-service:serve`(:8005)/ `npx nx test workspace-service`
迁移:`cd services/workspace-service && uv run alembic upgrade head`
