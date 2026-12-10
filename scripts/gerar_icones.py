#!/usr/bin/env python3
"""Render the web-app icons (web/icons/*.png) from the leaf logo with headless Chromium.

The PNGs are committed; run this only when the logo changes:

    python3 scripts/gerar_icones.py

Needs Playwright + Chromium (dev only). Sizes: 192/512 (Android, "any"), 512 maskable (safe zone:
the logo sits in the inner 60 %), 180 (iOS home screen) and 32 (favicon).
"""

from __future__ import annotations

import os
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "web" / "icons"
LEAF = re.search(r'"leaf": "(.*?)",\n', (ROOT / "web" / "js" / "icons.js").read_text(encoding="utf-8")).group(1).replace('\\"', '"')

PAGE = """<html><body style="margin:0;background:transparent">
<div id="i" style="width:{s}px;height:{s}px;border-radius:{r}px;display:grid;place-items:center;
  background:linear-gradient(135deg,#5b21b6 0%,#9333ea 50%,#db2777 100%)">
<svg viewBox="0 0 24 24" width="{g}" height="{g}" fill="none" stroke="#fff" stroke-width="2"
  stroke-linecap="round" stroke-linejoin="round">{leaf}</svg></div></body></html>"""

SIZES = [  # (file, size, corner radius fraction, glyph fraction)
    ("icone-192.png", 192, 0.22, 0.58),
    ("icone-512.png", 512, 0.22, 0.58),
    ("icone-maskable-512.png", 512, 0.0, 0.42),
    ("apple-touch-icon.png", 180, 0.0, 0.56),
    ("favicon-32.png", 32, 0.22, 0.7),
]


def _shrink(path: pathlib.Path) -> None:
    """Palette PNG (256 colours): a smooth gradient icon drops from ~130 KB to ~30 KB."""
    try:
        from PIL import Image
    except ImportError:  # optional
        return
    img = Image.open(path).convert("RGBA")
    img.quantize(colors=256, method=Image.Quantize.FASTOCTREE).save(path, optimize=True)


def main() -> None:
    if pathlib.Path("/opt/pw-browsers").is_dir():
        os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", "/opt/pw-browsers")
    from playwright.sync_api import sync_playwright

    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        for name, size, radius, glyph in SIZES:
            page.set_viewport_size({"width": size, "height": size})
            page.set_content(PAGE.format(s=size, r=int(size * radius), g=int(size * glyph), leaf=LEAF))
            page.locator("#i").screenshot(path=str(OUT / name), omit_background=True)
            _shrink(OUT / name)
            print(OUT / name, (OUT / name).stat().st_size, "bytes")
        browser.close()


if __name__ == "__main__":
    main()
