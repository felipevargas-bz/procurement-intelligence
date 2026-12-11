"""Provision local Compose secret files without replacing existing values."""

import argparse
import os
import secrets
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("directory", nargs="?", type=Path, default=Path(".secrets"))
args = parser.parse_args()
args.directory.mkdir(mode=0o700, parents=True, exist_ok=True)

for name in ("db-operator", "db-migration", "db-runtime", "backend-proxy"):
    path = args.directory / name
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o444)
    except FileExistsError:
        continue
    with os.fdopen(descriptor, "w", encoding="ascii") as secret_file:
        secret_file.write(secrets.token_hex(32) + "\n")
