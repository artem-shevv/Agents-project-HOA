@echo off
setlocal
cd /d "%~dp0"
docker image inspect hoa-agent:local >nul 2>&1
if errorlevel 1 goto build
if "%~1"=="--build" goto build
goto configured
:build
docker compose build api
if errorlevel 1 exit /b 1
:configured
if not exist ".env" (
  docker compose --profile tools run --rm -it setup
  if errorlevel 1 exit /b 1
)
docker compose up -d --no-build --remove-orphans
if errorlevel 1 exit /b 1
echo Open http://localhost:8501
echo Users: manager / resident. Passwords are in the local .env file.
