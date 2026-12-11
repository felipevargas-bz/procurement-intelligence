"""Create, verify, and restore age-encrypted local Compose snapshots."""

import argparse
from datetime import datetime, timezone
from hashlib import file_digest
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import tarfile
from tempfile import NamedTemporaryFile, TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
FILES = {"database.dump", "storage.tar", "manifest.json"}
PG_ENV = 'export PGPASSWORD="$(cat "$POSTGRES_PASSWORD_FILE")"; '
SCHEMA = "SELECT version_num FROM alembic_version"
EMPTY_SCHEMA = "SELECT count(*) FROM pg_tables WHERE schemaname='public'"
DUMP = (
    'exec pg_dump -Fc --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" '
    "--exclude-table-data=public.owner_sessions "
    "--exclude-table-data=public.auth_throttles "
    "--exclude-table-data=public.runtime_status"
)
RESTORE = (
    'exec pg_restore --exit-on-error --single-transaction '
    '--username "$POSTGRES_USER" --dbname "$POSTGRES_DB"'
)


def run(command, **kwargs):
    return subprocess.run(command, cwd=ROOT, check=True, **kwargs)


class Compose:
    def __init__(self, project: str):
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,62}", project):
            raise ValueError("Invalid Compose project name")
        self.project = project
        self.command = [os.getenv("PROCUREMENT_DOCKER", "docker"), "compose", "-f", "compose.yaml", "-p", project]

    def call(self, *args, **kwargs):
        return run(self.command + list(args), **kwargs)

    def sql(self, statement: str) -> str:
        whole = PG_ENV + 'exec psql -X -A -t -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" -c "$1"'
        return self.call("exec", "-T", "database", "sh", "-ec", whole, "sql", statement,
                         stdout=subprocess.PIPE, text=True).stdout.strip()

    def storage(self, *args, **kwargs):
        return self.call("run", "--rm", "--no-deps", "-T", "api", *args, **kwargs)


def digest(path: Path):
    with path.open("rb") as handle:
        return {"sha256": file_digest(handle, "sha256").hexdigest(), "bytes": path.stat().st_size}


def safe_files(archive: Path):
    entries = {}
    names = set()
    with tarfile.open(archive, "r:") as tar:
        for item in tar:
            name = PurePosixPath(item.name)
            if (
                name.is_absolute() or ".." in name.parts or "\\" in item.name or name in names
                or not (item.isdir() or item.isfile()) or (not name.parts and not item.isdir())
            ):
                raise ValueError("Unsafe entry in the saved storage archive")
            names.add(name)
            if item.isfile():
                with tar.extractfile(item) as file:
                    entries[str(name)] = {"sha256": file_digest(file, "sha256").hexdigest(), "bytes": item.size}
    return entries


def create(compose: Compose, output: Path, recipient: str):
    if output.exists():
        raise ValueError("The encrypted backup destination already exists")
    running = set(compose.call("ps", "--status", "running", "--services",
                               stdout=subprocess.PIPE, text=True).stdout.split())
    if "database" not in running:
        raise ValueError("Start the initialized source database before creating a backup")
    stopped = [service for service in ("web", "api", "worker") if service in running]
    with TemporaryDirectory(prefix="procurement-backup-") as scratch:
        scratch = Path(scratch)
        try:
            if stopped:
                compose.call("stop", "-t", "75", *stopped)
            schema = compose.sql(SCHEMA)
            if not re.fullmatch(r"[a-z0-9_]{1,32}", schema):
                raise ValueError("Could not identify the database schema revision")
            with (scratch / "database.dump").open("wb") as file:
                compose.call("exec", "-T", "database", "sh", "-ec", PG_ENV + DUMP, stdout=file)
            with (scratch / "storage.tar").open("wb") as file:
                compose.storage("tar", "-C", "/storage", "-cf", "-", ".", stdout=file, stdin=subprocess.DEVNULL)
        finally:
            if stopped:
                compose.call("start", *stopped)
        manifest = {
            "version": 1, "project": compose.project, "schema_revision": schema,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "database_dump": digest(scratch / "database.dump"), "storage_archive": digest(scratch / "storage.tar"),
            "storage_files": safe_files(scratch / "storage.tar"),
        }
        (scratch / "manifest.json").write_text(json.dumps(manifest, sort_keys=True), encoding="utf-8")
        bundle = scratch / "bundle.tar"
        with tarfile.open(bundle, "w") as tar:
            for name in sorted(FILES):
                tar.add(scratch / name, arcname=name, recursive=False)
        with NamedTemporaryFile(dir=output.parent, prefix=".backup-", delete=False) as encrypted:
            temporary = Path(encrypted.name)
            try:
                with bundle.open("rb") as plain:
                    run([os.getenv("PROCUREMENT_AGE", "age"), "--encrypt", "-r", recipient], stdin=plain, stdout=encrypted)
                encrypted.flush()
                os.fsync(encrypted.fileno())
                os.link(temporary, output, follow_symlinks=False)
            finally:
                temporary.unlink(missing_ok=True)
        return manifest


