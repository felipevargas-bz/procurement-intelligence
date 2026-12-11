"""Exercise real private API, durable storage and ClamAV with synthetic files."""

import base64
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import sleep, time
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

from sqlalchemy import text

from app.config import database_url
from app.db import connect
from app.ingestion import antivirus, reconcile, uploads


def check(config, availability="live"):
    origin = config["origin"]
    secret = Path("/run/secrets/backend_proxy").read_text().strip()
    engine = connect(database_url())
    with engine.connect() as db:
        case_id = db.execute(text("SELECT id FROM cases WHERE NOT archived ORDER BY created_at LIMIT 1")).scalar_one()
    api = "http://127.0.0.1:8000/v1"
    base = {"Origin": origin, "X-Backend-Proxy-Key": secret}

    def request(path, method="GET", body=None, headers=None):
        req = Request(api + path, data=body, method=method, headers=base | (headers or {}))
        try:
            result = urlopen(req, timeout=10)
        except HTTPError as error:
            result = error
        with result:
            document = result.read()
            return result.status, json.loads(document) if document else {}, result.headers.get_all("Set-Cookie") or []

    code, session, cookies = request("/auth/session")
    assert code == 200
    login = json.dumps({"username": config["username"], "password": config["replacement"]}).encode()
    code, session, cookies = request("/auth/login", "POST", login, {
        "Content-Type": "application/json", "X-CSRF-Token": session["csrf_token"], "Cookie": cookies[0].split(";")[0],
    })
    assert code == 200
    base["X-CSRF-Token"] = session["csrf_token"]
    base["Cookie"] = next(value.split(";")[0] for value in cookies if value.startswith("pi_session_dev="))

    def submit(content, filename, media="text/plain", *, key=None, cut=False):
        boundary = "source-boundary"
        body = (
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"label\"\r\n\r\nSynthetic upload\r\n"
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{filename}\"\r\n"
            f"Content-Type: {media}\r\n\r\n"
        ).encode() + content
        if not cut:
            body += f"\r\n--{boundary}--\r\n".encode()
        status, result, _ = request(f"/cases/{case_id}/sources/upload", "POST", body, {
            "Content-Type": f"multipart/form-data; boundary={boundary}", "Idempotency-Key": key or str(uuid4()),
        })
        return status, result

    def observed(result, desired):
        for _ in range(45):
            code, run, _ = request(f"/runs/{result['run_id']}")
            assert code == 200
            code, source, _ = request(f"/sources/{result['resource_id']}")
            assert code == 200
            if source["revision"]["scan_state"] == desired:
                return run, source
            sleep(0.25)
        raise AssertionError(f"Expected {desired}, observed {run['state']} and {source['revision']['scan_state']}")

    if availability == "outage":
        status, blocked = submit(b"Synthetic text for a scanner outage", "offline.txt")
        assert status == 202
        run, source = observed(blocked, "BLOCKED")
        assert run["state"] in {"WAITING_RETRY", "FAILED", "RUNNING"}
        assert source["text"] == ""
        print("Scanner outage kept the original privately blocked.")
        return

    assert submit(b"PDF", "spoof.pdf", "text/plain")[0] == 415
    assert submit(b"%PDF-1.7\ntruncated", "broken.pdf", "application/pdf")[0] == 415
    assert submit(b"temporary", "../unsafe.txt")[0] == 400
    assert submit(b"temporary", "C:\\unsafe\\name.txt")[0] == 400
    assert submit(b"a" * (uploads.MAX_FILE + 1), "large.txt")[0] == 413
    assert submit(b"truncated", "partial.txt", cut=True)[0] == 400
    key = str(uuid4())
    document = b"Synthetic safe text"
    code, original = submit(document, "clean.txt", key=key)
    assert code == 202
    assert submit(document, "clean.txt", key=key) == (202, original)
    code, second = submit(document, "another-source.txt")
    assert code == 202 and original["resource_id"] != second["resource_id"]
    first_run, first_source = observed(original, "CLEAN")
    _, second_source = observed(second, "CLEAN")
    assert first_source["revision"]["content_hash"] == second_source["revision"]["content_hash"]
    assert first_run["state"] in {"RUNNING", "WAITING_REVIEW"}

    harmless = base64.b64decode(config["scanner_fixture"])
    code, suspect = submit(harmless, "scanner-test.txt")
    assert code == 202
    run, source = observed(suspect, "QUARANTINED")
    assert run["state"] == "QUARANTINED" and run["error"]["code"] == "MALWARE_DETECTED"
    assert source["text"] == ""

    try:
        antivirus.parse_signature(b"ClamAV 1.4.7/1/Mon Jan  1 00:00:00 2024", datetime.now(timezone.utc))
    except antivirus.ScanError as error:
        assert error.code == "SCAN_SIGNATURES_STALE"
    else:
        raise AssertionError("Stale definitions were accepted")
    check_reconcile(engine)
    print("Live ClamAV clean and EICAR quarantine, type/size/path checks, replay and orphan reconciliation passed.")


def check_reconcile(engine):
    with TemporaryDirectory() as directory:
        root = Path(directory)
        with patch.object(uploads, "QUARANTINE", root), patch.object(reconcile, "QUARANTINE", root):
            old = time() - reconcile.GRACE - 10
            temporary = root / ".staged-abcdefgh"
            temporary.write_bytes(b"Interrupted input")
            interrupted = root / ".staged-hhhhhhhh"
            interrupted.write_bytes(b"Published before rollback")
            upload = uploads.Upload(interrupted, "test.txt", "Rollback test", "text/plain", "0" * 64, 25)
            key = upload.publish()
            orphan = uploads.artifact_path(key)
            source = uuid4()
            try:
                with engine.begin() as db:
                    case = db.execute(text("SELECT id, owner_id FROM cases ORDER BY created_at LIMIT 1")).mappings().one()
                    db.execute(text("""
                        INSERT INTO sources (id, case_id, kind, label, current_revision, created_by)
                        VALUES (:id, :case, 'FILE', 'Interrupted synthetic source', 1, :owner)
                    """), {"id": source, "case": case.id, "owner": case.owner_id})
                    db.execute(text("""
                        INSERT INTO source_revisions (source_id, number, storage_key, content_hash,
                            media_type, size_bytes, scan_state, actor_id, reason)
                        VALUES (:id, 1, :key, :hash, 'text/plain', :size, 'PENDING', :owner, 'Synthetic rollback')
                    """), {"id": source, "key": key, "hash": upload.digest, "size": upload.size,
                           "owner": case.owner_id})
                    raise InterruptedError("Synthetic interruption before commit")
            except InterruptedError:
                pass
            with engine.connect() as db:
                assert db.execute(text("SELECT id FROM sources WHERE id = :id"), {"id": source}).scalar() is None
            for candidate in (temporary, orphan):
                os.utime(candidate, (old, old))
            current = root / f"{uuid4()}.file"
            current.write_bytes(b"Active upload")
            outside = root / "unrelated.txt"
            outside.write_bytes(b"Unrelated data")
            os.utime(outside, (old, old))
            assert reconcile.reconcile(engine) == {"orphans": 2, "removed": 0}
            assert reconcile.reconcile(engine, apply=True) == {"orphans": 2, "removed": 2}
            assert current.exists() and outside.exists()
