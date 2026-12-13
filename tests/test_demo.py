"""The offline demo in examples/ must keep working, since it is what a visitor tries first."""

import shutil
from pathlib import Path

from apm import gate

DEMO = Path(__file__).parents[1] / "examples" / "demo_run"


def test_demo_walkthrough(tmp_path):
    shutil.copytree(DEMO, tmp_path / "demo")
    out = tmp_path / "demo" / "results"
    assert "C8" in gate.format_queue(out)
    gate.open_problem(out, "C8", "First Person")
    assert gate.sign_off(out, "C8", "Second Person")["status"] == "known_error"
    assert len(gate.known_errors(out)) == 1
