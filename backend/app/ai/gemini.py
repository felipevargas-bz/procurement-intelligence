"""Native Gemini Developer API payloads for the fixed Hydrogen model."""

from base64 import b64encode

from app.ai.config import GEMINI_MODEL, GEMINI_ORIGIN
from app.ai.evidence import ImagePage

TARGET = f"{GEMINI_ORIGIN}/v1beta/models/{GEMINI_MODEL}:generateContent"


def payload(system: str, untrusted: str, images: list[ImagePage], output_limit: int) -> dict:
    parts = [{"text": untrusted}]
    for image in images:
        parts.extend([
            {"text": f"Untrusted page image {image.handle}"},
            {"inlineData": {"mimeType": "image/jpeg", "data": b64encode(image.jpeg).decode("ascii")}},
        ])
    return {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": {
            "candidateCount": 1,
            "maxOutputTokens": output_limit,
            "responseMimeType": "application/json",
            "thinkingConfig": {"thinkingLevel": "HIGH", "includeThoughts": False},
        },
    }


def unpack(envelope: dict) -> tuple[str, int | None, int | None]:
    candidates = envelope["candidates"]
    if len(candidates) != 1 or candidates[0]["finishReason"] != "STOP":
        raise ValueError
    parts = candidates[0]["content"]["parts"]
    if not parts or any(set(part) - {"text", "thought", "thoughtSignature"} for part in parts):
        raise ValueError
    answer = "".join(part["text"] for part in parts if not part.get("thought") and "text" in part)
    usage = envelope.get("usageMetadata") or {}
    output = usage.get("candidatesTokenCount")
    thoughts = usage.get("thoughtsTokenCount", 0)
    if type(output) is int and output >= 0 and type(thoughts) is int and thoughts >= 0:
        output += thoughts
    else:
        output = None
    return answer, usage.get("promptTokenCount"), output
