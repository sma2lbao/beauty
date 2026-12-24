# syntax=docker/dockerfile:1
# 执行沙箱镜像:git + Python + Node + 常用 CLI 与编译工具链。
#
# 沙箱里跑的是 agent 的代码工作负载(control-plane checkout 的 git init/fetch/checkout、
# 后续 diff/commit、依赖安装与测试),所以 git 与工具链必须在沙箱镜像内,不能只靠
# 控制面。构建(仓库根):
#   docker build --platform linux/amd64 -f deploy/docker/sandbox.Dockerfile \
#     -t krccr.ccs.tencentyun.com/beauty/sandbox:1 .
# 发布由 Release workflow 推送(:1 与 :<sha7>);sandboxd 节点需先 docker pull,
# 并把镜像加入 SANDBOXD_IMAGES(见 labs/sandboxd/README.md)。

# ── Node 运行时:只取 node/npm/npx/corepack ───────────────────────────────
FROM node:22-bookworm-slim AS node

# ── 运行阶段 ─────────────────────────────────────────────────────────────
FROM python:3.11-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DEBIAN_FRONTEND=noninteractive

# git:仓库操作;build-essential/pkg-config/头文件:编译原生依赖;
# jq/ripgrep/curl/wget/unzip/zip/less/procps:agent 日常命令行工具。
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      git \
      ca-certificates \
      curl \
      wget \
      openssh-client \
      jq \
      ripgrep \
      unzip \
      zip \
      build-essential \
      pkg-config \
      libstdc++6 \
      libssl-dev \
      libffi-dev \
      less \
      procps \
 && rm -rf /var/lib/apt/lists/*

# Node.js / npm / npx / corepack
COPY --from=node /usr/local/bin /usr/local/bin
COPY --from=node /usr/local/lib/node_modules /usr/local/lib/node_modules

# uv(与 Python 服务镜像同版本)
COPY --from=ghcr.io/astral-sh/uv:0.11.26 /uv /usr/local/bin/uv

# pnpm 走 corepack 预置;safe.directory 避免挂载工作区 uid 与容器不一致时 git 拒绝操作。
RUN corepack enable \
 && npm install -g pnpm@9 \
 && git config --system --add safe.directory '*' \
 && mkdir -p /workspace

WORKDIR /workspace

CMD ["sleep", "infinity"]
