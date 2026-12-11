"""Drive failures against the isolated procurement-foundation Compose project."""

import json
import os
import subprocess
from time import monotonic, sleep

COMMAND = [os.getenv("PROCUREMENT_DOCKER", "docker"), "compose", "-p", "procurement-foundation"]
SETUP = """
import json
from uuid import uuid4
from app.processing import jobs
from sqlalchemy import text
from app.config import database_url
from app.db import connect
engine=connect(database_url())
with engine.begin() as db:
    donor = db.execute(text(\"\"\"
        SELECT s.id, s.current_revision, s.created_by FROM sources s JOIN source_revisions r ON r.source_id=s.id
        WHERE s.label='Offline test offer-c-scan.pdf' AND r.scan_state='CLEAN'
        ORDER BY s.created_at DESC LIMIT 1
    \"\"\")).mappings().one()
    case, source, correlation = uuid4(), uuid4(), uuid4()
    db.execute(text("INSERT INTO cases(id,owner_id,title,description,comparison_currency) VALUES (:id,:owner,'Operational recovery probe','','USD')"),
               {"id":case,"owner":donor.created_by})
    db.execute(text("INSERT INTO sources(id,case_id,kind,label,current_revision,created_by) VALUES (:id,:case,'FILE','Operational fixture',1,:owner)"),
               {"id":source,"case":case,"owner":donor.created_by})
    db.execute(text(\"\"\"
        INSERT INTO source_revisions(source_id,number,storage_key,content_hash,media_type,size_bytes,scan_state,actor_id,reason)
        SELECT :source,1,storage_key,content_hash,media_type,size_bytes,'PENDING',actor_id,'Synthetic restart fixture'
        FROM source_revisions WHERE source_id=:donor AND number=:revision
    \"\"\"), {"source":source,"donor":donor.id,"revision":donor.current_revision})
    identity=jobs.enqueue(db,kind='FILE_CAPTURE',case_id=case,source_id=source,request_id=correlation,
                          payload={"source_revision":1,"requirements_number":None})
print(json.dumps({"run":str(identity),"request":str(correlation),"source":str(source)}))
"""
QUERY = """
import json
from sqlalchemy import text
from app.config import database_url
from app.db import connect
with connect(database_url()).connect() as db:
    item=db.execute(text("SELECT state,generation,error_code FROM runs WHERE id=:id"),{"id":IDENTITY}).mappings().one()
    events=db.execute(text("SELECT event,stage,sequence FROM run_events WHERE run_id=:id ORDER BY sequence"),
                      {"id":IDENTITY}).mappings().all()
print(json.dumps(dict(item) | {"events":[dict(e) for e in events]}))
"""
EXPIRE = """
from app.config import database_url
from app.db import connect
from sqlalchemy import text
with connect(database_url()).begin() as db:
    count=db.execute(text("UPDATE runs SET lease_expires_at=clock_timestamp()-interval '1 second' WHERE id=:id AND state='RUNNING'"),
                     {"id":IDENTITY}).rowcount
    assert count==1
"""
DATABASE_OUTAGE = """
import json
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request,urlopen
key=Path('/run/secrets/backend_proxy').read_text().strip()
request=Request('http://127.0.0.1:8000/health/ready',headers={'X-Backend-Proxy-Key':key})
try:
    urlopen(request,timeout=6)
except HTTPError as error:
    failure=json.load(error)
    assert error.code==503 and failure["code"]=="DATABASE_UNAVAILABLE"
else:
    raise AssertionError('Database outage was not reflected by readiness')
"""
DISK = """
from asyncio import run
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from fastapi import HTTPException
from app.ingestion import uploads
with TemporaryDirectory() as path:
    root=Path(path)/'quarantine'
    with patch.object(uploads,'QUARANTINE',root), patch.object(uploads.shutil,'disk_usage',lambda _:SimpleNamespace(free=1)):
        request=SimpleNamespace(headers={'content-type':'multipart/form-data; boundary=test'})
        try:
            run(uploads.receive_upload(request))
        except HTTPException as error:
            assert error.status_code==507 and not list(root.iterdir())
        else:
            raise AssertionError('Low storage did not block intake')
"""


def compose(*args):
    return subprocess.run(COMMAND + list(args), check=True, text=True, capture_output=True).stdout


def api_python(program, **variables):
    prefix = "".join(f"{key}={value!r}\n" for key, value in variables.items())
    command = COMMAND + ["exec", "-T", "api", "python", "-"]
    result = subprocess.run(command, text=True, input=prefix + program, capture_output=True)
    if result.returncode:
        raise RuntimeError(result.stderr or result.stdout)
    return result.stdout


def await_run(identity, condition, seconds=35):
    deadline = monotonic() + seconds
    while monotonic() < deadline:
        row = json.loads(api_python(QUERY, IDENTITY=identity))
        if condition(row):
            return row
        sleep(0.5)
    raise AssertionError(f"Run did not reach the expected state: {row}")


def verify():
    compose("stop", "-t", "3", "parser")
    try:
        job = json.loads(api_python(SETUP))
        pending = await_run(job["run"], lambda row: any(
            event["event"] == "STAGE_STARTED" and event["stage"] == "PARSE_OCR" for event in row["events"]
        ))
        compose("kill", "-s", "SIGKILL", "worker")
        api_python(EXPIRE, IDENTITY=job["run"])
        compose("start", "parser")
        compose("start", "worker")
        recovered = await_run(job["run"], lambda row: row["state"] == "WAITING_REVIEW", seconds=60)
        assert recovered["generation"] > pending["generation"]
        assert any(event["event"] == "LEASE_RECOVERED" for event in recovered["events"])
        assert sum(event["event"] == "STAGE_SUCCEEDED" and event["stage"] == "SCAN" for event in recovered["events"]) == 1
        assert [e["sequence"] for e in recovered["events"]] == list(range(1, len(recovered["events"])+1))
    finally:
        compose("start", "parser", "worker")
    print("Killed the real worker between scan and parse, then resumed the durable run.")

    compose("stop", "-t", "4", "scanner")
    try:
        blocked = json.loads(api_python(SETUP))
        state = await_run(blocked["run"], lambda row: row["state"] in {"WAITING_RETRY", "FAILED"})
        assert state["error_code"] == "SCAN_UNAVAILABLE"
        log_text = compose("logs", "--no-color", "worker")
        match = next(json.loads(line[line.index("{"):]) for line in log_text.splitlines()
                     if blocked["run"] in line and '"stage_failure"' in line)
        assert match == {"event":"stage_failure","run_id":blocked["run"],"request_id":blocked["request"],"code":"SCAN_UNAVAILABLE"}
    finally:
        compose("start", "scanner")
    print("Linked a real scanner outage to the persisted run and a redacted request ID.")

    compose("stop", "-t", "8", "database")
    try:
        api_python(DATABASE_OUTAGE)
    finally:
        compose("up", "-d", "--wait", "database", "api", "worker")
    assert await_run(job["run"], lambda row: row["state"] == "WAITING_REVIEW")["state"] == "WAITING_REVIEW"
    api_python(DISK)
    print("Database outage preserved the source run and simulated low disk blocked before creating a file.")


if __name__ == "__main__":
    verify()
