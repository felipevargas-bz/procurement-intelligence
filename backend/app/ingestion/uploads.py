"""Bounded multipart streaming and private quarantine storage."""

import codecs
from dataclasses import dataclass
from hashlib import sha256
import os
from pathlib import Path
import re
import shutil
import stat
from tempfile import NamedTemporaryFile
from typing import BinaryIO
from uuid import UUID, uuid4

from fastapi import HTTPException, Request
from python_multipart import MultipartParser
from python_multipart.exceptions import MultipartParseError
from python_multipart.multipart import parse_options_header

MAX_FILE = 3 * 1024 * 1024
MAX_REQUEST = 4 * 1024 * 1024
MIN_FREE = 64 * 1024 * 1024
QUARANTINE = Path("/storage/quarantine")
TYPES = {
    ".pdf": "application/pdf", ".txt": "text/plain", ".png": "image/png",
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
}
SAFE_NAME = re.compile(r"[^/\\:\x00-\x1f\x7f]{1,200}")


@dataclass
class Upload:
    temp_path: Path
    filename: str
    label: str | None
    media: str
    digest: str
    size: int

    def publish(self) -> UUID:
        key = uuid4()
        os.link(self.temp_path, artifact_path(key), follow_symlinks=False)
        self.temp_path.unlink()
        sync_directory()
        return key


