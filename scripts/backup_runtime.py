"""Consistent local SQLite backup before the UI/workflow migration; no secret output."""

import sqlite3
from datetime import datetime, timezone

from hoa.config import Settings

cfg = Settings()
runtime = cfg.runtime
backup = (
    runtime
    / "backups"
    / ("before-update-" + datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S") + ".sqlite")
)
backup.parent.mkdir(parents=True, exist_ok=True)
if not backup.exists():
    with sqlite3.connect(cfg.db) as src, sqlite3.connect(backup) as dst:
        src.backup(dst)
with sqlite3.connect(cfg.db) as db:
    print(
        "Consistent backup saved. Active model runs:",
        db.execute("SELECT count(*) FROM runs WHERE status='running'").fetchone()[0],
    )
