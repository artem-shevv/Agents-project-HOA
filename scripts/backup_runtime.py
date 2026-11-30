"""Consistent local SQLite backup before the UI/workflow migration; no secret output."""

import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

runtime = Path(os.environ.get("RUNTIME_DIR", "runtime"))
backup = (
    runtime
    / "backups"
    / ("before-update-" + datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S") + ".sqlite")
)
backup.parent.mkdir(parents=True, exist_ok=True)
if not backup.exists():
    with sqlite3.connect(runtime / "hoa.sqlite") as src, sqlite3.connect(backup) as dst:
        src.backup(dst)
with sqlite3.connect(runtime / "hoa.sqlite") as db:
    print(
        "Consistent backup saved. Active model runs:",
        db.execute("SELECT count(*) FROM runs WHERE status='running'").fetchone()[0],
    )
