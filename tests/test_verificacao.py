"""Runs scripts/verificar.py --rapido (CLI smoke checks + negative invariants) as part of the suite."""

from __future__ import annotations

import pathlib
import subprocess
import sys

REPO = pathlib.Path(__file__).resolve().parent.parent


def test_cli_smoke_and_negative_invariants() -> None:
    res = subprocess.run([sys.executable, str(REPO / "scripts" / "verificar.py"), "--rapido"],
                         capture_output=True, text=True, timeout=600, cwd=REPO)
    assert res.returncode == 0, res.stdout[-4000:] + res.stderr[-2000:]
    assert "FALHOU" not in res.stdout and "verificações OK" in res.stdout
