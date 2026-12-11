"""Exercise the isolated parser, the worker spool and actual source fixtures."""

from base64 import b64decode
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import sleep
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

from sqlalchemy import text

from app.config import database_url
from app.db import connect
from app.processing import spool
from app.processing.worker import StageFailure


def exercise(config, fixtures, expected_errors=None):
    expected_errors = expected_errors or {}
    engine = connect(database_url())
    with engine.connect() as db:
        case_id = db.execute(text("SELECT id FROM cases WHERE NOT archived ORDER BY created_at LIMIT 1")).scalar_one()
    headers = {
        "Origin": config["origin"],
        "X-Backend-Proxy-Key": Path("/run/secrets/backend_proxy").read_text().strip(),
    }

    def request(path, body=None, more=None):
        req = Request(f"http://127.0.0.1:8000/v1{path}", data=body, headers=headers | (more or {}))
        try:
            handle = urlopen(req, timeout=10)
        except HTTPError as failure:
            handle = failure
        with handle:
            return handle.status, json.load(handle), handle.headers.get_all("Set-Cookie") or []

    status, anonymous, cookies = request("/auth/session")
    assert status == 200
    status, owner, cookies = request("/auth/login", json.dumps({
        "username": config["username"], "password": config["replacement"],
    }).encode(), {
        "Content-Type": "application/json", "X-CSRF-Token": anonymous["csrf_token"],
        "Cookie": cookies[0].split(";")[0],
    })
    assert status == 200
    headers["Cookie"] = cookies[0].split(";")[0]
    headers["X-CSRF-Token"] = owner["csrf_token"]
    submitted = {}
    for filename, media, encoded in fixtures:
        boundary = uuid4().hex
        payload = (
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"label\"\r\n\r\nOffline test {filename}\r\n"
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{filename}\"\r\n"
            f"Content-Type: {media}\r\n\r\n"
        ).encode() + b64decode(encoded) + f"\r\n--{boundary}--\r\n".encode()
        status, run, _ = request(f"/cases/{case_id}/sources/upload", payload, {
            "Content-Type": f"multipart/form-data; boundary={boundary}",
        })
        assert status == 202, (filename, status, run.get("code"))
        submitted[filename] = run

    for filename, run in submitted.items():
        for _ in range(90):
            status, result, _ = request(f"/runs/{run['run_id']}")
            assert status == 200
            if result["state"] in {"FAILED", "WAITING_REVIEW", "QUARANTINED"}:
                break
            sleep(0.3)
        if filename in expected_errors:
            assert result["state"] == "FAILED" and result["error"]["code"] == expected_errors[filename], result
            with engine.connect() as db:
                assert db.execute(text("SELECT id FROM document_artifacts WHERE run_id = :run"),
                                  {"run": run["run_id"]}).scalar() is None
            print(filename, result["error"]["code"])
            continue
        assert result["state"] == "WAITING_REVIEW", (filename, result["state"], result["error"])
        with engine.connect() as db:
            artifact = db.execute(text("""
                SELECT a.normalized_text, a.text_hash, a.pages, r.scan_state
                FROM document_artifacts a JOIN source_revisions r ON r.source_id = a.source_id
                AND r.number = a.source_revision WHERE a.run_id = :run
            """), {"run": run["run_id"]}).mappings().one()
        content = artifact.normalized_text
        assert sha256(content).hexdigest() == artifact.text_hash and artifact.scan_state == "CLEAN"
        decoded = content.decode("utf-8")
        assert decoded, filename
        for page in artifact.pages:
            assert page["start"] <= page["end"] <= len(decoded)
            if filename.endswith(".txt"):
                assert page["method"] == "TEXT" and page["raster"] is None
            else:
                assert page["raster"] and page["raster"]["bytes"] <= spool.MAX_RASTER
                if filename.endswith((".jpg", ".png", "-scan.pdf")):
                    assert page["method"] == "OCR", filename
                else:
                    assert page["method"] == "NATIVE", filename
        print(filename, [page["method"] for page in artifact.pages])
    rejects_untrusted_output()
    print("Offline parser and untrusted output checks passed.")


def rejects_untrusted_output():
    with TemporaryDirectory() as temp:
        root = Path(temp)
        metadata = {"run_id": str(uuid4()), "generation": 1, "media_type": "text/plain",
                    "size_bytes": 3, "input_hash": sha256(b"abc").hexdigest()}
        slot = root / spool.name_for(metadata)
        slot.mkdir()
        (slot / "complete.json").write_text(json.dumps({"input": metadata, "error": None}))
        (slot / "payload.json").write_text(json.dumps({
            "version": spool.VERSION, "input": metadata,
            "text": {"name": "text.txt", "bytes": 3, "sha256": sha256(b"abc").hexdigest()},
            "pages": [{"page": 1, "start": 0, "end": 3, "method": "TEXT", "raster": None}],
        }))
        artifact = slot / "text.txt"
        with patch.object(spool, "OUTPUT", root):
            for form in ("symlink", "fifo", "modified"):
                if form == "symlink":
                    artifact.symlink_to("/etc/passwd")
                elif form == "fifo":
                    os.mkfifo(artifact)
                else:
                    artifact.write_bytes(b"xyz")
                try:
                    spool.import_result(metadata)
                except StageFailure as failure:
                    assert failure.code == "PARSER_OUTPUT_INVALID"
                else:
                    raise AssertionError(f"Parser importer accepted {form}")
                artifact.unlink()
            artifact.write_bytes(b"abc")
            assert spool.import_result(metadata)[0] == b"abc"
