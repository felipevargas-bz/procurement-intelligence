"""Decimal money conversion using direct or crossed frozen rates."""

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP, localcontext
import re

from app.domain.rules import Money

ROUNDING_VERSION = "half-up-2-v1"
RATE = re.compile(r"(?:0|[1-9][0-9]{0,17})(?:\.[0-9]{1,8})?")


def rate_decimal(value: str):
    if not RATE.fullmatch(value):
        raise ValueError("Enter a positive decimal rate with up to eight fractional digits")
    number = Decimal(value)
    if not number or len(number.as_tuple().digits) > 18:
        raise ValueError("Rates must be positive and contain at most 18 significant digits")
    return number


@dataclass(frozen=True)
class Conversion:
    amount: str
    currency: str
    unrounded: str
    direction: str
    rounding: str = ROUNDING_VERSION
    rate_ids: tuple[str, ...] = ()


def conversion_path(source: str, target: str, snapshots: list[dict]):
    def leg(start, end):
        for rate in snapshots:
            if (rate["base_currency"], rate["quote_currency"]) == (start, end):
                return rate, "DIRECT"
            if (rate["quote_currency"], rate["base_currency"]) == (start, end):
                return rate, "INVERSE"
        return None

    if source == target:
        return []
    direct = leg(source, target)
    if direct:
        return [direct]
    currencies = {rate[key] for rate in snapshots for key in ("base_currency", "quote_currency")}
    for intermediate in sorted(currencies - {source, target}):
        first, second = leg(source, intermediate), leg(intermediate, target)
        if first and second:
            return [first, second]
    return None


def convert(money: Money, currency: str, snapshot: dict | list[dict] | None) -> Conversion | None:
    amount = Decimal(money.amount)
    snapshots = snapshot if isinstance(snapshot, list) else [snapshot] if snapshot else []
    path = conversion_path(money.currency, currency, snapshots)
    if path is None:
        return None
    with localcontext() as settings:
        settings.prec = 64
        numerator, denominator = amount, Decimal(1)
        for snapshot, direction in path:
            rate = rate_decimal(snapshot["rate"])
            if direction == "DIRECT":
                numerator *= rate
            else:
                denominator *= rate
        converted = numerator / denominator if denominator != 1 else numerator
        rounded = converted.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if rounded >= Decimal("1e18"):
            raise ValueError("The converted amount exceeds the supported range")
        direction = "CROSS" if len(path) > 1 else path[0][1] if path else "IDENTITY"
        return Conversion(format(rounded, "f"), currency, format(converted, "f"), direction,
                          rate_ids=tuple(rate["id"] for rate, _ in path if "id" in rate))
