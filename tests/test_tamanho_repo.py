"""The repository stays small: under 50 MB in total, no file over 10 MB (generated files included)."""

from __future__ import annotations

import pathlib

from comerbem.exporter import build_standalone_html

REPO = pathlib.Path(__file__).resolve().parent.parent
SKIP = {".git", "__pycache__", ".pytest_cache", "htmlcov", "casas"}
MB = 1024 * 1024


def test_repository_size_limits() -> None:
    files = [p for p in REPO.rglob("*") if p.is_file() and not SKIP & set(p.relative_to(REPO).parts)
             and p.suffix not in (".db", ".db-wal", ".db-shm")]
    sizes = {p.relative_to(REPO).as_posix(): p.stat().st_size for p in files}
    biggest = max(sizes, key=sizes.get)
    assert sum(sizes.values()) < 50 * MB
    assert sizes[biggest] < 10 * MB, biggest
    assert not [p for p in sizes if p.endswith((".jpg", ".jpeg", ".zip")) or "__MACOSX" in p]


def test_standalone_html_stays_under_10_mb() -> None:
    assert len(build_standalone_html().encode("utf-8")) < 10 * MB
