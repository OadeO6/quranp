"""The engine's tests that need the models, on a CPU at Modal: our server is too loaded for them.

A throwaway tool for milestone 2, within the budget of the caption gate (decision 0101).

    modal run checks/tests_on_modal.py

It runs what `just check-engine-whole` runs, a few files at a time, and shows what failed.
"""

# mypy: disable-error-code="import-not-found, untyped-decorator"

import os
import subprocess
import sys
import time
from pathlib import Path

import modal
from cpu_image import PYTHON, cpu_image
from gate_on_modal import APP, BUNDLE, TOKENIZER, put_the_bundle_together

ENGINE = Path(os.environ.get("TESTS_ENGINE", Path(__file__).parents[1] / "engine"))
"""Another version of the engine's folder tells whether a failure is new."""
PARTS = 4
"""Containers at once, each with a share of the tests."""

if modal.is_local():
    IMAGE = (
        cpu_image()
        .env({"HF_HUB_OFFLINE": "1", "QURAN_ENGINE_BUNDLE": "/bundle", "QURAN_THREADS": "4"})
        .add_local_dir(ENGINE, "/repo/engine", ignore=["**/__pycache__"])
        .add_local_dir(ENGINE / "src", "/gate/new", ignore=["**/__pycache__"])
        .add_local_dir(BUNDLE, "/gate/data", ignore=["models/**"])
        .add_local_file(BUNDLE / TOKENIZER, f"/gate/data/{TOKENIZER}")
        .add_local_python_source("cpu_image", "gate_on_modal", "differences")
    )
else:
    IMAGE = modal.Image.debian_slim()  # it is built already, and nobody looks at this

app = modal.App(APP)
models = modal.Volume.from_name("quran-engine-models").with_mount_options(read_only=True)


@app.function(
    image=IMAGE, cpu=4, memory=16 * 1024, volumes={"/volume": models}, block_network=True,
    timeout=30 * 60, min_containers=0, max_containers=PARTS, scaledown_window=2, retries=0,
)  # fmt: skip
def run(tests: list[str]) -> tuple[int, str, float]:
    """Run some of the tests."""
    begun = time.monotonic()
    if not Path("/bundle").exists():
        put_the_bundle_together()
    call = [PYTHON, "-m", "pytest", "-q", "--timeout=1500", "-m", "bundle", *tests]
    said = subprocess.run(  # noqa: S603  # our own
        call,
        cwd="/repo/engine",
        env=os.environ | {"PYTHONPATH": "/repo/engine/src"},
        capture_output=True,
        text=True,
        check=False,
    )
    return said.returncode, said.stdout[-6000:] + said.stderr[-1500:], time.monotonic() - begun


@app.local_entrypoint()
def main(only: str = "") -> None:
    """Share the tests out and show what came of them."""
    programs = sorted((ENGINE / "tests/core").glob("test_*.py"))
    tests = [f"tests/test_core.py::test_core[{path.stem}]" for path in programs]
    tests += ["tests/test_whole_engine.py", "tests/test_bundle.py", "tests/test_translate.py"]
    tests = [test for test in tests if any(word in test for word in only.split(","))]
    shares = [share for part in range(PARTS) if (share := tests[part::PARTS])]
    failed, ran = 0, 0.0
    for code, said, seconds in run.map(shares):
        failed += code != 0
        ran += seconds
        print(said if code else said.splitlines()[-1] if said else "nothing was said")
    print(f"{len(shares) - failed} of {len(shares)} shares passed; {ran:.0f} s of containers")
    sys.exit(1 if failed else 0)
