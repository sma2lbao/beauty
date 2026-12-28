# 腾讯云轻量（首尔）部署

Vercel（Web 静态）+ 腾讯云应用机（10 个 Python 服务 + Caddy + eval-retention）+ 基础设施机（PostgreSQL 15 / Redis / sandboxd）。
设计取舍与逐项分析见 [docs/operations/hybrid-deployment.md](../../docs/operations/hybrid-deployment.md)。

## 1. 机器与系统

| 项     | 选择                                                        |
| ------ | ----------------------------------------------------------- |
| 地域   | 首尔（ap-seoul）                                            |
| 套餐   | 入门型 2C4G 30Mbps 60GB / 1.5TB；活动价 ¥199/年（续费同价） |
| 升级位 | 通用型 4C8G 180GB 35Mbps ¥250/月（并发上来后）              |
| 系统   | Ubuntu 24.04 LTS 64 位纯净镜像                              |
| 安全组 | 只开 22（限自己 IP）、80、443；**不要开 8001–8010**         |

30M 是峰值带宽且官方不保障跨境质量；面向国内用户时延约 50–100ms。

应用机与基础设施机在**同一个 VPC 内网**（当前 `10.8.0.6/22` ↔ `10.8.0.14`），数据库/Redis/sandboxd 都走内网，不暴露公网。设计见 §6/§7。

初始化：

```bash
apt update && apt -y upgrade
curl -fsSL https://get.docker.com | sh
docker version && docker compose version

# 2GB swap（2C4G 必开）
fallocate -l 2G /swapfile && chmod 600 /swapfile
mkswap /swapfile && swapon /swapfile
echo '/swapfile none swap sw 0 0' >> /etc/fstab

mkdir -p /srv/beauty
```

## 2. 镜像与发布通道

轻量机器构建太慢，**镜像由 GitHub Actions 构建 amd64 并推 TCR，机器只 pull**（`.github/workflows/release.yml`）：
`main` 上 CI 绿后构建 `deploy/docker/python-service.Dockerfile`，tag 用提交的 sha7（不可变，不推 latest），
随后经人工审批 SSH 到应用机执行 `release.sh`。设计见 [docs/operations/github-cd.md](../../docs/operations/github-cd.md)。

手工兜底（CI 不可用或首次验证）仍可在本机构建推送：

```bash
# 镜像地址与 workflow 的 IMAGE_NAME 保持一致（TCR 个人版：<host>/<namespace>/<repo>）
IMAGE=krccr.ccs.tencentyun.com/beauty/python-service
TAG=$(git rev-parse --short HEAD)

docker build --platform linux/amd64 \
  -f deploy/docker/python-service.Dockerfile \
  --build-arg SERVICE=api-gateway \
  -t "$IMAGE:$TAG" .
docker push "$IMAGE:$TAG"
```

注意：

- 必须 `--platform linux/amd64`，否则 Apple Silicon 上会产出 arm64，轻量上 `exec format error`；
- 10 个服务共用一个镜像，只需构建一次；
- 镜像地址的唯一真源是 `.github/workflows/release.yml` 的 `IMAGE_NAME`；compose 用 `release.env` 的 `IMAGE:TAG`，服务器不存 registry。
- tag 必须与 `release.env` 的 `TAG` 语义一致（sha7），回滚 = 换回旧 tag。

### 1.1 基础设施机（PostgreSQL / Redis / sandboxd）

当前生产把有状态组件与本机 Docker 隔离到**另一台服务器**（目标形态是同 VPC 内网；当前生产暂经公网 IP 连接，见下方提示）：

| 组件          | 监听 | 说明                                                                                                                 |
| ------------- | ---- | -------------------------------------------------------------------------------------------------------------------- |
| PostgreSQL 15 | 5432 | 8 个库 `beauty_<service>`，一服务一库；与 `deploy/postgres/initdb/01-create-databases.sql` 同构，角色 `beauty_admin` |
| Redis         | 6379 | `requirepass`；account-service 动态注册限流、api-gateway 固定窗口限流                                                |
| sandboxd      | 8088 | gVisor（runsc）+ Docker，提供 `/v1/sandboxes` REST 与 PTY WebSocket                                                  |

