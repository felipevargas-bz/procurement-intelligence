import hashlib
import json
import re
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.api.dependencies import OwnerOperation, owner_operation

Operation = Annotated[OwnerOperation, Depends(owner_operation, scope="function")]
KEY = re.compile(r"[!-~]{1,128}")


def etag(version: int) -> str:
    return f'"{version}"'


def require_version(request: Request, version: int):
    values = request.headers.getlist("If-Match")
    if not values:
        raise HTTPException(428, "If-Match is required")
    if values != [etag(version)]:
        raise HTTPException(412, "The record has changed. Reload it and try again.")


def json_response(data, *, status: int = 200, version: int | None = None):
    headers = {"ETag": etag(version)} if version is not None else None
    return JSONResponse(jsonable_encoder(data), status_code=status, headers=headers)


@dataclass(frozen=True)
class Idempotency:
    operation: OwnerOperation
    key: str
    route: str
    digest: bytes

    @classmethod
    def from_request(cls, operation: OwnerOperation, request: Request, body: dict):
        values = request.headers.getlist("Idempotency-Key")
        if not values:
            return None
        if len(values) != 1 or not KEY.fullmatch(values[0]):
            raise HTTPException(400, "Invalid idempotency key")
        payload = json.dumps(body, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
        return cls(
            operation, values[0], f"{request.method} {request.url.path}",
            hashlib.sha256(payload).digest(),
        )

    def parameters(self):
        return {"owner_id": self.operation.owner_id, "key": self.key, "route": self.route}

    def replay(self):
        # Owner mutations acquire the active session row lock for this transaction.
        self.operation.db.execute(text("""
            DELETE FROM idempotency_records WHERE created_at < now() - interval '25 hours'
        """))
        item = self.operation.db.execute(text("""
            SELECT payload_hash, response_status, response_body, etag
            FROM idempotency_records WHERE owner_id = :owner_id AND key = :key AND route = :route
        """), self.parameters()).mappings().first()
        if item is None:
            return None
        if item.payload_hash != self.digest:
            raise HTTPException(409, "Idempotency key was used with a different request")
        return JSONResponse(item.response_body, status_code=item.response_status,
                            headers={"ETag": item.etag} if item.etag else None)

    def store(self, data, status: int, version: int | None = None):
        self.operation.db.execute(text("""
            INSERT INTO idempotency_records
            (owner_id, route, key, payload_hash, response_status, response_body, etag)
            VALUES (:owner_id, :route, :key, :digest, :status, CAST(:body AS jsonb), :etag)
        """), self.parameters() | {
            "digest": self.digest, "status": status, "body": json.dumps(jsonable_encoder(data)),
            "etag": etag(version) if version is not None else None,
        })


def idempotent_response(replay: Idempotency | None, data, *, status: int, version: int | None = None):
    if replay is not None:
        replay.store(data, status, version)
    return json_response(data, status=status, version=version)
