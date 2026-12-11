"""Fixed, bounded official ECB EUR/USD reference-rate feed."""

from asyncio import run, timeout
from datetime import date, datetime, timedelta, timezone
from functools import partial
from hashlib import sha256
from uuid import uuid4
from xml.etree import ElementTree
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import text

from app.audit.events import record
from app.domain.fx import rate_decimal
from app.processing.worker import Context, Plan, Result, Stage, StageFailure

URL = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml"
NAMESPACE = {"e": "http://www.ecb.int/vocabulary/2002-08-01/eurofxref"}
MAX_BYTES = 128 * 1024


def parse_rates(data: bytes, retrieved: datetime):
    try:
        xml = data.decode("utf-8")
        if len(data) > MAX_BYTES or "<!DOCTYPE" in xml.upper() or "<!ENTITY" in xml.upper():
            raise ValueError
        root = ElementTree.fromstring(xml)
        daily = root.findall("./e:Cube/e:Cube", NAMESPACE)
        if len(daily) != 1:
            raise ValueError
        publication = date.fromisoformat(daily[0].attrib["time"])
        current = retrieved.astimezone(ZoneInfo("Europe/Berlin")).date()
        if not current - timedelta(days=7) <= publication <= current:
            raise StageFailure("FX_STALE")
        usd = daily[0].findall("./e:Cube[@currency='USD']", NAMESPACE)
        if len(usd) != 1:
            raise ValueError
        literal = usd[0].attrib["rate"]
        rate_decimal(literal)
    except (UnicodeError, ElementTree.ParseError, ValueError, KeyError):
        raise StageFailure("FX_INVALID_RESPONSE") from None
    return {"base": "EUR", "quote": "USD", "rate": literal, "effective": publication,
            "note": "ECB euro reference rate. Published for information.", "url": URL,
            "hash": sha256(data).hexdigest(), "recorded": retrieved}


async def fetch_bytes(url, transport=None):
    try:
        async with timeout(10), httpx.AsyncClient(
            timeout=httpx.Timeout(8, connect=4), trust_env=False, follow_redirects=False, transport=transport,
        ) as client:
            async with client.stream("GET", url, headers={"Accept-Encoding": "identity"}) as response:
                if response.status_code != 200 or response.url != httpx.URL(url):
                    raise StageFailure("FX_UNAVAILABLE", transient=True)
                if response.headers.get("content-encoding", "identity") != "identity":
                    raise StageFailure("FX_INVALID_RESPONSE")
                data = bytearray()
                async for chunk in response.aiter_raw(chunk_size=4096):
                    if len(data) + len(chunk) > MAX_BYTES:
                        raise StageFailure("FX_INVALID_RESPONSE")
                    data.extend(chunk)
    except (TimeoutError, httpx.HTTPError):
        raise StageFailure("FX_UNAVAILABLE", transient=True) from None
    return bytes(data)


async def fetch(transport=None):
    return parse_rates(await fetch_bytes(URL, transport), datetime.now(timezone.utc))


def write_snapshot(db, context, identifier, rate):
    case = db.execute(text("SELECT owner_id FROM cases WHERE id=:id"), {"id": context.lease.case_id}).scalar_one()
    db.execute(text("""
        INSERT INTO fx_snapshots (id, case_id, run_id, actor_id, mode, base_currency, quote_currency,
            rate, effective_date, source_note, source_url, response_hash, recorded_at)
        VALUES (:id, :case, :run, :actor, 'EXTERNAL', :base, :quote, :rate, :effective, :note, :url, :hash, :recorded)
    """), rate | {"id": identifier, "case": context.lease.case_id, "run": context.lease.run_id, "actor": case})
    record(db, "FX_SNAPSHOT_CREATED", actor_id=case, case_id=context.lease.case_id, resource_id=identifier,
           run_id=context.lease.run_id, request_id=context.lease.request_id, metadata={"mode": "EXTERNAL"})


def stage(context: Context, _outputs: dict):
    if context.lease.payload.get("provider") == "TRM":
        from app.processing.trm import fetch as fetch_trm
        rate = run(fetch_trm())
    else:
        rate = run(fetch())
    identity = uuid4()
    return Result({"result_ref": str(identity)}, partial(write_snapshot, context=context, identifier=identity, rate=rate))


ECB_PLAN = Plan((Stage("ECB_FETCH", "ecb-1", stage),))
