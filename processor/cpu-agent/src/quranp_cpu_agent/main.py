"""The program."""

import asyncio
import contextlib
import os
import signal
import sys
from importlib.metadata import version
from pathlib import Path

from quran_engine.bundle import Use, build_id, check
from quran_engine.result import PROCESSING_VERSION
from quranp_contracts.processed import MadeBy
from quranp_cpu_agent.engine import EngineProcess, EngineSettings
from quranp_cpu_agent.handler import Process
from quranp_worker_kit import (
    Scratch,
    Storage,
    StorageSettings,
    WorkerSettings,
    configure_logs,
    run,
)

PATIENCE = 100.0
"""Seconds for one file on its way. After 120 without a mark a job counts as stuck."""


class AgentSettings(WorkerSettings):
    """What the agent is told by its environment. It has one engine for each of its `slots`."""

    bundle: Path
    """The folder with the models and texts."""
    engine_threads: int | None = None
    engine_memory: float | None = None
    """GB for each engine, at least 10; by itself as much as there is."""
    engine_precompile: bool = True


def main() -> None:
    """Run `process` jobs until told to stop."""
    settings = AgentSettings()
    configure_logs(settings.log_level)
    check(settings.bundle, Use.PROCESS)
    made_by = MadeBy(
        engine_version=version("quran-engine"),
        build=build_id(settings.build),
        processing_version=PROCESSING_VERSION,
        mode="cpu",
        processor=_processor(),
    )
    scratch = Scratch(settings.scratch)
    storage = Storage(StorageSettings(), at_once=settings.slots, patience=PATIENCE)
    gave_up = False

    def give_up() -> None:
        nonlocal gave_up
        gave_up = True
        os.kill(os.getpid(), signal.SIGTERM)  # as if told from outside: the other jobs may end

    with contextlib.closing(storage), contextlib.ExitStack() as engines:
        every = [
            engines.enter_context(contextlib.closing(_engine(settings, number)))
            for number in range(1, settings.slots + 1)
        ]

        async def load() -> None:
            for engine in every:
                # A little at a time, so that it ends soon when the agent is told to stop.
                while not await asyncio.to_thread(engine.wait_until_ready, 0.5):
                    pass

        handle = Process(storage, scratch, every, made_by, give_up=give_up)
        run("quranp-cpu-agent", handle, settings, pools=["cpu"], prepare=load)
    if gave_up:
        sys.exit("this worker gave up")  # its log says why


def _engine(settings: AgentSettings, number: int) -> EngineProcess:
    name = f"engine-{number}"
    told = EngineSettings(
        bundle=settings.bundle,
        work=settings.scratch / name,
        threads=settings.engine_threads,
        memory_limit=settings.engine_memory,
        precompile=settings.engine_precompile,
    )
    return EngineProcess(told.command(), name)


def _processor() -> str:
    """Name the type of this machine's processor."""
    for line in Path("/proc/cpuinfo").read_text().splitlines():
        name, _, value = line.partition(":")
        if name.strip() == "model name":
            return value.strip()
    return "unknown"


if __name__ == "__main__":
    main()
