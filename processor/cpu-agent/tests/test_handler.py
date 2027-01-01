"""One job, with storage in a folder and an engine that only pretends."""

import asyncio
import json
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, cast

import pytest

from jobline_worker import Job, JobFailedError, Progress
from quran_engine.process import Part
from quranp_contracts.process_result import ProcessResult
from quranp_contracts.processed import MadeBy, Processed
from quranp_cpu_agent import handler
from quranp_cpu_agent.engine import CantStartError, EngineProcess
from quranp_cpu_agent.handler import Process
from quranp_worker_kit import (
    AwayError,
    DeniedError,
    Fetched,
    GivingUp,
    MissingError,
    Scratch,
    Storage,
)

PRETEND = [sys.executable, str(Path(__file__).with_name("pretend.py"))]
MADE_BY = MadeBy(
    engine_version="0", build="abc+def", processing_version=0, mode="cpu", processor="a fast one"
)


class Folder:
    """Storage, in a folder. It can be away for some calls."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.away = 0
        self.denies = 0

    async def fetch(self, place: str, into: Path, *, tag: str | None = None) -> Fetched:
        assert tag is None
        self._answer()
        if not (self.root / place).exists():
            raise MissingError(place)
        into.write_bytes((self.root / place).read_bytes())
        return Fetched(0, "")

    async def store(self, file: Path, place: str, *, content_type: str) -> None:
        assert content_type == "application/json"
        self._answer()
        (self.root / place).parent.mkdir(parents=True, exist_ok=True)
        (self.root / place).write_bytes(file.read_bytes())

    def _answer(self) -> None:
        self.away -= 1
        if self.away >= 0:
            raise AwayError("nobody answers")
        self.denies -= 1
        if self.denies >= 0:
            raise DeniedError("this key is wrong")


class Agent:
    """A handler with its engines."""

    def __init__(self, folder: Path, *engines: EngineProcess) -> None:
        self.storage = Folder(folder / "storage")
        self.storage.root.mkdir()
        self.scratch = folder / "scratch"
        self.scratch.mkdir()
        self.gave_up = 0
        self.progress = Progress(lambda: None)
        storage = cast("Storage", self.storage)
        scratch = Scratch(self.scratch)
        self._process = Process(storage, scratch, engines, MADE_BY, GivingUp(self._give_up))

    def _give_up(self) -> None:
        self.gave_up += 1

    async def both(self, what: str) -> list[ProcessResult]:
        """Do two jobs at the same time."""
        (self.storage.root / "audio.flac").write_text(what)
        jobs = [self._process(self._job(attempt), Progress(lambda: None)) for attempt in (1, 2)]
        return [ProcessResult.model_validate(said) for said in await asyncio.gather(*jobs)]

    async def do(self, what: str, *, attempt: int = 1, **changed: object) -> ProcessResult:
        (self.storage.root / "audio.flac").write_text(what)
        job = self._job(attempt, **changed)
        self.progress = Progress(lambda: None)
        try:
            return ProcessResult.model_validate(await self._process(job, self.progress))
        finally:
            assert list(self.scratch.iterdir()) == []  # nothing of anybody's stays behind

    def _job(self, attempt: int, **changed: object) -> Job:
        wanted = {
            "audio": "audio.flac", "seconds": 3, "options": {"waqf": False}, "into": "processed",
        }  # fmt: skip
        return Job("j_1", attempt, "process", "cpu", wanted | changed, None)

    def found(self, place: str) -> Processed:
        return Processed.model_validate_json((self.storage.root / place).read_bytes())

    def marks(self) -> list[tuple[str, float, float]]:
        marks = self.progress.unsent(room=1 << 20, most=1000)
        return [(mark.doing, mark.done, mark.total) for mark in marks]


@pytest.fixture
def engine() -> Iterator[EngineProcess]:
    engine = EngineProcess(PRETEND, "engine-1", stop_within=1)
    yield engine
    engine.close()


@pytest.fixture
def agent(tmp_path: Path, engine: EngineProcess) -> Agent:
    return Agent(tmp_path, engine)


async def until(so: Callable[[], object]) -> None:
    async with asyncio.timeout(60):
        while not so():
            await asyncio.sleep(0.01)


async def test_a_result_is_stored_before_it_is_reported(agent: Agent) -> None:
    said = await agent.do("work", attempt=3, options={"waqf": True})
    assert said == ProcessResult(
        place="processed/j_1/3", build="abc+def", processing_version=0, mode="cpu"
    )
    found = agent.found(said.place)
    assert (found.format, found.made_by) == (1, MADE_BY)
    assert found.check_advised  # where the pretender puts the option
    assert json.loads(found.model_dump_json())["timings"] == {"listening": 1.5}
    # In this order, and within one the share never goes down (docs/contracts/events.md).
    assert agent.marks() == [
        ("fetching", 0, 2), ("fetching", 1, 2),
        (Part.LISTENING, 0, 2), (Part.PLACING_CAPTIONS, 0, 1), ("storing", 0, 1),
    ]  # fmt: skip


async def test_the_first_mark_comes_at_once(agent: Agent) -> None:
    """Jobline allows 30 seconds, and storage is given more."""

    async def never(*_: object, **__: object) -> Fetched:
        return await asyncio.Future()

    agent.storage.fetch = never  # type: ignore[method-assign]
    job = asyncio.create_task(agent.do("work"))
    await until(agent.marks)
    job.cancel()
    await asyncio.wait({job})


@pytest.mark.parametrize(
    ("what", "reason", "retry"),
    [
        ("refuse", "unusable_audio", False),
        ("lack memory", "out_of_memory", True),
        ("die", "internal_error", True),
    ],
)
async def test_why_a_recording_has_no_result(
    agent: Agent, what: str, reason: str, *, retry: bool
) -> None:
    with pytest.raises(JobFailedError) as failed:
        await agent.do(what)
    assert (failed.value.reason, failed.value.retry) == (reason, retry)
    assert not (agent.storage.root / "processed").exists()
    await agent.do("work")  # and the engine, or the next one, is there again


async def test_working_audio_that_is_gone_is_not_asked_for_again(agent: Agent) -> None:
    with pytest.raises(JobFailedError) as failed:
        await agent.do("work", audio="elsewhere.flac")
    assert (failed.value.reason, failed.value.retry) == ("working_audio_missing", False)


async def test_storage_that_is_away_gets_more_time_for_a_result_than_for_audio(
    agent: Agent,
) -> None:
    agent.storage.away = 1
    with pytest.raises(JobFailedError) as failed:
        await agent.do("work")
    assert (failed.value.reason, failed.value.retry) == ("storage_unavailable", True)

    fetch = agent.storage.fetch

    async def fetch_and_leave(place: str, into: Path, *, tag: str | None = None) -> Fetched:
        fetched = await fetch(place, into, tag=tag)
        agent.storage.away = away
        return fetched

    agent.storage.fetch = fetch_and_leave  # type: ignore[method-assign]
    away = handler._STORE_TRIES - 1  # noqa: SLF001
    await agent.do("work")
    assert agent.marks()[-away - 1 :] == [("storing", 0, 1)] * (away + 1)
    away += 1
    with pytest.raises(JobFailedError, match="storage_unavailable"):
        await agent.do("work")


@pytest.mark.parametrize("what", ["wait", "hang"])
async def test_a_stopped_job_ends_with_its_engine_free(
    agent: Agent, engine: EngineProcess, what: str
) -> None:
    """Whether the engine stops or has to be ended, and however often the job is cancelled."""
    job = asyncio.create_task(agent.do(what))
    await until(lambda: (Part.LISTENING, 0, 2) in agent.marks())
    asked = time.monotonic()
    while not job.done():
        job.cancel()
        await asyncio.wait({job}, timeout=0.2)
    assert job.cancelled()
    assert time.monotonic() - asked < 20
    await agent.do("work")
    assert engine.wait_until_ready()


async def test_a_job_can_be_stopped_while_an_engine_loads(tmp_path: Path) -> None:
    engine = EngineProcess([*PRETEND, "never"], "engine-1")
    try:
        agent = Agent(tmp_path, engine)
        job = asyncio.create_task(agent.do("work"))
        await until(lambda: ("fetching", 1, 2) in agent.marks())
        job.cancel()
        await asyncio.wait({job}, timeout=20)
        assert job.cancelled()
    finally:
        engine.close()


async def test_waiting_for_an_engine_is_not_silent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(handler, "_SIGN", 0.1)
    engine = EngineProcess([*PRETEND, "slowly"], "engine-1")
    try:
        agent = Agent(tmp_path, engine)
        await agent.do("work")
        assert agent.marks().count(("fetching", 1, 2)) > 1
    finally:
        engine.close()


async def test_a_job_whose_engine_cannot_start_goes_back_and_the_worker_ends(
    tmp_path: Path,
) -> None:
    """Otherwise it would take one waiting job after another, and fail them all."""
    engine = EngineProcess([*PRETEND, "badly"], "engine-1")
    try:
        agent = Agent(tmp_path, engine)
        job = asyncio.create_task(agent.do("work"))
        await until(lambda: agent.gave_up)
        assert not (await asyncio.wait({job}, timeout=0.3))[0]  # it waits to be handed back
        job.cancel()
        await asyncio.wait({job})
        assert job.cancelled()
    finally:
        engine.close()


async def test_what_is_not_the_agreed_form_is_never_stored(
    agent: Agent, monkeypatch: pytest.MonkeyPatch
) -> None:
    read: Callable[[str], Any] = json.loads
    monkeypatch.setattr(json, "loads", lambda text: read(text) | {"duration": -1})
    with pytest.raises(ValueError, match="duration"):
        await agent.do("work")
    assert not (agent.storage.root / "processed").exists()


@pytest.fixture
def two(tmp_path: Path) -> Iterator[Agent]:
    """An agent with two engines. Either starts once only."""
    engines = []
    for number in range(2):
        folder = tmp_path / f"engine-{number}"
        folder.mkdir()
        engines.append(EngineProcess([*PRETEND, "once", str(folder)], f"engine-{number}"))
    for engine in engines:
        engine.wait_until_ready()
    yield Agent(tmp_path, *engines)
    for engine in engines:
        engine.close()


async def test_two_jobs_at_once_have_an_engine_each(two: Agent) -> None:
    for _ in range(2):
        places = [said.place for said in await two.both("take a while")]
        assert len(set(places)) == 2
        # Where the pretender puts the number of its process.
        assert len({two.found(place).duration for place in places}) == 2


async def test_a_job_goes_to_an_engine_that_is_ready(two: Agent) -> None:
    """And not to one that died and has to be loaded again, which takes a minute."""
    with pytest.raises(JobFailedError, match="internal_error"):
        await two.do("die")
    used = {two.found((await two.do("work")).place).duration for _ in range(3)}
    assert len(used) == 1
    assert two.gave_up == 0


async def test_a_wrong_key_ends_the_worker_before_it_fails_a_single_job(agent: Agent) -> None:
    agent.storage.denies = 1
    job = asyncio.create_task(agent.do("work"))
    await until(lambda: agent.gave_up)
    assert not (await asyncio.wait({job}, timeout=0.3))[0]  # it waits to be handed back
    job.cancel()
    await asyncio.wait({job})
    assert job.cancelled()


async def test_a_key_that_is_withdrawn_fails_two_jobs_at_most(agent: Agent) -> None:
    await agent.do("work")
    for _ in range(2):
        agent.storage.denies = 1
        with pytest.raises(JobFailedError) as failed:
            await agent.do("work")
        assert (failed.value.reason, failed.value.retry) == ("storage_refused", True)
    agent.storage.denies = 1
    job = asyncio.create_task(agent.do("work"))
    await until(lambda: agent.gave_up)
    job.cancel()
    await asyncio.wait({job})


async def test_a_result_that_is_refused_is_offered_again(
    agent: Agent, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It cost up to half an hour."""
    monkeypatch.setattr(handler, "_PAUSE", 0.01)
    store, refused = agent.storage.store, 0

    async def refuse_twice(file: Path, place: str, *, content_type: str) -> None:
        nonlocal refused
        refused += 1
        if refused <= 2:
            raise DeniedError("not now")
        await store(file, place, content_type=content_type)

    agent.storage.store = refuse_twice  # type: ignore[method-assign]
    assert agent.found((await agent.do("work")).place).format == 1


async def test_an_engine_that_cannot_start_is_noticed_also_when_the_job_is_stopped(
    agent: Agent, engine: EngineProcess, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nobody waits for the answer any more, but the next job would."""
    begun, go = threading.Event(), threading.Event()

    def too_late(_: float | None = None) -> bool:
        begun.set()
        go.wait(60)
        raise CantStartError("no")

    monkeypatch.setattr(engine, "wait_until_ready", too_late)
    job = asyncio.create_task(agent.do("work"))
    await until(begun.is_set)
    job.cancel()
    await asyncio.sleep(0.1)
    go.set()
    await asyncio.wait({job})
    assert (job.cancelled(), agent.gave_up) == (True, 1)
