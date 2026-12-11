import argparse
import json
import sys
from getpass import getpass
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.engine import Engine

from app.audit.events import record
from app.config import ConfigurationError, database_url
from app.db import connect
from app.security import passwords, sessions


def create_owner(engine: Engine, username: str, encoded_hash: str):
    with engine.begin() as db:
        owner_id = db.execute(text("""
            INSERT INTO owners (id, username, password_hash)
            VALUES (:id, :username, :password_hash)
            ON CONFLICT (singleton) DO NOTHING RETURNING id
        """), {"id": uuid4(), "username": username, "password_hash": encoded_hash}).scalar()
        if owner_id is None:
            raise ValueError("An owner already exists.")
        record(db, "OWNER_CREATED", actor_id=owner_id)


def reset_password(engine: Engine, encoded_hash: str):
    with engine.begin() as db:
        owner_id = db.execute(text("""
            UPDATE owners SET password_hash = :password_hash RETURNING id
        """), {"password_hash": encoded_hash}).scalar()
        if owner_id is None:
            raise ValueError("Create the owner first.")
        sessions.revoke_owner(db, owner_id)
        db.execute(text("DELETE FROM owner_sessions WHERE owner_id IS NULL"))
        record(db, "PASSWORD_RESET", actor_id=owner_id)


def prompt_password() -> str:
    if not sys.stdin.isatty():
        raise ValueError("A local terminal is required.")
    password = passwords.new_password(getpass("Password: "))
    confirmation = passwords.normalized_password(getpass("Confirm password: "))
    if password != confirmation:
        raise ValueError("Passwords do not match.")
    return passwords.HASHER.hash(password)


def diagnostics(engine: Engine, args):
    if args.command == "files":
        from app.ingestion.reconcile import reconcile

        return reconcile(engine, apply=args.apply)
    with engine.connect() as db:
        if args.command == "health":
            rows = db.execute(text("SELECT component,state,observed_at FROM runtime_status ORDER BY component")).mappings()
            return {"database": "available", "observations": [dict(row) for row in rows]}
        item = db.execute(text("""
            SELECT id,case_id,kind,state,generation,attempt_count,request_id,error_code,updated_at
            FROM runs WHERE id=:id
        """), {"id": args.run_id}).mappings().first()
        if item is None:
            raise ValueError("Run not found.")
        events = db.execute(text("""
            SELECT sequence,event,state,stage,error_code,created_at FROM run_events WHERE run_id=:id
            ORDER BY sequence DESC LIMIT 25
        """), {"id": args.run_id}).mappings().all()
        return {"run": dict(item), "events": [dict(event) for event in reversed(events)]}


def main():
    parser = argparse.ArgumentParser()
    command = parser.add_subparsers(dest="command", required=True)
    actions = command.add_parser("owner").add_subparsers(dest="action", required=True)
    actions.add_parser("create").add_argument("username")
    actions.add_parser("reset-password")
    files = command.add_parser("files").add_subparsers(dest="action", required=True)
    files.add_parser("reconcile").add_argument("--apply", action="store_true")
    jobs = command.add_parser("jobs").add_subparsers(dest="action", required=True)
    jobs.add_parser("inspect").add_argument("run_id", type=UUID)
    health = command.add_parser("health").add_subparsers(dest="action", required=True)
    health.add_parser("check")
    args = parser.parse_args()
    if args.command != "owner":
        try:
            engine = connect(database_url())
            try:
                value = diagnostics(engine, args)
            finally:
                engine.dispose()
            print(json.dumps(value, default=str))
        except (ValueError, ConfigurationError) as error:
            parser.exit(1, f"{error}\n")
        except SQLAlchemyError:
            parser.exit(1, "Diagnostics are unavailable. Check database readiness.\n")
        return

    try:
        engine = connect(database_url(migration=True))
        try:
            if args.action == "create":
                username = passwords.normalized_username(args.username)
                if username is None:
                    raise ValueError("Username must contain 3 to 64 letters, digits, periods, underscores or hyphens.")
                create_owner(engine, username, prompt_password())
                print("Owner created.")
            else:
                reset_password(engine, prompt_password())
                print("Password reset. Sessions revoked.")
        finally:
            engine.dispose()
    except (ValueError, ConfigurationError) as error:
        parser.exit(1, f"{error}\n")
    except SQLAlchemyError:
        parser.exit(1, "The owner operation failed. Check database and migration readiness.\n")


if __name__ == "__main__":
    main()
