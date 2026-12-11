from datetime import datetime, timedelta, timezone
from functools import partial
from hashlib import sha256
from uuid import UUID, uuid4

from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Connection

from app.ai.extraction import process
from app.ingestion.source_names import source_title
from app.ai.transport import Provider
from app.ingestion import antivirus
from app.processing import spool
from app.processing.worker import Context, Plan, Result, Stage, StageFailure


def disposition(db: Connection, source_id: UUID, revision: int, state: str, metadata: dict):
    db.execute(text("""
        UPDATE source_revisions SET scan_state = :state, scan_metadata = :metadata
        WHERE source_id = :id AND number = :revision
    """).bindparams(bindparam("metadata", type_=JSONB)),
        {"state": state, "metadata": metadata, "id": source_id, "revision": revision})


def inspect(context: Context, _outputs: dict):
    lease = context.lease
    revision = lease.payload["source_revision"]
    with context.engine.connect() as db:
        item = db.execute(text("""
            SELECT r.storage_key, r.content_hash, r.size_bytes
            FROM source_revisions r JOIN sources s ON s.id = r.source_id
            WHERE r.source_id = :id AND r.number = :revision AND s.case_id = :case_id AND s.kind = 'FILE'
        """), {"id": lease.source_id, "revision": revision, "case_id": lease.case_id}).mappings().first()
    if item is None or item.storage_key is None:
        raise StageFailure("ARTIFACT_MISSING")
    write = partial(disposition, source_id=lease.source_id, revision=revision)
    context.ensure_active()
    try:
        clean, signature = antivirus.scan(item.storage_key, item.content_hash, item.size_bytes)
    except antivirus.ScanError as failure:
        transient = failure.code in {"SCAN_UNAVAILABLE", "SCAN_SIGNATURES_STALE", "SCAN_INCONCLUSIVE"}
        raise StageFailure(failure.code, transient=transient,
                           write=partial(write, state="BLOCKED", metadata={"code": failure.code})) from None
    metadata = signature.metadata() | {
        "content_hash": item.content_hash, "policy": "clamav-1", "scanned_at": datetime.now(timezone.utc).isoformat(),
    }
    if not clean:
        raise StageFailure("MALWARE_DETECTED", quarantined=True,
                           write=partial(write, state="QUARANTINED", metadata=metadata))
    return Result(metadata, write=partial(write, state="CLEAN", metadata=metadata))


def fresh_scan(output: dict) -> bool:
    now = datetime.now(timezone.utc)
    try:
        timestamps = [datetime.fromisoformat(output[key]) for key in ("scanned_at", "published_at")]
        return output["policy"] == "clamav-1" and all(
            now - timedelta(hours=24) <= value <= now + timedelta(minutes=5) for value in timestamps
        )
    except (KeyError, ValueError, TypeError):
        return False


def scan_checkpoint(_context: Context, output: dict):
    return fresh_scan(output)


def record_artifact(
    db: Connection, context: Context, revision: int, artifact_id: UUID,
    input_hash: str, content: bytes, text_hash: str, pages: list[dict],
):
    db.execute(text("""
        INSERT INTO document_artifacts (id, run_id, source_id, source_revision, parser_version, input_hash,
            text_hash, normalized_text, pages)
        VALUES (:id, :run_id, :source, :revision, :version, :input_hash, :text_hash, :text, :pages)
    """).bindparams(bindparam("pages", type_=JSONB)), {
        "id": artifact_id, "run_id": context.lease.run_id, "source": context.lease.source_id,
        "revision": revision, "version": spool.VERSION, "input_hash": input_hash,
        "text_hash": text_hash, "text": content, "pages": pages,
    })
    if context.lease.payload.get("derive_label"):
        name = source_title(content[:32000].decode("utf-8", errors="ignore"))
        if name:
            db.execute(text("""
                UPDATE sources SET label=:name
                WHERE id=:id AND case_id=:case AND current_revision=:revision
            """), {"name": name, "id": context.lease.source_id, "case": context.lease.case_id, "revision": revision})


