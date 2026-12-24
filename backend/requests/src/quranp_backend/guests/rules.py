"""The rules of the guests module: what tokens look like."""

import hashlib
import re
import secrets

_GUEST_PREFIX = "qg_"
_OPERATOR_PREFIX = "qo_"
_LEAST_RANDOM = 32
_OPERATOR_NAME = re.compile(r"[a-z][a-z0-9-]{0,49}")


def new_guest_token() -> str:
    """Make a guest's token: 256 random bits."""
    return _GUEST_PREFIX + secrets.token_urlsafe(32)


def new_operator_key() -> str:
    """Make an operator's key: 256 random bits."""
    return _OPERATOR_PREFIX + secrets.token_urlsafe(32)


def is_operator_key(token: str) -> bool:
    """Whether a token says that it belongs to an operator."""
    return token.startswith(_OPERATOR_PREFIX)


def is_good_operator_key(key: str) -> bool:
    """Whether a key somebody chose can be one: only what nobody can guess is safe as a hash."""
    return is_operator_key(key) and len(key) >= len(_OPERATOR_PREFIX) + _LEAST_RANDOM


def hash_token(token: str) -> bytes:
    """What we keep of a token. A plain hash is enough: nobody can guess 256 random bits."""
    return hashlib.sha256(token.encode()).digest()


def is_operator_name(name: str) -> bool:
    """Whether a name can be an operator's."""
    return _OPERATOR_NAME.fullmatch(name) is not None
