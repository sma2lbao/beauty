# 部署环境变量管理（CD 侧）

> 状态：P0/P1 与 P2a 已落库（2026-12-01，含 SOPS/age 加密入库与启动渲染），P2b（多节点/SSM/镜像 digest）待实施 · 关联：[github-cd.md](github-cd.md)（发布通道）、[hybrid-deployment.md](hybrid-deployment.md)（部署形态）、[architecture.md](../architecture.md) §11
>
> 目标：把「一台机器一个大 `.env`」收敛成**可归属、可校验、可按节点/角色下发**的配置模型，为多机与多角色部署让路。

## 1. 问题（2026-12-01 实测）

| #   | 现象                                                                                             | 后果                                                                                         |
| --- | ------------------------------------------------------------------------------------------------ | -------------------------------------------------------------------------------------------- |
| E1  | 单个 `.env` 170 个键，混了发布标识、域名、基础设施 DSN、业务配置、第三方密钥 5 类东西            | 改镜像 tag 与改数据库密码动的是同一个文件，没有边界                                          |
| E2  | compose 的 `x-common` 用 `env_file: .env`，10 个容器都注入全部键                                 | 最小权限为 0：knowledge-service 能读到 COS AK/SK、LLM master key、8 个库的 DSN、OAuth secret |
| E3  | 同一件事两个键：`WORKSPACE__SANDBOX_SANDBOXD_URL` 与 `os.environ["SANDBOXD_URL"]`；`.env` 用后者 | 别名只对 workspace-service 生效，但在平铺注入下所有容器都能看到 token                        |
| E4  | 无前缀共享键（`LOG_LEVEL`/`LANGFUSE_*` 等）由所有服务共读                                        | 无法按服务/角色给不同日志或采样配置                                                          |
| E5  | 镜像地址两处真源：workflow 的 `IMAGE_NAME` 与服务器 `.env` 的 registry                           | 改一处忘另一处 → 推上去的 tag 与拉取路径不一致（已修，见 §3.5）                              |
| E6  | `.env` 没有版本/指纹，compose 有编排指纹但配置没有                                               | 「谁在什么时候改了配置」不可回答；坏配置只能靠故障暴露                                       |
| E7  | 模型写死单机：一个 `.env` + 一个发布入口 + 一个 Compose 项目                                     | 多节点/多角色（edge/api/worker）无法表达「这台机器跑哪些服务、用哪份配置」                   |

> P0/P1 已闭合 E1/E2/E3/E5/E6：运行时配置按服务分层、最小注入、别名收敛、镜像单一真源、发布记录 `env` 指纹。E4 用前缀覆盖解决；E7 的多节点编排在 P2。

## 2. 目标与非目标

**目标**

1. **单一真源**：发布标识（镜像/tag）由 CI 产生；业务配置按层文件，同一变量只出现在一层。
2. **最小注入**：每个服务只拿到自己的 `<PREFIX>__*` + 显式声明的共享/别名变量。
3. **可表达**：环境（prod/staging）、主机（node-1/node-2）、角色（edge/api/worker）三个维度都能配置，且互不污染。
4. **可审计**：键归属清单 + 发布前审计 + 每次发布记录配置指纹（不记录值）。
5. **可演进**：从单机单文件平滑迁移，不要求服务代码改动。

**非目标**：本期不引入 K8s / Secret Manager（P2）、不改服务配置代码、不做自动密钥轮换。

## 3. 目标模型

### 3.1 分层与优先级（后层覆盖前层）

| 层       | 文件                         | 内容                                                                  | 谁能读       |
| -------- | ---------------------------- | --------------------------------------------------------------------- | ------------ |
| L0 平台  | `env/platform.env`           | `API_HOST`（compose 自用；不进业务进程配置）                          | compose 插值 |
| L2 服务  | `env/services/<service>.env` | `<PREFIX>__*`、DB/Redis DSN、COS/LLM/OAuth 密钥、按前缀展开的共享字段 | 仅该服务     |
| 日志外送 | `env/alloy.env`（可选）      | `GRAFANA_LOGS_*`（Grafana Cloud 写入凭据）                            | 仅 alloy     |
| 迁移     | `env/migrate.env`            | 8 个库的 `DATABASE_URL` + `ALEMBIC_VERSION_TABLE`（自动生成）         | 仅 migrate   |
| L3 主机  | `env/hosts/node.env`         | `instance_id`、本地路径、节点特有开关（默认空）                       | 该节点容器   |
| L4 发布  | `release.env`                | `IMAGE`、`TAG`（由 `release.sh` 原子写）                              | compose 插值 |

