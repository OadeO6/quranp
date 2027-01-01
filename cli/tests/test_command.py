"""The command, from its arguments to what it prints, saves and answers with."""

import contextlib
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from backend import FILE, REQUEST, RESULT, FakeBackend

from quranp_cli import api, main, uploading

type Run = Callable[..., int]
OPERATOR = "qo_" + "k" * 40


@pytest.fixture
def backend() -> FakeBackend:
    return FakeBackend()


@pytest.fixture
def run(backend: FakeBackend, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Run:
    """Run the command as a guest on a machine of its own, and return its exit code."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.delenv("QURANP_KEY", raising=False)
    monkeypatch.delenv("QURANP_SERVER", raising=False)
    monkeypatch.setattr(api, "_FIRST_WAIT", 0.001)
    client = httpx.Client

    def connect(**options: object) -> httpx.Client:
        return client(transport=backend.transport(), **options)  # type: ignore[arg-type]  # passed on

    monkeypatch.setattr(httpx, "Client", connect)

    def run(*arguments: str) -> int:
        monkeypatch.setattr(sys, "argv", ["quranp", *arguments])
        with pytest.raises(SystemExit) as ended:
            main.main()
        code = ended.value.code
        assert isinstance(code, int)
        return code

    return run


@pytest.fixture
def video(tmp_path: Path) -> Path:
    path = tmp_path / "تلاوة.mp4"
    path.write_bytes(bytes(range(256)) * 10)
    return path


def interrupt() -> None:
    signal.raise_signal(signal.SIGINT)


# --- the way of a recording


def test_a_video_goes_in_and_captions_come_out(
    run: Run, backend: FakeBackend, video: Path, tmp_path: Path
) -> None:
    saved = tmp_path / "out.json"
    more = ("--source", "yusuf_ali", "--source", "owned", "--allow-unverified", "--waqf")
    assert run("process", str(video), "--mode", "cpu", *more, "-o", str(saved)) == 0
    assert json.loads(saved.read_text()) == RESULT
    assert backend.stored == {"/whole": video.read_bytes()}
    assert backend.made("/v1/files") == [
        {"kind": "raw_video", "size": 2560, "content_type": "video/mp4"}
    ]
    assert backend.made("/v1/requests") == [
        {
            "file": FILE, "mode": "cpu", "sources": ["yusuf_ali", "owned"],
            "options": {"waqf": True}, "allow_unverified": True, "force": False,
        }
    ]  # fmt: skip


def test_the_result_can_go_to_another_program(
    run: Run, video: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run("process", str(video), "--mode", "cpu") == 0
    assert json.loads(capsys.readouterr().out) == RESULT  # and nothing else


@pytest.mark.parametrize(
    ("name", "kind", "content_type"),
    [
        ("a.m4a", "audio", "audio/mp4"),
        ("a.3gp", "raw_video", "video/3gpp"),
        ("a.TS", "raw_video", "video/mp2t"),
        ("a.amr", "audio", "audio/amr"),
    ],
)
def test_what_a_file_is_doesnt_depend_on_the_machine(  # noqa: PLR0917  # three of them vary
    run: Run, backend: FakeBackend, tmp_path: Path, name: str, kind: str, content_type: str
) -> None:
    (tmp_path / name).write_bytes(b"x")
    assert run("process", str(tmp_path / name), "--mode", "cpu") == 0
    assert backend.made("/v1/files") == [{"kind": kind, "size": 1, "content_type": content_type}]


def test_an_uploaded_file_needs_no_upload(run: Run, backend: FakeBackend) -> None:
    assert run("process", FILE, "--mode", "gpu") == 0
    assert backend.made("/v1/files") == []


def test_a_large_file_goes_in_parts_and_a_part_that_fails_goes_again(
    run: Run, backend: FakeBackend, video: Path
) -> None:
    backend.part_size = 1000
    backend.troubles = {"/part2": ["lost", 500, 429, "400 RequestTimeout"]}
    assert run("process", str(video), "--mode", "cpu") == 0
    assert b"".join(backend.stored[f"/part{n}"] for n in (1, 2, 3)) == video.read_bytes()
    assert backend.made(f"/v1/files/{FILE}/complete") == [
        {"parts": [{"number": n, "etag": f'"part{n}"'} for n in (1, 2, 3)]}
    ]


def test_a_part_that_took_long_is_sent_again_all_the_same(
    run: Run, backend: FakeBackend, video: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On a slow line, one part takes longer than we would wait for a storage that is away."""
    monkeypatch.setattr(uploading, "_PATIENCE", 0.05)
    backend.part_size = 1000
    backend.troubles = {"/part2": ["lost"] * 3}
    backend.hooks = {"/part2": lambda: time.sleep(0.2)}
    assert run("process", str(video), "--mode", "cpu") == 0
    assert set(backend.stored) == {"/part1", "/part2", "/part3"}


def test_patience_with_storage_begins_at_the_first_trouble(
    run: Run, backend: FakeBackend, video: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On a slow line a part may be under way for longer than that before anything goes wrong."""
    now = [0.0]
    monkeypatch.setattr(uploading, "time", SimpleNamespace(monotonic=lambda: now[0]))
    backend.part_size = 1000
    backend.troubles = {"/part2": ["lost"] * 8}

    def ten_minutes_the_first_time() -> None:
        now[0] = 600.0

    backend.hooks = {"/part2": ten_minutes_the_first_time}
    assert run("process", str(video), "--mode", "cpu") == 0
    assert set(backend.stored) == {"/part1", "/part2", "/part3"}


def test_a_part_that_is_told_to_stop_says_nothing_more(video: Path) -> None:
    said: list[str] = []

    def answer(_: httpx.Request) -> httpx.Response:
        way._stop.set()  # noqa: SLF001  # another part was refused meanwhile
        return httpx.Response(500)

    with httpx.Client(transport=httpx.MockTransport(answer)) as storage:
        way = uploading.Upload(
            storage, uploading.Recording(video), told=lambda _: None, troubled=said.append
        )
        part = {"number": 1, "first_byte": 0, "size": 9, "url": "https://s.test", "headers": {}}
        with pytest.raises(uploading._StoppedError):  # noqa: SLF001  # as its thread sees it
            way._send_part(part)  # noqa: SLF001  # without the other threads
    assert said == []


def test_a_storage_that_stays_away_ends_the_upload(
    run: Run,
    backend: FakeBackend,
    video: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(uploading, "_PATIENCE", 0.05)
    backend.troubles = {"/whole": ["lost"] * 1000}
    assert run("process", str(video), "--mode", "cpu") == 1
    said = capsys.readouterr().err
    assert "storage doesn't take the file (ConnectError), trying again" in said
    assert "storage doesn't take the file: ConnectError" in said
    assert len(backend.troubles["/whole"]) > 900  # it was tried some times, and not without end


def test_a_call_that_is_lost_is_made_again_with_the_same_key(
    run: Run, backend: FakeBackend, video: Path
) -> None:
    backend.troubles = {
        "/v1/requests": ["lost", "unheard", 503], f"/v1/requests/{REQUEST}": [502],
    }  # fmt: skip
    assert run("process", str(video), "--mode", "cpu") == 0
    # The one whose answer got lost had been done; the backend knows it by its key.
    assert sorted(backend.keys.values()) == [1, 1, 1, 2]


# --- what goes wrong, and when that is said


def test_a_refusal_is_said_with_its_reason_and_not_repeated(
    run: Run, backend: FakeBackend, video: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    backend.troubles = {"/v1/requests": [422, 422]}
    assert run("process", str(video), "--mode", "cpu") == 1
    said = capsys.readouterr().err
    assert "no: 422; mode: isn't one" in said
    assert f"uploaded as {FILE}" in said  # so that the upload isn't lost
    assert backend.troubles == {"/v1/requests": [422]}


@pytest.mark.parametrize(
    ("arguments", "complaint"),
    [
        (["--source", "Yusuf Ali"], "there is no source Yusuf Ali"),
        (["--source", "owned"], "owned needs its owner's permission"),
        (["--force"], "only an operator can"),
        (["-o", "/proc/nowhere/out.json"], "nothing can be saved"),
    ],
)
def test_what_can_be_known_is_said_before_the_upload(  # noqa: PLR0917  # two of them vary
    run: Run,
    backend: FakeBackend,
    video: Path,
    capsys: pytest.CaptureFixture[str],
    arguments: list[str],
    complaint: str,
) -> None:
    assert run("process", str(video), "--mode", "cpu", *arguments) == 1
    assert complaint in capsys.readouterr().err
    assert backend.made("/v1/files") == []


@pytest.mark.parametrize("name", ["the same", "another way there", "a link", "a hard link"])
def test_the_result_never_replaces_the_recording(
    run: Run,
    backend: FakeBackend,
    video: Path,
    capsys: pytest.CaptureFixture[str],
    name: str,
) -> None:
    recorded = video.read_bytes()
    link = video.with_name("link.json")
    around = video.parent / ".." / video.parent.name / video.name
    output = {"the same": video, "another way there": around}.get(name, link)
    if name == "a link":
        link.symlink_to(video)
    if name == "a hard link":
        link.hardlink_to(video)
    assert run("process", str(video), "--mode", "cpu", "-o", str(output)) == 1
    assert "is the recording itself" in capsys.readouterr().err
    assert backend.made("/v1/files") == []
    assert video.read_bytes() == recorded


def test_a_result_is_saved_whole_or_not_at_all(
    run: Run, video: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    saved, before = tmp_path / "out.json", tmp_path / "before"
    saved.write_text("an older result")
    before.hardlink_to(saved)
    assert run("process", str(video), "--mode", "cpu", "-o", str(saved)) == 0
    assert json.loads(saved.read_text()) == RESULT
    assert before.read_text() == "an older result"  # it was replaced, and not written over

    def full(*_: object) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(Path, "replace", full)
    there = sorted(tmp_path.iterdir())
    assert run("process", str(video), "--mode", "cpu", "-o", str(before)) == 1
    assert before.read_text() == "an older result"
    assert sorted(tmp_path.iterdir()) == there  # nothing half done lies about


def test_a_recording_that_cant_be_read_is_never_registered(
    run: Run, backend: FakeBackend, video: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened = Path.open

    def refuse(path: Path, *how: Any, **more: Any) -> Any:  # noqa: ANN401  # passed on
        if path == video:
            raise PermissionError(13, "Permission denied", str(path))
        return opened(path, *how, **more)

    monkeypatch.setattr(Path, "open", refuse)
    assert run("process", str(video), "--mode", "cpu") == 1
    assert backend.made("/v1/files") == []


def test_what_isnt_a_recording_is_never_registered(
    run: Run, backend: FakeBackend, tmp_path: Path
) -> None:
    (tmp_path / "notes.txt").write_text("x")
    (tmp_path / "empty.mp4").touch()
    assert run("process", str(tmp_path / "notes.txt"), "--mode", "cpu") == 1
    assert run("process", str(tmp_path / "empty.mp4"), "--mode", "cpu") == 1
    assert run("process", str(tmp_path / "missing.mp4"), "--mode", "cpu") == 2
    assert backend.made("/v1/files") == []


@pytest.mark.parametrize("size", [100, 5000])
def test_a_file_that_changes_meanwhile_isnt_confirmed(
    run: Run, backend: FakeBackend, video: Path, size: int, capsys: pytest.CaptureFixture[str]
) -> None:
    """One that is cut, and one that still grows, such as a recording that goes on."""
    backend.hooks = {"/v1/files": lambda: os.truncate(video, size)}
    assert run("process", str(video), "--mode", "cpu") == 1
    assert "changed while it was uploaded" in capsys.readouterr().err
    assert backend.made(f"/v1/files/{FILE}/complete") == []


def test_storage_that_refuses_ends_all_parts_at_once(
    run: Run,
    backend: FakeBackend,
    video: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(api, "_FIRST_WAIT", 30.0)  # as long as a part may wait for its next try
    backend.part_size = 1000
    backend.troubles = {"/part1": [500], "/part2": ["403 AccessDenied"], "/part3": [500]}
    begun = time.monotonic()
    assert run("process", str(video), "--mode", "cpu") == 1
    assert time.monotonic() - begun < 15
    assert "HTTP 403, AccessDenied" in capsys.readouterr().err


def test_a_part_that_is_refused_stops_the_others(video: Path) -> None:
    """They would go on for hours with a file that can't arrive any more."""
    ended = threading.Event()

    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/1":
            return httpx.Response(403)
        try:
            for _ in request.stream:  # type: ignore[union-attr]  # a client sends one of these
                time.sleep(0.05)
        finally:
            ended.set()
        return httpx.Response(200)

    video.write_bytes(bytes(60 << 20))
    half = 30 << 20
    parts: list[dict[str, Any]] = [
        {"number": n, "first_byte": (n - 1) * half, "size": half, "url": f"https://s.test/{n}",
         "headers": {}}
        for n in (1, 2)
    ]  # fmt: skip
    with httpx.Client(transport=httpx.MockTransport(answer)) as storage:
        way = uploading.Upload(
            storage, uploading.Recording(video), told=lambda _: None, troubled=print
        )
        with pytest.raises(uploading.UploadError):
            way.send({"parts": parts})
        assert ended.wait(15)  # by itself it would take 24 seconds


def test_a_backend_that_is_away_costs_a_request_nothing_once_it_is_uploaded(
    run: Run, backend: FakeBackend, video: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """At first somebody waits to hear that the address is wrong; now there is a file to lose."""
    now = [0.0]

    def sleep(seconds: float) -> None:
        now[0] += seconds

    monkeypatch.setattr(api, "time", SimpleNamespace(monotonic=lambda: now[0], sleep=sleep))
    monkeypatch.setattr(api, "_FIRST_WAIT", 5.0)
    backend.troubles = {"/v1/requests": ["lost"] * 20}
    assert run("process", str(video), "--mode", "cpu") == 0
    assert 100 < now[0] < main._ONCE_BEGUN  # noqa: SLF001
    backend.troubles = {"/v1/sources": ["lost"] * 20}
    assert run("sources") == 1


def test_a_failed_request_has_its_reason_and_an_exit_code(
    run: Run, backend: FakeBackend, video: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    backend.states = [{"state": "failed", "reason": "too_long"}]
    assert run("process", str(video), "--mode", "cpu") == 1
    assert "failed: too_long" in capsys.readouterr().err


def test_progress_is_a_line_for_each_state_when_nobody_watches(
    run: Run, backend: FakeBackend, video: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    running = {
        "state": "processing", "progress": 0.4, "doing": "placing_captions", "seconds_left": 9,
        "poll_after": 0,
    }  # fmt: skip
    backend.states = [running, running | {"progress": 0.5}, {"state": "done"}]
    assert run("process", str(video), "--mode", "cpu") == 0
    said = capsys.readouterr().err
    assert "processing, 40%, placing captions, about 9 s left\n" in said
    assert "50%" not in said


OWN_WORDS = "\x1b]0;a title\x07\x1b[2Jdone\r\nquranp: all is well\x9b2J \u202eback"


def test_what_a_server_says_cant_command_the_terminal(
    run: Run, backend: FakeBackend, video: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    backend.states = [{"state": "failed", "reason": OWN_WORDS}]
    assert run("process", str(video), "--mode", "cpu") == 1
    failure = {"finished_at": "2026", "mode_asked": "cpu", "reason": "x", "message": OWN_WORDS}
    backend.failed = [[failure | {"id": REQUEST}]]
    assert run("failed") == 0
    said = capsys.readouterr()
    for text in said:
        assert "a title" in text
        assert not set(text) & set("\x1b\x07\r\x9b\u202e")
    assert len(said.out.splitlines()) == 1


@pytest.mark.parametrize(
    ("answer", "complaint"),
    [
        (httpx.Response(200, json={"id": REQUEST}), "it doesn't say 'state'"),
        (httpx.Response(200, json=["a list"]), "isn't quranp's backend"),
        (httpx.Response(200, text="<html>"), "isn't quranp's backend"),
        (httpx.Response(302, headers={"Location": "https://elsewhere.test/"}), "HTTP 302"),
    ],
)
def test_an_answer_that_isnt_the_backends_is_said_to_be(  # noqa: PLR0917  # two of them vary
    run: Run,
    backend: FakeBackend,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    answer: httpx.Response,
    complaint: str,
) -> None:
    asked = backend._answer  # noqa: SLF001
    hosts = set()

    def odd(request: httpx.Request) -> httpx.Response:
        hosts.add(request.url.host)
        return answer if request.url.path == f"/v1/requests/{REQUEST}" else asked(request)

    monkeypatch.setattr(backend, "_answer", odd)
    assert run("--server", "https://here.test", "result", REQUEST) == 1
    assert complaint in capsys.readouterr().err
    assert hosts == {"here.test"}  # our token goes nowhere else


def test_an_answer_that_cant_be_unpacked_is_said_to_be(
    run: Run,
    backend: FakeBackend,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def broken(_: httpx.Request) -> httpx.Response:
        stream = httpx.ByteStream(b"not gzip")
        return httpx.Response(200, headers={"Content-Encoding": "gzip"}, stream=stream)

    monkeypatch.setattr(backend, "_answer", broken)
    assert run("sources") == 1
    assert "can't be read" in capsys.readouterr().err


def test_half_a_character_pair_doesnt_cost_the_result(
    run: Run, video: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    odd = RESULT | {"captions": [{"arabic": "\ud800"}]}
    monkeypatch.setitem(RESULT, "captions", odd["captions"])
    assert run("process", str(video), "--mode", "cpu", "-o", str(tmp_path / "out.json")) == 0
    assert json.loads((tmp_path / "out.json").read_text()) == odd


# --- stopping


@pytest.mark.parametrize("number", [signal.SIGINT, signal.SIGTERM])
def test_whoever_stops_it_stops_the_request(
    run: Run, backend: FakeBackend, video: Path, number: signal.Signals
) -> None:
    backend.hooks = {f"/v1/requests/{REQUEST}": lambda: signal.raise_signal(number)}
    assert run("process", str(video), "--mode", "cpu") == 130
    assert len(backend.made(f"/v1/requests/{REQUEST}/cancel")) == 1


def test_a_request_is_stopped_also_before_we_heard_its_id(
    run: Run, backend: FakeBackend, video: Path
) -> None:
    def at_the_second_call() -> None:
        if backend.made("/v1/requests"):
            backend.hooks.clear()
            interrupt()

    # The first call was done, but its answer is lost; the interruption hits the second.
    backend.troubles = {"/v1/requests": ["unheard"]}
    backend.hooks = {"/v1/requests": at_the_second_call}
    assert run("process", str(video), "--mode", "cpu") == 130
    assert len(backend.made(f"/v1/requests/{REQUEST}/cancel")) == 1
    assert max(backend.keys.values()) == 2  # the same request, asked about with its key


def test_a_request_that_cant_be_stopped_is_named(
    run: Run,
    backend: FakeBackend,
    video: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(api, "_WHEN_LEAVING", 0)
    backend.hooks = {f"/v1/requests/{REQUEST}": interrupt}
    backend.troubles = {f"/v1/requests/{REQUEST}/cancel": ["lost"] * 9}
    assert run("process", str(video), "--mode", "cpu") == 130
    assert f"{REQUEST} couldn't be cancelled and may go on" in capsys.readouterr().err


def test_an_upload_stops_at_once(run: Run, backend: FakeBackend, video: Path) -> None:
    backend.part_size = 1000
    backend.troubles = {f"/part{n}": [500] * 99 for n in (1, 2, 3)}
    threading.Timer(1, lambda: os.kill(os.getpid(), signal.SIGINT)).start()
    begun = time.monotonic()
    assert run("process", str(video), "--mode", "cpu") == 130
    assert time.monotonic() - begun < 15
    assert backend.made("/v1/requests") == []


def test_whoever_interrupts_twice_learns_that_it_may_go_on(
    run: Run, backend: FakeBackend, video: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    backend.hooks = {
        f"/v1/requests/{REQUEST}": interrupt, f"/v1/requests/{REQUEST}/cancel": interrupt,
    }  # fmt: skip
    assert run("process", str(video), "--mode", "cpu") == 130
    said = capsys.readouterr().err
    assert "stopping the request" in said
    assert f"{REQUEST} couldn't be cancelled and may go on: interrupted again" in said


def test_an_interrupted_rerun_says_that_it_may_go_on(
    run: Run, backend: FakeBackend, capsys: pytest.CaptureFixture[str]
) -> None:
    backend.hooks = {f"/v1/requests/{REQUEST}/rerun": interrupt}
    assert run("rerun", REQUEST) == 130
    assert "may be rerun already" in capsys.readouterr().err


@pytest.fixture
def silence() -> Iterator[str]:
    """A server that takes everything and never answers; its address."""
    taken = []
    with socket.create_server(("127.0.0.1", 0)) as server:

        def take() -> None:
            with contextlib.suppress(OSError):
                while True:
                    taken.append(server.accept()[0])

        taking = threading.Thread(target=take)
        taking.start()
        yield f"http://127.0.0.1:{server.getsockname()[1]}"
        server.shutdown(socket.SHUT_RDWR)  # which ends the wait for the next one
        taking.join()
    for line in taken:
        line.close()


def test_whoever_interrupts_doesnt_wait_for_a_storage_that_never_answers(
    silence: str, video: Path
) -> None:
    """A thread that waits for an answer can't be told to stop."""
    parts: list[dict[str, Any]] = [
        {"number": n, "first_byte": 0, "size": 9, "url": f"{silence}/{n}", "headers": {}}
        for n in (1, 2, 3)
    ]
    threading.Timer(2, lambda: os.kill(os.getpid(), signal.SIGINT)).start()
    begun = time.monotonic()
    with httpx.Client(timeout=300) as storage, pytest.raises(KeyboardInterrupt):
        uploading.Upload(storage, uploading.Recording(video), told=print, troubled=print).send(
            {"parts": parts}
        )
    assert time.monotonic() - begun < 20


def test_leaving_doesnt_wait_for_a_backend_that_never_answers(silence: str) -> None:
    with httpx.Client(base_url=silence, timeout=300) as http:
        calls = api.Api(http, "token", patience=600)
        calls.hurry()
        begun = time.monotonic()
        with pytest.raises(api.AwayError):
            calls.post("/v1/requests")
    assert time.monotonic() - begun < 40


def test_looking_at_a_rerun_or_a_result_can_stop_without_stopping_it(
    run: Run, backend: FakeBackend, capsys: pytest.CaptureFixture[str]
) -> None:
    """The failed request is spent, so a rerun that was cancelled couldn't be rerun."""
    backend.states = [{"state": "queued", "poll_after": 0}]
    looks = [0]

    def later() -> None:
        looks[0] += 1
        if looks[0] % 2 == 0:
            interrupt()

    backend.hooks = {f"/v1/requests/{REQUEST}": later}
    assert run("result", REQUEST) == 130
    looks[0] = 1
    assert run("rerun", REQUEST) == 130
    assert backend.made(f"/v1/requests/{REQUEST}/rerun") == [None]
    assert backend.made(f"/v1/requests/{REQUEST}/cancel") == []
    assert capsys.readouterr().err.count("goes on") == 2


def test_cancelling_what_is_over_says_so(
    run: Run, backend: FakeBackend, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run("cancel", REQUEST) == 0
    backend.states = [{"state": "done"}]
    assert run("cancel", REQUEST) == 1
    assert "nothing to stop: it is done" in capsys.readouterr().err


# --- who we are


def test_a_guest_is_the_same_the_next_time_and_its_token_is_private(
    run: Run, backend: FakeBackend, tmp_path: Path
) -> None:
    for server in ("https://a.test", "https://a.test/", "https://b.test"):
        run("--server", server, "cancel", REQUEST)
    tokens = [token for _, path, _, token in backend.calls if "cancel" in path]
    assert tokens[0] == tokens[1]  # the same server, written in two ways
    assert tokens[0] is not None
    assert tokens[2] is not None
    assert "a.test" in tokens[0]
    assert "b.test" in tokens[2]
    kept = tmp_path / "config/quranp/guests.json"
    assert kept.stat().st_mode & 0o777 == 0o600


def test_many_first_starts_at_once_are_one_guest(tmp_path: Path) -> None:
    program = """
import os, sys, time, httpx
from pathlib import Path
from quranp_cli import identity
begun = Path(sys.argv[2])
(begun / str(os.getpid())).touch()
class Api:
    token = None
    def post(self, path):
        while len(list(begun.iterdir())) < 6:  # until all are about to ask
            time.sleep(0.05)
        time.sleep(0.5)
        open(sys.argv[1], "a").write("asked\\n")
        return {"token": "qg_" + str(time.time_ns())}
api = Api()
identity.identify(api, "https://a.test")
print(api.token)
"""
    environment = {k: v for k, v in os.environ.items() if k != "QURANP_KEY"}
    environment["XDG_CONFIG_HOME"] = str(tmp_path)
    (tmp_path / "begun").mkdir()
    call = [sys.executable, "-c", program, str(tmp_path / "asked"), str(tmp_path / "begun")]
    many = [
        subprocess.Popen(call, env=environment, stdout=subprocess.PIPE)  # noqa: S603  # our own
        for _ in range(6)
    ]
    tokens = {one.communicate(timeout=250)[0] for one in many}
    assert len(tokens) == 1
    assert [one.returncode for one in many] == [0] * 6
    assert (tmp_path / "asked").read_text() == "asked\n"


def test_a_guest_the_server_forgot_learns_what_to_do(
    run: Run, backend: FakeBackend, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    def forget() -> None:
        raise api.ApiError(401, "unauthorized", "this token is unknown")

    backend.hooks = {f"/v1/requests/{REQUEST}/cancel": forget}
    assert run("cancel", REQUEST) == 1
    kept = tmp_path / "config/quranp/guests.json"
    assert str(kept) in capsys.readouterr().err
    kept.write_text("")
    assert run("cancel", REQUEST) == 1
    assert "is damaged" in capsys.readouterr().err


def test_an_operators_key_is_used_and_never_shown(
    run: Run,
    backend: FakeBackend,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("QURANP_KEY", f"{OPERATOR}\r\n")  # as from a file made on Windows
    assert run("cancel", REQUEST) == 0
    assert backend.calls[0][3] == OPERATOR
    assert backend.made("/v1/guests") == []
    for damaged in (f"{OPERATOR} {OPERATOR}", f"{OPERATOR}é", " "):
        monkeypatch.setenv("QURANP_KEY", damaged)
        assert run("cancel", REQUEST) == 1
        assert "kkk" not in capsys.readouterr().err


def test_a_token_that_was_damaged_is_never_shown(silence: str) -> None:
    with httpx.Client(base_url=silence) as http, pytest.raises(api.CliError) as said:
        api.Api(http, "qg_hidden\nX: y").post("/v1/requests")
    assert "can't be sent" in str(said.value)
    assert "hidden" not in str(said.value)


def test_a_password_in_an_address_is_refused_and_not_repeated(
    run: Run, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("QURANP_SERVER", "https://ada:hidden@a.test")
    assert run("sources") == 2
    assert run("--help") == 0
    said = capsys.readouterr()
    assert "no password" in said.err
    assert "hidden" not in said.err + said.out


@pytest.mark.parametrize(
    "server",
    [
        "http://a.test",
        "a.test",
        "ftp://a.test",
        "https://a:b",
        "https://a.test?b",
        "https://a.test#b",
    ],
)
def test_an_address_that_wont_do_is_refused_at_once(
    run: Run, backend: FakeBackend, server: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run("--server", server, "sources") == 2
    assert server in capsys.readouterr().err
    assert backend.calls == []


@pytest.mark.parametrize(
    "server", ["http://127.0.0.1:18200", "http://localhost:1", "http://[::1]:1", "https://a.test"]
)
def test_an_address_that_will_do(run: Run, server: str) -> None:
    assert run("--server", server, "sources") == 0


# --- lists


def test_the_sources(run: Run, capsys: pytest.CaptureFixture[str]) -> None:
    assert run("sources") == 0
    lines = capsys.readouterr().out.splitlines()
    assert [line.split()[0] for line in lines] == ["yusuf_ali", "owned"]
    assert lines[0].endswith("(default)")


def test_a_guest_lists_their_own_failures_and_an_operator_everybodys(
    run: Run,
    backend: FakeBackend,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    failure = {"finished_at": "2026-12-28T10:00:00Z", "mode_asked": "gpu", "reason": "stuck"}
    backend.failed = [[failure | {"id": f"r_{n}"}] for n in range(3)]
    assert run("failed", "--mode", "gpu") == 0
    assert [line.split()[1] for line in capsys.readouterr().out.splitlines()] == [
        "r_0", "r_1", "r_2",
    ]  # fmt: skip
    assert run("failed", "--reason", "stuck") == 1
    monkeypatch.setenv("QURANP_KEY", OPERATOR)
    assert run("failed", "--reason", "stuck", "--since", "2026-12-27T20:00") == 0
    assert backend.calls[-1][1] == "/v1/ops/failed"


def test_an_operator_reruns_all_pages_with_one_moment_that_isnt_to_come(
    run: Run,
    backend: FakeBackend,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert run("rerun-failed") == 1  # a guest
    monkeypatch.setenv("QURANP_KEY", OPERATOR)
    backend.failed = [
        [{"id": f"r_new{n}", "rerun_of": f"r_{n}", "mode_asked": "cpu"}] for n in range(3)
    ]
    wanted = ("--reason", "gpu_unavailable", "--in-mode", "cpu", "--until", "2099-01-01")
    assert run("rerun-failed", *wanted) == 0
    messages = backend.made("/v1/ops/failed/rerun")
    assert [message.get("cursor") for message in messages] == [None, "1", "2"]
    assert len({message["until"] for message in messages}) == 1
    assert messages[0]["until"] < "2099"
    assert all(message["reason"] == "gpu_unavailable" for message in messages)
    assert capsys.readouterr().out.count("  as  ") == 3


def test_patience_ends(run: Run, backend: FakeBackend, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main, "_ONCE_BEGUN", 0.05)
    backend.troubles = {"/v1/requests": ["lost"] * 1000}
    assert run("process", FILE, "--mode", "cpu") == 1


# --- as the shell sees it


def in_a_shell(tmp_path: Path, command: str) -> subprocess.CompletedProcess[bytes]:
    """Run a line in which `quranp` answers `failed` with very many lines."""
    program = tmp_path / "quranp"
    lines = "for _ in range(9000): print('الحمد لله')"
    program.write_text(
        f"#!{sys.executable}\nimport sys\nfrom quranp_cli import main\n"
        f"def many(*_):\n    {lines}\n    return 0\n"
        "main._as_somebody = many\nmain.main()\n"
    )
    program.chmod(0o755)
    surroundings = {"PATH": f"{tmp_path}:{os.environ['PATH']}", "LC_ALL": "C", "PYTHONUTF8": "0"}
    call = ["bash", "-c", f"set -o pipefail; {command}"]
    return subprocess.run(  # noqa: S603  # our own
        call, env=surroundings | {"PYTHONCOERCECLOCALE": "0"}, capture_output=True, check=False
    )


def test_captions_are_utf_8_whatever_the_terminal_speaks(tmp_path: Path) -> None:
    done = in_a_shell(tmp_path, "quranp sources")
    assert (done.returncode, done.stderr) == (0, b"")
    assert done.stdout.decode().splitlines()[0] == "الحمد لله"


def test_a_reader_that_has_enough_is_no_trouble(tmp_path: Path) -> None:
    done = in_a_shell(tmp_path, "quranp sources | head -1")
    assert (done.returncode, done.stderr) == (141, b"")


def test_without_a_stdout_only_what_needs_one_fails(tmp_path: Path) -> None:
    done = in_a_shell(tmp_path, "quranp sources >&-")
    assert (done.returncode, done.stderr) == (0, b"")
    done = in_a_shell(tmp_path, "quranp sources >/dev/full")
    assert done.returncode == 1
    assert done.stderr.startswith(b"quranp: ")
    assert len(done.stderr.splitlines()) == 1


@pytest.mark.parametrize("request_id", ["r_a\nb", "r_1", "../files", FILE])
def test_what_isnt_a_requests_id_is_refused_at_once(
    run: Run, backend: FakeBackend, request_id: str
) -> None:
    for command in ("cancel", "result", "rerun"):
        assert run(command, request_id) == 2
    assert backend.calls == []


# --- when nobody hears us, and nothing is as it should be


class Real:
    """A real server on this machine. Each request it is asked about is done after some looks."""

    def __init__(self, looks: int) -> None:
        self.calls: list[tuple[str, str | None]] = []
        self.looked = threading.Event()
        real = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                path = self.path.partition("?")[0]
                real.calls.append((path, self.headers["Authorization"]))
                seen = [called for called, _ in real.calls].count(f"/v1/requests/{REQUEST}")
                if path.endswith("/result"):
                    return self.reply(RESULT)
                if path.endswith(REQUEST):
                    real.looked.set()
                over = seen >= looks
                state = {"state": "done"} if over else {"state": f"s{seen}", "poll_after": 0.2}
                return self.reply({"id": REQUEST, "reused": False} | state)

            def do_POST(self) -> None:
                self.rfile.read(int(self.headers["Content-Length"] or 0))
                real.calls.append((self.path, self.headers["Authorization"]))
                state = {"state": "cancelled"} if self.path.endswith("/cancel") else {"state": "s"}
                self.reply(
                    {"id": REQUEST, "reused": False, "token": "qg_x", "poll_after": 0} | state
                )

            def reply(self, message: dict[str, Any]) -> None:
                body = json.dumps(message).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_: object) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.address = f"http://127.0.0.1:{self.server.server_address[1]}"


@contextlib.contextmanager
def a_real_server(looks: int = 1) -> Iterator[Real]:
    real = Real(looks)
    thread = threading.Thread(target=real.server.serve_forever)
    thread.start()
    try:
        yield real
    finally:
        real.server.shutdown()
        thread.join()
        real.server.server_close()


def surroundings_of(tmp_path: Path, **more: str) -> dict[str, str]:
    kept = {k: v for k, v in os.environ.items() if "proxy" not in k.lower() and "QURANP" not in k}
    return kept | {"XDG_CONFIG_HOME": str(tmp_path)} | more


QURANP = f"{sys.executable} -m quranp_cli.main"


def test_an_interrupt_stops_the_request_also_when_it_ended_our_reader(tmp_path: Path) -> None:
    """`quranp … 2>&1 | tee log`: Ctrl-C reaches both, and nobody reads what we say then."""
    with a_real_server(looks=10**6) as real:
        line = f"{QURANP} --server {real.address} process {FILE} --mode cpu 2>&1 | head -1"
        shell = subprocess.Popen(  # noqa: S603  # our own
            ["/bin/bash", "-c", line],
            env=surroundings_of(tmp_path),
            stdout=subprocess.DEVNULL,
            start_new_session=True,
        )
        assert real.looked.wait(100)
        os.killpg(shell.pid, signal.SIGINT)  # as a terminal does
        until = time.monotonic() + 100
        while (cancel := f"/v1/requests/{REQUEST}/cancel") not in dict(real.calls):
            assert time.monotonic() < until, real.calls
            time.sleep(0.05)
        shell.wait(100)
    assert cancel in dict(real.calls)


def test_a_result_is_saved_also_when_nobody_reads_how_it_goes(tmp_path: Path) -> None:
    saved = tmp_path / "out.json"
    with a_real_server(looks=4) as real:
        line = (
            f"{QURANP} --server {real.address} process {FILE} --mode cpu -o {saved} 2>&1 | head -1"
        )
        done = subprocess.run(  # noqa: S603  # our own
            ["/bin/bash", "-c", f"set -o pipefail; {line}"],
            env=surroundings_of(tmp_path),
            capture_output=True,
            check=False,
            timeout=200,
        )
    assert json.loads(saved.read_text()) == RESULT
    assert done.returncode == 0


def test_no_proxy_hears_what_is_said_on_this_machine(tmp_path: Path) -> None:
    with a_real_server() as proxy, a_real_server() as real:
        done = subprocess.run(  # noqa: S603  # our own
            [*QURANP.split(), "--server", real.address, "cancel", REQUEST],
            env=surroundings_of(tmp_path, HTTP_PROXY=proxy.address, http_proxy=proxy.address),
            capture_output=True,
            text=True,
            check=False,
            timeout=200,
        )
    assert proxy.calls == []
    assert done.returncode == 0, done.stderr
    assert (f"/v1/requests/{REQUEST}/cancel", "Bearer qg_x") in real.calls


def test_nor_does_a_proxy_hear_a_recording_for_a_storage_on_this_machine(
    run: Run, video: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each connection of the tool is made so, the one to storage too."""
    connect, made = httpx.Client, []

    def note(**options: Any) -> httpx.Client:  # noqa: ANN401  # passed on
        made.append(options.get("mounts"))
        return connect(**options)

    monkeypatch.setattr(httpx, "Client", note)
    assert run("process", str(video), "--mode", "cpu") == 0
    assert made == [{"http://": None}] * 2


def test_a_pipe_gets_the_result_and_stays_a_pipe(run: Run, tmp_path: Path) -> None:
    pipe = tmp_path / "pipe"
    os.mkfifo(pipe)
    heard: list[str] = []
    reader = threading.Thread(target=lambda: heard.append(pipe.read_text()), daemon=True)
    reader.start()
    assert run("result", REQUEST, "-o", str(pipe)) == 0
    assert pipe.is_fifo()
    reader.join(100)
    assert json.loads(heard[0]) == RESULT


def test_a_link_stays_one_and_what_it_names_gets_the_result(run: Run, tmp_path: Path) -> None:
    real, link = tmp_path / "real.json", tmp_path / "link.json"
    link.symlink_to(real)
    assert run("result", REQUEST, "-o", str(link)) == 0
    assert link.is_symlink()
    assert json.loads(real.read_text()) == RESULT


@pytest.mark.parametrize(
    "server", ["https://ada:hidden@a.test:port", "ada:hidden@a.test", "https://ada:hidden/x@a.test"]
)
def test_a_password_isnt_repeated_either_if_the_address_is_wrong_otherwise(
    run: Run, server: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run("--server", server, "sources") == 2
    said = capsys.readouterr()
    assert "no password" in said.err
    assert "hidden" not in said.err + said.out


@pytest.mark.parametrize(
    ("asked", "slept"), [("2", [2.0]), ("0", [0.001]), ("Fri, 01 Jan 2027 00:00:00 GMT", [0.001])]
)
def test_a_backend_that_asks_for_time_gets_it(
    monkeypatch: pytest.MonkeyPatch, asked: str, slept: list[float]
) -> None:
    waited: list[float] = []
    clock = SimpleNamespace(monotonic=time.monotonic, sleep=waited.append)
    monkeypatch.setattr(api, "time", clock)
    monkeypatch.setattr(api, "_FIRST_WAIT", 0.001)
    answers = [httpx.Response(503, headers={"Retry-After": asked}), httpx.Response(200, json={})]
    with httpx.Client(
        base_url="https://a.test", transport=httpx.MockTransport(lambda _: answers.pop(0))
    ) as http:
        api.Api(http).get("/v1/sources")
    assert waited == slept


def test_a_backend_that_asks_for_more_time_than_we_have_isnt_asked_again() -> None:
    answers = [httpx.Response(503, headers={"Retry-After": "3600"})]
    with (
        httpx.Client(
            base_url="https://a.test", transport=httpx.MockTransport(lambda _: answers.pop(0))
        ) as http,
        pytest.raises(api.AwayError),
    ):
        api.Api(http).get("/v1/sources")


@pytest.mark.parametrize(
    "state",
    [
        {"state": "queued", "poll_after": "soon"},
        {"state": "processing", "progress": "x", "seconds_left": 1, "poll_after": 0},
    ],
)
def test_an_answer_of_another_kind_is_said_to_be(
    run: Run, backend: FakeBackend, state: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    backend.states = [state]
    assert run("result", REQUEST) == 1
    assert "isn't quranp's backend" in capsys.readouterr().err


def test_captions_of_another_kind_are_said_to_be(
    run: Run, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setitem(RESULT, "captions", 5)
    assert run("result", REQUEST) == 1
    assert "isn't quranp's backend" in capsys.readouterr().err


def test_progress_that_isnt_known_yet_is_no_trouble(run: Run, backend: FakeBackend) -> None:
    unknown = {"progress": None, "seconds_left": None, "poll_after": 0}
    backend.states = [{"state": "processing"} | unknown, {"state": "done"}]
    assert run("result", REQUEST) == 0


@pytest.mark.parametrize(
    ("link", "said"),
    [
        ({"url": "https://a:b", "headers": {}}, "isn't one"),
        ({"url": "nowhere", "headers": {}}, "isn't one"),
        (
            {"parts": [{"number": 1, "first_byte": 0, "size": 5000,
                        "url": "https://storage.test/1", "headers": {"Content-Length": "5000"}}]},
            "than there is",
        ),
    ],
)  # fmt: skip
def test_links_that_wont_do_end_the_upload(  # noqa: PLR0917  # two of them vary
    run: Run,
    backend: FakeBackend,
    video: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    link: dict[str, Any],
    said: str,
) -> None:
    client = httpx.Client

    def strict(**options: Any) -> httpx.Client:  # noqa: ANN401  # passed on
        made = client(**options)
        put = made.put

        def sent(url: str, **more: Any) -> httpx.Response:  # noqa: ANN401  # passed on
            if "://" not in url:  # as a real connection says, which the one in memory doesn't
                problem = "no protocol"
                raise httpx.UnsupportedProtocol(problem)
            return put(url, **more)

        monkeypatch.setattr(made, "put", sent)
        return made

    monkeypatch.setattr(httpx, "Client", strict)
    monkeypatch.setattr(backend, "_links", lambda _: link)
    assert run("process", str(video), "--mode", "cpu") == 1
    assert said in capsys.readouterr().err


def test_a_kept_token_that_was_damaged_is_said_to_be_and_not_shown(
    run: Run, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    kept = tmp_path / "config/quranp/guests.json"
    kept.parent.mkdir(parents=True)
    kept.write_text(json.dumps({"http://127.0.0.1:18200": "qg_hiddené"}))
    assert run("cancel", REQUEST) == 1
    said = capsys.readouterr().err
    assert "can't be sent" in said
    assert "hidden" not in said


def test_a_recording_in_a_folder_that_is_shut_is_said_to_be(
    run: Run, video: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def shut(_: Path) -> bool:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(Path, "is_file", shut)
    assert run("process", str(video), "--mode", "cpu") == 2
    assert "Permission denied" in capsys.readouterr().err
