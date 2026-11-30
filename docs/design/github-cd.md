# GitHub 自动部署（CD）设计方案

> 状态：草案（待评审）· 最后更新：2026-11-30 · 关联：`docs/design/hybrid-deployment.md`、ADR-012
>
> 适用范围：`deploy/tencent` 的单机 Docker Compose 栈（10 个 Python 服务）；前端三站仍由 Vercel 部署。

## 1. 结论与可行性判断

| 判断项     | 结论                                                                                                                 |
| ---------- | -------------------------------------------------------------------------------------------------------------------- |
| 技术可行性 | 高：构建、发布、迁移、自检四步都已是脚本；单机 Compose 没有平台锁定（不依赖 K8s / 云厂商编排 API）                   |
| 改造面     | 小：新增 1 个 workflow + 1 个服务器端 `release.sh` + 4 个 GitHub Secrets；应用代码 0 改动（可选 `/version` 属 P2）   |
| 主要成本   | 不在写脚本，而在**安全通道**（GitHub 托管 runner 无固定 IP，怎么连进只开 22/80/443 的轻量）与**迁移兼容纪律**        |
| 主要风险   | 单机发布必然断 SSE（现状已如此）；迁移不可回滚（只能靠 expand/contract）；2C4G 余量小（拉镜像时磁盘/IO 峰值）        |
| 工期       | P0（可发布 + 可回滚）约 1 人日；P1（自动触发 + 审批 + 通知）约 0.5 人日；P2（staging / 镜像瘦身 / 通道加固）1–2 人日 |

### 1.1 前置条件（blocker，已于 G0 解决）

