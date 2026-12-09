@echo off
cd /d "%~dp0.."
set PYTHONPATH=.deps
python backend/app/main.py
