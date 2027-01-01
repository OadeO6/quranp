# ruff: noqa: ANN001, ANN002, ANN003, ANN201, ANN202, ARG001, F401, F811, PLW1510, S603, S607, SLF001
"""A reviewer's tests: each says what should hold. One that fails has found something."""

import json
import os
import signal
import stat
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from backend import FILE, REQUEST, RESULT
from test_command import backend, run, video

from quranp_cli import api, identity, uploading

CALL = [sys.executable, "-m", "quranp_cli.main"]


def env(tmp_path, **more):
    kept = {k: v for k, v in os.environ.items() if "proxy" not in k.lower() and "QURANP" not in k}
    return kept | {"XDG_CONFIG_HOME": str(tmp_path / "config")} | more


def serve(answer):
    """A real HTTP server. `answer(handler, method)` does what it likes."""

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_):
            pass

        def reply(self, status, what, **headers):
            body = json.dumps(what).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            for name, value in headers.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            answer(self, "GET")

        def do_POST(self):
            self.body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            answer(self, "POST")

        def do_PUT(self):
            answer(self, "PUT")

        def do_CONNECT(self):
            answer(self, "CONNECT")

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


# --- secrets


def test_secret_token_for_this_machine_isnt_given_to_a_proxy(tmp_path):
    """`a token goes over https only, except on this machine`."""
    seen = []

    def answer(h, method):
        seen.append((method, h.path, h.headers.get("Authorization")))
        h.reply(200, {"state": "cancelled"})

    proxy, address = serve(answer)
    here = "http://127.0.0.1:9"  # nobody listens there
    (tmp_path / "config/quranp").mkdir(parents=True)
    (tmp_path / "config/quranp/guests.json").write_text(json.dumps({here: "qg_secret"}))
    done = subprocess.run(
        [*CALL, "--server", here, "cancel", REQUEST],
        env=env(tmp_path, HTTP_PROXY=address, http_proxy=address),
        capture_output=True,
        text=True,
        timeout=120,
    )
    proxy.shutdown()
    print(done, seen)
    assert seen == []


@pytest.mark.parametrize(
    "address",
    [
        "https://ada:hidden@a.test",
        "https://ada:hidden@a.test:port",
        "https://ada:hidden/x@a.test",
        "https://ada:hidden#x@a.test",
        "ada:hidden@a.test",
        "https://ada:hidden@a.test:99999",
    ],
)
def test_secret_password_in_an_address_isnt_repeated(tmp_path, address):
    done = subprocess.run(
        [*CALL, "--server", address, "sources"],
        env=env(tmp_path),
        capture_output=True,
        text=True,
        timeout=120,
    )
    print(done.returncode, done.stderr)
    assert "hidden" not in done.stderr + done.stdout


# --- terminal


def test_terminal_result_on_stdout_holds_no_control_characters(run, video, monkeypatch, capsys):
    monkeypatch.setitem(RESULT, "captions", [{"arabic": "\x1b[2J \x9b2J \u202e x"}])
    assert run("process", str(video), "--mode", "cpu") == 0
    out = capsys.readouterr().out
    print(ascii(out))
    assert not set(out) & set("\x1b\x9b\u202e")


# --- nonsense


def traceback_of(run, *arguments):
    """Run it; an exception that gets out of main is what a person sees as a traceback."""
    assert run(*arguments) == 1


@pytest.mark.parametrize(
    "state",
    [
        {"state": "queued", "poll_after": "soon"},
        {"state": "processing", "progress": None, "seconds_left": 1, "poll_after": 0},
        {"state": "processing", "progress": "x", "seconds_left": 1, "poll_after": 0},
    ],
)
def test_nonsense_state_is_said_to_be(run, backend, state):
    backend.states = [state, {"state": "done"}]
    traceback_of(run, "result", REQUEST)


def test_nonsense_captions_is_said_to_be(run, monkeypatch):
    monkeypatch.setitem(RESULT, "captions", 5)
    traceback_of(run, "result", REQUEST)


def test_nonsense_link_is_said_to_be(run, backend, video, monkeypatch):
    monkeypatch.setattr(backend, "_links", lambda _: {"url": "https://a:b", "headers": {}})
    traceback_of(run, "process", str(video), "--mode", "cpu")


@pytest.mark.timeout(40)
def test_nonsense_part_beyond_the_end_of_the_file_ends(run, backend, video, monkeypatch):
    part = {
        "number": 1,
        "first_byte": 0,
        "size": 5000,
        "url": "https://storage.test/part1",
        "headers": {"Content-Length": "5000"},
    }
    monkeypatch.setattr(backend, "_links", lambda _: {"parts": [part]})
    traceback_of(run, "process", str(video), "--mode", "cpu")


def test_nonsense_damaged_token_is_said_to_be(run, tmp_path):
    (tmp_path / "config/quranp").mkdir(parents=True)
    (tmp_path / "config/quranp/guests.json").write_text(
        json.dumps({"http://127.0.0.1:18200": "qg_\u00e9"})
    )
    traceback_of(run, "cancel", REQUEST)


