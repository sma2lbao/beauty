#!/usr/bin/env bash
# 本地开发一键启动(默认连本机 compose Postgres,无需云依赖):
#   - 九个业务服务 + API 网关 + Vite SPA
#   - 缺 .env 时自动从 .env.example 复制
#   - 启动前把本地数据库(默认 Postgres)迁移到 alembic head(create_all 不给已有表加列)
#   - 统一日志与 Ctrl+C 清理
#
# 用法:
#   scripts/dev.sh              # 启动后端 + API 网关 + web
#   scripts/dev.sh --site       # 额外启动 Next.js 官网(:3000)
#   scripts/dev.sh --no-web     # 只启动 Python 服务
#   scripts/dev.sh --status     # 只检查健康状态
#   scripts/dev.sh --force      # 启动前回收本仓库遗留的旧服务进程(上次异常退出/手动 nohup 起的)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

LOG_DIR="$ROOT/.cache/dev"
mkdir -p "$LOG_DIR"

SERVICES=(
  "account-service|8001|/healthz"
  "agent-orchestrator|8002|/healthz"
  "llm-gateway|8003|/healthz"
  "connector-service|8004|/healthz"
  "workspace-service|8005|/healthz"
  "knowledge-service|8006|/healthz"
  "tool-service|8008|/healthz"
  "eval-service|8009|/healthz"
  "blog-service|8010|/healthz"
  "api-gateway|8007|/api/health"
)

MODE="start"
WITH_WEB=1
WITH_SITE=0
FORCE=0
PIDS=()

for arg in "$@"; do
  case "$arg" in
    --status) MODE="status" ;;
    --no-web) WITH_WEB=0 ;;
    --site) WITH_SITE=1 ;;
    --force|--restart) FORCE=1 ;;
    -h|--help)
      sed -n '2,13p' "$0" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
    *)
      echo "未知参数: $arg" >&2
      exit 2
      ;;
  esac
done

# 受限环境(如 agent sandbox)下把 uv 缓存放仓库内;普通环境不覆盖已有配置
if [ -d "$ROOT/.uv-cache" ] && [ -z "${UV_CACHE_DIR:-}" ]; then
  export UV_CACHE_DIR="$ROOT/.uv-cache"
fi
if [ -d "$ROOT/.uv-python" ] && [ -z "${UV_PYTHON_INSTALL_DIR:-}" ]; then
  export UV_PYTHON_INSTALL_DIR="$ROOT/.uv-python"
fi

# 让回环地址绕过系统代理:服务间调用全走 127.0.0.1,而 Python httpx 的 trust_env
# 会继承系统代理。macOS 上 urllib.getproxies() 只返回系统代理、不返回「绕过代理」
# 列表,于是本机开着 Clash 等代理时,服务之间的请求会被代理转发并返回 502
# (日志表现为 auth.jwks_unavailable / API 网关 502)。只加回环而不覆盖用户已配置
# 的 NO_PROXY;若外部域名也需要代理,自行 export HTTP_PROXY/HTTPS_PROXY
# (httpx 同时读环境变量代理,回环仍由本变量绕过)。
if [ -z "${NO_PROXY:-}" ]; then
  export NO_PROXY="127.0.0.1,localhost,::1"
else
  case ",$NO_PROXY," in
    *",127.0.0.1,"*) ;;
    *) export NO_PROXY="127.0.0.1,localhost,::1,$NO_PROXY" ;;
  esac
fi
export no_proxy="$NO_PROXY"

# 端口探测:lsof 缺失或不可用时回退 curl(探测者只判断"是否被占",不区分占用者);
# 输出 pid 供日志,无 lsof 时输出空串。macOS/Linux 通用。
port_pid() {
  local port="$1"
  if command -v lsof >/dev/null 2>&1; then
    lsof -nP -iTCP:"$port" -sTCP:LISTEN -t 2>/dev/null | head -1 || true
  else
    # 回退:TCP 可连即视为已占用(拿不到 pid,但能避免重复启动)
    if curl -fsS --max-time 1 "http://127.0.0.1:$port/" >/dev/null 2>&1 \
      || nc -z 127.0.0.1 "$port" >/dev/null 2>&1; then
      echo "(lsof 不可用,端口被占)"
    fi
  fi
}