- 系统同为 Ubuntu 24.04；规格按并发选（4C8G 起步更稳，sandboxd 会跑用户代码）。
- **当前生产实际连接方式**：基础设施机在另一网络，应用机经**公网 IP**（`101.33.78.123`）连 5432/6379/8088，安全组仅放行应用机公网出口 IP；PG/Redis 当前未启用 TLS。这是先上线的临时形态，建议尽快切到同 VPC 内网或启用 TLS（Geo 跨区时延迟与暴露面都更差）。
- **安全组**：5432 / 6379 / 8088 只对应用机内网 IP 放行，**不要对 `0.0.0.0/0` 开放**。
- 两台机必须能互通（同 VPC/子网，或轻量 → CVM 走云联网）；应用机 `.env` 里 DB/Redis/sandboxd 地址都填基础设施机的内网 IP。
- 数据备份与升级在基础设施机做（见 §8），应用机只负责无状态服务。

## 3. 首次部署

```bash
# 1) 代码/编排上机（拷仓库或只拷 deploy/tencent + deploy/docker）
cd /srv/beauty
# 分层模板与 env.enc/ 同构（platform.env / migrate.env / hosts/node.env / services/*.env / alloy.env）
cp -R deploy/tencent/.env.example deploy/tencent/env
chmod -R go-rwx deploy/tencent/env
vi deploy/tencent/env/services/*.env deploy/tencent/env/platform.env deploy/tencent/env/migrate.env
# 填 8 个 PG URL（基础设施机，services/*.env 与 migrate.env 保持一致）、Redis、sandboxd、域名、密钥；镜像地址不写这里

# 1.5) 归属审计（通过后再按 §5.3 用 env-bootstrap.sh --import 加密成 env.enc/）
#      不需要日志外送时删除 env/alloy.env，并从下面的文件列表去掉它
bash deploy/tencent/scripts/env-audit.sh deploy/tencent/env.manifest \
  deploy/tencent/env/platform.env deploy/tencent/env/migrate.env \
  deploy/tencent/env/hosts/node.env deploy/tencent/env/alloy.env \
  deploy/tencent/env/services/*.env
# 存量机器若仍是平铺 deploy/tencent/.env：跑 split-deploy-env.sh 拆层（别名收敛 + 审计后落盘，旧 env/ 备份为 env.bak.<ts>）

# 2) 密码/密钥（全部 32 字节 hex）
openssl rand -hex 32             # ACCOUNT__INTERNAL_SECRET / SESSION_SECRET / INTERNAL_SECRET 等

# 2.5) 发布指针：release.sh 每次发布原子写入 IMAGE/TAG；首次手工建，值 = 当前线上版本
#      compose 的 image 只从这里取，.env 不再存镜像地址
printf 'IMAGE=krccr.ccs.tencentyun.com/beauty/python-service\nTAG=7818c60\n' \
  > /srv/beauty/deploy/tencent/release.env && chmod 600 /srv/beauty/deploy/tencent/release.env

# 3) 迁移（一次性）
bash deploy/tencent/scripts/migrate.sh

# 4) 启动
bash deploy/tencent/scripts/deploy.sh

# 5) 自检
bash deploy/tencent/scripts/verify.sh
```

首次启动时 account-service 会在 `/data/keys/account-signing-key.pem` 自动生成并持久化 RSA 密钥（0600）。**这个文件要备份**：丢了等于所有已签发 token 全部失效。

## 4. DNS / TLS

1. `api.beautymoon.cn` A 记录 → 本机公网 IP；
2. 安全组放行 80/443；
3. Caddy 自动申请证书（HTTP-01 需要 80 可达）；
4. `apps/web` 的 `vercel.json` 已经 rewrite `/api/:path* → https://api.beautymoon.cn/api/:path*`，无需改。

灰度建议：先用 `api2.beautymoon.cn` 验证全链路，再切生产域名，旧解析保留 24h 便于回滚。

## 5. 发布 / 回滚

**正常发布**（GitHub Actions，唯一常规入口）：

