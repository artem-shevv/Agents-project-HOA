#!/bin/sh
set -eu
cd "$(dirname "$0")"
if [ ! -f .env ]; then
  printf 'Create .env from .env.example and set API_KEY plus four local passwords/secrets (>=32 characters).\n'
  exit 1
fi
exec docker compose up --build "$@"
