@echo off
setlocal
cd /d "%~dp0.."
if not exist .env (echo 缺少 .env，请先复制 .env.example 并配置 & exit /b 1)
for /f "usebackq eol=# tokens=1,* delims==" %%A in (".env") do (
  if /i "%%A"=="POSTGRES_USER" set "PGU=%%B"
  if /i "%%A"=="POSTGRES_PASSWORD" set "PGP=%%B"
  if /i "%%A"=="POSTGRES_DB" set "PGD=%%B"
)
if not exist backups mkdir backups
set "STAMP=%DATE:~0,4%%DATE:~5,2%%DATE:~8,2%_%TIME:~0,2%%TIME:~3,2%"
set "STAMP=%STAMP: =0%"
set "TARGET=backups\aiflow_%STAMP%.dump"
docker compose -f deploy/docker-compose.yml exec -T -e PGPASSWORD=%PGP% postgres pg_dump -U %PGU% -d %PGD% -Fc > "%TARGET%"
echo 备份完成: %TARGET%
