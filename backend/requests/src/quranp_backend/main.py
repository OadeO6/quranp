"""The program: `quranp-backend serve`, and its administration."""

import argparse
import asyncio
import json
import os
import signal
import socket
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import uvicorn
from alembic import command
from alembic.config import Config as AlembicConfig

from quranp_backend.app import TwoDoors, describe_public_app, make_internal_app, make_public_app
from quranp_backend.guests.service import GuestsService
from quranp_backend.platform.clock import SystemClock
from quranp_backend.platform.database import make_engine, make_unit_of_work
from quranp_backend.platform.errors import OperationError
from quranp_backend.platform.settings import Settings
from quranp_backend.platform.telemetry import configure_logs, start_tracing
from quranp_backend.wiring import open_backend

_STOP_SECONDS = 8


class _Server(uvicorn.Server):
    """uvicorn raises a signal again when it has stopped, which would end the program before our own
    loops, connections and last traces are brought to an end. So we take the signals ourselves.
    """

    @contextmanager
    def capture_signals(self) -> Iterator[None]:
        """Leave the signals alone."""
        yield


async def _serve(settings: Settings) -> None:
    environment = settings.environment
    public = _listen(environment.host, environment.port)
    internal = _listen(environment.host, environment.internal_port)
    async with open_backend(settings) as backend:
        doors = TwoDoors(
            make_public_app(backend, docs_page=environment.docs_page),
            make_internal_app(backend),
            internal.getsockname()[1],
        )
        server = _Server(
            uvicorn.Config(
                doors,
                lifespan="off",
                log_config=None,
                access_log=False,
                server_header=False,
                timeout_graceful_shutdown=_STOP_SECONDS,
                # Otherwise calls on one connection may take over the trace of an earlier one.
                reset_contextvars=True,
            )
        )
        loop = asyncio.get_running_loop()
        for number in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(number, server.handle_exit, number, None)
        await server.serve(sockets=[public, internal])


def _listen(host: str, port: int) -> socket.socket:
    listener = socket.create_server((host, port), backlog=2048)
    listener.setblocking(False)
    # asyncio does this only for sockets it makes itself. Without it an answer on a kept connection
    # waits 40 ms for the caller's system to confirm the one before.
    listener.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    return listener


def migrate(database_url: str) -> None:
    """Bring a database's layout up to date."""
    config = AlembicConfig()
    config.set_main_option("script_location", str(migrations_folder()))
    config.attributes["database_url"] = database_url
    command.upgrade(config, "head")


def migrations_folder() -> Path:
    """Where the migrations are: beside the source, or where the image puts them."""
    beside = Path(__file__).parents[2] / "migrations"
    return Path(os.environ.get("QURANP_MIGRATIONS", beside))


async def _operator_key(arguments: argparse.Namespace, database_url: str) -> None:
    engine = make_engine(database_url)
    guests = GuestsService(make_unit_of_work(engine, SystemClock()))
    try:
        if arguments.action == "withdraw":
            await guests.withdraw_operator(arguments.name)
        elif arguments.from_env:
            await guests.add_operator(arguments.name, os.environ[arguments.from_env])
        else:
            print(await guests.add_operator(arguments.name))  # noqa: T201  # the key is the output
    finally:
        await engine.dispose()


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="quranp-backend", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("serve", help="run the backend")
    commands.add_parser("migrate", help="bring the database's layout up to date")
    commands.add_parser("openapi", help="print the public API's description")
    key = commands.add_parser("operator-key", help="manage the operators' keys")
    key.add_argument("action", choices=["add", "withdraw"])
    key.add_argument("name")
    key.add_argument("--from-env", metavar="VAR", help="use the key in an environment variable")
    return parser


def main() -> None:
    """Run one command."""
    arguments = _parser().parse_args()
    if arguments.command == "openapi":
        description = describe_public_app().openapi()
        print(json.dumps(description, indent=2, ensure_ascii=False))  # noqa: T201  # the output
        return
    settings = Settings.load()
    configure_logs(settings.environment.log_level)
    database_url = settings.environment.database_url.get_secret_value()
    match arguments.command:
        case "serve":
            start_tracing(settings.environment.build)
            asyncio.run(_serve(settings))
        case "migrate":
            migrate(database_url)
        case "operator-key":
            try:
                asyncio.run(_operator_key(arguments, database_url))
            except OperationError as error:
                sys.exit(str(error))


if __name__ == "__main__":
    main()