def sync_directory():
    fd = os.open(QUARANTINE, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def artifact_path(key: UUID) -> Path:
    return QUARANTINE / f"{key}.file"


def open_artifact(key: UUID):
    fd = os.open(artifact_path(key), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise OSError("Invalid artifact type")
    return os.fdopen(fd, "rb")


class Parts:
    def __init__(self, file: BinaryIO):
        self.file = file
        self.digest = sha256()
        self.size = 0
        self.filename = ""
        self.label: bytearray | None = None
        self.media = ""
        self.header_key = bytearray()
        self.header_value = bytearray()
        self.header_bytes = 0
        self.headers: dict[bytes, bytes] = {}
        self.active = b""
        self.done = False

    def on_part_begin(self):
        self.headers.clear()
        self.header_bytes = 0
        self.active = b""

    def on_header_field(self, data, start, end):
        self.append_header(self.header_key, data, start, end)

    def on_header_value(self, data, start, end):
        self.append_header(self.header_value, data, start, end)

    def append_header(self, target, data, start, end):
        self.header_bytes += end - start
        if self.header_bytes > 2048:
            raise HTTPException(400, "Multipart headers exceed the limit")
        target.extend(data[start:end])

    def on_header_end(self):
        key = bytes(self.header_key).lower()
        if key in self.headers or key not in {b"content-type", b"content-disposition"}:
            raise HTTPException(400, "Invalid multipart headers")
        self.headers[key] = bytes(self.header_value)
        self.header_key.clear()
        self.header_value.clear()

    def on_headers_finished(self):
        raw = self.headers.get(b"content-disposition", b"")
        if b"\\" in raw:
            raise HTTPException(400, "Invalid multipart disposition")
        disposition, options = parse_options_header(raw)
        name = options.get(b"name")
        if disposition != b"form-data":
            raise HTTPException(400, "Invalid multipart disposition")
        if name == b"label" and set(options) == {b"name"} and self.label is None:
            self.label = bytearray()
        elif name == b"file" and set(options) == {b"name", b"filename"} and not self.filename:
            filename = options[b"filename"].decode("utf-8")
            if not SAFE_NAME.fullmatch(filename) or filename in {".", ".."} or filename != filename.strip():
                raise HTTPException(400, "Invalid filename")
            self.filename = filename
            self.media = TYPES.get(Path(filename).suffix.lower(), "")
            declared, params = parse_options_header(self.headers.get(b"content-type"))
            valid_declaration = declared.decode("ascii").lower() == self.media and not params
            if not self.media or not valid_declaration:
                raise HTTPException(415, "Unsupported file type or MIME mismatch")
        else:
            raise HTTPException(400, "Submit one file with at most one label")
        self.active = name

    def on_part_data(self, data, start, end):
        value = data[start:end]
        if self.active == b"label":
            if len(self.label) + len(value) > 640:
                raise HTTPException(400, "Source label exceeds the size limit")
            self.label.extend(value)
        elif self.active == b"file":
            self.size += len(value)
            if self.size > MAX_FILE:
                raise HTTPException(413, "The file exceeds 3 MiB")
            self.digest.update(value)
            self.file.write(value)
        else:
            raise HTTPException(400, "Invalid multipart part")

    def on_end(self):
        self.done = True


def validate_signature(file: BinaryIO, media: str, size: int):
    file.seek(0)
    first = file.read(32)
    file.seek(max(0, size - 1024))
    last = file.read()
    if media == "application/pdf":
        valid = bool(re.match(rb"%PDF-[12]\.\d(?:\r|\n)", first)) and last.rstrip().endswith(b"%%EOF")
    elif media == "image/png":
        valid = first.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR") and last.endswith(b"\x00\x00\x00\x00IEND\xaeB\x60\x82")
    elif media == "image/jpeg":
        valid = first.startswith(b"\xff\xd8\xff") and last.endswith(b"\xff\xd9")
    else:
        valid = valid_text(file)
    if not valid:
        raise HTTPException(415, "The file contents do not match a supported format")


def valid_text(file: BinaryIO):
    file.seek(0)
    decoder = codecs.getincrementaldecoder("utf-8")()
    try:
        while chunk := file.read(65536):
            content = decoder.decode(chunk)
            if any(ord(char) < 32 and char not in "\r\n\t" or ord(char) == 127 for char in content):
                return False
        decoder.decode(b"", final=True)
    except UnicodeError:
        return False
    return True


async def receive_upload(request: Request) -> Upload:
    content_type, options = parse_options_header(request.headers.get("content-type"))
    boundary = options.get(b"boundary", b"")
    if content_type != b"multipart/form-data" or not re.fullmatch(rb"[!-~]{1,70}", boundary):
        raise HTTPException(415, "Expected a multipart request with one file")
    size = request.headers.get("content-length")
    if size is not None and (not re.fullmatch(r"[0-9]{1,8}", size) or int(size) > MAX_REQUEST):
        raise HTTPException(413, "The request exceeds 4 MiB")
    QUARANTINE.mkdir(mode=0o700, exist_ok=True)
    if shutil.disk_usage(QUARANTINE).free < MIN_FREE + MAX_REQUEST:
        raise HTTPException(507, "Quarantine storage is temporarily full")

    path = None
    try:
        with NamedTemporaryFile(dir=QUARANTINE, prefix=".staged-", mode="w+b", delete=False) as file:
            path = Path(file.name)
            parts = Parts(file)
            callbacks = {
                name: getattr(parts, name) for name in (
                    "on_part_begin", "on_header_field", "on_header_value", "on_header_end",
                    "on_headers_finished", "on_part_data", "on_end",
                )
            }
            parser = MultipartParser(boundary, callbacks)
            received = 0
            async for chunk in request.stream():
                received += len(chunk)
                if received > MAX_REQUEST:
                    raise HTTPException(413, "The request exceeds 4 MiB")
                parser.write(chunk)
            parser.finalize()
            if not parts.done or not parts.size:
                raise HTTPException(400, "The multipart upload is incomplete")
            label = parts.label.decode("utf-8").strip() if parts.label is not None else None
            if label is not None and (not label or len(label) > 160 or "\x00" in label):
                raise HTTPException(400, "Invalid source label")
            file.flush()
            validate_signature(file, parts.media, parts.size)
            os.fsync(file.fileno())
        return Upload(path, parts.filename, label, parts.media, parts.digest.hexdigest(), parts.size)
    except BaseException as error:
        if path:
            path.unlink(missing_ok=True)
        if isinstance(error, (MultipartParseError, UnicodeError)):
            raise HTTPException(400, "Invalid multipart upload") from None
        if isinstance(error, OSError):
            raise HTTPException(507, "Quarantine storage is unavailable") from None
        raise
