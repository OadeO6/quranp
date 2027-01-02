"""A CPU node of ours as an image at Modal, for `gate_on_modal.py` and `tests_on_modal.py`.

Ubuntu 24.04 has the ffmpeg that the engine accepts, and the libraries are those of `uv.lock`, built
for a CPU: another build may calculate differently.
"""

# mypy: disable-error-code="import-not-found"

from pathlib import Path

import modal

PYTHON = "/env/bin/python"


def cpu_image() -> modal.Image:
    """Describe the image. What changes often is added by the caller."""
    here = Path(__file__).parents[1]
    image = (
        modal.Image.from_registry(
            "ubuntu:24.04",
            setup_dockerfile_commands=[
                "RUN apt-get update && apt-get install -y python3 python3-pip python-is-python3",
                "ENV PIP_BREAK_SYSTEM_PACKAGES=1",
            ],
        )
        # The main model is compiled at the first start.
        .apt_install("ffmpeg", "g++", "openssl", "python3-dev")
        .pip_install("uv==0.13.6")
    )
    # The lock file is the workspace's, so uv wants to see all its members.
    needed = [here / "pyproject.toml", here / "uv.lock", *here.glob("*/*/pyproject.toml")]
    needed += [here / "engine/pyproject.toml", *here.glob("jobline/python/*/pyproject.toml")]
    for file in sorted(set(needed)):
        image = image.add_local_file(file, f"/repo/{file.relative_to(here)}", copy=True)
    return image.run_commands(
        # Not --locked: Modal builds with a package mirror, which is another source to uv.
        "cd /repo && UV_PROJECT_ENVIRONMENT=/env uv sync --frozen --no-install-workspace"
        " --package quran-engine --extra process-cpu --group dev",
        # What only the old engine loads, in the versions of its own image.
        f"uv pip install --python {PYTHON} librosa==1.0.0 RapidFuzz==3.14.6 joblib tqdm",
    )