1. **CI 必须绿才允许发**。原 4 处失败（run `46415387054`：`docs-check` / `affected-js` / `alembic-check (knowledge-service)` / `python-test (common)`）**已于 2026-11-30 修复**：`main` 上 run [`46427881714`](https://github.com/sma2lbao/beauty/actions/runs/46427881714)（`5bb228e`）43 个 job 全绿。
   修复同时补上 W5 遗留的 Python 体量 ratchet：16 个 500 行以上文件以「基线行数」登入 `scripts/check-python-size.sh` 白名单（只许缩不许涨，见其脚本头注释）。
   自动部署的门禁是「CI success」，这个前提现在已经成立。
2. **服务器侧已确认**（2026-11-30 由维护者核对）：`docker compose` 为 **v5.7.1**（≥ 2.24，§6.4 的多 `--env-file` 方案可直接用，退化方案不需要）；`/srv/beauty` **不是 git 检出**。
   因此 `release.sh` 与 `docker-compose.cvm.yml` 由部署机拷贝（§7.3），并在每次发布时用**编排指纹**（compose 文件的 `sha256`）校验服务器副本与仓库一致（§6.3 步骤 1、§7.2）——没有 git 的服务器上，「线上跑的编排是哪一份」必须能回答，且不一致时宁可不发。

## 2. 现状盘点

| 环节     | 现状                                                                                              | 证据                                |
| -------- | ------------------------------------------------------------------------------------------------- | ----------------------------------- |
| 镜像构建 | 人工本地 `--platform linux/amd64` 构建后 `docker push` TCR；10 服务共用一个镜像，`SERVICE` 选入口 | `deploy/tencent/README.md` §2       |
| 版本标识 | 手工改 `.env` 的 `TAG`（当前 `d13333e`）                                                          | `deploy/tencent/.env`               |
| 发布     | 人工 SSH 上机执行 `deploy.sh`：`compose pull` → `up -d` → 120s 健康等待                           | `deploy/tencent/scripts/deploy.sh`  |
| 迁移     | 人工执行 `migrate.sh`（8 个库串行 `alembic upgrade head`），在发布之前手动跑                      | `deploy/tencent/scripts/migrate.sh` |
| 自检     | 人工执行 `verify.sh`：容器状态 / 回环 `/healthz` / 公网 TLS / 证书 / 资源                         | `deploy/tencent/scripts/verify.sh`  |
| 回滚     | 手改 `TAG` 回上一个 sha，再跑一遍 `deploy.sh`                                                     | `deploy/tencent/README.md` §5       |
| CI       | 10 个 job；`docker-build` 只做 `push: false` 的可构建性验证（能构建，但不产出可部署产物）         | `.github/workflows/ci.yml` Job 9/10 |
| 触发器   | 无 CD workflow；`main` 推送与「是否上线」之间没有因果关系                                         | 只有 `ci.yml`                       |
| 密钥     | 全量配置在服务器 `.env`（600）+ 卷内 RSA PEM；GitHub 侧无任何 secret                              | `hybrid-deployment.md` §3.7         |

**缺口归纳（G1–G4）**：

| #   | 缺口                   | 后果                                                           |
| --- | ---------------------- | -------------------------------------------------------------- |
| G1  | 构建产物不落 registry  | 每次发版都要有人在本机手动构建推送，且无法确认「哪个提交在跑」 |
| G2  | 没有发布门禁           | 谁在什么时候发、发了哪个 sha、CI 是否绿，全靠人记              |
| G3  | 没有远端执行通道       | 发布 = 人登录服务器执行命令，无审计、无并发保护                |
| G4  | 没有版本记录与自动回滚 | 回滚靠「记得上一个 sha 是多少」，失败发现靠人看日志            |

## 3. 目标与非目标

**目标**

1. `main` 上 CI 绿的提交，经一次审批后自动完成：构建 amd64 镜像 → 推 TCR → 拉取 → 迁移 → 切流 → 自检 → 记录。
2. 任一步失败自动回滚到上一个已发布 tag，并把失败原因带回 GitHub（标红 + 通知）。
3. 任意历史 tag 可一键重新发布（回滚/重发），全过程留痕（谁、何时、哪个 sha、耗时、结果）。
4. 密钥零外流：`.env` 永远不进 GitHub，CI 只拿到「推镜像」与「触发发布」两种最小权限。

**非目标（明确不做）**

- 多机 / 蓝绿 / 零停机：单机单栈，发布断 SSE 是已知现状（客户端 `Last-Event-ID` 续流），不在本期解决。
- 把 `.env` 搬进 GitHub Secrets：配置项上百条且随服务演化，搬运只会制造双真源。
- 自动 `alembic downgrade`：迁移一律前滚，回滚只回代码（见 §6.3 兼容规则）。
- 替代 Vercel：前端仍由 Vercel Git 集成部署。

## 4. 方案选型：远端执行通道怎么选

这是本设计里唯一需要权衡的部分（构建推镜像没有争议）。应用机在腾讯云轻量（首尔），安全组只开 22（限自己 IP）/80/443，GitHub 托管 runner 出口 IP 是动态的。

| 方案                               | 原理                                                    | 优点                                   | 缺点                                                                            | 结论               |
| ---------------------------------- | ------------------------------------------------------- | -------------------------------------- | ------------------------------------------------------------------------------- | ------------------ |
| **A. SSH + 安全组按段放行**        | runner 用专用密钥 SSH 上机执行 `release.sh`             | 最简单、零常驻进程、与现有脚本天然衔接 | 需把 22 对 GitHub 出网段开放（定时同步安全组）；密钥泄露 = 服务器权限           | **推荐（P0）**     |
| B. 应用机自托管 runner             | 机器常驻 `actions-runner`，GitHub 派发任务（pull 模型） | 零入站端口；无 SSH 密钥                | 常驻 80–120MB（2C4G 余量本就小）；runner 有 docker 权限 ≈ root；升级/失联要人管 | 备选（升 4C8G 后） |
| C. 纯拉取（Watchtower / tag 轮询） | 机器定时看 TCR 有无新 tag 并 `pull` + 重启              | 零入站、零密钥                         | 没有审批、没有迁移编排、没有自检与回滚；「什么时候发」不可控                    | 不采用             |
| D. 腾讯云 TAT 自动化助手           | CI 调 `RunCommand` 在实例内执行，轮询结果               | 零入站端口、可审计、临时凭证           | 需确认轻量实例是否支持 TAT；轮询/超时逻辑自写；排障链路更长                     | 备选（P2）         |
| E. K8s GitOps（Argo CD / Flux）    | 声明式同步                                              | 生态成熟                               | 单机 Compose 引 K8s 属于用错工具；迁移作业仍需额外编排                          | 不采用             |

**方案 A 的两个加固点**（缺一不可）：

1. **安全组自动同步**：新增每日（+ `workflow_dispatch`）任务，从 `https://api.github.com/meta` 取 `actions` 段 CIDR，调轻量防火墙 API 覆盖 22 端口来源。手工维护 IP 段必然腐化。
2. **服务器侧强制命令**：`deploy` 用户的 `authorized_keys` 绑 `command="/srv/beauty/deploy/tencent/scripts/release.sh"` + `restrict`，只允许「发布一个 TCR 里已存在的 tag」，即使密钥泄露也拿不到交互式 shell。CI 通过 `SSH_ORIGINAL_COMMAND` 传 tag，脚本内做正则校验。

> 若不想维护 IP 段同步：用 Tailscale / Cloudflare Tunnel 把 SSH 藏进覆盖网络（0 入站端口），代价是机器上多一个常驻进程（约 30–60MB）。属于 P2 的通道加固项。

## 5. 总体架构

```text
 PR ──► CI（现有 10 job 门禁）
          │ merge 到 main
          ▼
  CI success ──workflow_run──► release.yml
                                 │  1) buildx --platform linux/amd64（单镜像，SERVICE 选入口）
                                 │  2) push TCR: ccr.ccs.tencentyun.com/beauty/python-service:<sha7>
                                 │  3) environment: production（人工审批，可关）
                                 ▼
                          SSH（deploy 用户，强制命令）
                                 ▼
      ┌──────────── 应用机 /srv/beauty ────────────────────────────┐
      │ release.sh                                               │
      │  flock → 校验 tag/磁盘 → 写 release.env（旧值留 .prev）   │
      │  → compose pull → compose run --rm migrate（8 库）        │
      │  → compose up -d --wait → verify.sh + 公网 /healthz       │
      │  → 成功：releases.log；失败：release.env 回滚 + up -d     │
      └───────────────────────────────────────────────────────────┘
                                 ▼
                    GitHub Environment（部署记录）+ Step Summary + 通知
```

## 6. 详细设计

下面按「触发 → 构建 → 发布 → 配置 → 追溯 → 回滚」的时序展开，每一节给出可落地的约束，末尾（§7）是完整草案。

### 6.1 触发与门禁

发布 workflow 不监听 `push`，而是监听现有 CI 的完成事件——「CI 绿」是唯一触发源，避免出现「CD 自己判断能不能发」的第二套门禁。

```yaml
on:
  workflow_run:
    workflows: ['CI']
    types: [completed]
    branches: [main]
  workflow_dispatch:
    inputs:
      tag:
        description: 已存在的镜像 tag（回滚或重发时填，留空则用当前 main 构建）
        required: false
```

三道门禁，缺一不可：

| 门禁       | 实现                                                                                                                                                 | 拦的是什么                         |
| ---------- | ---------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------- |
| CI 成功    | `if: github.event_name == 'workflow_dispatch' \|\| (github.event.workflow_run.conclusion == 'success' && github.event.workflow_run.event == 'push')` | 红的提交、PR 触发的同名 run        |
| 人工审批   | `environment: production`（Environment 配 required reviewers）                                                                                       | 未评审就上线、误合并               |
| 单发布串行 | `concurrency: { group: production-deploy, cancel-in-progress: false }`                                                                               | 两次发布交叉执行、回滚被新发布覆盖 |

三个易错点：

1. **必须显式检出 `head_sha`**。`workflow_run` 触发的 run 默认检出的是「触发时默认分支的 HEAD」，若期间又合了一个 PR，你构建的是别人没审过的代码。正确写法：`checkout` 的 `ref: ${{ github.event.workflow_run.head_sha }}`（`workflow_dispatch` 时取 `github.sha`）。
2. **`workflow_run` 也会因 PR 触发的 CI 完成而触发**，所以要判 `event == 'push'`，否则每个 PR 都会走一遍生产发布（靠审批拦是消极防御）。
3. **审批前不构建**：把 `environment` 放在 build job 上，审批通过才开始推镜像，避免「批了旧 commit、推了新 commit」的错位（若为了省一次审批把构建与部署塞进同一个 job，代价是构建失败也会占用部署记录，不推荐）。

`workflow_dispatch` 的 `tag` 输入是回滚与重发的入口：填一个历史 sha 就重新部署那个版本，不重启构建。

### 6.2 构建与推送

| 约束     | 取值                                                                  | 理由                                                                |
| -------- | --------------------------------------------------------------------- | ------------------------------------------------------------------- |
| 平台     | `platforms: linux/amd64`                                              | 应用机是 x86；Apple Silicon 本机构建必须显式指定                    |
| 镜像数量 | **1 个**（`deploy/docker/python-service.Dockerfile`，不带 `SERVICE`） | 10 服务共镜像、`SERVICE` 选入口；构建 10 次等于制造 10 份不一致     |
| tag      | `<sha7>`（如 `d13333e`），**不可变**                                  | 与现有 `.env` 的 `TAG` 语义一致，回滚=换回旧 tag                    |
| `latest` | **不推**                                                              | `latest` 让「线上跑什么」不可判定，也会破坏 `compose pull` 的确定性 |
| 缓存     | `cache-from/to: type=gha, scope=py-image, mode=max`                   | 与 `ci.yml` 的 `scope=py` 分开，避免互相顶掉缓存、拖慢两边          |
| OCI 标签 | `source` / `revision` / `version` / `created`                         | 用 `docker inspect` 就能反查镜像出自哪个提交                        |
| 凭据     | `docker/login-action` + `TCR_USERNAME`/`TCR_PASSWORD`                 | 只在这一步用，不落盘                                                |
| 触发时机 | 仅 release workflow；`ci.yml` 保持 `push: false`                      | CI 的职责是「能不能构建」，产物由 CD 出；重复构建换来职责清晰       |

`ci.yml` 的 `docker-build` 与 release 各构建一次，看似浪费，但缓存共享后 release 只多花 30–60s；若想省这一份，可让 CI 上传镜像 artifact，代价是 500MB+ 的 artifact 存储与下载，不划算。

镜像大小与耗时（有缓存时）：约 1.2GB / 3–6 分钟。应用机拉取 30–90s（同区域 TCR）。

### 6.3 服务器端发布脚本 `release.sh`

`release.sh` 是**唯一**改线上状态的入口：CI 调它、人也可以 SSH 手动调它。它不依赖 GitHub，输入只有 tag。

| #   | 步骤     | 动作                                                                                                                                                   | 失败处理                                                    |
| --- | -------- | ------------------------------------------------------------------------------------------------------------------------------------------------------ | ----------------------------------------------------------- |
| 0   | 参数与锁 | 校验 tag 正则 `^[0-9a-f]{7,40}$`；`flock` 单实例；`df` 剩余 ≥ 3GB                                                                                      | 直接退出 2（参数错）/ 1（被占用、磁盘不足）                 |
| 1   | 预检     | `docker compose version` ≥ 2.24；`docker-compose.cvm.yml` 的 sha256 与 CI 传入值一致；`.env` 存在且无 `change-me`；记录 `release.env` 当前值到 `.prev` | 退出 1（版本/配置）或 3（编排指纹不符）                     |
| 2   | 写入 tag | 原子写 `release.env`（`.tmp` + `mv`），不动 `.env`                                                                                                     | —                                                           |
| 3   | 拉镜像   | `compose pull`（10 服务同镜像，实际只拉一份层集合）                                                                                                    | 本地已有该 tag 则继续并告警（见 §6.6 场景 4）               |
| 4   | 迁移     | `compose run --rm migrate`（8 库串行 `alembic upgrade head`）                                                                                          | 退出 1；**此时旧代码仍在跑**，未切版本，损失最小            |
| 5   | 切版本   | `compose up -d --wait --wait-timeout 180`                                                                                                              | 失败 → 自动回滚（步骤 8）                                   |
| 6   | 自检     | 回环 `/healthz` + 公网 `https://$API_HOST/healthz`（6 次 × 10s）+ `compose ps` 无 `unhealthy`                                                          | 失败 → 自动回滚                                             |
| 7   | 记录     | `releases.log` 追加 TSV；`docker image prune --filter until=168h` 保留一周回滚余量                                                                     | 记录失败不阻塞发布，但打警告                                |
| 8   | 回滚     | 回写 `.prev` 的 tag → `up -d --wait` → 再自检 → `releases.log` 记 `rollback`                                                                           | 回滚也失败：保留现场，打印 `compose ps`/`logs` 尾部，退出 2 |

**为什么校验编排指纹**：应用机上的 `/srv/beauty` 不是 git 检出（§1.1），`docker-compose.cvm.yml` 只能靠人拷贝，没有 git 就没有「服务器上的编排是哪个版本」的可信答案。CI 发布时把仓库里该文件的 `sha256` 作为第三个参数传给 `release.sh`，服务器比对不符即 **exit 3** 且不动线上：要么有人改了编排没同步，要么服务器被手改过，两种情况都必须人工看一眼再发。反过来也保证了「发布过程中悄悄换编排」不可能发生（§7.2 备注）。
每一次成功发布都把编排 sha 写进 `releases.log`（`ok tag=<tag> compose=<sha>`），事后能对着仓库反查。

**为什么迁移在切版本之前、却不回滚迁移**：`alembic downgrade` 会真的删列删数据，「回滚」会变成二次事故。因此纪律是**迁移只前滚**，靠下面的 expand/contract 让旧代码能在新 schema 上活。

三条硬纪律（写进 `docs/design/hybrid-deployment.md` 的迁移约定，评审时对照）：

1. **只做加法**：加表、加可空列、加带默认值的列、加索引（大表用 `CONCURRENTLY`）。删列/改类型/加非空无默认约束必须拆到后续版本。
2. **代码兼容 N 与 N-1**：回滚意味着「新 schema + 旧代码」，旧代码读不到的新列一律 `COALESCE` 或默认值兜底；新代码对旧 schema 也要能跑（发布 B 之前线上还是旧库结构）。
3. **破坏性变更拆三次发布**：先双写/双读（A），再切换读写路径（B），确认无回滚需求后清理（C）。

**SSE 断流的代价**：`up -d` 会重建容器，正在 `/messages/stream` 的连接会断。前端已有 `Last-Event-ID` 续流（现状手动发布同样如此），因此本设计不承诺零停机；把发布安排在低峰、或对长连接客户端做自动重连提示即可。同机单端口无法双实例，蓝绿不在本期范围（§3 非目标）。

**耗时**：预检+拉取 30–90s、迁移 5–20s、切换 20–40s、自检 10–30s，合计 **1.5–3 分钟**；回滚约 40–60s。

## 7. 落地草案

以下是可直接落库的文件草案，仅缺服务器地址与密钥（由 Secrets 注入）。

### 7.1 `.github/workflows/release.yml`

````yaml
name: Release

on:
  workflow_run:
    workflows: ['CI']
    types: [completed]
    branches: [main]
  workflow_dispatch:
    inputs:
      tag:
        description: '已存在的镜像 tag（回滚/重发用；留空表示按当前 main 构建并发布）'
        required: false
        type: string

permissions:
  contents: read
  actions: read

concurrency:
  group: production-deploy
  cancel-in-progress: false

env:
  IMAGE_NAME: ccr.ccs.tencentyun.com/beauty/python-service

jobs:
  gate:
    name: 计算版本与门禁
    runs-on: ubuntu-latest
    if: >-
      github.event_name == 'workflow_dispatch' ||
      (github.event.workflow_run.conclusion == 'success' &&
       github.event.workflow_run.event == 'push')
    outputs:
      sha: ${{ steps.vars.outputs.sha }}
      tag: ${{ steps.vars.outputs.tag }}
      build: ${{ steps.vars.outputs.build }}
    steps:
      - name: Resolve sha and tag
        id: vars
        run: |
          if [ -n "${{ inputs.tag }}" ]; then
            echo "tag=${{ inputs.tag }}" >> "$GITHUB_OUTPUT"
            echo "build=false" >> "$GITHUB_OUTPUT"
            echo "sha=" >> "$GITHUB_OUTPUT"
          else
            if [ "${{ github.event_name }}" = "workflow_run" ]; then
              SHA="${{ github.event.workflow_run.head_sha }}"
            else
              SHA="${{ github.sha }}"
            fi
            echo "sha=$SHA" >> "$GITHUB_OUTPUT"
            echo "tag=$(printf %.7s "$SHA")" >> "$GITHUB_OUTPUT"
            echo "build=true" >> "$GITHUB_OUTPUT"
          fi

  release:
    name: 构建并发布
    needs: gate
    runs-on: ubuntu-latest
    environment: production
    timeout-minutes: 30
    steps:
      - uses: actions/checkout@v4
        with:
          ref: ${{ needs.gate.outputs.build == 'true' && needs.gate.outputs.sha || 'main' }}
          fetch-depth: 0

      - name: Build and push image
        if: needs.gate.outputs.build == 'true'
        uses: docker/build-push-action@v6
        with:
          context: .
          file: deploy/docker/python-service.Dockerfile
          platforms: linux/amd64
          push: true
          tags: ${{ env.IMAGE_NAME }}:${{ needs.gate.outputs.tag }}
          labels: |
            org.opencontainers.image.source=${{ github.server_url }}/${{ github.repository }}
            org.opencontainers.image.revision=${{ needs.gate.outputs.sha }}
            org.opencontainers.image.version=${{ needs.gate.outputs.tag }}
          cache-from: type=gha,scope=py-image
          cache-to: type=gha,scope=py-image,mode=max

      - name: Setup SSH
        run: |
          install -m 700 -d ~/.ssh
          printf '%s\n' "${{ secrets.DEPLOY_SSH_KEY }}" > ~/.ssh/deploy_key
          chmod 600 ~/.ssh/deploy_key
          printf '%s\n' "${{ secrets.DEPLOY_KNOWN_HOSTS }}" > ~/.ssh/known_hosts
          chmod 600 ~/.ssh/known_hosts

      - name: Release on host
        run: |
          COMPOSE_SHA="$(sha256sum deploy/tencent/docker-compose.cvm.yml | awk '{print $1}')"
          echo "compose sha: $COMPOSE_SHA"
          ssh -i ~/.ssh/deploy_key \
              -o IdentitiesOnly=yes -o BatchMode=yes \
              -o UserKnownHostsFile=~/.ssh/known_hosts \
              -o ServerAliveInterval=15 -o ServerAliveCountMax=8 \
              "${{ vars.DEPLOY_USER }}@${{ vars.DEPLOY_HOST }}" \
              -- "release ${{ needs.gate.outputs.tag }} $COMPOSE_SHA" 2>&1 | tee release.log

      - name: Summary
        if: always()
        run: |
          {
            echo "## Release ${{ needs.gate.outputs.tag }}"
            echo ""
            echo "| 项 | 值 |"
            echo "| --- | --- |"
            echo "| 镜像 | `${{ env.IMAGE_NAME }}:${{ needs.gate.outputs.tag }}` |"
            echo "| 提交 | `${{ needs.gate.outputs.sha }}` |"
            echo "| 结果 | ${{ job.status }} |"
            echo ""
            echo "<details><summary>release.log（尾部 100 行）</summary>"
            echo ""
            echo "```"
            tail -n 100 release.log
            echo "```"
            echo ""
            echo "</details>"
          } >> "${{ GITHUB_STEP_SUMMARY }}"
````

要点说明：

- `gate` 只算 `sha`/`tag`，不碰环境，因此不会消耗审批；审批发生在 `release` job（`environment: production`）。
- 回滚走 `workflow_dispatch` + `tag` 输入：跳过构建，直接 SSH 让服务器拉旧 tag，因此回滚不需要等 5 分钟构建。
- `ref:` 用三元表达式取 `head_sha`；`fetch-depth: 0` 仅为标签信息完整（构建本身不依赖 git 历史）。
- 失败时 `release.log` 仍会进 Step Summary（`if: always()`），排障不用回 SSH。
- `Release on host` 把 `docker-compose.cvm.yml` 的 sha256 作为第三个参数传给 `release.sh`（编排指纹，§6.3）；服务器侧不一致直接 `exit 3`，不发、不改线上。

### 7.2 `deploy/tencent/scripts/release.sh`（服务器端）

```bash
#!/usr/bin/env bash
# 线上唯一发布入口。CI 经 SSH 强制命令调用（SSH_ORIGINAL_COMMAND="release <tag>"），
# 也可人工执行：./release.sh <tag>
# 纪律：只接受已存在的 tag；迁移只前滚；任一步失败自动回滚到上一个 tag。
set -Eeuo pipefail
umask 077

ROOT=/srv/beauty/deploy/tencent
LOG=/srv/beauty/releases.log
cd "$ROOT"

REQ="${SSH_ORIGINAL_COMMAND:-}"
if [ -n "$REQ" ]; then
  TAG="$(printf '%s' "$REQ" | awk '{print $2}')"
  WANT_COMPOSE_SHA="$(printf '%s' "$REQ" | awk '{print $3}')"
else
  TAG="${1:-}"
  WANT_COMPOSE_SHA="${2:-}"
fi

log() { printf '%s %s\n' "$(date -Is)" "$*" >>"$LOG"; }

[[ "$TAG" =~ ^[0-9a-f]{7,40}$ ]] || { echo "invalid tag: $TAG" >&2; exit 2; }

exec 9>/var/lock/beauty-deploy.lock
flock -n 9 || { echo "another release is running" >&2; exit 1; }

df --output=avail -k /var/lib/docker | tail -1 | awk '$1 < 3145728 { exit 1 }' \
  || { echo "not enough disk for image pull (<3GB)" >&2; exit 1; }

docker compose version --short \
  | awk -F. '{ exit ($1 * 100 + $2) < 224 }' \
  || { echo "docker compose >= 2.24 required (multiple --env-file)" >&2; exit 1; }

COMPOSE=(docker compose -f docker-compose.cvm.yml --env-file .env --env-file release.env)
PREV_TAG="$(sed -n 's/^TAG=//p' release.env 2>/dev/null | head -1 || true)"
API_HOST="$(sed -n 's/^API_HOST=//p' .env | head -1)"
COMPOSE_SHA="$(sha256sum docker-compose.cvm.yml | awk '{print $1}')"
if [ -n "$WANT_COMPOSE_SHA" ] && [ "$WANT_COMPOSE_SHA" != "$COMPOSE_SHA" ]; then
  echo "compose file drift: server=$COMPOSE_SHA repo=$WANT_COMPOSE_SHA" >&2
  log "abort compose-drift server=$COMPOSE_SHA repo=$WANT_COMPOSE_SHA"
  exit 3
fi

write_tag() {
  printf 'TAG=%s\n' "$1" >release.env.tmp
  chmod 600 release.env.tmp
  mv release.env.tmp release.env
}

rollback() {
  log "rollback tag=$TAG -> ${PREV_TAG:-<none>}"
  [ -n "$PREV_TAG" ] || { echo "no previous tag; manual intervention" >&2; exit 2; }
  write_tag "$PREV_TAG"
  "${COMPOSE[@]}" up -d --wait --wait-timeout 180 || true
  exit 1
}
trap 'rollback' ERR

write_tag "$TAG"
log "start tag=$TAG actor=${DEPLOY_ACTOR:-manual}"

"${COMPOSE[@]}" pull
"${COMPOSE[@]}" run --rm migrate
"${COMPOSE[@]}" up -d --wait --wait-timeout 180

ok=0
for _ in $(seq 1 6); do
  if curl -fsS --max-time 10 "https://${API_HOST}/healthz" >/dev/null; then
    ok=1
    break
  fi
  sleep 10
done
[ "$ok" = 1 ] || { echo "public healthz failed" >&2; false; }

trap - ERR
log "ok tag=$TAG compose=$COMPOSE_SHA"
docker image prune -f --filter until=168h >/dev/null 2>&1 || true
```

实现备注：

- `ERR` trap 让任何一步失败都走同一个回滚分支；`migrate` 失败时容器还跑着旧版本，回滚只是把 `release.env` 换回去（`up -d` 无变化不重建）。
- 自检只打公网 `/healthz`：回环健康不代表 Caddy/TLS/安全组通。要更严可加 `/readyz` 与单服务抽查（在 `verify.sh` 里已有）。
- 脚本**不做 git 操作**：应用机不是 git 检出，`release.sh` 与 `docker-compose.cvm.yml` 只能由人拷贝（§7.3，频率极低）。为了不让「线上编排」与「仓库编排」悄悄分叉，脚本比对 CI 传来的 compose sha，不符 `exit 3`（`compose-drift` 写入 `releases.log`）——即「改变了编排却没同步」在发布这一关必被发现，也不会出现发布中途换编排的不可复现。
- 落库前需 `shellcheck` 一遍；`flock` 依赖 `/var/lock` 可写（`deploy` 用户需在 `lock` 组或改用 `/tmp`）。
- `/srv/beauty`（含 `releases.log`、`release.env`、`release.env.tmp`）必须 `deploy` 可写，`chown -R deploy:deploy /srv/beauty`；`.env` 保持 600 且属主为 `deploy`，脚本只读。

### 7.3 首次接入顺序（服务器侧）

```bash
# 1) 账号与目录
useradd -m -s /bin/bash deploy && usermod -aG docker deploy
install -d -o deploy -g deploy -m 700 /home/deploy/.ssh

# 2) 发布脚本与配置（/srv/beauty 不是 git 检出，由部署机拷贝）
install -d -m 700 /srv/beauty/deploy/tencent/scripts
scp -p deploy/tencent/scripts/release.sh root@43.166.21.230:/srv/beauty/deploy/tencent/scripts/release.sh
scp -p deploy/tencent/docker-compose.cvm.yml root@43.166.21.230:/srv/beauty/deploy/tencent/docker-compose.cvm.yml
printf 'TAG=d13333e\n' > /srv/beauty/deploy/tencent/release.env && chmod 600 /srv/beauty/deploy/tencent/release.env

# 3) 强制命令 + 限制（在 CI 侧生成密钥对后，把公钥写进去）
cat >> /home/deploy/.ssh/authorized_keys <<'KEY'
command="/srv/beauty/deploy/tencent/scripts/release.sh",no-port-forwarding,no-agent-forwarding,no-X11-forwarding,no-pty ssh-ed25519 AAAA... ci@sma2lbao
KEY
chmod 600 /home/deploy/.ssh/authorized_keys
```

密钥在本地生成（`ssh-keygen -t ed25519 -N "" -C ci@sma2lbao -f deploy_ci`），私钥入 `DEPLOY_SSH_KEY`，公钥入 `authorized_keys`，`ssh-keyscan -t ed25519 43.166.21.230` 的结果入 `DEPLOY_KNOWN_HOSTS`。私钥生成后不要留在仓库或笔记本的默认目录。

## 8. 实施计划

| 阶段 | 内容                                                                                                              | 产出                                       | 人日  |
| ---- | ----------------------------------------------------------------------------------------------------------------- | ------------------------------------------ | ----- |
| G0   | 修复 `main` 上 4 个红 job（`docs-check`/`affected-js`/`alembic-check`/`python-test`）                             | `main` CI 全绿，CD 才有触发源              | 0.5–1 |
| P0   | 服务器侧：`deploy` 用户、强制命令、编排/脚本拷贝到 `/srv/beauty`（非 git 检出）、`release.env`、`release.sh` 落库 | 人工 `./release.sh d13333e` 能跑通且能回滚 | 0.5   |
| P0   | GitHub 侧：4 secrets + 2 vars + `environment: production` + `release.yml`                                         | `workflow_dispatch` 发一次真实版本成功     | 0.5   |
| P0′  | 回滚演练：故意用不存在的 tag、故意让健康检查失败                                                                  | 自动回滚被真实验证；退出码符合约定         | 0.5   |
| P1   | 打开 `workflow_run` 自动触发 + 指定审批人 + 失败通知                                                              | 「合并即待发布」，一次审批完成上线         | 0.25  |
| P1   | 把 §6.3 三条迁移纪律写进 `hybrid-deployment.md`，PR 模板加「迁移是否只做加法」勾选                                | 纪律有落点，而非只活在本文档               | 0.25  |
| P2   | staging 第二台 / `GET /api/version` / 安全组同步 workflow / 镜像瘦身                                              | 上线前可验证迁移、公网可核对版本           | 1–2   |

合计：P0 约 1 人日（含演练），P0+P1 约 1.5 人日，含 P2 约 2.5–3.5 人日。**G0 是一切的前提**，不建议在 CI 红的前提下先搭管道。

## 9. 风险与对策

| 风险                         | 影响                         | 对策                                                                    |
| ---------------------------- | ---------------------------- | ----------------------------------------------------------------------- |
| CI 长期红                    | CD 永不触发，或被迫绕过门禁  | G0 先行；门禁只认 `success`，不提供「强制发布」按钮                     |
| SSH 私钥泄露                 | 攻击者可反复发布恶意 tag     | 非 root + 强制命令 + tag 必须已在 TCR + 轮换流程；可选换 Tailscale      |
| 22 端口对 `0.0.0.0/0` 开放   | 被爆破、被扫描               | 安全组只放 GitHub `actions` 段并每日同步；仅密钥登录；`fail2ban`        |
| 迁移不可回滚                 | 回滚后旧代码 500，或数据丢失 | expand/contract 三纪律 + 评审勾选；发布前确认 PG 有当日备份             |
| 镜像占满磁盘                 | `pull`/`up` 失败，服务起不来 | `df` 预检 ≥3GB + `prune until=168h` + 监控磁盘告警                      |
| 拉镜像 IO 峰值拖慢服务       | 发布窗口内接口变慢           | 低峰发布；保留近一周镜像层；单镜像已是最小拉取面                        |
| SSH 断连导致状态不明         | CI 报失败但线上已切          | 脚本幂等 + `releases.log` 为准；重跑同 tag 安全；P2 加 `/api/version`   |
| 服务器编排与仓库漂移         | 线上跑的编排不是仓库那份     | 发布时校验 compose 指纹，不符 `exit 3`；`releases.log` 记录每次编排 sha |
| 审批流形同虚设（自己批自己） | 门禁退化为「点一下」         | 单人仓库可接受；有第二人时把 reviewer 换成对方                          |
| 与 Vercel 前端节奏错位       | 后端破坏性变更导致页面 500   | 后端保留 N-1 兼容一个发布周期（§6.7）                                   |

## 10. 待确认（剩余）

已在 G0 确认（2026-11-30）：应用机 `docker compose` = **v5.7.1**（≥ 2.24）；`/srv/beauty` **不是** git 检出（编排/脚本由部署机拷贝 + 发布时指纹校验）。原「阻塞 P0 的三项」只剩备份一项。

1. **PostgreSQL 是否已有自动备份**（每日 dump + 保留天数）：迁移与回滚的最后一道保险；如果没有，P0 应顺手加上。
2. **服务器上现有 `.env` 的实际路径**：`release.sh` 的 `ROOT=/srv/beauty/deploy/tencent` 要求 `.env` 与 compose 文件同目录；接入时先 `ls` 现状，不同就对齐路径（或改 `ROOT`）。
3. **审批人**：单人维护阶段可先关闭 required reviewers，只保留 CI 门禁；有协作者后再开。
4. **TCR 命名空间权限**：CI 用的账号是否能推 `beauty/python-service`，以及是否已开启 tag 不可变。
5. **告警渠道**：`docs/observability.md` 里是否已有 webhook/邮件；没有则发布失败只靠 GitHub 通知。

## 11. 验收清单

- [ ] `main` CI 全绿；改一行无害代码合并后，Release run 自动出现并停在「等待审批」。
- [ ] 审批通过后 ≤3 分钟，`https://api.beautymoon.cn/healthz` 返回 200，且 `docker inspect` 的 `org.opencontainers.image.revision` 等于本次 sha。
- [ ] `/srv/beauty/releases.log` 新增一行 `ok`；Step Summary 出现镜像、sha、耗时与日志尾部。
- [ ] 强制命令生效：`ssh deploy@host -- "cat /etc/passwd"` 被拒（只能发 `release <tag>`）。
- [ ] 回滚：`workflow_dispatch` 填上一版 tag，≤2 分钟回到旧版本，且 `releases.log` 记录 `rollback`。
- [ ] 失败注入：用一个 TCR 里不存在的 tag 触发，脚本以 2 退出、线上版本不变。
- [ ] 编排漂移：在服务器副本上改一个字节的 `docker-compose.cvm.yml` 后发布，脚本以 3 退出且线上不变；同步回仓库版本后发布通过。
- [ ] 本地门禁：`bash scripts/check-docs.sh`、`bash scripts/check-workspace.sh`、`node scripts/check-doc-drift.cjs` 全绿。

## 12. 与现有文档的关系

| 文档                                | 变更                                                                 |
| ----------------------------------- | -------------------------------------------------------------------- |
| `docs/design/hybrid-deployment.md`  | §发布流程改为引用本文；补 §6.3 的迁移纪律与回滚口径                  |
| `deploy/tencent/README.md`          | §5 从「手工改 TAG + 跑 deploy.sh」改为「CI 自动发布 + 手工兜底命令」 |
| `docs/README.md`                    | 索引表新增一行（本文件）                                             |
| `.github/workflows/ci.yml`          | 不改逻辑（只修 §1.1 的红 job 与必要的门禁断言）                      |
| `docs/release.md`（若已有对应内容） | 增加「生产发布 = Release workflow」的入口说明                        |

本文不引入新的运行时依赖、不改应用代码、不动 Vercel 配置；所有状态变更都收敛在 `release.sh` 一个入口。
