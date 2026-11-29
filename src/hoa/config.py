from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import dotenv_values

ROOT = Path(os.getenv("HOA_ROOT", str(Path(__file__).resolve().parents[2])))
MODEL = "deepseek/deepseek-v4-flash"
PROVIDER = "streamlake/fp8"
BASE_URL = "https://polza.ai/api/v1"
EMBEDDING_MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"


def env(name: str, default: str = "") -> str:
    local = dotenv_values(ROOT / ".env")
    return str(local[name] or "") if name in local else os.getenv(name, default)


@dataclass(frozen=True)
class Settings:
    runtime: Path = field(default_factory=lambda: Path(env("RUNTIME_DIR", str(ROOT / "runtime"))))
    dataset: Path = field(default_factory=lambda: Path(env("DATASET_DIR", str(ROOT / "demo" / "public"))))
    qdrant_url: str = field(default_factory=lambda: env("QDRANT_URL", "http://localhost:6333"))
    secret: str = field(default_factory=lambda: env("SESSION_SECRET"), repr=False)
    worker_secret: str = field(default_factory=lambda: env("WORKER_SECRET"), repr=False)

    @property
    def db(self) -> Path:
        return self.runtime / "hoa.sqlite"


def provider_config() -> tuple[str, dict]:
    base = env("BASE_URL", BASE_URL).rstrip("/")
    parsed = urlsplit(base)
    if parsed.scheme != "https" or parsed.netloc != "polza.ai" or parsed.query or parsed.fragment:
        raise ValueError("BASE_URL должен быть https://polza.ai/api/v1")
    if parsed.path != "/api/v1" and not parsed.path.startswith("/dashboard/models/"):
        raise ValueError("Недопустимый endpoint Polza")
    if env("MODEL", MODEL) != MODEL or env("PROVIDER", PROVIDER) != PROVIDER:
        raise ValueError("Разрешены только DeepSeek V4 Flash и streamlake/fp8")
    key = env("API_KEY")
    if not key:
        raise ValueError("Укажите API_KEY в локальном .env")
    effort = env("REASONING_EFFORT", "none") or "none"
    if effort not in {"none", "high", "xhigh"}:
        raise ValueError("Неизвестный REASONING_EFFORT")
    return key, {
        "provider": {"only": [PROVIDER], "order": [PROVIDER], "allow_fallbacks": False},
        "reasoning": {"effort": effort},
    }
