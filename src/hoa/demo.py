"""Select a fresh demonstration workspace explicitly; never deletes old data or calls the model."""

from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from dotenv import set_key

from hoa.config import ROOT


def new_workspace(env_path: Path) -> str:
    if not env_path.is_file():
        raise ValueError("Сначала запустите start.cmd для настройки окружения")
    name = "review-" + datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-") + uuid4().hex[:6]
    set_key(str(env_path), "WORKSPACE_ID", name, quote_mode="never")
    return name


def main():
    name = new_workspace(ROOT / ".env")
    print("New empty review workspace:", name)
    print("Existing data is preserved. No model requests were sent.")


if __name__ == "__main__":
    main()
