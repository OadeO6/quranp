"""Our own IDs: a letter for what they name, and 128 random bits."""

import secrets

_ALPHABET = "abcdefghijklmnopqrstuvwxyz234567"
_LENGTH = 26  # letters of five bits each: 130 bits


def new_id(prefix: str) -> str:
    """Make an ID such as `f_k3v9…`."""
    return f"{prefix}_{''.join(secrets.choice(_ALPHABET) for _ in range(_LENGTH))}"
