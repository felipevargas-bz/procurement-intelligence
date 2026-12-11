import re
from secrets import token_urlsafe
from threading import BoundedSemaphore
from unicodedata import normalize

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError, InvalidHashError

HASHER = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=1)
USERNAME = re.compile(r"[A-Za-z0-9._-]{3,64}")
VERIFICATIONS = BoundedSemaphore(2)
# Common password variants after removing punctuation and whitespace.
COMMON = frozenset({
    "123456789012345", "0123456789012345", "12345678901234567890",
    "000000000000000", "111111111111111", "1234567812345678",
    "passwordpassword", "password123456789", "letmeinletmeinletmein",
    "password12345678", "password1234567", "qwertyqwertyqwerty",
    "qwertyuiopasdfghjkl", "qwertyuiopasdfghjklzxcvbnm",
    "adminadminadmin", "iloveyouiloveyou", "123456789qwerty",
    "qwerty1234567890", "correcthorsebatterystaple", "changemechangeme",
})


def normalized_username(value: str) -> str | None:
    return value.lower() if USERNAME.fullmatch(value) else None


def normalized_password(value: str) -> str | None:
    result = normalize("NFC", value)
    return result if 15 <= len(result) <= 128 else None


def new_password(value: str) -> str:
    result = normalized_password(value)
    if result is None:
        raise ValueError("Password must contain 15 to 128 characters.")
    blocklist_key = "".join(character for character in result.casefold() if character.isalnum())
    if blocklist_key in COMMON or len(set(result)) == 1:
        raise ValueError("Choose a less common password.")
    return result


def dummy_hash() -> str:
    return HASHER.hash(token_urlsafe(32))


def verify(encoded_hash: str, value: str) -> bool:
    try:
        return HASHER.verify(encoded_hash, value)
    except (VerificationError, InvalidHashError):
        return False
