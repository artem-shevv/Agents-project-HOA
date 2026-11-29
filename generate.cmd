@echo off
setlocal
cd /d "%~dp0"
docker image inspect hoa-agent:local >nul 2>&1
if errorlevel 1 (
  docker compose build api
  if errorlevel 1 exit /b 1
)
docker compose --profile tools run --rm generator %*
if errorlevel 1 exit /b 1
