#!/usr/bin/env bash
# 一次性迁移作业：8 个库按依赖顺序 alembic upgrade head（幂等，可重复执行）。
set -euo pipefail

cd "$(dirname "$0")/.."
COMPOSE=(docker compose -f docker-compose.cvm.yml --env-file env/platform.env --env-file release.env)

if [[ ! -f env/platform.env ]]; then
  echo "缺少 env/platform.env：先跑 scripts/split-deploy-env.sh 生成分层配置" >&2
  exit 1
fi
if [[ ! -f release.env ]] || ! grep -qE '^IMAGE=.+' release.env; then
  echo "缺少 release.env 的 IMAGE：正常发布由 release.sh 写入；人工发布先按 release.env.example 创建" >&2
  exit 1
fi

"${COMPOSE[@]}" run --rm migrate