def test_nonsense_path_that_may_not_be_looked_at(tmp_path):
    shut = tmp_path / "shut"
    shut.mkdir()
    (shut / "a.mp4").write_bytes(b"x")
    shut.chmod(0)
    done = subprocess.run(
        [*CALL, "process", str(shut / "a.mp4"), "--mode", "cpu"],
        env=env(tmp_path),
        capture_output=True,
        text=True,
        timeout=120,
    )
    shut.chmod(0o700)
    print(done.returncode, done.stderr)
    assert "Traceback" not in done.stderr


# --- output


def test_output_fifo_isnt_replaced(run, tmp_path):
    """As root the same happens to /dev/null."""
    pipe = tmp_path / "pipe"
    os.mkfifo(pipe)
    code = run("result", REQUEST, "-o", str(pipe))
    print(code, oct(pipe.stat().st_mode))
    assert stat.S_ISFIFO(pipe.stat().st_mode)


def test_output_dev_null_as_root_stays_a_device(tmp_path):
    def answer(h, method):
        h.reply(
            200,
            RESULT
            if h.path.endswith("result")
            else {"id": REQUEST, "state": "done", "reused": False, "token": "qg_x"},
        )

    _, address = serve(answer)
    # A device of our own, so that the machine's stays.
    null = tmp_path / "null"
    subprocess.run(["sudo", "mknod", "-m", "666", str(null), "c", "1", "3"], check=True)
    done = subprocess.run(
        [
            "sudo",
            "env",
            f"XDG_CONFIG_HOME={tmp_path}",
            *CALL,
            "--server",
            address,
            "result",
            REQUEST,
            "-o",
            str(null),
        ],
        capture_output=True,
        text=True,
        timeout=120,
    )
    print(done, oct(null.stat().st_mode))
    assert stat.S_ISCHR(null.stat().st_mode)


def test_output_link_is_followed(run, tmp_path):
    real, link = tmp_path / "real.json", tmp_path / "link.json"
    real.write_text("old")
    link.symlink_to(real)
    assert run("result", REQUEST, "-o", str(link)) == 0
    assert link.is_symlink()


def test_output_private_file_stays_private(run, tmp_path):
    saved = tmp_path / "out.json"
    saved.write_text("old")
    saved.chmod(0o600)
    assert run("result", REQUEST, "-o", str(saved)) == 0
    assert oct(saved.stat().st_mode & 0o777) == "0o600"


# --- contract


def test_contract_retry_after_is_kept(monkeypatch):
    """api.md: 503, try again after `Retry-After` seconds."""
    slept = []
    monkeypatch.setattr(api, "time", SimpleNamespace(monotonic=lambda: 0.0, sleep=slept.append))
    answers = [
        httpx.Response(503, json={"code": "unavailable"}, headers={"Retry-After": "2"}),
        httpx.Response(200, json={}),
    ]
    with httpx.Client(
        base_url="https://a.test", transport=httpx.MockTransport(lambda _: answers.pop(0))
    ) as http:
        api.Api(http, "t").get("/v1/sources")
    assert slept[0] >= 2


# --- with real connections


