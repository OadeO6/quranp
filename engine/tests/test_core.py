"""The tests that came with the core. Each is a program that prints its checks and exits with 1 when
one fails. They need the bundle and the speech libraries: `just check-engine-whole`."""

import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = [pytest.mark.bundle, pytest.mark.core]

PROGRAMS = sorted((Path(__file__).parent / "core").glob("test_*.py"))

RUN = """
import runpy, sys
from pathlib import Path
from quran_engine import places
_, data, work, program = sys.argv
places.use(data=Path(data), work=Path(work))
sys.path.insert(0, str(Path(program).parent))
sys.argv = [program]
runpy.run_path(program, run_name="__main__")
"""


@pytest.mark.timeout(1800)
@pytest.mark.parametrize("program", PROGRAMS, ids=lambda program: program.stem)
def test_core(program: Path, bundle_folder: Path, tmp_path: Path) -> None:
    run = [sys.executable, "-c", RUN, str(bundle_folder), str(tmp_path), str(program)]
    said = subprocess.run(run, capture_output=True, text=True, check=False)  # noqa: S603
    assert said.returncode == 0, said.stdout[-3000:] + said.stderr[-3000:]
    assert "FAIL" not in said.stdout
