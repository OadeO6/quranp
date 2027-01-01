"""Errors as answers, and what the log says about them."""

import json
import logging

import httpx
import pytest
from starlette.types import Message
from support import Caller, client_of, refused

from quranp_backend.app import make_public_app
from quranp_backend.platform.settings import Settings
from quranp_backend.platform.telemetry import configure_logs
from quranp_backend.wiring import Backend


async def test_unknown_paths_and_methods(stranger: Caller) -> None:
    assert refused(await stranger.get("/v1/nothing"), 404, "not_found")
    wrong = await stranger.call("DELETE", "/v1/guests")
    assert refused(wrong, 405, "method_not_allowed")
    assert wrong.headers["Allow"] == "POST"


async def test_a_wrong_message_names_its_fields(guest: Caller) -> None:
    answer = await guest.post("/v1/files", {"kind": "audio", "size": "large"})
    assert refused(answer, 422, "invalid")
    assert {field["field"] for field in answer.json()["fields"]} == {"size", "content_type"}
    broken = await guest.http.post(
        "/v1/files", content=b"{", headers={"Authorization": f"Bearer {guest.token}"}
    )
    assert refused(broken, 422, "invalid")


async def test_messages_have_a_largest_size(stranger: Caller) -> None:
    async def endless() -> object:
        for _ in range(40):
            yield b"x" * 64 * 1024

    for body in (b"x" * (1024 * 1024 + 1), endless()):
        headers = {"Idempotency-Key": "k" * 22}
        answer = await stranger.http.post("/v1/guests", content=body, headers=headers)  # type: ignore[arg-type]  # an async iterator is fine
        assert refused(answer, 413, "too_large")


async def test_the_docs_page_is_only_there_when_asked_for(
    backend: Backend, stranger: Caller, settings: Settings
) -> None:
    assert not settings.environment.docs_page  # nobody asked for it here
    assert refused(await stranger.get("/docs"), 404, "not_found")
    async with client_of(make_public_app(backend, docs_page=True)) as http:
        page = await http.get("/docs")
        assert page.status_code == 200
        assert "/v1/openapi.json" in page.text


async def test_a_slash_too_many_is_just_unknown(stranger: Caller) -> None:
    assert refused(await stranger.post("/v1/guests/"), 404, "not_found")


async def test_a_caller_who_hangs_up_is_no_fault_of_ours(
    backend: Backend, inside: httpx.AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    app = make_public_app(backend)
    sent: list[Message] = []

    async def receive() -> Message:
        return {"type": "http.disconnect"}

    async def send(message: Message) -> None:
        sent.append(message)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/v1/guests",
        "raw_path": b"/v1/guests",
        "root_path": "",
        "query_string": b"",
        "headers": [(b"idempotency-key", b"k" * 22), (b"content-length", b"10")],
        "server": ("backend.test", 80),
        "client": ("127.0.0.1", 1),
    }
    await app(scope, receive, send)
    assert [record for record in caplog.records if record.levelname == "ERROR"] == []
    measured = (await inside.get("/metrics")).text
    assert 'route="POST /v1/guests",status="499"' in measured


async def test_made_up_methods_share_one_measurement(
    stranger: Caller, inside: httpx.AsyncClient
) -> None:
    for number in range(20):
        assert refused(
            await stranger.call(f"MADEUP{number}", "/v1/guests"), 405, "method_not_allowed"
        )
    measured = (await inside.get("/metrics")).text
    assert 'route="other /v1/guests",status="405"} 20.0' in measured
    assert "MADEUP" not in measured


async def test_a_fault_of_ours_tells_the_caller_nothing_and_the_log_everything(
    stranger: Caller,
    backend: Backend,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    async def broken(**_: object) -> None:
        raise RuntimeError("the secret inside")

    monkeypatch.setattr(backend.guests, "create_guest", broken)
    handlers, level = logging.root.handlers, logging.root.level
    try:
        configure_logs("info")
        trace_id = "4bf92f3577b34da6a3ce929d0e0e4736"
        answer = await stranger.http.post(
            "/v1/guests?token=hidden", headers={"traceparent": f"00-{trace_id}-00f067aa0ba902b7-01"}
        )
    finally:
        logging.root.handlers, logging.root.level = handlers, level
    assert refused(answer, 500, "internal_error")
    assert "secret" not in answer.text
    printed = capsys.readouterr().out
    lines = [json.loads(line) for line in printed.splitlines()]
    failed = next(line for line in lines if line["msg"] == "a call failed")
    assert "the secret inside" in failed["exception"]
    assert failed["trace_id"] == trace_id
    call = next(line for line in lines if line["msg"] == "call")
    assert (call["route"], call["status"], call["trace_id"]) == ("POST /v1/guests", 500, trace_id)
    assert "hidden" not in printed
