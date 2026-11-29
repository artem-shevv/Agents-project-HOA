@echo off
setlocal
cd /d "%~dp0"
if not exist ".env" (
  docker compose --profile tools run --build --rm -it setup
  if errorlevel 1 exit /b 1
)
docker compose up --build -d
if errorlevel 1 exit /b 1
echo Open http://localhost:8501
echo Users: manager / resident. Passwords are in the local .env file.
