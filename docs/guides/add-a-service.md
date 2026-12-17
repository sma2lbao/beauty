# 新增一个 Python 服务

> 照着做即可。涉及 6 个必须同步的位置——漏一个，CI 就会在某个 job 上红。
> 相关契约见 [architecture.md](../architecture.md) §3（服务与职责）、[reference/api-endpoints.md](../reference/api-endpoints.md)。

## 0. 前置判断

先确认这件事**真的需要新服务**：新服务 = 新的部署单元 + 新的数据库 + 新的进程。如果你只是要加一组能力，先看能不能放进现有服务（`docs/contracts/` 里每个机制都写清了归属）。

## 1. 生成项目骨架

```sh
npx nx g @nxlv/python:uv-project <项目名> \
  --projectType=application \
  --directory=services/<目录名> \
  --moduleName=<python模块名> \
  --pyenvPythonVersion=3.12 \
  --no-interactive
```

## 2. 登记到 uv workspace（漏了会 `uv sync` 失败）

根 `pyproject.toml` 有三处要加，**都是显式清单，不能用 glob**：

1. `[project].dependencies` 加项目名；
2. `[tool.uv.workspace].members` 加路径；
3. `[tool.uv.sources]` 加对应条目。

然后同步：

```sh
npx nx run <项目名>:sync
```

## 3. 接 service_kit（不要手写 create_app）

`main.py` 用 `common.service_kit.create_service_app()`，传入 `routers`、`state` 与 `lifespan`。统一装配顺序（错误处理 → 中间件 → 请求上下文 → 路由）由 kit 保证，服务只声明差异。

探针两个端点必须有：`/healthz`（存活）与 `/readyz`（依赖就绪）。

## 4. 数据库与迁移

- 在 `deploy/postgres/initdb/01-create-databases.sql` 加 `CREATE DATABASE beauty_<name>;`（当前 8 个库，加完就是 9 个）；
- 服务内配 `migrations/`，`env.py` 用 `common.alembic_kit`；
- 每个服务用**独立**的 `*__ALEMBIC_VERSION_TABLE`，别和其他服务共用默认表名；
- 迁移写法见 [add-a-migration.md](./add-a-migration.md)。

## 5. 同步这 6 处（逐个核对）

| 位置                                      | 要改什么                                                                                                                                                           | 不改的后果                 |
| ----------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------ | -------------------------- |
| `scripts/dev.sh` 的 `SERVICES`            | 加一行 `<名>                                                                                                                                                       | <端口>                     | /healthz` | 本地 `npm run dev` 起不来；`check-doc-drift` 报端口不一致 |
| `scripts/dev.sh` 端口段                   | 选一个未占用端口                                                                                                                                                   | 同上                       |
| `.github/workflows/ci.yml`                | 有迁移的服务在 `alembic-check` 的 `ALEMBIC_SERVICES` 加一行 `<名>:<前缀>__DATABASE_URL`（`python-lint`/`python-test` 矩阵由 uv members 自动覆盖，无需改 workflow） | CI 不检查你的迁移          |
| `deploy/docker/python-service.Dockerfile` | `SERVICE` 的 case 分支加一项                                                                                                                                       | 镜像起不来                 |
| `deploy/docker-compose.yml`               | 加服务定义 + 健康检查                                                                                                                                              | 本地全栈编排缺服务         |
| `AGENTS.md` 项目结构表                    | 加一行（路径/项目名/类型/技术栈）                                                                                                                                  | `check-doc-drift` 报缺服务 |

## 6. 刷新生成物

```sh
python scripts/gen-docs.py
python scripts/check-env-examples.py   # 校验 .env.example 与 Settings 字段对齐
```

`reference/api-endpoints.md`、`reference/config-catalog.md`、`reference/migrations.md` 会自动带上新服务。**不要手改这三份**。

## 7. 验证

```sh
npx nx lint <项目名>
npx nx format <项目名>
npx nx test <项目名>
gh workflow run ci.yml   # 或等 PR 的 CI
bash scripts/check-docs.sh
```
