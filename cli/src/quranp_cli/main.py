"""The program."""

import argparse
import io
import ipaddress
import json
import os
import re
import signal
import sys
import tempfile
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from quranp_cli.api import Api, ApiError, CliError, new_key
from quranp_cli.identity import KEY, identify, is_operator, kept_in
from quranp_cli.showing import Screen, line_of, tell
from quranp_cli.uploading import Recording, upload

SERVER = "QURANP_SERVER"
_HERE = "http://127.0.0.1:18200"
# The backend itself may take a minute to put a large upload together.
_TIMEOUT = httpx.Timeout(75, connect=10)
_UPLOAD_TIMEOUT = httpx.Timeout(120, connect=10, write=30)
_NO_PROXY = {"http://": None}
"""Without encryption we only talk to this machine, where a token is safe and a proxy has no part.
HTTP_PROXY would send both the token and the recording to it in the open."""
_ONCE_BEGUN = 600.0
"""How many seconds an outage may last once something would be lost by giving up."""
_INTERRUPTED = 130
_NOBODY_READS = 141
"""What the shell says of a program that SIGPIPE ended."""


def main() -> None:
    """Run a command and exit with 0 if it did what was asked."""
    options = _parser().parse_args()
    # Whoever ends us with `kill` or `timeout` means the same as with Ctrl-C.
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    if isinstance(sys.stdout, io.TextIOWrapper):
        # Captions are Arabic, wherever they go. Half a character pair stays what it is in JSON.
        sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    screen = Screen()
    try:
        with httpx.Client(base_url=options.server, timeout=_TIMEOUT, mounts=_NO_PROXY) as http:
            api = Api(http, troubled=lambda line: screen.show(line, state="trouble"))
            command: Callable[[Api, Screen, argparse.Namespace], int] = options.command
            code = _as_somebody(api, screen, options, command)
        if sys.stdout is not None:
            sys.stdout.flush()
    except BrokenPipeError:
        # Whoever read our lines has enough, as with `| head`.
        _write_no_more()
        code = _NOBODY_READS
    except (CliError, OSError) as error:
        screen.say(f"quranp: {error}")
        _write_no_more()
        code = 1
    except KeyboardInterrupt:
        code = _INTERRUPTED
    sys.exit(code)


def _write_no_more() -> None:
    """Drop what stdout still holds, or Python would try to write it once more at the end."""
    try:
        sys.stdout.flush()
    except OSError:
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    except AttributeError:
        return  # there is none


def _as_somebody(
    api: Api,
    screen: Screen,
    options: argparse.Namespace,
    command: Callable[[Api, Screen, argparse.Namespace], int],
) -> int:
    identify(api, options.server)
    try:
        return command(api, screen, options)
    except ApiError as error:
        if error.code == "unauthorized" and not is_operator():
            screen.say(
                f"{options.server} doesn't know the guest whose token is in {kept_in()};"
                " take it out of there to begin as a new one"
            )
        raise


def _process(api: Api, screen: Screen, options: argparse.Namespace) -> int:
    # Everything that can be known to go wrong is looked at before the upload, which may take long.
    if options.force:
        _need_a_key("process a recording again")
    recording = Recording(options.file) if isinstance(options.file, Path) else None
    _check_output(options.output, recording)
    _check_sources(api, options)
    file = options.file
    api.patience = _ONCE_BEGUN
    if recording is not None:
        with httpx.Client(timeout=_UPLOAD_TIMEOUT, mounts=_NO_PROXY) as storage:
            file = upload(
                api,
                storage,
                recording,
                lambda share: screen.show(f"uploading, {share:.0%}", state="uploading"),
            )
        # Whatever happens from here on, `quranp process f_…` goes on without the upload.
        screen.say(f"uploaded as {file}")
    wanted = {
        "file": file,
        "mode": options.mode,
        "sources": options.source,
        "options": {"waqf": options.waqf},
        "allow_unverified": options.allow_unverified,
        "force": options.force,
    }
    key = new_key()
    try:
        request = api.post("/v1/requests", wanted, key=key)
        screen.say(f"request {request['id']}")
        return _follow(api, screen, request, options.output)
    except KeyboardInterrupt:
        _stop(api, screen, lambda: api.post("/v1/requests", wanted, key=key))
        raise


