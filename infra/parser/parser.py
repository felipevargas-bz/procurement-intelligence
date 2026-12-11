"""Offline parser process. It accepts only the fixed slot protocol."""

from hashlib import sha256
import json
import os
from pathlib import Path
import re
import resource
import shutil
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep, time
import unicodedata
from uuid import UUID
import warnings

from PIL import Image, ImageOps, UnidentifiedImageError

ACTIVE = Path("/spool/input/active")
OUTPUT = Path("/spool/output")
MAX_TEXT = 2 * 1024 * 1024
MAX_RASTER = 2 * 1024 * 1024
MAX_PIXELS = 25_000_000
VERSION = "offline-2"
TYPES = {"application/pdf", "image/png", "image/jpeg", "text/plain"}
KEYS = {"run_id", "generation", "media_type", "input_hash", "size_bytes"}
Image.MAX_IMAGE_PIXELS = MAX_PIXELS
warnings.simplefilter("error", Image.DecompressionBombWarning)


class InvalidDocument(Exception):
    pass


def manifest():
    with (ACTIVE / "ready.json").open("rb") as file:
        metadata = json.loads(file.read(4097))
    if (
        not isinstance(metadata, dict) or set(metadata) != KEYS
        or str(UUID(metadata["run_id"])) != metadata["run_id"]
        or type(metadata["generation"]) is not int or not 1 <= metadata["generation"] < 2**63
        or metadata["media_type"] not in TYPES
        or not re.fullmatch(r"[0-9a-f]{64}", metadata["input_hash"])
        or type(metadata["size_bytes"]) is not int or not 1 <= metadata["size_bytes"] <= 3 * 1024 * 1024
    ):
        raise ValueError("Invalid parser manifest")
    return metadata


def slot_name(metadata):
    return f'{metadata["run_id"]}-{metadata["generation"]}'


def write_atomic(path: Path, data: bytes):
    temp = path.with_name(path.name + ".tmp")
    temp.write_bytes(data)
    temp.replace(path)


def record(path: Path):
    content = path.read_bytes()
    return {"name": path.name, "bytes": len(content), "sha256": sha256(content).hexdigest()}


def normalize(value: str):
    return unicodedata.normalize("NFC", value.replace("\r\n", "\n").replace("\r", "\n").replace("\x0c", "")).strip()


def run_tool(args, path: Path, *, seconds=12):
    with path.open("wb") as output, (path.parent / "stderr").open("w+b") as errors:
        completed = subprocess.run(args, stdout=output, stderr=errors, check=False, timeout=seconds)
        if completed.returncode:
            errors.seek(0)
            if args[0] == "pdfinfo" and b"Incorrect password" in errors.read(4096):
                raise InvalidDocument("PARSE_ENCRYPTED_PDF")
            raise InvalidDocument("PARSE_INVALID_DOCUMENT")
    if path.stat().st_size > MAX_TEXT:
        raise InvalidDocument("PARSE_LIMIT_EXCEEDED")
    try:
        return normalize(path.read_text(encoding="utf-8"))
    except UnicodeError:
        raise InvalidDocument("PARSE_INVALID_DOCUMENT") from None


def raster(source: Path, output: Path, media: str | None = None):
    with Image.open(source) as image:
        if media is not None and Image.MIME.get(image.format) != media:
            raise InvalidDocument("PARSE_INVALID_DOCUMENT")
        if image.width * image.height > MAX_PIXELS:
            raise InvalidDocument("PARSE_LIMIT_EXCEEDED")
        if getattr(image, "n_frames", 1) != 1:
            raise InvalidDocument("PARSE_UNSUPPORTED_IMAGE")
        image = ImageOps.exif_transpose(image)
        image.thumbnail((1800, 1800))
        if image.mode in {"RGBA", "LA", "P"}:
            alpha_image = image.convert("RGBA")
            clean = Image.new("RGB", alpha_image.size, "white")
            clean.paste(alpha_image, mask=alpha_image.getchannel("A"))
        else:
            clean = image.convert("RGB")
        clean.save(output, "JPEG", quality=82, optimize=True)
        if output.stat().st_size > MAX_RASTER:
            raise InvalidDocument("PARSE_LIMIT_EXCEEDED")
        return clean.width, clean.height


