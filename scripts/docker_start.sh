#!/usr/bin/env bash
# AIFLOW 一键启动（Docker Compose，Linux/macOS/WSL 终端）
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

if [ ! -f .env ]; then
  echo "缺少 .env：请先复制 .env.example 为 .env 并设置 POSTGRES_PASSWORD"
  exit 1
fi

echo "[1/3] 构建并启动所有服务..."
docker compose --env-file .env -f deploy/docker-compose.yml up -d --build

echo "[2/3] 等待 API 就绪..."
for i in $(seq 1 60); do
  if curl -fsS http://127.0.0.1:8017/health >/dev/null 2>&1; then
    echo "  API 已就绪"
    break
  fi
  sleep 2
done

echo "[3/3] 当前服务状态："
docker compose --env-file .env -f deploy/docker-compose.yml ps
echo ""
echo "Web 界面:   http://localhost:8080"
echo "API 文档:   http://127.0.0.1:8017/docs"
echo "停止服务:   docker compose -f deploy/docker-compose.yml down"