- 目录与文件权限：`env/` 0700，含密钥的层 0600，属主 `deploy`。
- 注入方式：compose 每个服务显式 `env_file: [platform, services/<svc>, hosts/node]`；`migrate` 只拿 `platform + migrate.env + hosts/node`；`caddy` 只拿 `API_HOST`；`alloy` 只拿 `alloy.env`（存在时）。不再有 `x-common` 的全量注入。
- 共享字段**不带无前缀形式**：服务的 pydantic-settings 设了 `env_prefix="<PREFIX>__"`，只认 `<PREFIX>__<KEY>`；
  存量平铺 `.env` 里的 `common` 键在拆层时按每个服务展开成 `<PREFIX>__<KEY>` 写进 L2；分层模板、运行时 `env/` 与
  `env.enc/` 里都已是展开后的写法。无前缀写法会被静默忽略
  （曾导致生产 `ENV` 落到默认 `dev`，日志退化成 Console 文本而非 JSON）。
- 配置模板与运行时、密文同构：`deploy/tencent/.env.example/` 直接按 `platform.env` / `migrate.env` /
  `hosts/node.env` / `services/<svc>.env` / `alloy.env` 分层，新机器复制为 `env/` 即可；CI 校验模板与
  `env.enc/` 的文件清单一致。
- 存量部署迁移（2026-12）：把 `env/platform.env` 的 `ENV=` 搬到各 `env/services/<svc>.env` 的 `<PREFIX>__ENV=`，
  删掉平台层那行，再 `env-bootstrap.sh --import --force` 重新加密 `env.enc/`；`env-audit` 会把服务层里的
  无前缀共享键判红，防止再写错。
- 基础设施连接（PG/Redis/sandboxd）都带服务前缀，随 L2 下发，不再单独设 `infra.env`。

### 3.2 变量归属（唯一性）

仓库内维护一份**键归属清单** `deploy/tencent/env.manifest`（纯文本，服务器无 Python/Node 也能读）：

| 类型                    | 含义                                          | 例                                                                     |
| ----------------------- | --------------------------------------------- | ---------------------------------------------------------------------- |
| `prefix <P> <svc>`      | `<P>__XXX` 只属于该服务                       | `prefix WORKSPACE workspace-service`                                   |
| `alias <K> <svc> <T>`   | 非前缀别名及其收敛目标键                      | `alias SANDBOXD_URL workspace-service WORKSPACE__SANDBOX_SANDBOXD_URL` |
| `deploy <K>`            | compose/发布脚本自用，不进业务进程            | `deploy IMAGE`、`deploy API_HOST`                                      |
| `common <K>`            | 所有服务共享的字段（拆层时展开为 `<P>__<K>`） | `common LOG_LEVEL`                                                     |
| `require <svc> <FIELD>` | 该服务必填：`<P>__<FIELD>`                    | `require account-service DATABASE_URL`                                 |

校验由 `deploy/tencent/scripts/env-audit.sh` 完成（bash 3.2+，不依赖 node/Python）：

- 未知 `<P>__` 前缀 → **FAIL**（拼错会被 pydantic `extra="ignore"` 静默忽略）；
- 未归属的无前缀键 → **WARN**（可能是拼写错，也可能是新共享键）；
- 缺必填 → **FAIL**；同文件重复键 → **FAIL**；
- CI 用同一脚本审计 `.env.example/` 分层模板（`ci.yml` 的 `docker-build` job），发布侧 `release.sh` 审计服务器 `env/` 分层——**同一实现，判据不漂移**。
- 各服务 `services/<svc>/.env.example` 由 `scripts/check-env-examples.py` 与 `Settings` 字段对账（CI `e2e` job）：
  活跃键不得是死键、每个 `Settings` 字段必须有记录（活跃或注释示例）、生产分层模板不得含死键，
  且默认值为回环地址（`127.0.0.1`/`localhost`）的字段必须在生产模板显式配置（`LANGFUSE_HOST` 豁免）。

