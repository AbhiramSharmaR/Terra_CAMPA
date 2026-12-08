"""ULID identifiers for run IDs.

Universally Unique Lexicographically Sortable Identifiers.  128 bits:
48-bit millisecond timestamp + 80 bits of randomness, encoded in Crockford
base-32 (26 characters total).  Pure standard library; no external dependency.
"""

from __future__ import annotations

import secrets
import time

_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_ALPHABET_INDEX = {ch: i for i, ch in enumerate(_ALPHABET)}

_TIMESTAMP_CHARS = 10   # ceil(48 bits / 5 bits per char)
_RANDOM_CHARS = 16      # ceil(80 bits / 5 bits per char)
_TOTAL_CHARS = _TIMESTAMP_CHARS + _RANDOM_CHARS  # 26


def _encode_uint64(value: int, width: int) -> str:
    """Encode a non-negative integer as Crockford base-32 of fixed width."""
    if value < 0:
        raise ValueError("value must be non-negative")
    chars: list[str] = []
    for _ in range(width):
        value, rem = divmod(value, 32)
        chars.append(_ALPHABET[rem])
    if value != 0:
        raise ValueError("value too large for width %d" % width)
    return "".join(reversed(chars))


def ulid() -> str:
    """Generate a ULID string (26 Crockford base-32 characters)."""

    timestamp_ms = int(time.time() * 1000)
    random_int = int.from_bytes(secrets.token_bytes(10), "big")
    return _encode_uint64(timestamp_ms, _TIMESTAMP_CHARS) + _encode_uint64(
        random_int, _RANDOM_CHARS
    )


def parse_ulid(value: str) -> tuple[int, int]:
    """Parse a ULID into ``(timestamp_ms, random_int)`` for validation."""

    if len(value) != _TOTAL_CHARS:
        raise ValueError("ULID must be %d characters" % _TOTAL_CHARS)
    timestamp = 0
    random_int = 0
    for ch in value[:_TIMESTAMP_CHARS]:
        if ch not in _ALPHABET_INDEX:
            raise ValueError("invalid ULID character %r" % ch)
        timestamp = timestamp * 32 + _ALPHABET_INDEX[ch]
    for ch in value[_TIMESTAMP_CHARS:]:
        if ch not in _ALPHABET_INDEX:
            raise ValueError("invalid ULID character %r" % ch)
        random_int = random_int * 32 + _ALPHABET_INDEX[ch]
    return timestamp, random_int


def is_ulid(value: str) -> bool:
    """Return True if ``value`` is a well-formed ULID."""

    try:
        parse_ulid(value)
    except ValueError:
        return False
    return True