1. PR 合并到 `main` → CI 全绿 → `Release` workflow 出现在 Actions 页，停在 `production` 环境等审批；
2. 审批通过：构建镜像 → 推 TCR → SSH 同步受控部署配置（compose / `env.manifest` / `env.enc` / `alloy/config.alloy`，强制命令 `sync-config`）→ 执行 `release.sh`（拉镜像 → 迁移 → 切版本 → 公网自检）；
3. 结果看 workflow 的 Step Summary 与 `/srv/beauty/releases.log`。

**回滚 / 重发**：Actions → Release → Run workflow，`tag` 填上一个已发布 sha7（如 `7818c60`），
审批后跳过构建直接发布；任一步失败 `release.sh` 会自动把 `release.env` 换回上一个 tag 并重启。

**人工兜底**（SSH 上机）：

```bash
cd /srv/beauty/deploy/tencent
bash scripts/release.sh <tag>     # 唯一发布入口：迁移 + 自检 + 失败回滚
bash scripts/deploy.sh            # 旧路径：只 pull + 起，不迁移、不自检、不回滚
```

发布/重启会断开所有 SSE 连接；客户端带 `Last-Event-ID` 自动续流，run 不丢。

### 5.1 接入 GitHub 发布（一次性）

| 类型        | 名称                 | 内容                                    |
| ----------- | -------------------- | --------------------------------------- |
| Secret      | `DEPLOY_SSH_KEY`     | `deploy` 用户的私钥（ed25519，CI 专用） |
| Secret      | `DEPLOY_KNOWN_HOSTS` | `ssh-keyscan -t ed25519 <host>` 的输出  |
| Secret      | `TCR_USERNAME`       | 能推 `beauty/...` 的 TCR 账号           |
| Secret      | `TCR_PASSWORD`       | 该账号的 TCR 独立密码                   |
| Variable    | `DEPLOY_USER`        | `deploy`                                |
| Variable    | `DEPLOY_HOST`        | 应用机公网 IP / 域名                    |
| Environment | `production`         | 可选 required reviewers；审批落在这里   |

服务器侧（`deploy` 用户、`/srv/beauty`、强制命令 `authorized_keys`、`release.env`）的完整命令见
[docs/operations/github-cd.md](../../docs/operations/github-cd.md) §7.3。
`authorized_keys` 的 `command=` 指向 `scripts/deploy-gate.sh`（分发 `release` / `sync-config`）；
`scripts/*.sh` 变更仍需人工拷贝，compose、`env.manifest` 与 `env.enc/**` 由 CI 自动同步。

### 5.2 环境变量（P1 分层已启用）

- 运行时只读 `env/` 分层：`platform.env`（`API_HOST`，compose 自用）、`services/<svc>.env`（仅该服务：`<PREFIX>__*` 与按前缀展开的共享字段）、`hosts/node.env`（节点覆盖）、
  `migrate.env`（迁移专用：只有 8 个库的 URL 与版本表）、`alloy.env`（可选：日志外送凭据，仅 Alloy 注入）。
  compose 每个服务显式 `env_file`，不再全量注入；`.env` 已不是运行时配置。
- 共享字段（manifest 的 `common`：`ENV`/`LOG_LEVEL`/`LOG_JSON`/`SENTRY_*`/`LANGFUSE_*` 等）**按服务前缀下发**
  （`ACCOUNT__ENV=prod`，不是 `ENV=prod`）：服务的 pydantic-settings 设了 `env_prefix`，无前缀写法会被静默忽略；
  服务层文件里出现无前缀共享键时 `env-audit` 直接判红。
- 模板、运行时、密文三层同构：`.env.example/`（分层样例）、`env/`（运行时渲染目标）、`env.enc/`（SOPS 密文）
  共用同一份文件清单；新机器直接 `cp -R .env.example env`，按层修改。CI 校验模板与 `env.enc/` 文件清单一致。
- 存量平铺 `.env` 仍可由 `scripts/split-deploy-env.sh` 拆层（别名 `SANDBOXD_URL` → `WORKSPACE__SANDBOX_SANDBOXD_URL`），
  生成后自动跑 `env-audit`，通过才落盘；旧目录备份为 `env.bak.<ts>`。
