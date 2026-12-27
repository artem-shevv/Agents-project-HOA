from __future__ import annotations

import os
import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import dotenv_values

ROOT = Path(os.getenv("HOA_ROOT", str(Path(__file__).resolve().parents[2])))
MODEL = "deepseek/deepseek-v4-flash"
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
    workspace: str = field(default_factory=lambda: env("WORKSPACE_ID", "demo-v3"))

    @property
    def workspace_dir(self) -> Path:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", self.workspace):
            raise ValueError("Недопустимый WORKSPACE_ID")
        return self.runtime if self.workspace == "legacy" else self.runtime / "workspaces" / self.workspace

    @property
    def db(self) -> Path:
        return self.workspace_dir / "hoa.sqlite"

    @property
    def adk_db(self) -> Path:
        return self.workspace_dir / "adk.sqlite"


def fallback_pairs(value: str) -> list[tuple[str, str]]:
    pairs = []
    for item in value.split(",") if value.strip() else ():
        provider, _, model = (part.strip() for part in item.partition("|"))
        if not provider or not model or "|" in model:
            raise ValueError("MODEL_FALLBACKS: ожидается список пар провайдер|модель через запятую")
        pairs.append((provider, model))
    return pairs


@dataclass(frozen=True)
class ModelConfig:
    api_key: str = field(repr=False)
    provider: str
    model: str = MODEL
    reasoning_effort: str = ""
    fallbacks: str = ""

    @property
    def routes(self) -> tuple[ModelConfig, ...]:
        pairs = dict.fromkeys([(self.provider, self.model), *fallback_pairs(self.fallbacks)])
        return tuple(replace(self, provider=provider, model=model, fallbacks="") for provider, model in pairs)

    def __post_init__(self):
        if not self.provider.strip():
            raise ValueError("Укажите MODEL_PROVIDER или PROVIDER в локальном .env. Автовыбор провайдера отключён.")

    @property
    def extra_body(self) -> dict:
        options = {
            "provider": {"only": [self.provider], "order": [self.provider], "allow_fallbacks": False},
        }
        if self.reasoning_effort:
            options["reasoning"] = {"effort": self.reasoning_effort}
        return options


def provider_config() -> ModelConfig:
    base = (env("MODEL_API_BASE").strip() or env("BASE_URL").strip() or BASE_URL).rstrip("/")
    parsed = urlsplit(base)
    if parsed.scheme != "https" or parsed.netloc != "polza.ai" or parsed.query or parsed.fragment:
        raise ValueError("MODEL_API_BASE или BASE_URL должен быть https://polza.ai/api/v1")
    if parsed.path != "/api/v1" and not parsed.path.startswith("/dashboard/models/"):
        raise ValueError("Недопустимый endpoint Polza")
    key = env("MODEL_API_KEY").strip() or env("API_KEY").strip()
    if not key:
        raise ValueError("Укажите MODEL_API_KEY или API_KEY в локальном .env")
    return ModelConfig(
        api_key=key,
        model=env("MODEL_NAME").strip() or env("MODEL").strip() or MODEL,
        provider=env("MODEL_PROVIDER", env("PROVIDER")).strip(),
        reasoning_effort=env("REASONING_EFFORT").strip(),
        fallbacks=env("MODEL_FALLBACKS").strip(),
    )