### 3.3 别名收敛（已落库）

`SANDBOXD_URL`/`SANDBOXD_TOKEN` 是历史别名，与 `WORKSPACE__SANDBOX_SANDBOXD_URL/TOKEN` 等价。`split-deploy-env.sh` 在拆分时按 manifest 的 `alias` 目标改写为前缀键；代码里的 `os.environ` 回退保留（本地/测试兼容），部署侧不再出现别名。

### 3.4 共享变量的作用域

`LOG_LEVEL`、`LANGFUSE_*` 等无前缀键等价于「所有服务同一份」，放 L0 平台层。需要按服务/角色区分时，用对应前缀覆盖（如 `KNOWLEDGE__LOG_LEVEL`），或在 L3 `hosts/node.env` 放节点级默认值。

### 3.5 发布标识单一真源（P0 已落库）

```text
CI: IMAGE=krccr.ccs.tencentyun.com/beauty/python-service  TAG=<sha7>
  └─ ssh: release <tag> <compose_sha> <actor> <image>
       └─ release.sh 校验 → 原子写 release.env（IMAGE/TAG）
            └─ compose: image: ${IMAGE}:${TAG}
```

- 服务器不再维护 registry/仓库路径；换镜像地址只改 workflow 一处。
- `release.sh` 校验镜像格式；回滚会同时恢复上一个 `IMAGE` 与 `TAG`（跨 registry 迁移时也正确）。
- `releases.log` 每行记录 `image`、`tag`、`compose`、`env` 四个指纹，可回答「这次发布用的哪份配置」。

### 3.6 生成、注入与校验（已落库）

```bash
cd /srv/beauty/deploy/tencent
# 新机器：直接复制分层模板（与 env.enc/ 同构）
cp -R .env.example env && chmod -R go-rwx env
# 存量平铺 .env：拆层（别名收敛、审计通过才落盘，旧目录备份）
bash scripts/split-deploy-env.sh
docker compose -f docker-compose.cvm.yml --env-file env/platform.env --env-file release.env config -q
```

- 生成的 `env/services/<svc>.env` 只含该服务的键；`migrate.env` 只含 DB URL 与版本表。
- CI 直接审计 `.env.example/` 并用 `dir` provider 在临时目录跑 `env-bootstrap` 渲染 → `compose config`，
  同时校验模板与 `env.enc/` 文件清单一致；存量 splitter 路径有别名收敛的兼容回归。
- 发布侧 `release.sh` 用同一 `env-audit` 校验整棵 `env/`，失败在 `pull` 前 exit 2。

## 4. 为分布式部署（P2）

### 4.1 角色与编排

| 角色    | 服务                                                | 说明                                               |
| ------- | --------------------------------------------------- | -------------------------------------------------- |
| edge    | `caddy` +（可选）`api-gateway`                      | 公网入口、TLS、SSE 不缓冲；多 api 节点时配上游列表 |
| api     | 10 个无状态服务                                     | 可按服务再拆（如 blog/eval 独立节点）              |
| worker  | `eval-retention`、outbox dispatcher、sandbox reaper | 常驻循环，单实例语义靠 DB 租约                     |
| migrate | 一次性迁移作业                                      | **只在 primary 节点跑一次**，不随每台机器重复      |

compose 用 profiles 表达角色（`edge`/`api`/`worker`），节点只启动自己的 profile；`release.sh` 增加 `--roles` 与 `--no-migrate`，发布按节点/角色分批。

### 4.2 配置源：从「机器上的 .env」到「加密入库 + 启动渲染」（已落库）

单机文件有三类主流替代路线：