- `release.sh` 发布前用同一个 audit 校验 `env/`（失败 exit 2，不碰线上）；CI 直接审计 `.env.example/` 并用
  `env-bootstrap.sh --provider dir` 渲染后跑 `compose config`。
- 配置源演进（SOPS+age 加密入库 + 启动渲染，零成本；SSM 可选）见 [cd-env-management.md](../../docs/operations/cd-env-management.md) §4.2。
- 手工审计：

```bash
bash deploy/tencent/scripts/env-audit.sh deploy/tencent/env.manifest \
  deploy/tencent/env/platform.env deploy/tencent/env/migrate.env \
  deploy/tencent/env/hosts/node.env deploy/tencent/env/services/*.env
```

启用日志外送时，在命令末尾追加 `deploy/tencent/env/alloy.env`。

**HTTP MCP 迁移后的必配项（2026-12-17）**：HTTP MCP 的连接/OAuth/预设归属改由
connector-service 承载后，`services/agent-orchestrator.env` 必须补齐
`AGENT_ORCHESTRATOR__CONNECTOR_BASE_URL=http://connector-service:8004`、
`AGENT_ORCHESTRATOR__CONNECTOR_INTERNAL_SECRET=<与 CONNECTOR__INTERNAL_SECRET 同值>`，
否则 Web 在 connector-service 创建的 HTTP MCP 连接不会被编排器装配为工具；同时确认
`services/connector-service.env` 已设置 `CONNECTOR__MCP_OAUTH_REDIRECT_URI`（指向
`https://api.beautymoon.cn/api/connector/v1/mcp/oauth/callback`）与生产
`CONNECTOR__MCP_SECRET`。修改 `env/` 后按 §5.3 重新加密 `env.enc/` 再发布。
历史 HTTP MCP 连接须在新版 orchestrator 迁移（删除 `mcp_server_auth`）前，
通过 DBX/数据库控制台完成复制：保留连接 id，token/OAuth 密文按两端
`mcp_secret` 重新加密，tools_cache 的 `inputSchema` 规范化为 `input_schema`；
详见 [mcp-client-runtime.md](../../docs/contracts/mcp-client-runtime.md) §5。

### 5.3 配置源：SOPS + age（可选，零成本）

运行时 `env/` 可以由 SOPS 密文渲染，节点不再手写 `.env`：

1. **节点生成密钥（一次性）**：`age-keygen -o /etc/beauty/age.key && chmod 600 /etc/beauty/age.key`；输出的 `age1...` 公钥可公开，私钥不外发。
2. **开发机填接收方**：`cp deploy/tencent/.sops.yaml.example deploy/tencent/.sops.yaml`，把占位公钥换成节点公钥；按节点隔离时用 `hosts/<hostname>.env`。
3. **加密现有 `env/`**：`cd deploy/tencent && ./scripts/env-bootstrap.sh --import` → 生成 `env.enc/`；提交 `env.enc/` 与 `.sops.yaml`。
4. **节点渲染**：安装 `sops`/`age`，`SOPS_AGE_KEY_FILE` 可读；`release.sh` 检测到 `env.enc/` 会自动渲染，或装 [systemd unit](./systemd/beauty-env.service)。
5. **改配置**：`cd deploy/tencent && sops edit env.enc/services/<svc>.env` → commit → 发布。
6. **轮换**：新公钥加入 `.sops.yaml` → `sops updatekeys` 所有密文 → 各节点换私钥 → 移除旧公钥。

- 没有 `env.enc/` 时行为不变（P1 分层 `env/` 流程）；`BEAUTY_ENV_BOOTSTRAP=0` 可临时跳过渲染。
- CI 只用 `.env.example/` 的 `dir` provider 做 render→compose 校验，不接触密钥。
- 失败语义：解密/审计失败保留上一份 `env/`，发布失败（fail closed）。

## 6. 数据库与 Redis（基础设施机）

