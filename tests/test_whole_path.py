"""What the systems do together when nothing goes wrong."""

import json
import os
import secrets
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from collector import Span
from conftest import Together
from programs import IN_THE_END, OPERATOR, OPERATOR_KEY, eventually
from recordings import sound

from quranp_contracts.result_v1 import Result


def test_a_file_from_its_registration_to_its_confirmation(together: Together) -> None:
    with httpx.Client(base_url=together.backend.url) as http:
        mine, theirs = (
            {"Authorization": f"Bearer {http.post('/v1/guests').json()['token']}"} for _ in range(2)
        )
        body = secrets.token_bytes(300_000)
        message = {"kind": "raw_video", "size": len(body), "content_type": "video/mp4"}
        new = http.post("/v1/files", json=message, headers=mine).json()
        file, link = f"/v1/files/{new['file']}", new["upload"]
        early = http.post(f"{file}/complete", headers=mine)
        assert (early.status_code, early.json()["code"]) == (409, "file_not_uploaded")

        # As a phone would: with the link and the headers it was told, and nothing of ours.
        assert httpx.request(
            link["method"], link["url"], content=body, headers=link["headers"]
        ).is_success
        assert http.post(f"{file}/complete", headers=mine).json()["state"] == "uploaded"
        assert http.get(file, headers=mine).json()["state"] == "uploaded"
        assert http.get(file, headers=theirs).status_code == 404


def upload(http: httpx.Client, body: bytes, kind: str = "audio") -> str:
    """Register, upload and confirm a file, in as many parts as the backend says."""
    message = {"kind": kind, "size": len(body), "content_type": "audio/wav"}
    new = http.post("/v1/files", json=message).json()
    parts = new["upload"].get("parts")
    if parts is None:
        link = new["upload"]
        assert httpx.put(link["url"], content=body, headers=link["headers"]).is_success
        confirmed = http.post(f"/v1/files/{new['file']}/complete")
    else:
        tags = []
        for part in parts:
            piece = body[part["first_byte"] : part["first_byte"] + part["size"]]
            sent = httpx.put(part["url"], content=piece, headers=part["headers"])
            assert sent.is_success, sent.text
            tags.append({"number": part["number"], "etag": sent.headers["ETag"]})
        confirmed = http.post(f"/v1/files/{new['file']}/complete", json={"parts": tags})
    assert confirmed.json()["state"] == "uploaded", confirmed.text
    return str(new["file"])


def ask(http: httpx.Client, file: str, mode: str = "cpu", **headers: str) -> str:
    """Ask for processing."""
    message = {"file": file, "mode": mode}
    answer = http.post("/v1/requests", json=message, headers=headers)
    assert answer.status_code == 202, answer.text
    return str(answer.json()["id"])


def over(http: httpx.Client, request: str, within: float = IN_THE_END) -> dict[str, Any]:
    """Follow a request to its end, which on a busy machine takes long."""
    seen: dict[str, Any] = {}

    def is_over() -> bool:
        seen.update(http.get(f"/v1/requests/{request}").json())
        return "poll_after" not in seen or seen["state"] in {"done", "failed", "cancelled"}

    try:
        eventually(f"{request} is over", is_over, within)
    except AssertionError as error:
        message = f"{error}; it is {seen}"
        raise AssertionError(message) from None
    return dict(http.get(f"/v1/requests/{request}").json())


@pytest.fixture
def guest(together: Together) -> Iterator[httpx.Client]:
    with httpx.Client(base_url=together.backend.url, timeout=20) as http:
        http.headers["Authorization"] = f"Bearer {http.post('/v1/guests').json()['token']}"
        yield http


def test_from_a_recording_to_its_captions(together: Together, guest: httpx.Client) -> None:
    """In parts, through every program, as one trace; then a second time from what is there."""
    file = upload(guest, sound(80, 220))  # 7 MB
    trace_id = secrets.token_hex(16)
    request = ask(guest, file, traceparent=f"00-{trace_id}-{secrets.token_hex(8)}-01")
    seen = over(guest, request)
    assert (seen["state"], seen["reused"]) == ("done", False), seen
    result = guest.get(f"/v1/requests/{request}/result").json()
    assert Result.model_validate(result).translations["made_up"].text == ["1", "2"]

    way = [
        ("quranp-backend", "POST /v1/requests"),
        ("jobline", "POST /v1/jobs"),
        ("quranp-extract-worker", "job extract"),
        ("quranp-extract-worker", "fetch"),
        ("quranp-extract-worker", "store"),
        ("process-worker", "job process"),
        ("quranp-backend", "POST /internal/jobline/events"),
        ("quranp-backend", "finish request"),
    ]

    def whole() -> bool:
        spans = together.traces.of(trace_id)
        known = {span.id for span in spans}
        first = {span.name for span in spans if span.parent not in known}
        steps = {(span.service, span.name) for span in spans}
        return steps.issuperset(way) and first == {"POST /v1/requests"}

    eventually("the trace is whole", whole)

    again = over(guest, ask(guest, file))
    assert (again["state"], again["reused"]) == ("done", True)


