"""Exchange exactly one approved input for bounded, independently copied output."""

from contextlib import contextmanager
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import stat
from tempfile import NamedTemporaryFile
from time import monotonic, sleep
from typing import Annotated, Literal
from uuid import UUID, uuid4

from pydantic import Field, StringConstraints, ValidationError

from app.domain.rules import Model
from app.ingestion.uploads import MAX_FILE, open_artifact
from app.processing.worker import Context, StageFailure

INPUT = Path("/spool/input")
OUTPUT = Path("/spool/output")
DERIVATIVES = Path("/storage/derivatives")
MAX_TEXT = 2 * 1024 * 1024
MAX_RASTER = 2 * 1024 * 1024
VERSION = "offline-2"
SHA256 = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
ERROR_CODES = {
    "PARSE_INVALID_DOCUMENT", "ARTIFACT_INVALID", "PARSE_LIMIT_EXCEEDED", "PARSER_TIMEOUT",
    "PARSER_FAILED", "PARSE_ENCRYPTED_PDF", "PARSE_UNSUPPORTED_IMAGE",
}


class Entry(Model):
    name: Annotated[str, StringConstraints(pattern=r"^(text\.txt|page-[1-9][0-9]?\.jpg)$")]
    bytes: Annotated[int, Field(ge=0, le=MAX_RASTER)]
    sha256: SHA256


class Raster(Entry):
    width: Annotated[int, Field(ge=1, le=1800)]
    height: Annotated[int, Field(ge=1, le=1800)]


class Page(Model):
    page: Annotated[int, Field(ge=1, le=20)]
    start: Annotated[int, Field(ge=0, le=MAX_TEXT)]
    end: Annotated[int, Field(ge=0, le=MAX_TEXT)]
    method: Literal["TEXT", "NATIVE", "OCR", "UNREADABLE"]
    raster: Raster | None


class Payload(Model):
    version: Literal["offline-2"]
    input: dict
    text: Entry
    pages: Annotated[list[Page], Field(min_length=1, max_length=20)]


@contextmanager
def directory(path, parent=None):
    flags = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY
    descriptor = os.open(path, flags, dir_fd=parent)
    try:
        yield descriptor
    finally:
        os.close(descriptor)


def bounded_read(fd: int, name: str, limit: int) -> bytes:
    descriptor = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    with os.fdopen(descriptor, "rb") as file:
        metadata = os.fstat(file.fileno())
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > limit:
            raise StageFailure("PARSER_OUTPUT_INVALID")
        content = file.read(limit + 1)
    if len(content) > limit:
        raise StageFailure("PARSER_OUTPUT_INVALID")
    return content


def checked(fd: int, entry: Entry, limit: int) -> bytes:
    value = bounded_read(fd, entry.name, limit)
    if len(value) != entry.bytes or sha256(value).hexdigest() != entry.sha256:
        raise StageFailure("PARSER_OUTPUT_INVALID")
    return value


def declare_slot(key: UUID, metadata: dict):
    active = INPUT / "active"
    staging = INPUT / "preparing"
    staging.mkdir(mode=0o755)
    try:
        try:
            with open_artifact(key) as original:
                content = original.read(MAX_FILE + 1)
        except OSError:
            raise StageFailure("ARTIFACT_MISSING") from None
        if len(content) != metadata["size_bytes"] or sha256(content).hexdigest() != metadata["input_hash"]:
            raise StageFailure("ARTIFACT_INVALID")
        (staging / "source").write_bytes(content)
        (staging / "ready.json").write_text(json.dumps(metadata, separators=(",", ":")))
        staging.rename(active)
    finally:
        if staging.is_dir():
            remove_input(staging)


def remove_input(path: Path):
    for name in ("source", "ready.json"):
        path.joinpath(name).unlink(missing_ok=True)
    path.rmdir()


def slot_metadata():
    try:
        with directory(INPUT / "active") as slot:
            return json.loads(bounded_read(slot, "ready.json", 4096))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        raise StageFailure("PARSER_SLOT_INVALID") from None


def name_for(metadata):
    try:
        identity = str(UUID(metadata["run_id"]))
        generation = metadata["generation"]
        if identity != metadata["run_id"] or type(generation) is not int or not 1 <= generation < 2**63:
            raise ValueError
    except (ValueError, KeyError, TypeError):
        raise StageFailure("PARSER_SLOT_INVALID") from None
    return f"{identity}-{generation}"


def receipt(metadata: dict):
    name = name_for(metadata)
    try:
        with directory(OUTPUT) as root, directory(name, root) as slot:
            result = json.loads(bounded_read(slot, "complete.json", 4096))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        raise StageFailure("PARSER_OUTPUT_INVALID") from None
    if (
        not isinstance(result, dict) or set(result) != {"input", "error"}
        or result["input"] != metadata or result["error"] is not None and result["error"] not in ERROR_CODES
    ):
        raise StageFailure("PARSER_OUTPUT_INVALID")
    return result


def wait_for_receipt(context: Context, metadata: dict, seconds: float):
    expires = monotonic() + seconds
    while monotonic() < expires:
        context.ensure_active()
        result = receipt(metadata)
        if result is not None:
            return result
        sleep(0.25)
    raise StageFailure("PARSER_UNAVAILABLE", retryable=True)