def test_real_interrupt_while_an_answer_is_awaited_cancels(tmp_path):
    called, waiting = [], threading.Event()

    def answer(h, method):
        called.append((method, h.path))
        if method == "GET" and h.path.endswith(REQUEST):
            waiting.set()
            time.sleep(60)
            return
        state = "cancelled" if h.path.endswith("cancel") else "queued"
        h.reply(
            200, {"token": "qg_x", "id": REQUEST, "state": state, "reused": False, "poll_after": 0}
        )

    _, address = serve(answer)
    one = subprocess.Popen(
        [*CALL, "--server", address, "process", FILE, "--mode", "cpu"],
        env=env(tmp_path),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    assert waiting.wait(60)
    one.send_signal(signal.SIGINT)
    _, said = one.communicate(timeout=50)
    print(one.returncode, said, called)
    assert one.returncode == 130
    assert called[-1] == ("POST", f"/v1/requests/{REQUEST}/cancel")


def test_real_ctrl_c_in_a_pipe_cancels_too(tmp_path):
    """`quranp process ... 2>&1 | tee log`: Ctrl-C ends tee too, so nobody hears us any more."""
    called, waiting = [], threading.Event()

    def answer(h, method):
        called.append((method, h.path))
        if method == "GET" and h.path.endswith(REQUEST):
            waiting.set()
            time.sleep(1)
        state = "cancelled" if h.path.endswith("cancel") else "queued"
        h.reply(
            200, {"token": "qg_x", "id": REQUEST, "state": state, "reused": False, "poll_after": 3}
        )

    _, address = serve(answer)
    line = (
        f"{' '.join(CALL)} --server {address} process {FILE} --mode cpu 2>&1 | tee {tmp_path}/log"
    )
    shell = subprocess.Popen(
        ["bash", "-c", line],
        env=env(tmp_path),
        start_new_session=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    assert waiting.wait(60)
    os.killpg(shell.pid, signal.SIGINT)  # as a terminal does
    shell.communicate(timeout=60)
    time.sleep(3)
    print(shell.returncode, called, (tmp_path / "log").read_text())
    assert ("POST", f"/v1/requests/{REQUEST}/cancel") in called


def test_real_storage_that_refuses_before_it_read_all_is_heard(tmp_path, monkeypatch):
    """Storage says 403 at the headers and closes; the person should hear 403, at once."""
    tries = []

    def answer(h, method):
        tries.append(h.path)
        h.send_response(403)
        h.send_header("Content-Length", "0")
        h.send_header("Connection", "close")
        h.end_headers()
        h.close_connection = True

    _, address = serve(answer)
    large = tmp_path / "a.mp4"
    large.write_bytes(bytes(16_000_000))
    monkeypatch.setattr(uploading, "_PATIENCE", 1)
    part = {
        "number": 1,
        "first_byte": 0,
        "size": 16_000_000,
        "url": f"{address}/1",
        "headers": {"Content-Length": "16000000"},
    }
    with httpx.Client(timeout=20) as storage:
        way = uploading.Upload(
            storage, uploading.Recording(large), told=lambda _: None, troubled=print
        )
        with pytest.raises(api.CliError) as said:
            way.send({"parts": [part]})
    print(said.value, len(tries))
    assert "403" in str(said.value)
    assert len(tries) == 1


def test_real_part_cut_in_the_middle_is_sent_again(tmp_path):
    """Milestone 2, done when 7, with real connections."""
    got, cut = {}, []

    def answer(h, method):
        size = int(h.headers["Content-Length"])
        if h.path == "/2" and not cut:
            cut.append(h.rfile.read(size // 2))
            h.connection.close()
            return
        got.setdefault(h.path, []).append(h.rfile.read(size))
        h.reply(200, {}, ETag=f'"{h.path[1:]}"')

    _, address = serve(answer)
    large = tmp_path / "a.mp4"
    content = os.urandom(3_000_000)
    large.write_bytes(content)
    parts = [
        {
            "number": n,
            "first_byte": (n - 1) * 1_000_000,
            "size": 1_000_000,
            "url": f"{address}/{n}",
            "headers": {"Content-Length": "1000000"},
        }
        for n in (1, 2, 3)
    ]
    with httpx.Client(timeout=20) as storage:
        way = uploading.Upload(
            storage, uploading.Recording(large), told=lambda _: None, troubled=print
        )
        tags = way.send({"parts": parts})
    assert [t["etag"] for t in tags] == ['"1"', '"2"', '"3"']
    assert {k: len(v) for k, v in got.items()} == {"/1": 1, "/2": 1, "/3": 1}
    assert b"".join(got[f"/{n}"][0] for n in (1, 2, 3)) == content


def test_real_stderr_that_is_closed_doesnt_cost_the_result(tmp_path):
    """`quranp process … -o out.json 2>&1 | head -1`"""
    called, n = [], [0]

    def answer(h, method):
        called.append((method, h.path))
        if h.path.endswith("result"):
            return h.reply(200, RESULT)
        if method == "GET":
            n[0] += 1
            time.sleep(1)
        state = {"state": "done"} if n[0] > 3 else {"state": f"s{n[0]}", "poll_after": 0}
        return h.reply(200, {"token": "qg_x", "id": REQUEST, "reused": False} | state)

    _, address = serve(answer)
    out = tmp_path / "out.json"
    line = f"{' '.join(CALL)} --server {address} process {FILE} --mode cpu -o {out} 2>&1 | head -1"
    done = subprocess.run(
        ["bash", "-c", f"set -o pipefail; {line}"],
        env=env(tmp_path),
        capture_output=True,
        text=True,
        timeout=100,
    )
    print(done, called)
    assert out.exists() or ("POST", f"/v1/requests/{REQUEST}/cancel") in called


def test_real_hung_server_doesnt_hold_up_another(tmp_path):
    """The lock on the guests' file is held while one server is asked for an identity."""
    asked = threading.Event()

    def hang(h, method):
        asked.set()
        time.sleep(60)

    def good(h, method):
        h.reply(200, {"state": "cancelled"})

    (_, slow), (_, quick) = serve(hang), serve(good)
    (tmp_path / "config/quranp").mkdir(parents=True)
    (tmp_path / "config/quranp/guests.json").write_text(json.dumps({quick: "qg_x"}))
    first = subprocess.Popen(
        [*CALL, "--server", slow, "sources"], env=env(tmp_path), stderr=subprocess.DEVNULL
    )
    try:
        assert asked.wait(60)
        done = subprocess.run(
            [*CALL, "--server", quick, "cancel", REQUEST],
            env=env(tmp_path),
            capture_output=True,
            text=True,
            timeout=20,
        )
        assert done.returncode == 0
    finally:
        first.kill()
        first.wait()


def test_real_guest_file_that_cant_be_written_leaves_no_token_about(tmp_path, monkeypatch):
    def full(*_, **__):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(identity.json, "dump", full)
    with pytest.raises(OSError, match="No space"):
        identity._write(tmp_path / "guests.json", {"a": "qg_x"})
    assert list(tmp_path.iterdir()) == []