def test_the_command_goes_the_whole_way(together: Together, tmp_path: Path) -> None:
    """As a person at a terminal uses it, as a guest and then as an operator."""
    recording, saved = tmp_path / "recitation.wav", tmp_path / "captions.json"
    recording.write_bytes(sound(70, 550))  # in two parts
    quranp = [sys.executable, "-m", "quranp_cli.main", "--server", together.backend.url]
    surroundings = dict(os.environ) | {"XDG_CONFIG_HOME": str(tmp_path)}
    surroundings.pop("QURANP_KEY", None)  # whoever runs these tests may be an operator

    def run(*arguments: str, **more: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(  # noqa: S603  # our own program
            [*quranp, *arguments],
            env=surroundings | more,
            capture_output=True,
            text=True,
            timeout=100,
            check=False,
        )

    done = run("process", str(recording), "--mode", "cpu", "-o", str(saved))
    assert done.returncode == 0, done.stderr
    result = Result.model_validate_json(saved.read_text())
    assert result.translations["made_up"].credit == "Made up by a test"

    recording.write_bytes(b"not a recording at all" * 100)
    failed = run("process", str(recording), "--mode", "cpu")
    assert (failed.returncode, "failed: not_audio" in failed.stderr) == (1, True), failed.stderr
    everybodys = run("failed", "--reason", "not_audio", QURANP_KEY=OPERATOR_KEY)
    request = next(word for word in failed.stderr.split() if word.startswith("r_"))
    assert request in everybodys.stdout


def test_what_is_wrong_with_a_file_is_said(guest: httpx.Client) -> None:
    seen = over(guest, ask(guest, upload(guest, b"not a recording at all" * 100)))
    assert (seen["state"], seen["reason"]) == ("failed", "not_audio")


def test_content_that_was_exchanged_is_refused(guest: httpx.Client) -> None:
    body = sound(3, 330)
    message = {"kind": "audio", "size": len(body), "content_type": "audio/wav"}
    new = guest.post("/v1/files", json=message).json()
    link = new["upload"]
    httpx.put(link["url"], content=body, headers=link["headers"])
    guest.post(f"/v1/files/{new['file']}/complete")
    # The link still works, and this has the right size and type.
    assert httpx.put(link["url"], content=sound(3, 440), headers=link["headers"]).is_success
    seen = over(guest, ask(guest, new["file"]))
    assert (seen["state"], seen["reason"]) == ("failed", "file_changed")


def test_one_request_is_one_trace_through_every_program(together: Together) -> None:
    trace_id = secrets.token_hex(16)
    asked = httpx.post(
        f"{together.backend.url}/v1/ops/echo",
        json={"say": "salaam"},
        headers=OPERATOR | {"traceparent": f"00-{trace_id}-{secrets.token_hex(8)}-01"},
    )
    echo = f"{together.backend.url}/v1/ops/echo/{asked.json()['echo']}"

    def done() -> bool:
        answer = httpx.get(echo, headers=OPERATOR).json()
        return bool(answer["state"] == "done" and answer["said"] == "salaam")

    eventually("the echo comes back", done)

    # The way there and back, step by step: who did it, and what.
    way = [
        ("quranp-backend", "POST /v1/ops/echo"),
        ("quranp-backend", "jobline relay"),
        ("jobline", "POST /v1/jobs"),
        ("pretend-worker", "job echo"),
        ("jobline", "POST /v1/worker/started"),
        ("jobline", "POST /v1/worker/finish"),
        ("quranp-backend", "POST /internal/jobline/events"),
    ]

    def whole() -> bool:
        spans = together.traces.of(trace_id)
        # All of it hangs together: every step's parent is another one, but for the first.
        known = {span.id for span in spans}
        first = {span.name for span in spans if span.parent not in known}
        steps = {(span.service, span.name) for span in spans}
        return steps.issuperset(way) and first == {"POST /v1/ops/echo"}

    eventually("the trace is whole", whole)

    logs = {
        "backend": together.backend.log,
        "jobline": together.jobline.log,
        "worker": "".join(worker.log for worker in together.workers),
    }
    for name, log in logs.items():
        lines = [json.loads(line) for line in log.splitlines() if trace_id in line]
        assert lines, f"no line of the {name} names the trace"
        assert all(line["trace_id"] == trace_id for line in lines)


def test_calls_on_one_connection_keep_their_own_traces(together: Together) -> None:
    """A proxy sends the calls of many users over few connections."""
    sent = [secrets.token_hex(16) for _ in range(12)]
    with httpx.Client(base_url=together.backend.url, headers=OPERATOR) as http:
        # A long message makes the server pause its reading, which once mixed up the traces.
        http.post("/v1/ops/echo", json={"say": "x" * 200_000})
        for number, trace_id in enumerate(sent):
            traceparent = f"00-{trace_id}-{secrets.token_hex(8)}-01"
            http.get(f"/v1/ops/echo/e_{number}?secret=hidden", headers={"traceparent": traceparent})

    def calls(trace_id: str) -> list[Span]:
        return [s for s in together.traces.of(trace_id) if s.name.startswith("GET /v1/ops")]

    eventually("each call is in its trace", lambda: all(len(calls(trace)) == 1 for trace in sent))
    assert not any("hidden" in calls(trace)[0].attributes for trace in sent)


def test_questions_about_health_leave_no_traces(together: Together) -> None:
    together.traces.forget()
    for _ in range(3):
        together.backend.ready()
        time.sleep(1.1)
    names = {span.name for span in together.traces.all()}
    assert not {name for name in names if "ready" in name or name in {"connect", "SELECT 1"}}


def test_an_answer_on_an_open_connection_comes_at_once(together: Together) -> None:
    with httpx.Client(base_url=together.backend.url) as http:
        took = [http.get("/healthz").elapsed.total_seconds() for _ in range(30)]
    # The quickest, because the machine may be busy. What this guards against delays every answer
    # but the first by 40 ms.
    assert min(took[1:]) < 0.03


def test_everybody_leaves_when_asked(together: Together) -> None:
    for program in together.everything[::-1]:
        assert program.stop() == 0, program.log[-2000:]
        program.start()
    together.backend.wait_ready()
