import os
from pathlib import Path
import shutil
from threading import Event
from time import monotonic, time

from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.exc import SQLAlchemyError

from app.ai.config import ProviderSettings
from app.ingestion.antivirus import ScanError, signature
from app.ingestion.uploads import MIN_FREE
from app.processing.spool import OUTPUT, directory, bounded_read
from app.processing.worker import StageFailure, log

HEARTBEAT = 5


def parser_state():
    try:
        with directory(OUTPUT) as folder:
            heartbeat = float(bounded_read(folder, "heartbeat", 40))
        return "Ready" if 0 <= time() - heartbeat < 75 else "Unavailable"
    except (OSError, ValueError, StageFailure):
        return "Unavailable"


def observe(settings: ProviderSettings | None):
    try:
        version = signature(monotonic() + 4)
        scanner = ("Ready", {"signature_date": version.published_at.date().isoformat()})
    except ScanError as error:
        scanner = ("Unavailable", {"code": error.code})
    try:
        available = shutil.disk_usage(Path("/storage")).free
        storage = ("Ready" if available >= MIN_FREE else "Low capacity", {"free_bytes": available})
    except OSError:
        storage = ("Unavailable", {})
    if settings:
        provider = ("Configured", {"kind": settings.kind, "model": settings.text_model,
                                    "vision": bool(settings.vision_model),
                                    "billable": settings.billable})
    elif os.getenv("AI_PROVIDER") == "gemini":
        provider = ("Free tier not confirmed", {"kind": "gemini"})
    else:
        provider = ("Not configured", {})
    return {
        "worker": ("Running", {}),
        "scanner": scanner,
        "parser": (parser_state(), {}),
        "provider": provider,
        "storage": storage,
    }


def monitor(engine, stop: Event, settings):
    while not stop.is_set():
        data = observe(settings)
        try:
            with engine.begin() as db:
                db.execute(text("""
                    INSERT INTO runtime_status (component,state,metadata)
                    VALUES (:name,:state,:metadata)
                    ON CONFLICT (component) DO UPDATE
                    SET state=EXCLUDED.state, metadata=EXCLUDED.metadata, observed_at=clock_timestamp()
                """).bindparams(bindparam("metadata", type_=JSONB)), [
                    {"name": name, "state": state, "metadata": metadata}
                    for name, (state, metadata) in data.items()
                ])
        except SQLAlchemyError:
            log("runtime_status_database_unavailable", code="DATABASE_UNAVAILABLE")
        stop.wait(HEARTBEAT)
