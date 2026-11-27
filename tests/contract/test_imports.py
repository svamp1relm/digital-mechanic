import subprocess
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize(
    "code",
    (
        "import backend.evidence",
        "import agent.service",
        "import backend.evidence; import agent.service",
        "import agent.service; import backend.evidence",
    ),
)
def test_agent_and_backend_imports_have_no_cycle(code):
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert "partially initialized module" not in result.stderr