| 路线                        | 代表实现                                                                                  | 配置/密钥存在哪          | 节点上还留什么                                     | 成本                          | 适用                               |
| --------------------------- | ----------------------------------------------------------------------------------------- | ------------------------ | -------------------------------------------------- | ----------------------------- | ---------------------------------- |
| GitOps 加密（零成本，推荐） | SOPS + age（KMS 可选）、Sealed Secrets                                                    | git（密文）              | 解密后的 `env/`；节点只有一把 age 私钥             | 0 元：sops/age 免费           | 成本敏感、想「配置即代码」、可离线 |
| 中心存储 + 启动渲染         | 腾讯云 SSM（SecretString JSON + 版本 + KMS）、AWS SSM/Secrets Manager、Doppler、Infisical | 云端，按环境/层/服务拆分 | 渲染出的 `env/`（0600 或 tmpfs），**没有手工文件** | 按量计费（SSM/KMS 单独收费）  | 多环境/多团队、要集中轮换          |
| 配置中心 / Agent            | Vault Agent、Consul Template、Nacos、Apollo                                               | 配置中心/KV              | 无文件，启动时注入或 SDK 拉取                      | 软件免费，但多一个常驻组件/HA | 多团队、热更新、动态凭据           |

Compose 原生的 `secrets`/`configs` 只解决「文件挂载」：值仍要落盘/挂载，应用要改成读文件（pydantic-settings 的 `secrets_dir` 不适合 170 个嵌套键），`docker stack` 的 secrets 还要换编排。所以它们适合证书/密钥文件，不适合替代整棵 env。

**推荐形态（SOPS + age，零成本）**

- `deploy/tencent/env.enc/` 与 `env/` 同构，SOPS 以 dotenv 格式加密后入库：PR 里只看到密文，历史/回滚都走 git。
- 节点只放一把 **age 私钥**（`/etc/beauty/age.key`，0600），由 cloud-init / Ansible 一次性下发；不再有 170 键的手工文件。
- `scripts/env-bootstrap.sh --provider sops`：`sops -d` 解密 → `env-audit` 通过 → 原子替换 `env/`（旧目录备份）→ 失败保留上一份；`release.sh` 发布前调用，或 systemd oneshot（`Before=docker.service`）。
- 轮换：改配置 → `sops` 重新加密提交 → 发布/重启；轮换 age key 用 `sops updatekeys`；`.sops.yaml` 可按路径加密，例如 `hosts/<node>.env` 只给该节点解密。
- 多节点：同一份 `env.enc/`，host 层按节点加密；新节点 = 下发私钥 + 跑一次 bootstrap。
- 可选层：`env/alloy.env` 只放 Grafana Cloud 日志外送的三项凭据（Alloy 的 `env_file`，manifest 归属类型 `alloy`），仍走同一加密/渲染流程；见 [grafana-cloud-logs.md](./grafana-cloud-logs.md)。
- CI 不接触生产密钥：CI 用 `dir` provider 的 fixture（`.env.example/` 分层模板）跑 `compose config`，与现在一致。
- 失败语义：解密/审计失败保留上一份 `env/` 并让发布失败（fail closed），不降级到空配置。

**落地命令（2026-12-01 已落库）**

```bash
# 节点（一次性）：生成 age 密钥，公钥可公开、私钥不外发
age-keygen -o /etc/beauty/age.key && chmod 600 /etc/beauty/age.key

# 开发机：填接收方 -> 加密现有 env/ -> 提交密文
cp deploy/tencent/.sops.yaml.example deploy/tencent/.sops.yaml   # 填 age1... 公钥
cd deploy/tencent && ./scripts/env-bootstrap.sh --import
git add env.enc .sops.yaml && git commit

# 节点：渲染（release.sh 检测到 env.enc/ 会自动做这一步）
SOPS_AGE_KEY_FILE=/etc/beauty/age.key deploy/tencent/scripts/env-bootstrap.sh --provider sops
# 或安装 systemd unit：deploy/tencent/systemd/beauty-env.service

# 漂移检查（只输出文件名，不输出值）
deploy/tencent/scripts/env-bootstrap.sh --provider sops --check
```

> 换源只换渲染上游：P1 的 `env/` 是**渲染目标**，compose、audit、`releases.log` 的 `env` 指纹都不变。后续若想要集中轮换/API 访问审计，可把 provider 换成腾讯云 SSM（按量计费）或 Vault，bootstrap 契约不变。
> 另一条零成本路线：把整份 JSON 放进 GitHub Actions Secret，发布时经 SSH 写节点——更省事，但 CI 会持有业务密钥、GitHub 成为配置源；只在“单人维护、优先省事”时选。

