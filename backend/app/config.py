"""Validated process configuration. Errors contain setting names only."""

import ipaddress
import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from sqlalchemy import URL


class ConfigurationError(RuntimeError):
    pass


def required(name: str) -> str:
    value = os.getenv(name, "")
    if not value or value != value.strip() or any(ord(char) < 32 for char in value):
        raise ConfigurationError(f"Missing or invalid setting: {name}")
    return value


def read_secret(name: str) -> str:
    setting = f"{name}_FILE"
    path = Path(required(setting))
    try:
        with path.open("r", encoding="utf-8") as handle:
            value = handle.read(4097).removesuffix("\n")
    except (OSError, UnicodeError):
        raise ConfigurationError(f"Cannot read secret file: {setting}") from None
    if not 32 <= len(value) <= 4096 or any(not 33 <= ord(char) <= 126 for char in value):
        raise ConfigurationError(f"Invalid secret file: {setting}")
    return value


def application_origin() -> str:
    profile = required("APP_PROFILE")
    origin = required("APP_ORIGIN")
    try:
        parsed = urlsplit(origin)
        hostname = parsed.hostname
        parsed.port
        if (
            not hostname
            or origin != f"{parsed.scheme}://{parsed.netloc}"
            or parsed.username is not None
            or "\\" in parsed.netloc
            or any(char.isspace() for char in parsed.netloc)
        ):
            raise ValueError
        if parsed.scheme == "https" and profile == "https":
            return origin
        if parsed.scheme == "http" and profile == "local":
            if hostname == "localhost" or ipaddress.ip_address(hostname).is_loopback:
                return origin
    except ValueError:
        pass
    raise ConfigurationError("Invalid APP_ORIGIN or APP_PROFILE")


def database_url(*, migration: bool = False) -> URL:
    role = "MIGRATION" if migration else "RUNTIME"
    return URL.create(
        "postgresql+psycopg",
        username=required(f"DB_{role}_USER"),
        password=read_secret(f"DB_{role}_PASSWORD"),
        host=required("DB_HOST"),
        database=required("DB_NAME"),
    )


@dataclass(frozen=True)
class Settings:
    origin: str
    database: URL = field(repr=False)
    proxy_key: str = field(repr=False)

    @classmethod
    def load(cls) -> "Settings":
        return cls(application_origin(), database_url(), read_secret("BACKEND_PROXY_KEY"))
