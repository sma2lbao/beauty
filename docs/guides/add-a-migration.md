# 新增一次数据库迁移

> 最容易踩的坑：测试走 `create_all` 会自动建表，**缺迁移在测试里看不出来、真实库上直接 500**。

## 1. 改模型

改 ORM 模型（`<模块>/models/`）。表结构真源是模型，不是迁移文件。

## 2. 生成迁移

在服务目录内：

```sh
uv run alembic revision --autogenerate -m "<一句话说明>"
```

生成在 `migrations/versions/`。**要读一遍生成的文件**——autogenerate 不认重命名，会把 rename 拆成 drop + add（丢数据）。

## 3. 校验一致性

```sh
uv run alembic check   # 模型与迁移必须一致，不一致退出非 0
```

CI 的 `alembic-check` job 会对 8 个服务各跑一次 `upgrade + check`（真 Postgres），这一步失败说明你的迁移和模型对不上。

## 4. 各服务的规矩

- 每个服务独立库、**独立**的 `*__ALEMBIC_VERSION_TABLE`，别用默认 `alembic_version`；
- 迁移必须可重复执行（幂等）——CI 会对已迁移的库再跑一次；
- 生产 `AUTO_CREATE_TABLES=false`，表结构只由迁移推进。

## 5. 本地应用

```sh
npm run dev:migrate   # 升级到 head（dev 启动前自动执行）
npm run dev:reset     # 或重置 8 个库重来
```

## 6. 刷新生成物

```sh
python scripts/gen-docs.py   # reference/migrations.md 自动更新
```
