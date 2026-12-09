#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
PY="$ROOT/.venv-wsl/bin/python"

if [ ! -x "$PY" ]; then
  echo "未找到 WSL 虚拟环境，请先运行：bash scripts/wsl_setup.sh"
  exit 1
fi

if ! curl -s -m 2 http://127.0.0.1:11434/api/tags >/dev/null 2>&1; then
  echo "本地 Ollama 未运行。请在另一个终端执行：ollama serve"
  echo "（LLM 冷启动需要它；仅规则模式可继续，但建议先启动）"
fi

echo "AIFLOW API 启动于 http://127.0.0.1:8017 （接口文档 /docs）"
exec "$PY" backend/app/main.py
