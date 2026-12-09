#!/usr/bin/env bash
set -e
cd "$(dirname "$0")/.."

export PYTHONPATH=".deps${PYTHONPATH:+:$PYTHONPATH}"
python backend/app/main.py
