"""Entry point for the single PostgreSQL worker."""

import signal
from threading import Event, Thread

from app.ai.config import ProviderSettings
from app.ai.transport import Provider
from app.config import database_url
from app.db import connect
from app.processing.analysis import ANALYSIS_PLAN
from app.processing.assistant import assistant_plan
from app.processing.ecb import ECB_PLAN
from app.processing.files import file_plan
from app.processing.status import monitor
from app.processing.setup import setup_plan
from app.processing.manual import manual_plan
from app.processing.worker import run_worker


def main():
    stop = Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    settings = ProviderSettings.load()
    provider = Provider(settings) if settings else None
    engine = connect(database_url())
    diagnostics = Thread(target=monitor, args=(engine, stop, settings), daemon=True)
    diagnostics.start()
    try:
        run_worker(engine, stop, {
            "MANUAL_CAPTURE": manual_plan(provider), "FILE_CAPTURE": file_plan(provider),
            "ASSISTANT": assistant_plan(provider),
            "PURCHASE_SETUP": setup_plan(provider),
            "FX_EXTERNAL": ECB_PLAN,
            "ANALYSIS": ANALYSIS_PLAN,
        })
    finally:
        stop.set()
        diagnostics.join(timeout=5)
        engine.dispose()


if __name__ == "__main__":
    main()
