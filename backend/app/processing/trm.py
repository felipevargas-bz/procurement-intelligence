"""Read the official USD/COP TRM valid on the Colombian calendar date."""

from datetime import datetime, timezone
from hashlib import sha256
import json
from zoneinfo import ZoneInfo

from app.domain.fx import rate_decimal
from app.processing.ecb import fetch_bytes
from app.processing.worker import StageFailure

URL = "https://www.datos.gov.co/resource/32sa-8pi3.json"
QUERY = "?%24limit=10&%24order=vigenciadesde%20DESC"


def parse_trm(data: bytes, retrieved: datetime):
    today = retrieved.astimezone(ZoneInfo("America/Bogota")).date()
    try:
        rows = json.loads(data)
        if not isinstance(rows, list) or len(rows) > 10:
            raise ValueError
        matches = set()
        for row in rows:
            starts = datetime.fromisoformat(row["vigenciadesde"]).date()
            ends = datetime.fromisoformat(row["vigenciahasta"]).date()
            if starts <= today <= ends:
                if row["unidad"] != "COP":
                    raise ValueError
                rate_decimal(row["valor"])
                matches.add((starts, row["valor"]))
        if not matches:
            raise StageFailure("FX_STALE")
        if len(matches) != 1:
            raise ValueError
        effective, rate = matches.pop()
    except (ValueError, TypeError, KeyError):
        raise StageFailure("FX_INVALID_RESPONSE") from None
    return {"base": "USD", "quote": "COP", "rate": rate, "effective": effective,
            "note": "Official Colombian TRM, Superintendencia Financiera de Colombia.", "url": URL,
            "hash": sha256(data).hexdigest(), "recorded": retrieved}


async def fetch(transport=None):
    return parse_trm(await fetch_bytes(URL + QUERY, transport), datetime.now(timezone.utc))