def page_extract(source, media, path, temp):
    if media == "text/plain":
        yield normalize(source.read_text(encoding="utf-8")), "TEXT", None
        return
    if media == "application/pdf":
        info = run_tool(["pdfinfo", "-box", str(source)], temp / "metadata")
        if re.search(r"^Encrypted:\s+yes", info, re.MULTILINE):
            raise InvalidDocument("PARSE_ENCRYPTED_PDF")
        match = re.search(r"^Pages:\s+([0-9]+)$", info, re.MULTILINE)
        if not match or not 1 <= int(match[1]) <= 20:
            raise InvalidDocument("PARSE_LIMIT_EXCEEDED")
        count = int(match[1])
    else:
        count = 1

    for number in range(1, count + 1):
        image = path / f"page-{number}.jpg"
        text = ""
        if media == "application/pdf":
            page_id = str(number)
            text = run_tool(["pdftotext", "-f", page_id, "-l", page_id, "-layout", "-enc", "UTF-8",
                             str(source), "-"], temp / "native")
            prefix = temp / "page"
            source_raster = prefix.with_suffix(".png")
            subprocess.run(
                ["pdftocairo", "-f", page_id, "-l", page_id, "-singlefile", "-scale-to", "1800", "-png",
                 str(source), str(prefix)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                check=True, timeout=12,
            )
            width, height = raster(source_raster, image)
            source_raster.unlink()
        else:
            width, height = raster(source, image, media)
        method = "NATIVE"
        if not text or "\ufffd" in text:
            text = run_tool(["tesseract", str(image), "stdout", "-l", "eng+spa", "--psm", "3"], temp / "ocr")
            method = "OCR" if text else "UNREADABLE"
        yield text, method, record(image) | {"width": width, "height": height}


def extract(metadata, destination: Path):
    source = ACTIVE / "source"
    content = source.read_bytes()
    if len(content) != metadata["size_bytes"] or sha256(content).hexdigest() != metadata["input_hash"]:
        raise InvalidDocument("ARTIFACT_INVALID")
    resource.setrlimit(resource.RLIMIT_FSIZE, (8 * 1024 * 1024, 8 * 1024 * 1024))
    texts = []
    pages = []
    offset = size = 0
    with TemporaryDirectory(dir="/tmp") as temporary:
        for index, (value, method, image) in enumerate(
            page_extract(source, metadata["media_type"], destination, Path(temporary)), 1,
        ):
            if index > 1:
                offset += 2
                size += 2
            size += len(value.encode())
            if size > MAX_TEXT or "\x00" in value:
                raise InvalidDocument("PARSE_LIMIT_EXCEEDED")
            pages.append({"page": index, "start": offset, "end": offset + len(value), "method": method, "raster": image})
            offset += len(value)
            texts.append(value)
    output = destination / "text.txt"
    write_atomic(output, "\n\n".join(texts).encode())
    write_atomic(destination / "payload.json", json.dumps({
        "version": VERSION, "input": metadata, "text": record(output), "pages": pages,
    }, separators=(",", ":")).encode())


def child():
    metadata = manifest()
    destination = OUTPUT / slot_name(metadata)
    try:
        extract(metadata, destination)
        return 0
    except InvalidDocument as failure:
        write_atomic(destination / "error", str(failure).encode())
    except (Image.DecompressionBombError, Image.DecompressionBombWarning, subprocess.TimeoutExpired):
        write_atomic(destination / "error", b"PARSE_LIMIT_EXCEEDED")
    except (UnidentifiedImageError, UnicodeError, ValueError, OSError, subprocess.SubprocessError):
        write_atomic(destination / "error", b"PARSE_INVALID_DOCUMENT")
    return 1


def supervise(metadata, destination: Path, *, timeout_seconds: float = 60):
    destination.mkdir(mode=0o755, exist_ok=True)
    with subprocess.Popen(
        [sys.executable, __file__, "--job"], stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL, start_new_session=True,
    ) as process:
        try:
            status = process.wait(timeout=timeout_seconds)
            error = None if status == 0 else "PARSER_FAILED"
            if status == 1 and (destination / "error").is_file():
                error = (destination / "error").read_text()[:64]
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()
            error = "PARSER_TIMEOUT"
    write_atomic(destination / "complete.json", json.dumps({"input": metadata, "error": error}).encode())


def serve():
    updated = 0.0
    while True:
        if monotonic() - updated >= 2:
            write_atomic(OUTPUT / "heartbeat", str(time()).encode())
            updated = monotonic()
        try:
            current = manifest()
        except (OSError, ValueError, TypeError, KeyError):
            current = None
        key = slot_name(current) if current is not None else None
        for path in OUTPUT.iterdir():
            if path.name != key and path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)
        if current is not None:
            destination = OUTPUT / key
            if not (destination / "complete.json").is_file():
                if destination.exists():
                    shutil.rmtree(destination)
                supervise(current, destination)
        sleep(0.25)


if __name__ == "__main__":
    if sys.argv[1:] == ["--job"]:
        sys.exit(child())
    serve()
