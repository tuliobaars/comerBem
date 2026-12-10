#!/usr/bin/env python3
"""Test coverage of the whole project: Python (coverage.py) and the web app's JavaScript (V8).

    python3 scripts/cobertura.py            # runs the full test-suite once, prints both reports
    python3 scripts/cobertura.py --minimo 80 # exit 1 if Python line coverage is below 80 %

JavaScript coverage is collected from the real browser (Chromium, tests/test_ui_playwright.py) and
from the Node parity tests (tests/web_harness.js), as executed bytes of each web/js file. Code that
only runs in subprocesses (CLI smoke tests) is not counted for Python. Needs: pytest-cov (dev only).
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
JS_DIR = ROOT / "web" / "js"


def _covered(functions: list[dict], length: int) -> bytearray:
    """Executed bytes of one script run (V8 block coverage: nested ranges override their parents)."""
    mark = bytearray(length)
    for fn in functions:
        for rng in fn["ranges"]:
            lo, hi = max(0, rng["startOffset"]), min(length, rng["endOffset"])
            value = 1 if rng["count"] > 0 else 0
            mark[lo:hi] = bytes([value]) * (hi - lo)
    return mark


def js_report(browser_file: pathlib.Path, node_dir: pathlib.Path) -> list[tuple[str, int, int]]:
    sources = {p.name: p.read_bytes().decode("utf-8") for p in JS_DIR.glob("*.js")}
    union = {name: bytearray(len(src)) for name, src in sources.items()}

    def add(name: str, functions: list[dict]) -> None:
        if name not in sources:
            return
        run = _covered(functions, len(sources[name]))  # offsets are UTF-16 code units; ASCII-dominated sources
        acc = union[name]
        for i, v in enumerate(run):
            if v:
                acc[i] = 1

    if browser_file.exists():
        for line in browser_file.read_text(encoding="utf-8").splitlines():
            entry = json.loads(line)
            add(entry["url"], entry["functions"])
    for path in node_dir.glob("*.json"):
        for script in json.loads(path.read_text(encoding="utf-8")).get("result", []):
            name = script["url"].rsplit("/", 1)[-1]
            if name in sources and "web_harness" not in script["url"]:
                add(name, script["functions"])
    out = []
    for name in sorted(sources):
        src = sources[name]
        code = [i for i, ch in enumerate(src) if not ch.isspace()]
        hit = sum(1 for i in code if union[name][i])
        out.append((name, hit, len(code)))
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--minimo", type=float, default=None, help="Python line coverage required (percent).")
    ap.add_argument("pytest_args", nargs="*", help="Extra pytest arguments (e.g. -k ui).")
    args = ap.parse_args()
    with tempfile.TemporaryDirectory(prefix="comerbem-cobertura-") as tmp:
        tmpdir = pathlib.Path(tmp)
        browser_file, node_dir = tmpdir / "js.jsonl", tmpdir / "node"
        node_dir.mkdir()
        env = {**os.environ, "COMERBEM_JS_COBERTURA": str(browser_file), "NODE_V8_COVERAGE": str(node_dir),
               "COVERAGE_CORE": os.environ.get("COVERAGE_CORE", "sysmon")}   # Python 3.12+: much faster tracing
        cmd = [sys.executable, "-m", "pytest", "-q", "-o", "addopts=", "-p", "no:cacheprovider", "--cov=comerbem",
               "--cov-report=term-missing:skip-covered", f"--cov-report=json:{tmpdir / 'py.json'}", *args.pytest_args]
        res = subprocess.run(cmd, cwd=ROOT, env=env)
        py = json.loads((tmpdir / "py.json").read_text(encoding="utf-8"))["totals"]
        print(f"\nPython (comerbem/): {py['percent_covered']:.1f}% das linhas ({py['covered_lines']}/{py['num_statements']})")
        rows = js_report(browser_file, node_dir)
        total_hit = sum(r[1] for r in rows)
        total = sum(r[2] for r in rows)
        print("\nJavaScript (web/js, bytes executados no Chromium + Node):")
        for name, hit, n in rows:
            print(f"  {name:<16} {100 * hit / n:5.1f}%")
        print(f"  {'TOTAL':<16} {100 * total_hit / total:5.1f}%")
        if res.returncode != 0:
            return res.returncode
        if args.minimo is not None and py["percent_covered"] < args.minimo:
            print(f"cobertura Python abaixo de {args.minimo}%")
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
