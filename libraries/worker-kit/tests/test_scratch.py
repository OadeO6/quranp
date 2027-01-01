"""The folder each job gets."""

from pathlib import Path

import pytest

from quranp_worker_kit import Scratch


def test_nothing_of_a_job_stays(tmp_path: Path) -> None:
    scratch = Scratch(tmp_path)
    with pytest.raises(RuntimeError), scratch.folder() as folder:
        (folder / "video").write_bytes(b"somebody's")
        raise RuntimeError("the job failed")
    assert list(tmp_path.iterdir()) == []


def test_what_a_killed_worker_left_is_deleted_at_the_next_start(tmp_path: Path) -> None:
    left = Scratch(tmp_path).folder()
    with left as folder:
        (folder / "video").write_bytes(b"somebody's")
        (tmp_path / "not-ours").touch()
        Scratch(tmp_path)  # as if the program had died here and was started again
        assert [path.name for path in tmp_path.iterdir()] == ["not-ours"]
        folder.mkdir()  # so that the first one can leave in peace