def _stop(api: Api, screen: Screen, ask_again: Callable[[], dict[str, Any]]) -> None:
    """Cancel what was asked for, also if we were interrupted before we heard its ID."""
    screen.say("stopping the request")
    api.hurry()
    request = None
    try:
        request = ask_again()["id"]
        stopped = api.post(f"/v1/requests/{request}/cancel")
        screen.say(f"{stopped['state']}: {request}")
    except (CliError, KeyboardInterrupt) as error:
        name = request or "the request, if it arrived,"
        why = str(error) or "interrupted again"
        screen.say(f"{name} couldn't be cancelled and may go on: {why}")


def _follow(api: Api, screen: Screen, request: dict[str, Any], output: Path | None) -> int:
    """Wait until a request is over, and save its result."""
    path = f"/v1/requests/{request['id']}"
    while (wait := request.get("poll_after")) is not None:
        screen.show(line_of(request), state=request["state"])
        time.sleep(max(wait, 0))
        request = api.get(path)
    if request["state"] != "done":
        screen.say(f"{request['state']}: {request.get('reason', 'somebody stopped it')}")
        return 1
    result = api.get(f"{path}/result")
    again = ", from an earlier processing" if request["reused"] else ""
    advice = "; a person should check it" if result["check_advised"] else ""
    screen.say(f"done{again}: {len(result['captions'])} captions{advice}")
    text = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if output is None:
        sys.stdout.write(text)
    else:
        _save(text, output)
        screen.say(f"saved to {output}")
    return 0


def _go_on_with(
    api: Api, screen: Screen, request: dict[str, Any], options: argparse.Namespace
) -> int:
    """Follow a request that isn't ours to stop: whoever interrupts only stops looking."""
    api.patience = _ONCE_BEGUN
    try:
        return _follow(api, screen, request, options.output)
    except KeyboardInterrupt:
        screen.say(f"{request['id']} goes on; `quranp cancel {request['id']}` stops it")
        raise


def _check_output(output: Path | None, recording: Recording | None = None) -> None:
    if output is None:
        if sys.stdout is None:
            message = "there is no stdout to write the result to; name a file with --output"
            raise CliError(message)
        return
    if _is_no_file(output):
        good = os.access(output, os.W_OK)
    else:
        folder = output.resolve().parent
        good = not output.is_dir() and folder.is_dir() and os.access(folder, os.W_OK)
    if not good:
        message = f"nothing can be saved as {output}"
        raise CliError(message)
    # The same file, whatever it is called: another path to it, a link, other letters on a disk
    # that doesn't tell large from small.
    if recording and output.exists() and output.samefile(recording.path):
        message = f"{output} is the recording itself, and the result would replace it"
        raise CliError(message)


def _is_no_file(output: Path) -> bool:
    """Whether something is there that takes what is written to it: a pipe, or /dev/null."""
    return output.exists() and not output.is_file() and not output.is_dir()


def _save(text: str, output: Path) -> None:
    """Write the whole file or nothing."""
    if _is_no_file(output):
        # Putting a file in its place would destroy it, and its reader would never get the result.
        with output.open("w", encoding="utf-8", errors="backslashreplace") as taker:
            taker.write(text)
        return
    output = output.resolve()  # a link stays one, /dev/stdout above all
    with tempfile.NamedTemporaryFile(
        "w", dir=output.parent, prefix=".quranp-", delete=False,
        encoding="utf-8", errors="backslashreplace",
    ) as file:  # fmt: skip
        aside = Path(file.name)
        try:
            file.write(text)
            file.flush()
            # Such files are private; this one is as public as any other that is saved here.
            umask = os.umask(0)
            os.umask(umask)
            aside.chmod(0o666 & ~umask)
            aside.replace(output)
        except BaseException:
            aside.unlink(missing_ok=True)
            raise


def _check_sources(api: Api, options: argparse.Namespace) -> None:
    if not options.source:
        return
    known = {source["source"]: source["status"] for source in api.get("/v1/sources")["sources"]}
    for source in options.source:
        if source not in known:
            message = f"there is no source {source}; `quranp sources` lists them"
            raise CliError(message)
        if known[source] == "unavailable" and not options.allow_unverified:
            message = f"{source} needs its owner's permission; with it, add --allow-unverified"
            raise CliError(message)


