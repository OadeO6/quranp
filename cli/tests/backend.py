"""A backend and a storage in memory, which fail when the test wants them to.

It is no kinder than the real one: a call that contracts/api/openapi.json doesn't describe, or a
message that isn't as it says, is a mistake of the tool and fails the test.
"""

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
from jsonschema import Draft202012Validator

API: dict[str, Any] = json.loads(
    (Path(__file__).parents[2] / "contracts/api/openapi.json").read_text()
)
RESULT = {"captions": [{}, {}], "check_advised": False, "translations": {}}
FILE, REQUEST = "f_" + "a" * 26, "r_" + "b" * 26


def described(method: str, path: str) -> dict[str, Any]:
    """Return what the API says of a call."""
    for template, calls in API["paths"].items():
        if re.fullmatch(re.sub(r"\{\w+\}", "[a-z2-7_]+", template), path):
            call: dict[str, Any] = calls[method.lower()]
            return call
    raise AssertionError(f"the API has no {method} {path}")


def check(schema: dict[str, Any], value: object) -> None:
    Draft202012Validator(schema | {"components": API["components"]}).validate(value)


@dataclass
class FakeBackend:
    """Answers the calls the tool makes, as the real one would."""

    states: list[dict[str, Any]] = field(
        default_factory=lambda: [{"state": "queued", "poll_after": 0}, {"state": "done"}]
    )
    """What a request says of itself, one after the other; the last one stays."""
    part_size: int | None = None
    """Uploads come in parts of this size."""
    troubles: dict[str, list[int | str]] = field(default_factory=dict)
    """By path: what to answer before it works. A status; `lost` breaks the connection before the
    call arrived, `unheard` after it did its work; more after a status goes into the answer."""
    failed: list[list[dict[str, Any]]] = field(default_factory=lambda: [[]])
    """Pages of failed requests."""
    hooks: dict[str, Callable[[], None]] = field(default_factory=dict)
    """By path: what happens while the call is under way."""

    calls: list[tuple[str, str, Any, str | None]] = field(default_factory=list)
    """Method, path, message and token of each call that got through."""
    keys: dict[str, int] = field(default_factory=dict)
    """How often each Idempotency-Key was used."""
    stored: dict[str, bytes] = field(default_factory=dict)

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._answer)

    def made(self, path: str) -> list[Any]:
        """Return the messages of the calls to a path."""
        return [message for _, called, message, _ in self.calls if called == path]

    def _answer(self, request: httpx.Request) -> httpx.Response:
        path, body = request.url.path, request.read()
        if hook := self.hooks.get(path):
            hook()
        trouble = self.troubles[path].pop(0) if self.troubles.get(path) else None
        if trouble == "lost":
            raise httpx.ConnectError("lost", request=request)
        if request.url.host == "storage.test":
            return self._store(path, body, request, trouble)
        if trouble not in {None, "unheard"}:
            problem = {"code": f"c{trouble}", "detail": f"no: {trouble}"}
            wrong = [{"field": "mode", "problem": "isn't one"}] if trouble == 422 else []
            return httpx.Response(int(str(trouble)), json=problem | {"fields": wrong})
        if key := request.headers.get("Idempotency-Key"):
            self.keys[key] = self.keys.get(key, 0) + 1
        answer = self._do(request, path, json.loads(body) if body else None)
        if trouble == "unheard":
            raise httpx.ReadTimeout("no answer", request=request)
        return httpx.Response(200, content=json.dumps(answer))  # in ASCII, whatever it holds

    def _do(self, request: httpx.Request, path: str, message: Any) -> dict[str, Any]:  # noqa: ANN401  # JSON
        call = described(request.method, path)
        queries = {p["name"]: p["schema"] for p in call.get("parameters", ()) if p["in"] == "query"}
        for name, value in request.url.params.items():
            assert name in queries, f"{path} takes no {name}"
            check(queries[name], value)
        if message is not None or call.get("requestBody", {}).get("required"):
            check(call["requestBody"]["content"]["application/json"]["schema"], message)
        token = request.headers.get("Authorization", "").removeprefix("Bearer ") or None
        assert token or path == "/v1/guests"
        self.calls.append((request.method, path, message, token))
        cursor = (message or {}).get("cursor") or request.url.params.get("cursor")
        answers: dict[str, Callable[[], dict[str, Any]]] = {
            "/v1/guests": lambda: {"token": f"qg_of_{request.url.host}_{len(self.calls)}"},
            "/v1/files": lambda: {"file": FILE, "upload": self._links(message["size"])},
            f"/v1/files/{FILE}/complete": lambda: {"state": "uploaded"},
            f"/v1/requests/{REQUEST}/result": lambda: RESULT,
            f"/v1/requests/{REQUEST}/cancel": self._cancel,
            "/v1/sources": lambda: {
                "default": "yusuf_ali",
                "sources": [_source("yusuf_ali", "available"), _source("owned", "unavailable")],
            },
            "/v1/ops/failed": lambda: self._page(cursor),
            "/v1/ops/failed/rerun": lambda: self._page(cursor),
        }
        if (request.method, path) == ("GET", "/v1/requests"):
            return self._page(cursor)
        return answers.get(path, self._request)()

    def _store(
        self, path: str, body: bytes, request: httpx.Request, trouble: int | str | None
    ) -> httpx.Response:
        assert int(request.headers["Content-Length"]) == len(body)
        if trouble is not None:
            status, _, code = str(trouble).partition(" ")
            return httpx.Response(int(status), text=f"<Error><Code>{code}</Code></Error>")
        self.stored[path] = body
        return httpx.Response(200, headers={"ETag": f'"{path[1:]}"'})

    def _links(self, size: int) -> dict[str, Any]:
        if self.part_size is None:
            return {"url": "https://storage.test/whole", "headers": {"Content-Length": str(size)}}
        starts = range(0, size, self.part_size)
        sizes = [min(self.part_size, size - start) for start in starts]
        return {
            "parts": [
                {
                    "number": number, "first_byte": start, "size": length,
                    "url": f"https://storage.test/part{number}",
                    "headers": {"Content-Length": str(length)},
                }
                for number, (start, length) in enumerate(zip(starts, sizes, strict=True), 1)
            ]
        }  # fmt: skip

    def _request(self) -> dict[str, Any]:
        state = self.states.pop(0) if len(self.states) > 1 else self.states[0]
        return {"id": REQUEST, "reused": False, "mode_asked": "cpu"} | state

    def _cancel(self) -> dict[str, Any]:
        over = self.states[0]["state"] in {"done", "failed"}
        return self._request() | ({} if over else {"state": "cancelled"})

    def _page(self, cursor: str | None) -> dict[str, Any]:
        number = int(cursor or 0)
        page: dict[str, Any] = {"requests": self.failed[number]}
        return page | ({"next": str(number + 1)} if number + 1 < len(self.failed) else {})


def _source(name: str, status: str) -> dict[str, str]:
    return {
        "source": name, "language": "en", "edition": "An edition", "translator": "Somebody",
        "status": status, "credit": "",
    }  # fmt: skip
