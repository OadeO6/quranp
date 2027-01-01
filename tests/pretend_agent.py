"""The real CPU agent, with engines that only pretend: the real one needs 4 GB of models that aren't
in the repository.

    python -m pretend_agent [how its engines start]

Everything else is as on a node: the program, its settings, its engine processes and how it talks to
them, Jobline and storage.
"""

import sys
from pathlib import Path
from unittest import mock

from quranp_cpu_agent import main as agent
from quranp_cpu_agent.engine import EngineSettings

ENGINE = Path(__file__).parents[1] / "processor/cpu-agent/tests/pretend.py"

if __name__ == "__main__":
    command = [sys.executable, str(ENGINE), *sys.argv[1:]]
    mock.patch.object(EngineSettings, "command", return_value=command).start()
    mock.patch.object(agent, "check").start()  # it asks for the real models
    agent.main()
