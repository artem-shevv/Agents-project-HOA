#!/bin/sh
set -eu
cd "$(dirname "$0")"
if [ ! -f .env ]; then
  printf 'Create .env from .env.example and set API_KEY plus four local passwords/secrets (>=32 characters).\n'
  exit 1
fi
if [ "${1:-}" = "--build" ]; then
  docker compose build api
  shift
elif ! docker image inspect hoa-agent:local >/dev/null 2>&1; then
  docker compose build api
fi
exec docker compose up --no-build --remove-orphans "$@"