def unpack(scratch: Path, source: Path, identity: Path):
    target = scratch / "bundle.tar"
    with source.open("rb") as encrypted, target.open("wb") as plain:
        run([os.getenv("PROCUREMENT_AGE", "age"), "--decrypt", "-i", str(identity)], stdin=encrypted, stdout=plain)
    extracted = set()
    with tarfile.open(target, "r:") as bundle:
        for entry in bundle:
            if entry.name not in FILES or entry.name in extracted or not entry.isfile():
                raise ValueError("Unexpected entry in the backup bundle")
            if entry.name == "manifest.json" and entry.size > 64 * 1024 * 1024:
                raise ValueError("Backup manifest exceeds the supported size")
            with bundle.extractfile(entry) as member, (scratch / entry.name).open("xb") as file:
                shutil.copyfileobj(member, file, length=1024 * 1024)
            extracted.add(entry.name)
    if extracted != FILES:
        raise ValueError("The backup bundle is incomplete")
    manifest = json.loads((scratch / "manifest.json").read_text(encoding="utf-8"))
    if (
        manifest.get("version") != 1
        or manifest.get("database_dump") != digest(scratch / "database.dump")
        or manifest.get("storage_archive") != digest(scratch / "storage.tar")
        or manifest.get("storage_files") != safe_files(scratch / "storage.tar")
    ):
        raise ValueError("Backup manifest or content validation failed")
    return manifest


def restore(compose: Compose, path: Path, manifest: dict):
    if compose.project == manifest["project"]:
        raise ValueError("Choose a fresh Compose project different from the backup source")
    existing = compose.call("ps", "-a", "--services", stdout=subprocess.PIPE, text=True).stdout.split()
    if set(existing) - {"database"}:
        raise ValueError("Stop and preserve this project. Choose a fresh restore project.")
    # Restore never starts a frontend, API listener, or provider worker.
    compose.call("up", "-d", "--wait", "database")
    if compose.sql(EMPTY_SCHEMA) != "0":
        raise ValueError("The destination database already has application tables")
    empty = 'test -z "$(find /storage -mindepth 1 -print -quit)"'
    compose.call("build", "migrate")
    compose.storage("sh", "-ec", empty, stdin=subprocess.DEVNULL)
    with (path / "database.dump").open("rb") as file:
        compose.call("exec", "-T", "database", "sh", "-ec", PG_ENV + RESTORE, stdin=file)
    with (path / "storage.tar").open("rb") as file:
        compose.storage("tar", "-C", "/storage", "--no-same-owner", "--no-same-permissions", "-xf", "-", stdin=file)
    if compose.sql(SCHEMA) != manifest["schema_revision"]:
        raise ValueError("Restored schema revision does not match the backup")
    if compose.sql("SELECT count(*) FROM owner_sessions") != "0":
        raise ValueError("Restored session table is not empty")
    restored = path / "verified-storage.tar"
    with restored.open("wb") as file:
        compose.storage("tar", "-C", "/storage", "-cf", "-", ".", stdout=file, stdin=subprocess.DEVNULL)
    if safe_files(restored) != manifest["storage_files"]:
        raise ValueError("The restored storage files do not match the manifest")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="action", required=True)
    command = subcommands.add_parser("create")
    command.add_argument("--project", required=True)
    command.add_argument("--recipient", required=True)
    command.add_argument("archive", type=Path)
    for name in ("verify", "restore"):
        command = subcommands.add_parser(name)
        command.add_argument("--identity", required=True, type=Path)
        if name == "restore":
            command.add_argument("--project", required=True)
        command.add_argument("archive", type=Path)
    args = parser.parse_args()
    try:
        if args.action == "create":
            manifest = create(Compose(args.project), args.archive.resolve(), args.recipient)
        else:
            with TemporaryDirectory(prefix="procurement-restore-") as directory:
                scratch = Path(directory)
                manifest = unpack(scratch, args.archive.resolve(), args.identity.resolve())
                if args.action == "restore":
                    restore(Compose(args.project), scratch, manifest)
        print(json.dumps({"action": args.action, "schema_revision": manifest["schema_revision"],
                          "verified_files": len(manifest["storage_files"])}))
    except (OSError, ValueError, subprocess.CalledProcessError, tarfile.TarError) as error:
        if isinstance(error, subprocess.CalledProcessError):
            parser.exit(1, f"Backup operation failed with process exit status {error.returncode}.\n")
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
