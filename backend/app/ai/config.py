"""Operator-only configuration for the compatible HTTPS provider."""

from dataclasses import dataclass, field
import os
import re
from urllib.parse import urlsplit

from app.config import ConfigurationError, read_secret, required

MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,119}")
GEMINI_ORIGIN = "https://generativelanguage.googleapis.com"
GEMINI_MODEL = "gemini-4-hydrogen"


def endpoint(origin: str) -> str:
    try:
        url = urlsplit(origin)
        url.port
        if (
            url.scheme != "https" or not url.hostname or url.username is not None
            or origin != f"https://{url.netloc}" or "\\" in url.netloc
            or any(char.isspace() or ord(char) < 32 for char in origin)
        ):
            raise ValueError
    except ValueError:
        raise ConfigurationError("Invalid AI_ORIGIN") from None
    return origin + "/v1/chat/completions"


def bounded_int(name: str, minimum: int, maximum: int, default: int | None = None) -> int:
    value = os.getenv(name, str(default) if default is not None else "")
    if not re.fullmatch(r"[0-9]{1,10}", value) or not minimum <= int(value) <= maximum:
        raise ConfigurationError(f"Missing or invalid setting: {name}")
    return int(value)


@dataclass(frozen=True)
class ProviderSettings:
    origin: str
    text_model: str
    vision_model: str | None
    key: str = field(repr=False)
    context_limit: int = 24_000
    output_limit: int = 2_000
    timeout_seconds: int = 25
    max_calls: int = 12
    max_vision_calls: int = 4
    max_run_tokens: int = 120_000
    max_run_microusd: int = 100_000
    input_microusd_per_million: int = 0
    output_microusd_per_million: int = 0
    kind: str = "compatible"
    billable: bool = False

    def __post_init__(self):
        endpoint(self.origin)
        if not MODEL.fullmatch(self.text_model) or self.vision_model and not MODEL.fullmatch(self.vision_model):
            raise ConfigurationError("Invalid AI model identifier")
        if not re.fullmatch(r"[!-~]{32,4096}", self.key):
            raise ConfigurationError("Invalid AI credential")
        if self.kind == "gemini" and (
            self.origin != GEMINI_ORIGIN or self.text_model != GEMINI_MODEL or self.vision_model != GEMINI_MODEL
        ):
            raise ConfigurationError("Gemini requires the fixed endpoint and model")
        if self.kind == "gemini":
            prices = (self.input_microusd_per_million, self.output_microusd_per_million)
            if (self.billable and min(prices) <= 0) or (not self.billable and any(prices)):
                raise ConfigurationError("Gemini prices must match the authorized billing mode")
        if self.kind not in {"compatible", "gemini"}:
            raise ConfigurationError("Invalid AI_PROVIDER")

    @classmethod
    def load(cls):
        kind = os.getenv("AI_PROVIDER", "compatible")
        if kind not in {"compatible", "gemini"}:
            raise ConfigurationError("Invalid AI_PROVIDER")
        gemini = kind == "gemini"
        billable = gemini and os.getenv("GEMINI_ALLOW_BILLABLE") == "1"
        if gemini:
            free_tier = os.getenv("GEMINI_FREE_TIER_CONFIRMED")
            if billable and free_tier == "1":
                raise ConfigurationError("Choose one Gemini billing mode")
            if not billable:
                if free_tier == "0":
                    return None
                if free_tier != "1":
                    raise ConfigurationError("Confirm the Gemini project uses the Free tier or authorize billable use")
        if not gemini and not os.getenv("AI_ORIGIN"):
            if any(os.getenv(name) for name in ("AI_KEY_FILE", "AI_TEXT_MODEL", "AI_VISION_MODEL")):
                raise ConfigurationError("AI_ORIGIN is required when AI is configured")
            return None
        return cls(
            origin=GEMINI_ORIGIN if gemini else required("AI_ORIGIN"),
            text_model=GEMINI_MODEL if gemini else required("AI_TEXT_MODEL"),
            vision_model=GEMINI_MODEL if gemini else os.getenv("AI_VISION_MODEL") or None,
            key=required("GEMINI_API_KEY") if gemini else read_secret("AI_KEY"),
            context_limit=bounded_int("AI_CONTEXT_LIMIT", 4096, 128_000, 24_000),
            output_limit=bounded_int("AI_OUTPUT_LIMIT", 256, 8192, 2000),
            timeout_seconds=bounded_int("AI_TIMEOUT_SECONDS", 5, 60, 60 if gemini else 25),
            max_calls=bounded_int("AI_MAX_CALLS", 1, 20, 12),
            max_vision_calls=bounded_int("AI_MAX_VISION_CALLS", 1, 10, 4),
            max_run_tokens=bounded_int("AI_MAX_RUN_TOKENS", 4096, 512_000, 120_000),
            max_run_microusd=bounded_int("AI_MAX_RUN_MICROUSD", 1, 10_000_000, 100_000),
            input_microusd_per_million=bounded_int("AI_INPUT_MICROUSD_PER_MILLION", 0, 1_000_000_000,
                                                   0 if gemini and not billable else None),
            output_microusd_per_million=bounded_int("AI_OUTPUT_MICROUSD_PER_MILLION", 0, 1_000_000_000,
                                                    0 if gemini and not billable else None),
            kind=kind, billable=billable,
        )
