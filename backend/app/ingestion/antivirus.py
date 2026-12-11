"""Private ClamAV protocol client. Only an explicit complete scan is clean."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import re
import socket
import struct
from time import monotonic
from uuid import UUID

from app.ingestion.uploads import MAX_FILE, open_artifact

TIMEOUT = 20
MAX_REPLY = 1024


class ScanError(RuntimeError):
    def __init__(self, code: str):
        self.code = code


@dataclass(frozen=True)
class Signature:
    program: str
    revision: str
    published_at: datetime

    def metadata(self):
        return {"program": self.program, "revision": self.revision,
                "published_at": self.published_at.isoformat()}


def scanner_connection():
    return socket.create_connection(("scanner", 3310), timeout=3)


def send(connection: socket.socket, value: bytes, deadline: float):
    connection.settimeout(max(0.01, deadline - monotonic()))
    if monotonic() >= deadline:
        raise TimeoutError
    connection.sendall(value)


def reply(connection: socket.socket, deadline: float) -> bytes:
    payload = bytearray()
    while True:
        connection.settimeout(max(0.01, deadline - monotonic()))
        if monotonic() >= deadline:
            raise TimeoutError
        chunk = connection.recv(MAX_REPLY + 1 - len(payload))
        if not chunk:
            raise ScanError("SCAN_INCONCLUSIVE")
        payload.extend(chunk)
        if len(payload) > MAX_REPLY:
            raise ScanError("SCAN_INCONCLUSIVE")
        if payload.endswith(b"\0") and payload.count(b"\0") == 1:
            return bytes(payload[:-1])


def parse_signature(value: bytes, now: datetime) -> Signature:
    try:
        version, revision, stamp = value.decode("ascii").split("/")
        if not re.fullmatch(r"ClamAV [0-9]+\.[0-9]+\.[0-9]+", version) or not re.fullmatch(r"[0-9]{1,12}", revision):
            raise ValueError
        published = datetime.strptime(stamp, "%a %b %d %H:%M:%S %Y").replace(tzinfo=timezone.utc)
    except ValueError:
        raise ScanError("SCAN_INCONCLUSIVE") from None
    if not now - timedelta(hours=24) <= published <= now + timedelta(minutes=5):
        raise ScanError("SCAN_SIGNATURES_STALE")
    return Signature(version, revision, published)


def signature(deadline: float) -> Signature:
    try:
        with scanner_connection() as connection:
            send(connection, b"zVERSION\0", deadline)
            return parse_signature(reply(connection, deadline), datetime.now(timezone.utc))
    except OSError:
        raise ScanError("SCAN_UNAVAILABLE") from None


def scan(storage_key: UUID, expected_hash: str, expected_size: int) -> tuple[bool, Signature]:
    deadline = monotonic() + TIMEOUT
    before = signature(deadline)
    digest = hashlib.sha256()
    total = 0
    try:
        file = open_artifact(storage_key)
    except OSError:
        raise ScanError("ARTIFACT_MISSING") from None
    with file:
        try:
            with scanner_connection() as connection:
                send(connection, b"zINSTREAM\0", deadline)
                while chunk := file.read(65536):
                    total += len(chunk)
                    if total > MAX_FILE or total > expected_size:
                        raise ScanError("ARTIFACT_INVALID")
                    digest.update(chunk)
                    send(connection, struct.pack("!I", len(chunk)) + chunk, deadline)
                if total != expected_size or digest.hexdigest() != expected_hash:
                    raise ScanError("ARTIFACT_INVALID")
                send(connection, bytes(4), deadline)
                result = reply(connection, deadline)
        except OSError:
            raise ScanError("SCAN_UNAVAILABLE") from None
    after = signature(deadline)
    if before != after:
        raise ScanError("SCAN_INCONCLUSIVE")
    if result == b"stream: OK":
        return True, after
    if result.startswith(b"stream: Heuristics.Limits.Exceeded"):
        raise ScanError("SCAN_INCONCLUSIVE")
    if re.fullmatch(rb"stream: [A-Za-z0-9_.() -]{1,128} FOUND", result):
        return False, after
    raise ScanError("SCAN_INCONCLUSIVE")
