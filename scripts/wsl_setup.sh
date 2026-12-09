#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
echo "== AIFLOW WSL setup =="

if ! command -v python3 >/dev/null; then echo "缺少 python3"; exit 1; fi
if ! command -v ollama >/dev/null; then echo "缺少 ollama，请先安装：curl -fsSL https://ollama.com/install.sh | sh"; exit 1; fi

if [ ! -x .venv-wsl/bin/python ]; then
  python3 -m venv .venv-wsl
fi
.venv-wsl/bin/pip install -q --upgrade pip
.venv-wsl/bin/pip install -q \
  fastapi==0.115.6 uvicorn==0.34.0 python-multipart==0.0.20 pydantic==2.10.4 \
  openpyxl==3.1.5 sqlalchemy==2.0.36 httpx==0.28.1 pytest==8.3.4 \
  pymupdf==1.24.14 pdfplumber==0.11.5 pillow==11.1.0

# 扫描件 OCR：默认用系统 tesseract + chi_sim 中文包
if ! command -v tesseract >/dev/null; then
  echo "提示：缺少 tesseract，扫描件 PDF 将无法解析。安装：sudo apt install -y tesseract-ocr tesseract-ocr-chi-sim"
elif ! tesseract --list-langs 2>/dev/null | grep -q chi_sim; then
  echo "提示：缺少中文语言包，安装：sudo apt install -y tesseract-ocr-chi-sim"
fi

# 本地模型：默认 qwen2.5:3b（CPU 可跑），缺失时提示用户自行拉取（不强制联网）
if ! ollama list 2>/dev/null | grep -q "qwen2.5:3b"; then
  echo "提示：本地缺少 qwen2.5:3b，如需 LLM 冷启动请执行：ollama pull qwen2.5:3b"
fi

echo "setup 完成：bash scripts/wsl_start.sh 启动服务"
