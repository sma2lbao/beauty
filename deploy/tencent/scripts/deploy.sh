#!/usr/bin/env bash
# 拉取镜像并启动全部服务；等待 api-gateway 健康后打印状态。
set -euo pipefail

cd "$(dirname "$0")/.."
COMPOSE=(docker compose -f docker-compose.cvm.yml --env-file env/platform.env --env-file release.env)

# 日志外送（可选）：env/alloy.env 存在才启用 logs profile（SOPS 渲染产物，
# 见 docs/operations/grafana-cloud-logs.md）。缺凭据时不启动 Alloy。
COMPOSE_RUN=("${COMPOSE[@]}")
if [[ -f env/alloy.env ]]; then
  COMPOSE_RUN+=(--profile logs)
fi

if [[ ! -f env/platform.env ]]; then
  echo "缺少 env/platform.env：先跑 scripts/split-deploy-env.sh 生成分层配置" >&2
  exit 1
fi
if [[ ! -f release.env ]] || ! grep -qE '^IMAGE=.+' release.env; then
  echo "缺少 release.env 的 IMAGE：正常发布由 release.sh 写入；人工发布先按 release.env.example 创建" >&2
  exit 1
fi

"${COMPOSE_RUN[@]}" pull
"${COMPOSE_RUN[@]}" up -d --remove-orphans

echo "等待 api-gateway 健康（最多 120s）…"
for _ in $(seq 1 60); do
  if curl -fsS --max-time 2 http://127.0.0.1:8007/healthz >/dev/null 2>&1; then
    "${COMPOSE_RUN[@]}" ps
    host="$(grep -E '^API_HOST=' env/platform.env | cut -d= -f2-)"
    echo "OK：https://${host} 就绪（证书由 Caddy 自动申请）"
    exit 0
  fi
  sleep 2
done

echo "api-gateway 未在 120s 内健康，最近日志：" >&2
"${COMPOSE[@]}" ps >&2
"${COMPOSE[@]}" logs --tail=80 api-gateway caddy >&2
exit 1
