#!/usr/bin/env bash
# PostgreSQL 冷备份：pg_dump 自定义格式，输出 backups/aiflow_<时间戳>.dump
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
if [ -f .env ]; then
  set -a
  # shellcheck disable=SC1091
  source .env
  set +a
fi
: "${POSTGRES_USER:=aiflow}"
: "${POSTGRES_DB:=aiflow}"
OUT="${1:-$ROOT/backups}"
mkdir -p "$OUT"
STAMP="$(date +%Y%m%d_%H%M%S)"
TARGET="$OUT/aiflow_${STAMP}.dump"
docker compose -f deploy/docker-compose.yml exec -T \
  -e PGPASSWORD="${POSTGRES_PASSWORD:-aiflow}" postgres \
  pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc > "$TARGET"
echo "备份完成: $TARGET"
