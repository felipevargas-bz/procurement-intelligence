from functools import partial

from app.ai.extraction import process
from app.ai.transport import Provider
from app.processing.worker import Context, Plan, Result, Stage


def skip(reason: str, _context: Context, _outputs: dict):
    return Result({"reason": reason}, state="NOT_APPLICABLE")


def manual_plan(provider: Provider | None):
    return Plan((
        Stage("SCAN", "manual-1", partial(skip, "Antivirus does not apply to owner-entered content.")),
        Stage("PARSE", "manual-1", partial(skip, "Original input is already structured or UTF-8 text.")),
        Stage("OCR", "manual-1", partial(skip, "No image pages were supplied.")),
        Stage("EXTRACT", "source-extraction-2", partial(process, provider=provider)),
    ), review=True)