def parse(context: Context, previous: dict):
    lease = context.lease
    revision = lease.payload["source_revision"]
    scan_metadata = previous["SCAN"]
    with context.engine.connect() as db:
        item = db.execute(text("""
            SELECT r.storage_key, r.content_hash, r.size_bytes, r.media_type, r.scan_state
            FROM source_revisions r JOIN sources s ON s.id = r.source_id
            WHERE r.source_id = :id AND r.number = :revision AND s.case_id = :case_id AND s.kind = 'FILE'
        """), {"id": lease.source_id, "revision": revision, "case_id": lease.case_id}).mappings().first()
    if item is None or item.storage_key is None:
        raise StageFailure("ARTIFACT_MISSING")
    if item.scan_state != "CLEAN" or scan_metadata.get("content_hash") != item.content_hash or not fresh_scan(scan_metadata):
        raise StageFailure("SCAN_REQUIRED", retryable=True)
    metadata = {"run_id": str(lease.run_id), "generation": lease.generation, "media_type": item.media_type,
                "size_bytes": item.size_bytes, "input_hash": item.content_hash}
    with context.engine.connect() as db:
        existing = db.execute(text("""
            SELECT d.normalized_text, d.text_hash, d.pages FROM document_artifacts d
            JOIN sources s ON s.id=d.source_id AND s.case_id=:case
            JOIN source_revisions r ON r.source_id=d.source_id AND r.number=d.source_revision
            WHERE d.input_hash=:hash AND d.parser_version=:version AND r.scan_state='CLEAN'
            ORDER BY d.created_at DESC LIMIT 1
        """), {"case": lease.case_id, "hash": item.content_hash, "version": spool.VERSION}).mappings().first()
    reused = existing is not None and intact(existing)
    if reused:
        try:
            with spool.open_artifact(item.storage_key) as original:
                payload = original.read(spool.MAX_FILE + 1)
        except OSError:
            raise StageFailure("ARTIFACT_MISSING") from None
        if len(payload) != item.size_bytes or sha256(payload).hexdigest() != item.content_hash:
            raise StageFailure("ARTIFACT_INVALID")
        content, text_hash, pages = existing.normalized_text, existing.text_hash, existing.pages
    else:
        content, text_hash, pages = spool.exchange(context, item.storage_key, metadata)
    artifact_id = uuid4()
    return Result(
        {"artifact_id": str(artifact_id), "input_hash": item.content_hash, "text_hash": text_hash,
         "page_count": len(pages), "reused": reused, "unreadable": sum(page["method"] == "UNREADABLE" for page in pages)},
        partial(record_artifact, context=context, revision=revision, artifact_id=artifact_id,
                input_hash=item.content_hash, content=content, text_hash=text_hash, pages=pages),
    )


def parser_checkpoint(context: Context, output: dict):
    try:
        artifact_id = UUID(output["artifact_id"])
        with context.engine.connect() as db:
            item = db.execute(text("""
                SELECT input_hash, text_hash, normalized_text, pages FROM document_artifacts
                WHERE id = :id AND run_id = :run AND source_id = :source AND parser_version = :version
            """), {"id": artifact_id, "run": context.lease.run_id, "source": context.lease.source_id,
                   "version": spool.VERSION}).mappings().first()
        if item is None or item.input_hash != output["input_hash"] or item.text_hash != output["text_hash"]:
            return False
        return intact(item)
    except (KeyError, ValueError, OSError, StageFailure):
        return False


def intact(item):
    try:
        if sha256(item.normalized_text).hexdigest() != item.text_hash:
            return False
        for page in item.pages:
            raster = page["raster"]
            if raster is not None:
                path = spool.derivative_path(UUID(raster["storage_key"]))
                with spool.directory(path.parent) as folder:
                    content = spool.bounded_read(folder, path.name, spool.MAX_RASTER)
                if len(content) != raster["bytes"] or sha256(content).hexdigest() != raster["sha256"]:
                    return False
        return True
    except (KeyError, ValueError, OSError, StageFailure):
        return False


def file_plan(provider: Provider | None):
    return Plan((
        Stage("SCAN", "clamav-1", inspect, scan_checkpoint),
        Stage("PARSE_OCR", spool.VERSION, parse, parser_checkpoint),
        Stage("EXTRACT", "source-extraction-1", partial(process, provider=provider)),
    ), review=True)
