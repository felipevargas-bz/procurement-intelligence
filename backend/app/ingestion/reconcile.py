"""Reconcile older generated files after interrupted quarantine writes."""

from time import time
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.ingestion.uploads import QUARANTINE, sync_directory

GRACE = 24 * 3600


def reconcile(engine: Engine, *, apply: bool = False, now: float | None = None):
    cutoff = (time() if now is None else now) - GRACE
    if not QUARANTINE.is_dir():
        return {"orphans": 0, "removed": 0}
    found = removed = 0
    with engine.connect() as db:
        for path in QUARANTINE.iterdir():
            if path.is_symlink() or not path.is_file() or path.stat().st_mtime >= cutoff:
                continue
            if path.name.startswith(".staged-"):
                generated = len(path.name.removeprefix(".staged-")) == 8
            elif path.suffix == ".file":
                try:
                    key = UUID(path.stem)
                except ValueError:
                    continue
                generated = str(key) == path.stem and db.execute(text("""
                    SELECT 1 FROM source_revisions WHERE storage_key = :key
                """), {"key": key}).scalar() is None
            else:
                continue
            if generated:
                found += 1
                if apply:
                    path.unlink(missing_ok=True)
                    removed += 1
        if removed:
            sync_directory()
    return {"orphans": found, "removed": removed}
