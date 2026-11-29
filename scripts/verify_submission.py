"""Inspect the Git index for real local secrets and unwanted runtime files."""

import re
import subprocess
from pathlib import Path

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]


def git(*args):
    result = subprocess.run(
        ["git", "-c", f"safe.directory={ROOT.as_posix()}", *args], cwd=ROOT, capture_output=True, check=True
    )
    return result.stdout


def main():
    paths = [
        p
        for p in git("diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z").decode().split("\0")
        if p
    ]
    values = dotenv_values(ROOT / ".env")
    secrets = [
        str(v).encode()
        for k, v in values.items()
        if v
        and k
        in {
            "API_KEY",
            "OPENAI_API_KEY",
            "MANAGER_PASSWORD",
            "RESIDENT_PASSWORD",
            "SESSION_SECRET",
            "WORKER_SECRET",
        }
    ]
    bad = []
    for path in paths:
        if path.startswith(("runtime/", "generated/", ".venv/")) or path == ".env" or "oracle" in path:
            bad.append(path)
            continue
        content = git("show", ":" + path)
        if any(secret in content for secret in secrets) or re.search(
            rb"(?:sk-[A-Za-z0-9_-]{24,}|gh[pousr]_[A-Za-z0-9_]{30,})", content
        ):
            bad.append(path)
    if bad:
        raise SystemExit("Публикация запрещена; проверьте файлы: " + ", ".join(bad))
    print(f"Secret/runtime/oracle scan: PASS ({len(paths)} staged files)")


if __name__ == "__main__":
    main()