- PostgreSQL 15（实例 15.20）+ Redis 部署在基础设施机上，应用机经内网或公网 IP 连接；不再依赖 Neon/云 Redis。同 VPC 内网时 RTT 通常 < 1ms，公网跨区时实测约 30–60ms。
- 8 个库一服务一库，**不能合并**（各自 alembic 链共用默认 `alembic_version` 表）；每个库用独立版本表 `*__ALEMBIC_VERSION_TABLE`。
- 生产 `*__AUTO_CREATE_TABLES=false`，表结构只由 `deploy/tencent/scripts/migrate.sh`（compose 的 `migrate` 作业）推进。
- 内网连接不需要 `?ssl=require`；如基础设施机启用 TLS，再给 URL 加 `?ssl=require` 并配证书校验。
- Redis：`ACCOUNT__REDIS_URL` / `API_GATEWAY__REDIS_URL` 指向基础设施机（`redis://:PASS@10.8.0.14:6379`）；两者可留空回退进程内限流，但多副本前必须接 Redis。
- 排障：应用机 `nc -vz 10.8.0.14 5432/6379/8088`；不通先看安全组与基础设施机监听地址（必须 `0.0.0.0`/内网 IP，不能只听 127.0.0.1）。

## 6.1 从 Neon 迁移

旧部署用的是 Neon pooler + `?ssl=require`（历史，现已自建）；切到自建 PG 时把 8 个 `*__DATABASE_URL` 换成基础设施机 URL（去掉 `?ssl=require`、去掉 `-pooler`），并在 `.env` 里保持同样的 `*__ALEMBIC_VERSION_TABLE`。库内容迁移用 `pg_dump`/`pg_restore`（6 个库分别导）。

## 7. 沙箱

轻量没有 `/dev/kvm`，`microsandbox` 不能跑。生产用外置隔离面，当前选 **`sandboxd`**
（基础设施机上的 gVisor + Docker，本服务通过 REST 管理、WebSocket 提供 PTY）；
托管 microVM（**`e2b`**，E2B 官方云或阿里云 Agent Sandbox 极速版）作为备选。

```dotenv
WORKSPACE__SANDBOX_PROVIDER=sandboxd
SANDBOXD_URL=http://10.8.0.14:8088
SANDBOXD_TOKEN=CHANGE-ME-sandboxd-token
WORKSPACE__SANDBOX_SANDBOXD_IMAGE=krccr.ccs.tencentyun.com/beauty/sandbox:1
WORKSPACE__SANDBOX_SANDBOXD_REQUEST_TIMEOUT_SECONDS=30
WORKSPACE__SANDBOX_REAPER_ENABLED=true
# 仓库拉取在沙箱内完成(控制面镜像不带 git):关闭 mirror,allowlist 只放行 GitHub
WORKSPACE__SNAPSHOT_MIRROR_ENABLED=false
WORKSPACE__SANDBOX_NETWORK=allowlist
WORKSPACE__SANDBOX_DEFAULT_EGRESS_HOSTS=github.com,codeload.github.com
```

- 目标机安装 gVisor（runsc）+ Docker 并运行 sandboxd；应用机只需能访问其内网地址，
  不需要本机 Docker/`/dev/kvm`；
- 保证应用机到 sandboxd 的内网连通，并让 token 只具备创建/执行/删除权限；
- sandboxd 侧需预拉镜像、给 `/workspace` 可写；CPU/内存/TTL 由本服务透传；生产默认镜像
  `krccr.ccs.tencentyun.com/beauty/sandbox:1`（含 git/Node/Python 工具链，Release 流水线推送）
  需先 `docker pull` 并加入 `/etc/sandboxd/sandboxd.env` 的 `SANDBOXD_IMAGES`，再
  `systemctl restart sandboxd`；
- 沙箱出网走 sandboxd egress proxy(`WORKSPACE__SANDBOX_SANDBOXD_EGRESS_SUPPORTED=true`),
  默认 allowlist 只放行 GitHub 443;控制面镜像不需要 git / mirror 缓存；
- **PTY 走 WebSocket**（`/v1/sandboxes/{id}/pty`）：`open_shell` 可用，文本帧即 stdin；
  但 sandboxd 没有可重连的 session id/pid，`attach_shell` 返回 `sandbox.provider_unsupported`，
  服务重启后会话按 `session_lost` 处理；需要跨重启接管时改用 `e2b`；
