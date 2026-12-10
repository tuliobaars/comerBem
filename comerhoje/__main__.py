"""Deprecated entrypoint: `python3 -m comerhoje` now runs `python3 -m comerbem`."""

from __future__ import annotations

import sys

from comerbem.cli import main

if __name__ == "__main__":
    print("aviso: 'comerhoje' agora se chama 'comerbem' (use: python3 -m comerbem)", file=sys.stderr)
    sys.exit(main())
