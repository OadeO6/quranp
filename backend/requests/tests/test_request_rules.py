"""The rules of the requests module, one by one."""

from datetime import UTC, datetime, timedelta

import pytest

from quranp_backend.requests.rules import (
    EXTRACT,
    PROCESS,
    JobStep,
    JobTimes,
    Mark,
    Mode,
    Options,
    Reason,
    expected_seconds,
    job_times,
    key_again,
    least_version_of_key,
    process_key,
    progress,
    reason_of,
    sound_of_key,
)

START = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)


def at(*seconds_and_states: tuple[float, str]) -> list[JobStep]:
    return [JobStep(to, START + timedelta(seconds=s)) for s, to in seconds_and_states]


def test_the_key_holds_everything_that_changes_a_result() -> None:
    def key(
        audio: str = "a", *, waqf: bool = False, version: int = 0, forced_by: str | None = None
    ) -> str:
        return process_key(audio, Options(waqf), minimum_version=version, forced_by=forced_by)

    others = [key("b"), key(waqf=True), key(version=1), key(forced_by="r_1"), key(forced_by="r_2")]
    assert key_again(key(), 0) == key()
    assert len({key(), key_again(key(), 1), key_again(key(), 2)}) == 3
    longest = key_again(key(waqf=True, forced_by="r_1"), 1)
    assert sound_of_key(key()) == sound_of_key(longest) == "a"
    assert (least_version_of_key(longest), least_version_of_key(key(version=12))) == (0, 12)
    assert key() == key()
    assert len({key(), *others}) == 6


def test_progress_follows_the_marks_and_never_goes_back() -> None:
    """Whatever the clock says: each answer is at least the one before."""
    expected = timedelta(seconds=100)
    marks = [
        None,
        Mark("fetching", 0, 1),
        *(Mark("listening", n, 10) for n in range(11)),
        *(Mark("repairing", n, 3) for n in range(4)),
        Mark("placing_captions", 0, 1),
        Mark("storing", 0, 1),
    ]
    for speed in (0.1, 1.0, 10.0):  # much faster than expected, as expected, much slower
        seen = 0.0
        for number, mark in enumerate(marks):
            for within in (0.0, 0.5, 0.99):
                spent = timedelta(seconds=(number + within) / len(marks) * 100 * speed)
                now = progress(mark, running_for=spent, expected=expected)
                assert now is not None
                assert seen <= now.share <= 0.99, (speed, mark)
                seen = now.share
        assert seen > 0.9


def test_progress_waits_for_the_next_mark() -> None:
    late = progress(
        Mark("listening", 5, 10), running_for=timedelta(hours=1), expected=timedelta(seconds=60)
    )
    assert late is not None
    assert late.share == pytest.approx(0.02 + 0.55 * 0.6, abs=0.001)  # the sixth of ten
    assert late.doing == "listening"
    assert late.seconds_left >= 1


def test_a_mark_we_dont_know_doesnt_hurt() -> None:
    unknown = Mark("polishing", 3, 4)
    assert progress(unknown, running_for=timedelta(), expected=timedelta(seconds=9)) is None
    nothing = progress(Mark("listening", 0, 0), running_for=timedelta(), expected=timedelta())
    assert nothing is not None
    assert nothing.share == 0.02


def test_a_gpu_is_expected_to_be_faster() -> None:
    assert expected_seconds(Mode.GPU, 600) < expected_seconds(Mode.CPU, 600) / 10


def test_the_times_of_a_job_that_was_lost_once() -> None:
    steps = at(
        (0, "waiting"), (5, "given"), (6, "running"), (36, "waiting"), (40, "given"),
        (42, "running"), (102, "done"),
    )  # fmt: skip
    assert job_times(steps) == JobTimes(queue=9, start=3, run=60, lost=30)


def test_an_attempt_that_never_began_is_lost_time() -> None:
    steps = at((0, "waiting"), (5, "given"), (35, "waiting"), (36, "given"), (38, "running"),
               (48, "done"))  # fmt: skip
    assert job_times(steps) == JobTimes(queue=6, start=2, run=10, lost=30)


def test_the_times_of_a_result_that_was_there() -> None:
    assert job_times(at((0, "done"))) == JobTimes(queue=0, start=0, run=0, lost=0)
    assert job_times([]) == JobTimes(queue=0, start=0, run=0, lost=0)


@pytest.mark.parametrize(
    ("kind", "failure", "mode", "reason"),
    [
        (PROCESS, "pool_unavailable", Mode.GPU, Reason.GPU_UNAVAILABLE),
        (PROCESS, "pool_unavailable", Mode.CPU, Reason.CPU_UNAVAILABLE),
        # The caller's mode has nothing to do with who extracts the audio.
        (EXTRACT, "pool_unavailable", Mode.GPU, Reason.INTERNAL_ERROR),
        (EXTRACT, "not_audio", Mode.CPU, Reason.NOT_AUDIO),
        (EXTRACT, "too_long", Mode.CPU, Reason.TOO_LONG),
        (EXTRACT, "file_changed", Mode.CPU, Reason.FILE_CHANGED),
        (PROCESS, "stuck", Mode.CPU, Reason.STUCK),
        (PROCESS, "something new", Mode.CPU, Reason.INTERNAL_ERROR),
        (PROCESS, None, Mode.CPU, Reason.INTERNAL_ERROR),
    ],
)
def test_why_it_failed_in_the_callers_words(
    kind: str, failure: str | None, mode: Mode, reason: Reason
) -> None:
    assert reason_of(kind, failure, mode) is reason