- exec 的 `stdin` 由本服务先上传临时文件再重定向到命令（`run_code` 依赖此路径）。

### 备选：e2b（托管 microVM）

不想自建时可用托管 microVM（需 E2B API Key；Hobby 单沙箱寿命 ≤1h）：

```dotenv
WORKSPACE__SANDBOX_PROVIDER=e2b
E2B_API_KEY=CHANGE-ME-e2b-key
# 阿里云极速版（可选）：同时设置
# E2B_API_URL=https://api.cn-hongkong.sandbox.aliyuncs.com
# E2B_DOMAIN=cn-hongkong.sandbox.aliyuncs.com
# 沙箱最大寿命要 ≤ 套餐上限（Hobby 1h）
WORKSPACE__SANDBOX_MAX_TTL_SECONDS=3600
```

两个远端 provider 都没配时保持 `WORKSPACE__SANDBOX_PROVIDER=unavailable`（工具执行返回
明确的「沙箱不可用」错误，其余功能正常）。sandboxd 的 TTL 由本服务透传（默认 7200）；
用 e2b 备选时按套餐调整 `WORKSPACE__SANDBOX_MAX_TTL_SECONDS`（Hobby ≤3600）。

- **禁止**在生产用 `WORKSPACE__SANDBOX_PROVIDER=local`：等于在宿主机直接跑用户代码。
- 其它方案：Modal Sandboxes provider（尚未实现，`sandbox_provider/modal.py`）用 `MODAL_TOKEN_ID`/`MODAL_TOKEN_SECRET` 认证；接口契约与 microsandbox 一致（argv + stdin + 超时）。
- 未配置任何隔离 provider（`e2b` / `sandboxd` / 本机 `microsandbox`）时，Agent 的文件/命令类工具不可用（对话、知识库、连接器不受影响）。

## 8. 备份 / 监控

| 项     | 做法                                                                                               |
| ------ | -------------------------------------------------------------------------------------------------- |
| 数据库 | 基础设施机每日 `pg_dump`（8 个库分别导）到 COS/另一块盘；要 PITR 就开 WAL 归档                     |
| 密钥   | `docker run --rm -v beauty-prod_account-keys:/k alpine tar -C /k -cf - . > keys.tar`               |
| 交付物 | 已由 workspace 直存 COS（`ARTIFACT_STORE=cos`）；本地 `workspace-artifacts` 卷只剩历史对象，可清理 |
| 监控   | 云监控看 CPU/内存/磁盘；Caddy 访问日志在卷 `caddy-data`；`docker stats` 周检                       |

### 8.1 日志外送（Grafana Cloud，可选）

服务只写 stdout（单行 JSON），生产由 **Alloy** 采集后送到 Grafana Cloud Loki（Free：50 GB/月、14 天保留）。
完整说明、查询与告警见 [docs/operations/grafana-cloud-logs.md](../../docs/operations/grafana-cloud-logs.md)。

凭据走与其他 env 相同的 SOPS 流程（`env/` 明文 + `env.enc/` 密文，发布时渲染），
**不要**在机器上长期维护手工 env 文件——渲染会整目录替换 `env/`。

```bash
cd /srv/beauty/deploy/tencent

# 1) 明文写入渲染目录（env/ 已被 git 忽略）
cp .env.example/alloy.env env/alloy.env
vi env/alloy.env && chmod 600 env/alloy.env   # URL / 实例 ID / logs:write token

# 2) 单文件加密入库（.sops.yaml 已含 alloy.env 规则）
sops --encrypt --config .sops.yaml --input-type dotenv --output-type dotenv \
  env/alloy.env > env.enc/alloy.env
git add env.enc/alloy.env && git commit -m "chore(deploy): add grafana cloud logs credentials"

# 3) 渲染 + 启动
bash scripts/env-bootstrap.sh --provider sops
bash scripts/deploy.sh        # 检测到 env/alloy.env 才会加 --profile logs 启动 Alloy
bash scripts/verify.sh        # 「日志外送」段：容器状态 + 最近日志
```