def raster_dimensions(data: bytes):
    if not data.startswith(b"\xff\xd8") or not data.endswith(b"\xff\xd9"):
        raise StageFailure("PARSER_OUTPUT_INVALID")
    cursor = 2
    while cursor + 3 < len(data) and data[cursor] == 0xFF:
        marker = data[cursor + 1]
        length = int.from_bytes(data[cursor + 2:cursor + 4], "big")
        if length < 2 or cursor + length + 2 > len(data):
            break
        if marker == 0xC0 and length >= 8:
            return (int.from_bytes(data[cursor + 7:cursor + 9], "big"),
                    int.from_bytes(data[cursor + 5:cursor + 7], "big"))
        if marker == 0xDA:
            break
        cursor += length + 2
    raise StageFailure("PARSER_OUTPUT_INVALID")


def derivative_path(key: UUID) -> Path:
    return DERIVATIVES / f"{key}.jpg"


def copy_raster(value: bytes, expected: Raster):
    if raster_dimensions(value) != (expected.width, expected.height):
        raise StageFailure("PARSER_OUTPUT_INVALID")
    DERIVATIVES.mkdir(mode=0o700, exist_ok=True)
    key = uuid4()
    with NamedTemporaryFile(dir=DERIVATIVES, prefix=".incoming-", mode="w+b", delete=False) as file:
        temp = Path(file.name)
        try:
            file.write(value)
            file.flush()
            file.seek(0)
            if sha256(file.read(MAX_RASTER + 1)).hexdigest() != expected.sha256:
                raise StageFailure("PARSER_OUTPUT_INVALID")
            os.fsync(file.fileno())
            os.link(temp, derivative_path(key), follow_symlinks=False)
        finally:
            temp.unlink(missing_ok=True)
    with directory(DERIVATIVES) as folder:
        os.fsync(folder)
    return str(key)


def import_result(metadata: dict):
    copied = []
    try:
        with directory(OUTPUT) as root, directory(name_for(metadata), root) as slot:
            payload = Payload.model_validate_json(bounded_read(slot, "payload.json", 16 * 1024))
            if payload.input != metadata or payload.text.name != "text.txt":
                raise StageFailure("PARSER_OUTPUT_INVALID")
            content = checked(slot, payload.text, MAX_TEXT)
            text = content.decode("utf-8")
            permitted = set(os.listdir(slot))
            expected = {"complete.json", "payload.json", "text.txt"}
            pages = []
            next_start = 0
            for number, page in enumerate(payload.pages, 1):
                if page.page != number or page.start != next_start or not page.start <= page.end <= len(text):
                    raise StageFailure("PARSER_OUTPUT_INVALID")
                if number < len(payload.pages) and text[page.end:page.end + 2] != "\n\n":
                    raise StageFailure("PARSER_OUTPUT_INVALID")
                next_start = page.end + 2
                raw = page.model_dump()
                image = page.raster
                if metadata["media_type"] == "text/plain":
                    if image is not None or page.method != "TEXT" or len(payload.pages) != 1:
                        raise StageFailure("PARSER_OUTPUT_INVALID")
                else:
                    if image is None or image.name != f"page-{number}.jpg" or page.method == "TEXT":
                        raise StageFailure("PARSER_OUTPUT_INVALID")
                    expected.add(image.name)
                    key = copy_raster(checked(slot, image, MAX_RASTER), image)
                    copied.append(key)
                    raw["raster"] = {
                        "storage_key": key, "sha256": image.sha256, "bytes": image.bytes,
                        "width": image.width, "height": image.height,
                    }
                pages.append(raw)
            if next_start != len(text) + 2 or permitted != expected or "\x00" in text:
                raise StageFailure("PARSER_OUTPUT_INVALID")
            return content, payload.text.sha256, pages
    except (UnicodeError, ValidationError, OSError, StageFailure) as error:
        for key in copied:
            derivative_path(UUID(key)).unlink(missing_ok=True)
        if isinstance(error, StageFailure):
            raise
        raise StageFailure("PARSER_OUTPUT_INVALID") from None


def exchange(context: Context, key: UUID, metadata: dict):
    try:
        descriptor = os.open(INPUT / ".worker-lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    except OSError:
        raise StageFailure("PARSER_SLOT_INVALID") from None
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise StageFailure("PARSER_BUSY", transient=True) from None
        return exchange_locked(context, key, metadata)
    finally:
        os.close(descriptor)


def exchange_locked(context: Context, key: UUID, metadata: dict):
    previous = slot_metadata()
    if previous is not None:
        # A restarted worker never releases an older slot until the parser has stopped.
        wait_for_receipt(context, previous, 65)
        remove_input(INPUT / "active")
    if (INPUT / "preparing").is_dir():
        remove_input(INPUT / "preparing")
    context.ensure_active()
    declare_slot(key, metadata)
    completed = wait_for_receipt(context, metadata, 65)
    try:
        context.ensure_active()
        if completed["error"]:
            raise StageFailure(completed["error"], transient=completed["error"] == "PARSER_TIMEOUT")
        return import_result(metadata)
    finally:
        remove_input(INPUT / "active")
