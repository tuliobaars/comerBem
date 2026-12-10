"""Module entrypoint: `python3 -m comerbem ...`."""

from __future__ import annotations

import sys

from comerbem.cli import main

if __name__ == "__main__":
    sys.exit(main())