# 回收「本仓库拉起的」遗留服务进程(--force 才用):只认 cwd/可执行文件落在本仓库
# 内的进程;别的项目或 IDE 起的进程一律不动,只提示占用。
reclaim_port() {
  local port="$1" pid cwd exe i
  pid="$(port_pid "$port")"
  case "$pid" in
    ""|*lsof*) return 1 ;;
  esac
  command -v lsof >/dev/null 2>&1 || return 1
  # 归属判定用 lsof 看 cwd / 可执行文件路径:ps 在受限环境(agent 沙箱等)会被拒绝,
  # 而 cwd 落在本仓库内就足以说明是本仓库拉起的服务,不会误杀别的项目。
  cwd="$(lsof -nP -p "$pid" -a -d cwd -Fn 2>/dev/null | sed -n 's/^n//p' | head -1)"
  exe="$(lsof -nP -p "$pid" -a -d txt -Fn 2>/dev/null | sed -n 's/^n//p' | head -1)"
  case "$cwd" in
    "$ROOT"|"$ROOT"/*) ;;
    *) case "$exe" in "$ROOT"/*) ;; *) return 1 ;; esac ;;
  esac
  kill "$pid" 2>/dev/null || return 1
  # uvicorn 优雅关停通常 1s 内退出;超时补 KILL,否则端口仍被占、启动照样被跳过
  for i in $(seq 1 10); do
    kill -0 "$pid" 2>/dev/null || break
    sleep 0.3
  done
  kill -0 "$pid" 2>/dev/null && kill -9 "$pid" 2>/dev/null || true
  echo "  已回收 :$port 上的旧实例(pid $pid)"
  return 0
}

healthy() {
  curl -fsS --max-time 2 "http://127.0.0.1:$1$2" >/dev/null 2>&1
}

web_healthy() {
  curl -fsS --max-time 2 "http://localhost:5173/" >/dev/null 2>&1
}

site_healthy() {
  curl -fsS --max-time 2 "http://localhost:3000/" >/dev/null 2>&1
}

ensure_env() {
  local svc="$1"
  if [ ! -f "$ROOT/services/$svc/.env" ] && [ -f "$ROOT/services/$svc/.env.example" ]; then
    cp "$ROOT/services/$svc/.env.example" "$ROOT/services/$svc/.env"
    echo "  已创建 services/$svc/.env"
  fi
}

wait_health() {
  local name="$1" port="$2" path="$3"
  local i
  for i in $(seq 1 120); do
    if healthy "$port" "$path"; then
      return 0
    fi
    sleep 1
  done
  echo "❌ $name 启动超时(:$port);日志:" >&2
  tail -n 30 "$LOG_DIR/$name.log" >&2 || true
  return 1
}

if [ "$MODE" = "status" ]; then
  failed=0
  for spec in "${SERVICES[@]}"; do
    IFS="|" read -r name port path <<< "$spec"
    if healthy "$port" "$path"; then
      echo "✅ $name  http://127.0.0.1:$port"
    else
      echo "❌ $name  未就绪(:$port)"
      failed=1
    fi
  done
  if web_healthy; then echo "✅ web    http://localhost:5173"; else echo "❌ web    未就绪(:5173)"; failed=1; fi
  if site_healthy; then echo "✅ site   http://localhost:3000"; else echo "ℹ️  site   未启动(可选)"; fi
  exit "$failed"
fi

cleanup() {
  trap - INT TERM EXIT
  if [ ${#PIDS[@]} -gt 0 ]; then
    echo ""
    echo "停止本地开发进程..."
    for pid in "${PIDS[@]}"; do
      # 先温和终止;进程可能已退出(正常或超时被 kill)。
      if kill -0 "$pid" 2>/dev/null; then
        # 杀整个子进程组(负 pid):nx/npx 会派生 uvicorn/vite 子进程,
        # 只杀父进程会留孤儿继续占端口(已知问题:kill nx 父进程不清理子进程)。
        # 后台任务以本 shell 为组长,kill -- -pid 对脚本自启进程有效;
        # 若进程组不可用(非组长)则退化为只杀 pid,再 pkill 兜底。
        kill -- -"$pid" 2>/dev/null || kill "$pid" 2>/dev/null || true
      fi
    done
    # 兜底:只清理本脚本记录过的端口上的 uvicorn/vite/node 孤儿。
    # 不再扫描全部固定端口——那会误杀用户在 800x/5173 上跑的其他进程。
    sleep 1
    for port in $STARTED_PORTS; do
      local orphan
      orphan="$(port_pid "$port")"
      # 空 = 未占用;含「lsof 不可用」= 探测回退模式拿不到 pid,跳过。
      if [ -z "$orphan" ] || [ "${orphan#*lsof}" != "$orphan" ]; then
        continue
      fi
      # 端口仍被占:若是 uvicorn/vite/node(nx run 启动的服务进程),补杀。
      if command -v lsof >/dev/null 2>&1; then
        if lsof -nP -iTCP:"$port" -sTCP:LISTEN 2>/dev/null | grep -qE 'uvicorn|vite|node'; then
          kill "$orphan" 2>/dev/null || true
          echo "  已清理 :$port 残留进程(pid $orphan)"
        fi
      fi
    done
  fi
  wait 2>/dev/null || true
}
trap cleanup INT TERM EXIT

# 启动前把共享 venv 同步到「全 workspace dev 依赖」:
# - nx 的 sync target 底层是根目录 `uv sync`,只装根项目 dev group,会剪掉各服务的 dev 依赖;
# - `uv run`(如 npx nx test/lint <服务>)也会按单项目 dev group 精确同步并剪掉兄弟项目依赖;
# - 测试与 SQLite 覆盖库仍需要 aiosqlite(只声明在各服务 dev group),被剪掉后
#   测试/离线迁移会直接 ModuleNotFoundError;默认 Postgres 路径用主依赖 asyncpg。
# 所以这里显式带 --all-packages --all-groups;检测到 aiosqlite/asyncpg 缺失时也会重新同步。
if [ ! -d "$ROOT/.venv" ] \
  || [ "$ROOT/uv.lock" -nt "$ROOT/.venv" ] \
  || ! "$ROOT/.venv/bin/python" -c "import aiosqlite, asyncpg" >/dev/null 2>&1; then
  echo "▶ 同步共享 venv(全 workspace dev 依赖)…"
  if ! (cd "$ROOT" && npx nx run agent-orchestrator:sync --args="--all-packages --all-groups"); then
    echo "⚠️  uv sync 失败,继续尝试启动(若服务报缺依赖,先手动执行:" >&2
    echo "   npx nx run agent-orchestrator:sync --args=\"--all-packages --all-groups\")" >&2
  fi
fi

# 启动服务前把本地数据库(默认 Postgres)迁移到 alembic head:
# 服务内 AUTO_CREATE_TABLES 的 create_all 只建缺失的表、不会给已有表加列;
# ORM 加列(如 M4a 的 runs.todos)后旧库会持续 500(no such column)。
# 迁移失败直接中止启动,避免带着错结构跑出一堆 500。
if ! bash "$ROOT/scripts/migrate-local.sh"; then
  echo "❌ 本地数据库迁移失败,已中止启动;" >&2
  echo "   先确认 Postgres 已启动:docker compose -f deploy/docker-compose.yml up -d postgres" >&2
  echo "   修复后重试,或 npm run dev:reset(会重置本地 Postgres 库与 SQLite/产物)。" >&2
  exit 1
fi

# --force:先回收上次遗留的服务进程。dev.sh 只记住**本次运行**拉起的 pid,
# 上次异常退出(终端被杀、或手动 nohup 起的服务)会留下占端口却不由本脚本
# 管理的孤儿;之后每次启动都只能「跳过」,页面/日志看着正常,实际跑的是旧代码。
if [ "$FORCE" = "1" ]; then
  for port in 8001 8002 8003 8004 8005 8006 8007 8008 8009 8010 5173; do
    reclaim_port "$port" || true
  done
  if [ "$WITH_SITE" = "1" ]; then reclaim_port 3000 || true; fi
fi

# 本脚本记录已启动的端口(区分"我们启动的"与"外部占用的")。
# 用空格分隔字符串而非关联数组:macOS 自带 bash 3.2 无 declare -A,
# 在 set -e 下会直接中止脚本。
STARTED_PORTS=" "

for spec in "${SERVICES[@]}"; do
  IFS="|" read -r name port path <<< "$spec"
  ensure_env "$name"
  existing="$(port_pid "$port")"
  if [ -n "$existing" ]; then
    case "$STARTED_PORTS" in
      *" $port "*) is_started=1 ;;
      *) is_started=0 ;;
    esac
    if [ "$is_started" = "1" ]; then
      echo "⚠️  $name 的 :$port 是本脚本先前启动的实例,跳过"
    else
      echo "⚠️  $name 端口 :$port 已被外部进程(pid $existing)占用,跳过(不属于本脚本,不会清理;若是本仓库旧实例,用 --force 回收)"
    fi
    continue
  fi
  echo "▶ 启动 $name(:$port)"
  (cd "$ROOT" && npx nx run "$name:serve") > "$LOG_DIR/$name.log" 2>&1 &
  PIDS+=("$!")
  STARTED_PORTS="$STARTED_PORTS$port "
done

if [ "$WITH_WEB" = "1" ]; then
  if [ -n "$(port_pid 5173)" ]; then
    echo "⚠️  web 已在 :5173 运行,跳过"
  else
    echo "▶ 启动 web(:5173)"
    (cd "$ROOT" && npx nx dev @beauty/web) > "$LOG_DIR/web.log" 2>&1 &
    PIDS+=("$!")
    STARTED_PORTS="$STARTED_PORTS5173 "
  fi
fi

if [ "$WITH_SITE" = "1" ]; then
  if [ -n "$(port_pid 3000)" ]; then
    echo "⚠️  site 已在 :3000 运行,跳过"
  else
    echo "▶ 启动 site(:3000)"
    (cd "$ROOT" && npx nx run @beauty/site:dev) > "$LOG_DIR/site.log" 2>&1 &
    PIDS+=("$!")
    STARTED_PORTS="$STARTED_PORTS3000 "
  fi
fi

echo "等待服务就绪(首次启动可能要先 uv sync)…"
failed=0
for spec in "${SERVICES[@]}"; do
  IFS="|" read -r name port path <<< "$spec"
  if ! wait_health "$name" "$port" "$path"; then
    failed=1
  else
    echo "✅ $name :$port"
  fi
done

if [ "$WITH_WEB" = "1" ] && [ -f "$LOG_DIR/web.log" ]; then
  if ! web_healthy; then
    echo "❌ web 启动超时(:5173);日志:" >&2
    tail -n 30 "$LOG_DIR/web.log" >&2 || true
    failed=1
  else
    echo "✅ web http://localhost:5173"
  fi
fi

if [ "$WITH_SITE" = "1" ] && [ -f "$LOG_DIR/site.log" ]; then
  if ! site_healthy; then
    echo "❌ site 启动超时(:3000);日志:" >&2
    tail -n 30 "$LOG_DIR/site.log" >&2 || true
    failed=1
  else
    echo "✅ site http://localhost:3000"
  fi
fi

if [ "$failed" -ne 0 ]; then
  echo "有服务未就绪,请查看 $LOG_DIR/*.log" >&2
  exit 1
fi

echo ""
echo "本地开发已就绪:"
if [ "$WITH_WEB" = "1" ]; then echo "  Web      http://localhost:5173"; fi
if [ "$WITH_SITE" = "1" ]; then echo "  官网     http://localhost:3000"; fi
echo "  API 网关  http://127.0.0.1:8007/api/health"
echo "  日志     $LOG_DIR"
echo "  Ctrl+C 停止本脚本启动的进程"
echo ""

# 任一子进程退出即整体退出
while true; do
  if [ ${#PIDS[@]} -gt 0 ]; then
    for pid in "${PIDS[@]}"; do
      if ! kill -0 "$pid" 2>/dev/null; then
        echo "⚠️  子进程 $pid 已退出,停止其余进程" >&2
        exit 1
      fi
    done
  fi
  sleep 2
done