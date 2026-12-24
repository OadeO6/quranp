"""What the systems do together when nothing goes wrong."""

import json
import secrets
import time

import httpx
from collector import Span
from conftest import Together
from programs import OPERATOR, eventually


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
    for program in (*together.workers, together.backend):
        assert program.stop() == 0, program.log[-2000:]
        program.start()
    together.backend.wait_ready()
