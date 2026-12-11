"""Exercise owner session behavior against a running private API and PostgreSQL."""

import json
from http.cookiejar import CookieJar
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, Request, build_opener

from sqlalchemy import text

from app.config import database_url
from app.db import connect


def suite(config, phase):
    origin = config["origin"]
    key = Path("/run/secrets/backend_proxy").read_text().strip()
    opener = build_opener(HTTPCookieProcessor(CookieJar()))
    engine = connect(database_url())

    def request(path, body=None, csrf=None, *, proxy=True):
        headers = {"Origin": origin}
        if proxy:
            headers["X-Backend-Proxy-Key"] = key
        if csrf:
            headers["X-CSRF-Token"] = csrf
        if body is not None:
            headers["Content-Type"] = "application/json"
        body = json.dumps(body).encode() if body is not None else None
        try:
            result = opener.open(Request(f"http://127.0.0.1:8000/v1{path}", data=body, headers=headers), timeout=5)
        except HTTPError as error:
            result = error
        with result:
            content = result.read()
            return result.code, json.loads(content) if content else None

    def login(user, password):
        status, session = request("/auth/session")
        assert status == 200 and not session["authenticated"]
        return request("/auth/login", {"username": user, "password": password}, session["csrf_token"])

    if phase == "before_restart":
        assert request("/auth/session", proxy=False)[0] == 403
        assert request("/system/status")[0] == 401

        for statement in (
            "UPDATE owner_sessions SET last_activity = clock_timestamp() - interval '31 minutes' WHERE owner_id IS NOT NULL",
            "UPDATE owner_sessions SET expires_at = clock_timestamp() - interval '1 second' WHERE owner_id IS NOT NULL",
        ):
            status, _ = login(config["username"], config["password"])
            assert status == 200
            assert request("/system/status")[0] == 200
            with engine.begin() as db:
                db.execute(text(statement))
            assert request("/system/status")[0] == 401

        invalid = "unsupported-password-phrase"
        status, unknown = login("t02-unknown-user", invalid)
        assert status == 401
        status, denied = login(config["username"], invalid)
        assert status == 401 and denied["detail"] == unknown["detail"]
        for _ in range(4):
            assert login("t02-throttle-probe", invalid)[0] == 401
        assert login("t02-throttle-probe", invalid)[0] == 401
        print("Direct proxy bypass, unauthorized reads, both expiry modes, and generic failure passed.")
    elif phase == "after_restart":
        assert login("t02-throttle-probe", "unsupported-password-phrase")[0] == 429
        assert login(config["username"], config["password"])[0] == 200
        assert request("/system/status")[0] == 200
        print("Throttle persisted across an API restart.")
    elif phase == "after_reset":
        assert login(config["username"], config["password"])[0] == 401
        assert login(config["username"], config["replacement"])[0] == 200
        print("Old password failed and the replacement authenticated.")
