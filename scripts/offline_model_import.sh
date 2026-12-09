#!/usr/bin/env bash
# 离线现场：把已有 Ollama 模型目录导入 compose 卷，避免联网拉取。
# 用法：bash scripts/offline_model_import.sh [卷名] [模型目录]
#   默认卷名 aiflow_ollama_data，默认模型目录 ~/.ollama/models
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

VOL="${1:-aiflow_ollama_data}"
SRC="${2:-$HOME/.ollama/models}"

if [ ! -d "$SRC/manifests" ] || [ ! -d "$SRC/blobs" ]; then
  echo "[ERROR] 模型目录不合法：$SRC（缺少 manifests 或 blobs）" >&2
  exit 1
fi

echo "导入模型: $SRC -> 卷 $VOL"
docker volume create "$VOL" >/dev/null

SEED="aiflow-model-seed"
docker rm -f "$SEED" >/dev/null 2>&1 || true
docker create --name "$SEED" -v "$VOL:/root/.ollama" ollama/ollama:0.40.3 >/dev/null
docker cp "$SRC/." "$SEED:/root/.ollama/models/"
docker rm "$SEED" >/dev/null

echo "完成。启动后 model-init 检测到模型会自动跳过拉取。"
echo "  docker compose -f deploy/docker-compose.yml up -d"
