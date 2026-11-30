@echo off
setlocal
cd /d "%~dp0"
if not exist ".env" (
  echo Run start.cmd first to configure the project.
  exit /b 1
)
docker compose --profile tools run --rm --entrypoint python setup -m hoa.demo
if errorlevel 1 exit /b 1
call start.cmd
