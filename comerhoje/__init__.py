"""Deprecated alias: the project was renamed to ``comerbem`` (comerBem).

``import comerhoje.meals`` and ``python3 -m comerhoje`` keep working and emit a
DeprecationWarning. New code should import ``comerbem``.
"""

from __future__ import annotations

import importlib
import sys
import warnings

warnings.warn(
    "o pacote 'comerhoje' foi renomeado para 'comerbem' / 'comerhoje' was renamed to 'comerbem'",
    DeprecationWarning,
    stacklevel=2,
)

from comerbem import *  # noqa: E402,F401,F403

for _name in ("cli", "exporter", "fixtures", "i18n", "meals", "models", "normalize",
              "pricing", "receipts", "server", "storage", "stores"):
    _mod = importlib.import_module(f"comerbem.{_name}")
    sys.modules[f"{__name__}.{_name}"] = _mod
    globals()[_name] = _mod  # so `comerhoje.meals` works as an attribute too