def _sources(api: Api, _: Screen, __: argparse.Namespace) -> int:
    known = api.get("/v1/sources")
    for source in known["sources"]:
        default = " (default)" if source["source"] == known["default"] else ""
        tell(
            f"{source['source']:<24} {source['language']:<4} {source['status']:<12}"
            f" {source['translator']}, {source['edition']}{default}"
        )
    return 0


def _result(api: Api, screen: Screen, options: argparse.Namespace) -> int:
    _check_output(options.output)
    request = api.get(f"/v1/requests/{options.request}")
    return _go_on_with(api, screen, request, options)


def _cancel(api: Api, screen: Screen, options: argparse.Namespace) -> int:
    state = api.post(f"/v1/requests/{options.request}/cancel")["state"]
    if state == "cancelled":
        tell(state)
        return 0
    screen.say(f"there is nothing to stop: it is {state}")
    return 1


def _rerun(api: Api, screen: Screen, options: argparse.Namespace) -> int:
    _check_output(options.output)
    mode = {"mode": options.mode} if options.mode else None
    try:
        again = api.post(f"/v1/requests/{options.request}/rerun", mode)
    except KeyboardInterrupt:
        screen.say(f"{options.request} may be rerun already, and that goes on")
        raise
    screen.say(f"request {again['id']}")
    return _go_on_with(api, screen, again, options)


def _failed(api: Api, _: Screen, options: argparse.Namespace) -> int:
    which = {"mode": options.mode}
    if is_operator():
        path = "/v1/ops/failed"
        which |= {"reason": options.reason, "since": options.since, "until": options.until}
    else:
        path = "/v1/requests"
        which |= {"state": "failed"}
        if options.reason or options.since or options.until:
            _need_a_key("filter by reason or time")
    for request in api.pages(path, "requests", **which):
        message = f"  {request['message']}" if request.get("message") else ""
        rerun = f"  rerun as {request['rerun_as']}" if request.get("rerun_as") else ""
        tell(
            f"{request['finished_at']}  {request['id']}  {request['mode_asked']}"
            f"  {request['reason']}{message}{rerun}"
        )
    return 0


def _rerun_failed(api: Api, screen: Screen, options: argparse.Namespace) -> int:
    _need_a_key("rerun what failed")
    api.patience = _ONCE_BEGUN
    # The same moment for every page, and never a later one than now, so that a rerun that fails at
    # once isn't rerun again.
    now = datetime.now(UTC)
    until = min(now, datetime.fromisoformat(options.until)) if options.until else now
    which = {
        "reason": options.reason, "mode": options.mode, "since": options.since,
        "until": until.isoformat(), "in_mode": options.in_mode,
    }  # fmt: skip
    message = {name: value for name, value in which.items() if value is not None}
    count, cursor = 0, None
    while True:
        page = api.post("/v1/ops/failed/rerun", message | ({"cursor": cursor} if cursor else {}))
        for request in page["requests"]:
            tell(f"{request['rerun_of']}  as  {request['id']}  {request['mode_asked']}")
        count += len(page["requests"])
        cursor = page.get("next")
        if cursor is None:
            break
    screen.say(f"{count} rerun")
    return 0


def _need_a_key(what: str) -> None:
    if not is_operator():
        message = f"only an operator can {what}; set {KEY}"
        raise CliError(message)


def _request(given: str) -> str:
    if re.fullmatch("r_[a-z2-7]{26}", given) is None:
        message = f"{given!r} isn't the ID of a request"
        raise argparse.ArgumentTypeError(message)
    return given


