"""What can go wrong with an operation, as the caller may know it.

Services raise these; `api/errors.py` turns them into HTTP answers. The `code` is part of the
public API: programs decide by it.
"""


class OperationError(Exception):
    """An operation that wasn't done, for a reason the caller can understand."""

    code = "invalid"

    def __init__(self, detail: str, *, code: str | None = None) -> None:
        super().__init__(detail)
        self.detail = detail
        if code is not None:
            self.code = code


class InvalidError(OperationError):
    """What was asked for makes no sense."""


class UnauthorizedError(OperationError):
    """We don't know who is calling."""

    code = "unauthorized"


class ForbiddenError(OperationError):
    """We know who is calling, and they may not do this."""

    code = "forbidden"


class NotFoundError(OperationError):
    """There is no such thing, or it is somebody else's. The caller isn't told which."""

    code = "not_found"


class ConflictError(OperationError):
    """The state of things doesn't allow it now."""

    code = "conflict"


class TooLargeError(OperationError):
    """Over a limit on size."""

    code = "too_large"


class UnavailableError(OperationError):
    """Something we depend on can't be reached now; the same call can be tried again."""

    code = "unavailable"


class KeyReusedError(OperationError):
    """An `Idempotency-Key` was used before, for something else."""

    code = "idempotency_key_reused"
