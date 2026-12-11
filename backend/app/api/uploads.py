from asyncio import Semaphore, timeout
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import text
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

from app.api.cases import case_row
from app.api.common import Idempotency, idempotent_response
from app.api.dependencies import OwnerOperation
from app.api.sources import Accepted, accepted, register_source
from app.audit.events import record
from app.ingestion.uploads import Upload, receive_upload
from app.ingestion.source_names import display_name
from app.processing import jobs
from app.security import sessions
from app.security.boundary import require_csrf, require_origin, require_proxy

router = APIRouter()
UPLOADS = Semaphore(2)


def preflight(request: Request, case_id: UUID):
    require_proxy(request)
    require_origin(request)
    with request.app.state.engine.connect() as db:
        active = sessions.find(db, request)
        if active is None:
            raise HTTPException(401, "Owner session required")
        require_csrf(request, active.csrf)
        operation = OwnerOperation(db, active.owner_id, active.username, request.state.request_id)
        if case_row(operation, case_id)["archived"]:
            raise HTTPException(409, "Reopen the case to add sources")


def persist(request: Request, case_id: UUID, incoming: Upload, language: Literal["en", "es"] = "en"):
    # Revalidate after streaming, then fence the short persistence transaction.
    with request.app.state.engine.begin() as db:
        active = sessions.find(db, request, lock=True)
        if active is None:
            raise HTTPException(401, "Owner session required")
        require_csrf(request, active.csrf)
        sessions.touch(db, active.token_hash)
        operation = OwnerOperation(db, active.owner_id, active.username, request.state.request_id)
        case = case_row(operation, case_id)
        replay = Idempotency.from_request(operation, request, {
            "label": incoming.label, "filename": incoming.filename, "media": incoming.media,
            "hash": incoming.digest, "size": incoming.size,
            **({"language": language} if language != "en" else {}),
        })
        if replay and (previous := replay.replay()):
            return previous
        if case["archived"]:
            raise HTTPException(409, "Reopen the case to add sources")
        try:
            key = incoming.publish()
        except OSError:
            raise HTTPException(507, "Quarantine storage is unavailable") from None
        label = incoming.label or display_name(incoming.filename) or "Untitled quotation"
        source_id = register_source(operation, case_id=case_id, kind="FILE", label=label)
        db.execute(text("""
            INSERT INTO source_revisions (source_id, number, storage_key, content_hash, media_type,
                original_name, size_bytes, scan_state, actor_id, reason)
            VALUES (:id, 1, :key, :hash, :media, :name, :size, 'PENDING', :owner, 'Initial owner upload')
        """), {"id": source_id, "key": key, "hash": incoming.digest, "media": incoming.media,
               "name": incoming.filename, "size": incoming.size, "owner": operation.owner_id})
        try:
            run_id = jobs.enqueue(
                db, kind="FILE_CAPTURE", case_id=case_id, source_id=source_id,
                payload={"source_revision": 1, "requirements_number": case["requirement_number"],
                         "derive_label": incoming.label is None, "language": language},
                request_id=operation.request_id,
            )
        except jobs.QueueFull:
            raise HTTPException(429, "The processing queue is full") from None
        record(db, "FILE_QUARANTINED", actor_id=operation.owner_id, case_id=case_id,
               resource_id=source_id, run_id=run_id, request_id=operation.request_id,
               metadata={"size_bytes": incoming.size})
        return idempotent_response(replay, accepted(source_id, run_id), status=202, version=1)


@router.post("/v1/cases/{case_id}/sources/upload", status_code=202, response_model=Accepted)
async def upload(case_id: UUID, request: Request, language: Literal["en", "es"] = "en"):
    await run_in_threadpool(preflight, request, case_id)
    if UPLOADS.locked():
        raise HTTPException(429, "Too many uploads are in progress", headers={"Retry-After": "2"})
    async with UPLOADS:
        return await stage_upload(request, case_id, language)


async def stage_upload(request: Request, case_id: UUID, language: Literal["en", "es"] = "en"):
    try:
        async with timeout(20):
            received = await receive_upload(request)
    except TimeoutError:
        raise HTTPException(408, "Upload timed out") from None
    except ClientDisconnect:
        raise HTTPException(400, "Upload was interrupted") from None
    try:
        return await run_in_threadpool(persist, request, case_id, received, language)
    finally:
        received.temp_path.unlink(missing_ok=True)
