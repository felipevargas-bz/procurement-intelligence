from collections.abc import Iterator
from dataclasses import dataclass
from uuid import UUID

from fastapi import HTTPException, Request
from sqlalchemy.engine import Connection

from app.security import sessions
from app.security.boundary import require_csrf, require_origin, require_proxy


@dataclass(frozen=True)
class OwnerOperation:
    db: Connection
    owner_id: UUID
    username: str
    request_id: UUID


def owner_operation(request: Request) -> Iterator[OwnerOperation]:
    require_proxy(request)
    mutation = request.method not in {"GET", "HEAD"}
    if mutation:
        require_origin(request)

    with request.app.state.engine.begin() as db:
        active = sessions.find(db, request, lock=mutation)
        if active is None:
            raise HTTPException(401, "Owner session required")
        if mutation:
            require_csrf(request, active.csrf)
            sessions.touch(db, active.token_hash)
        yield OwnerOperation(db, active.owner_id, active.username, request.state.request_id)
