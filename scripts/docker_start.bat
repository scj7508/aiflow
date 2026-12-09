@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0.."

if not exist .env (echo 缺少 .env：请先复制 .env.example 为 .env 并设置 POSTGRES_PASSWORD & exit /b 1)

echo [1/3] Building and starting all services...
docker compose --env-file .env -f deploy/docker-compose.yml up -d --build
if errorlevel 1 goto :fail

echo [2/3] Waiting for API...
powershell -NoProfile -Command "$ok=$false; for($i=0;$i -lt 60;$i++){ try { $r=Invoke-WebRequest -Uri 'http://127.0.0.1:8017/health' -UseBasicParsing -TimeoutSec 2; if($r.StatusCode -eq 200){$ok=$true;break} } catch {}; Start-Sleep -Seconds 2 }; if(-not $ok){exit 1}"
if errorlevel 1 goto :fail

echo [3/3] Service status:
docker compose --env-file .env -f deploy/docker-compose.yml ps
echo.
echo Web UI:   http://localhost:8080
echo API docs: http://127.0.0.1:8017/docs
echo Stop:     docker compose -f deploy/docker-compose.yml down
exit /b 0

:fail
echo.
echo [ERROR] Startup failed. Make sure Docker Desktop is running.
exit /b 1
