"""Create local secrets. Never displays the API key or overwrites an existing .env."""

import argparse
import getpass
import secrets
from pathlib import Path

from dotenv import dotenv_values

from hoa.config import ROOT


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--copy-polza-from", type=Path)
    p.add_argument("--interactive", action="store_true")
    args = p.parse_args()
    target = ROOT / ".env"
    if target.exists():
        print(".env уже существует: сохранён без изменений.")
        return
    key = ""
    if args.copy_polza_from:
        values = dotenv_values(args.copy_polza_from)
        key = values.get("API_KEY") or values.get("OPENAI_API_KEY") or ""
    elif args.interactive:
        key = getpass.getpass("Polza API_KEY (hidden): ").strip()
        if not key:
            raise SystemExit("API_KEY is required; .env was not created")
    manager, resident = secrets.token_urlsafe(12), secrets.token_urlsafe(12)
    lines = [
        "BASE_URL=https://polza.ai/api/v1",
        f"API_KEY={key}",
        "MODEL=deepseek/deepseek-v4-flash",
        "PROVIDER=streamlake/fp8",
        "REASONING_EFFORT=none",
        f"MANAGER_PASSWORD={manager}",
        f"RESIDENT_PASSWORD={resident}",
        f"SESSION_SECRET={secrets.token_urlsafe(48)}",
        f"WORKER_SECRET={secrets.token_urlsafe(48)}",
    ]
    # Exclusive creation prevents clobbering a separately configured key.
    with target.open("x", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")
    print("Local .env created. Passwords: MANAGER_PASSWORD and RESIDENT_PASSWORD in .env.")
    print("Polza API key: " + ("saved" if key else "set API_KEY in .env"))


if __name__ == "__main__":
    main()