def _server(given: str) -> str:
    """Take an address, always in the same form, because a guest's token is kept under it."""
    try:
        url = httpx.URL(given)
        port_is_good = url.port is None or url.port > 0
    except httpx.InvalidURL:
        url, port_is_good = httpx.URL(), False
    if url.userinfo or "@" in given:
        # Not repeated: it may hold a password.
        message = "an address holds no name and no password; they would be sent instead of a token"
        raise argparse.ArgumentTypeError(message)
    good = url.scheme in {"http", "https"} and url.host and port_is_good
    if not good or url.query or url.fragment:
        message = f"{given} isn't an address such as https://api.example.org"
        raise argparse.ArgumentTypeError(message)
    if url.scheme == "http" and not _is_here(url.host):
        message = f"{given}: a token goes over https only, except on this machine"
        raise argparse.ArgumentTypeError(message)
    return str(url).rstrip("/")


def _is_here(host: str) -> bool:
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False


def _file(given: str) -> Path | str:
    """Take a path, or the ID of a file that was uploaded before."""
    path = Path(given)
    try:
        if path.is_file():
            return path
    except OSError as error:
        message = f"{given} can't be looked at: {error.strerror}"
        raise argparse.ArgumentTypeError(message) from error
    if given.startswith("f_") and "/" not in given:
        return given
    message = f"there is no file {given}"
    raise argparse.ArgumentTypeError(message)


def _moment(given: str) -> str:
    """Take a time; one without a zone is local."""
    try:
        return datetime.fromisoformat(given).astimezone().isoformat()
    except ValueError as error:
        message = f"{given} isn't a time such as 2026-12-28 or 2026-12-28T20:00"
        raise argparse.ArgumentTypeError(message) from error


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="quranp",
        description="Finds the Quran recitation in a recording and captions it.",
        epilog=f"With {KEY} set to an operator's key you act as that operator; otherwise as a"
        " guest, whose token is kept in ~/.config/quranp.",
    )
    parser.add_argument(
        "--server",
        type=_server,
        default=os.environ.get(SERVER, _HERE),
        help=f"the backend's address; or set {SERVER}. Without both, {_HERE}",
    )
    commands = parser.add_subparsers(title="commands", required=True, metavar="COMMAND")

    process = commands.add_parser("process", help="process a recording and save its captions")
    process.add_argument("file", type=_file, help="a video or audio file, or the ID of one")
    process.add_argument("--mode", choices=["cpu", "gpu"], required=True)
    process.add_argument(
        "--source", action="append", default=[], help="a translation; may be given several times"
    )
    process.add_argument("--waqf", action="store_true", help="break captions at stop signs")
    process.add_argument(
        "--allow-unverified", action="store_true", help="also sources that need permission"
    )
    process.add_argument(
        "--force", action="store_true", help="even if there is a result (operators)"
    )
    process.set_defaults(command=_process)

    rerun = commands.add_parser("rerun", help="run a failed request again")
    rerun.add_argument("request", type=_request, help="its ID, r_…")
    rerun.add_argument("--mode", choices=["cpu", "gpu"], help="as before, if left out")
    rerun.set_defaults(command=_rerun)
    result = commands.add_parser("result", help="wait for a request and save its captions")
    result.add_argument("request", type=_request, help="its ID, r_…")
    result.set_defaults(command=_result)
    for command in (process, rerun, result):
        command.add_argument(
            "--output", "-o", type=Path, help="where to save the result; stdout, if left out"
        )

    cancel = commands.add_parser("cancel", help="stop a request")
    cancel.add_argument("request", type=_request, help="its ID, r_…")
    cancel.set_defaults(command=_cancel)

    sources = commands.add_parser("sources", help="list the translations")
    sources.set_defaults(command=_sources)

    failed = commands.add_parser("failed", help="list failed requests: your own, or everybody's")
    failed.set_defaults(command=_failed)
    rerun_failed = commands.add_parser(
        "rerun-failed", help="run failed requests again, all or some (operators)"
    )
    rerun_failed.add_argument("--in-mode", choices=["cpu", "gpu"], help="run them all in this mode")
    rerun_failed.set_defaults(command=_rerun_failed)
    for command in (failed, rerun_failed):
        command.add_argument("--reason", help="such as gpu_unavailable")
        command.add_argument("--mode", choices=["cpu", "gpu"], help="the mode they asked for")
        command.add_argument("--since", type=_moment, help="they failed then or later")
        command.add_argument("--until", type=_moment, help="they failed then or earlier")
    return parser


if __name__ == "__main__":
    main()
