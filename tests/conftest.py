"""Shared pytest configuration."""

from __future__ import annotations

from collections.abc import Iterator

import pytest


@pytest.fixture(autouse=True, scope="session")
def _default_language() -> Iterator[None]:
    """Tests assert default (PT-BR) output: ignore a developer's COMERBEM_LANG.

    Session-scoped so it is active before module-scoped fixtures are built.
    """
    patcher = pytest.MonkeyPatch()
    for name in ("COMERBEM_LANG", "COMERHOJE_LANG"):
        patcher.delenv(name, raising=False)
    yield
    patcher.undo()