### 4.3 一致性与回滚

- 镜像：所有节点同一 `IMAGE:TAG`；P2 可改用 digest（`IMAGE=...@sha256:...`）固定不可变引用。
- 配置：同一 env 指纹（`env-sha`）应出现在同批所有节点的 `releases.log`；不一致即告警。
- 回滚：按节点恢复 `IMAGE/TAG`；数据库只前滚（见 github-cd.md §6.3 迁移纪律）。
- 迁移：只在 primary 执行，其他节点 `--no-migrate`。

### 4.4 状态边界（不在 env 里假装）

会话、run、事件、用量都在 PG/Redis（外置）；交付物在 COS；sandbox shell 归属在 DB（`instance_id` 区分节点）。节点可随时替换，配置只描述「怎么连」，不描述「状态在哪」。

## 5. 密钥生命周期

| 阶段 | 现在（P0/P1）                                                  | 目标（P2）                           |
| ---- | -------------------------------------------------------------- | ------------------------------------ |
| 生成 | `openssl rand -hex 32`，写 L2 服务层文件                       | 同左，或 SSM 参数                    |
| 存储 | 服务器 0600 文件，`deploy` 属主                                | SOPS+age（零成本）或 SSM/KMS（可选） |
| 使用 | compose 注入所需服务                                           | 同左                                 |
| 轮换 | 改对应层 → `release.sh`（或只重启受影响服务）→ 记录 actor/time | 参数版本 + 滚动重启                  |
| 吊销 | 改键 → 发布 → 旧值失效                                         | 同左 + 审计事件                      |
| 审计 | `releases.log` 的 `env` 指纹（摘要，不含值）                   | 同左 + 密钥访问日志                  |

CI 只持有「推镜像」与「触发发布」两类凭据（TCR/SSH）；业务密钥永不过 CI。

## 6. 迁移阶段

| 阶段 | 内容                                                                                     | 状态          |
| ---- | ---------------------------------------------------------------------------------------- | ------------- |
| P0   | `env.manifest` + `env-audit.sh` + CI 归属门禁 + 镜像单一真源 + 发布记录 `image/env` 指纹 | ✅ 2026-12-01 |
| P1   | `.env` 拆成 L0–L3 层；compose 每服务 `env_file` 最小注入；别名收敛；迁移专用 env         | ✅ 2026-12-01 |
| P2a  | SOPS+age 加密入库 + `env-bootstrap.sh`（sops/dir、`--import`/`--check`、systemd）        | ✅ 2026-12-01 |
| P2b  | `inventory.yml` + 角色 profile + 多节点发布；staging；SSM 可选；digest；漂移告警         | 待做          |

P1 已按上述步骤落库：`deploy/tencent/scripts/split-deploy-env.sh` 读旧 `.env` → 生成 `env/`（0600）→ `env-audit` 通过才落盘（旧目录备份为 `env.bak.<ts>`）→ compose 切到 `env_file` 分层；`.env.example/` 也已改为与 `env.enc/` 同构的分层模板，新机器直接复制即可。staging 环境留到 P2（需要第二台节点）。

## 7. 验收

- [x] `env-audit.sh` 对 `.env.example/`、拆分后的 `env/` 均通过；故意拼错前缀时 `release.sh` 在 `pull` 前 exit 2、线上不变。
- [x] `scripts/check-env-manifest.sh` 在 CI 拦截「新增服务/改前缀但没更新清单」。
- [x] 换镜像地址只改 `.github/workflows/release.yml` 的 `IMAGE_NAME` 一处，服务器无感。
- [x] 每次发布 `releases.log` 出现 `image/tag/compose/env` 四项，回滚同时恢复 image 与 tag。
- [x] P1 后：每个服务容器只出现自己的前缀 + `ENV`/`API_HOST`（实测 14–38 键，原 170）。
- [x] SOPS：`env-bootstrap.sh --provider dir` 在 CI 跑 render→compose（模板与 `env.enc/` 同构）；`--provider sops`（stub）验证 import/render/check/失败保留。
- [ ] P2 后：两台节点发布同一 digest，`env` 指纹一致。