要点：

- 启用条件是**渲染后 `env/alloy.env` 存在**；没有它 Alloy 完全不启动，不影响发布与 `up --wait`；
- 分层模板已含 `.env.example/alloy.env`（占位值）；不需要日志外送时从模板与渲染目录删除它，`env.enc/` 中也不要保留；
- 存量平铺 `.env` 迁移时也可把三行写进 `deploy/tencent/.env`：`split-deploy-env.sh` 按 manifest 的 `alloy` 归属单独写 `env/alloy.env`；
- 轮换 token：改 `env/alloy.env` → 单文件 sops 加密提交 → `env-bootstrap.sh --provider sops` → `--profile logs up -d alloy`；
- 停用：删除 `env.enc/alloy.env` 并提交（只删明文会被下次渲染还原），再 `--profile logs rm -sf alloy`；
- 采集只覆盖 compose 项目 `beauty-prod`，排除 `alloy` 自身与 `caddy`；Alloy UI 只绑 `127.0.0.1:12345`。

## 9. 排障

| 现象                             | 排查                                                                                                                  |
| -------------------------------- | --------------------------------------------------------------------------------------------------------------------- |
| `exec format error`              | 镜像不是 amd64：用 `--platform linux/amd64` 重建                                                                      |
| 变量改了不生效                   | 前缀拼错会被 pydantic `extra="ignore"` 静默忽略：跑 §5.2 的 `env-audit` 查归属；发布记录看 `releases.log` 的 env 指纹 |
| 502 / `/healthz` 不通            | `docker compose ... logs api-gateway`；看 `depends_on` 服务是否 healthy                                               |
| 登录后立刻掉线 / 401             | `ACCOUNT__AUTH_ISSUER` 与 `API_GATEWAY__RUNTIME_PUBLIC_URL` 是否都是公网 https；Cookie `Secure` 需 HTTPS              |
| SSE 不吐字 / 攒一批才出          | Caddy `flush_interval -1` 是否生效；中间不要再加压缩/缓存                                                             |
| 迁移报 `alembic_version` 冲突    | 该库被别的服务迁移过；一服务一库，检查 `.env` 的 6 个 URL 没串                                                        |
| 工具执行报 `sandbox.unavailable` | 查 `WORKSPACE__SANDBOX_PROVIDER` 与 `SANDBOXD_URL/TOKEN`；应用机 `curl http://10.8.0.14:8088/healthz`                 |
| 迁移/启动报 DB 连接失败          | 应用机 `nc -vz 10.8.0.14 5432`；确认 infra PG 监听 `0.0.0.0`、`pg_hba.conf` 放行应用机 IP、安全组放行                 |
| 限流/动态注册报 Redis 错误       | `nc -vz 10.8.0.14 6379`；确认 `requirepass` 与 `.env` URL 密码一致；不可用时可留空回退进程内                          |
| 内存被 OOM kill                  | `docker stats` 找峰值；先确认 swap 已开，再把 `mem_limit` 调到 4C8G 机型                                              |

## 10. 已知限制

1. **单机**：发布/重启断 SSE（可续流）、磁盘单点、纵向扩容有上限；50+ 在线后应上多机 + CLB。
2. **2C4G 余量小**：常驻约 2.8G，只够 2–3 个并发 run；团队使用建议直接 4C8G。
3. **30M 跨境质量不保障**：大文件上传/下载、拉镜像（2.5GB ≈ 11 分钟）会慢。
4. **沙箱外置**：sandboxd 在基础设施机（同 VPC，多一跳内网）；用户代码不在应用机执行。
5. **无对象存储直传**：交付物先落本地卷，Vercel 代理还有 4.5MB 请求上限。

## 11. 与旧文档的关系

- 平台横向对比与「为什么不是 Cloud Run / 全 Vercel」：见 [hybrid-deployment.md](../../docs/operations/hybrid-deployment.md) §11；
- 本文是**当前落地主线**（2026-11-11；2026-12-01 起生产发布走 GitHub Actions，见 §5），架构决策见 `docs/architecture.md` ADR-012。
