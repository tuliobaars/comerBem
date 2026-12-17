"""Offline exporters: standalone HTML bundle, stock CSV, and comparison/costing JSON."""

from __future__ import annotations

import base64
import csv
import json
import pathlib
import re
from typing import Any

from comerbem.fixtures import synthetic_store_offers
from comerbem.meals import load_catalog
from comerbem.models import StoreComparisonReport
from comerbem.normalize import effective_expiry, today_br
from comerbem.pricing import estimate_lot_unit_price
from comerbem.storage import MemoryStore, SQLiteStore, state_for_client

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
DEFAULT_WEB_DIR = REPO_ROOT / "web"

_CSS_ORDER = ("00-base.css", "10-lumen.css", "20-neue.css")
def _js_order(web_dir: pathlib.Path) -> list[str]:
    """Script files in the order web/index.html loads them (single source of truth)."""
    html = (web_dir / "index.html").read_text(encoding="utf-8")
    names = re.findall(r'<script src="\./js/([A-Za-z0-9._-]+\.js)"></script>', html)
    return [n for n in names if n != "tema-inicial.js"]


def _safe_json_for_script(obj: Any) -> str:
    """Serialize JSON safely for embedding inside an HTML <script> tag."""
    return json.dumps(obj, ensure_ascii=True, separators=(",", ":")).replace("<", "\\u003c")


def _inline_css_fonts(css_text: str, fonts_dir: pathlib.Path) -> str:
    """Replace local ../fonts/*.woff2 references with inline base64 data URIs."""

    def _replace(match: re.Match[str]) -> str:
        filename = match.group(1)
        font_path = fonts_dir / filename
        if not font_path.exists():
            return match.group(0)
        encoded = base64.b64encode(font_path.read_bytes()).decode("ascii")
        return f'url("data:font/woff2;base64,{encoded}")'

    return re.sub(r'url\(["\']?\.\./fonts/([a-zA-Z0-9._-]+\.woff2)["\']?\)', _replace, css_text)


_CLIENT_DROP = {"fonte_nutricional", "origem", "equivale_a"}


def client_catalog(cat: dict[str, Any]) -> dict[str, Any]:
    """Catalog for the browser: drops server-only ingredient fields and empty values.

    web/js/dados.js treats missing keys as empty/zero. With 4k+ ingredients this keeps the
    bootstrap payload and the standalone HTML ~25% smaller.
    """
    ingredientes = [
        {k: v for k, v in ing.items() if k not in _CLIENT_DROP and v not in (None, "")}
        for ing in cat["ingredientes"]
    ]
    return {**cat, "ingredientes": ingredientes}


def _columns(rows: list[dict[str, Any]], order: list[str] | None = None) -> dict[str, Any]:
    fields = list(order or [])
    for row in rows:
        for key in row:
            if key not in fields:
                fields.append(key)
    return {"campos": fields, "linhas": [[row.get(f) for f in fields] for row in rows]}


def compact_payload(catalog: dict[str, Any], offers: list[Any]) -> dict[str, Any]:
    """Catalog + offers in a columnar form (~45% smaller JSON, much faster to parse on phones).

    ``{"catalogo": {..., "ingredientes": {"campos": [...], "linhas": [[...]]}},
       "ofertas": {"lojas": [...], "campos": [...], "linhas": [[loja index, ...]]}}`` —
    web/js/dados.js expands both (it also still accepts the plain lists).
    """
    cat = client_catalog(catalog)  # idempotent
    ingredientes = _columns(cat["ingredientes"], ["id", "nome", "categoria_id", "unidade_base"])
    plain = client_offers(offers)
    lojas = sorted({o["loja"] for o in plain})
    idx = {name: k for k, name in enumerate(lojas)}
    fields = ["ingrediente_id", "embalagem", "quantidade", "unidade", "preco", "produto"]
    linhas = [[idx[o["loja"]]] + [o.get(f) for f in fields] for o in plain]
    return {"catalogo": {**cat, "ingredientes": ingredientes},
            "ofertas": {"lojas": lojas, "campos": ["loja"] + fields, "linhas": linhas}}


def client_offers(offers: list[Any]) -> list[dict[str, Any]]:
    """Offers for the browser: no ids/timestamps; generated labels are rebuilt by dados.js."""
    out = []
    for offer in offers:
        data = offer.to_dict() if hasattr(offer, "to_dict") else dict(offer)
        data.pop("atualizado_em", None)
        if str(data.pop("id", "")).startswith("ofa_"):
            data.pop("produto", None)  # "<nome> (<loja>)", rebuilt client-side
        out.append(data)
    return out


def build_standalone_html(
    web_dir: pathlib.Path | str | None = None,
    framework: str = "lumen",
    store: MemoryStore | SQLiteStore | None = None,
    catalog: dict[str, Any] | None = None,
    exemplo_se_vazio: bool = True,
) -> str:
    """Build a self-contained single-file offline HTML application from `web/`.

    When the store has no household data (or there is no store) and ``exemplo_se_vazio`` is
    true, the pre-loaded example household is embedded, so the file opens with examples.
    """
    wdir = pathlib.Path(web_dir) if web_dir else DEFAULT_WEB_DIR
    css_dir = wdir / "css"
    js_dir = wdir / "js"
    fonts_dir = wdir / "fonts"

    css_parts = []
    for name in _CSS_ORDER:
        p = css_dir / name
        if p.exists():
            css_parts.append(_inline_css_fonts(p.read_text(encoding="utf-8"), fonts_dir))
    combined_css = "\n".join(css_parts)

    tema_path = js_dir / "tema-inicial.js"
    tema_js = tema_path.read_text(encoding="utf-8") if tema_path.exists() else ""

    js_parts = []
    for name in _js_order(wdir):
        p = js_dir / name
        if p.exists():
            js_parts.append(f"/* ---- {name} ---- */\n" + p.read_text(encoding="utf-8").replace("</script", "<\\/script"))
    # One <script> per file, like web/index.html: the files share the global scope but keep their own
    # top-level evaluation order (a single concatenated script would put `const CH` of base.js in the
    # temporal dead zone for icons.js, which runs first).
    combined_js = "</script>\n<script>".join(js_parts)

    cat = catalog or load_catalog()
    initial_state = state_for_client(store) if store is not None else None
    if exemplo_se_vazio:
        from comerbem.exemplo import has_household_data, showcase_operations
        from comerbem.storage import apply_ops_once

        if store is None or not has_household_data(store):
            demo = MemoryStore(cat)
            apply_ops_once(demo, showcase_operations())
            initial_state = state_for_client(demo)
    from comerbem.atlas import client_atlas_payload

    atlas_payload = dict(client_atlas_payload())
    coast = atlas_payload.get("coastlines") or {}
    atlas_payload["coastlines"] = {"rings": coast.get("rings", [])}

    compact = compact_payload(cat, store.store_offers() if store is not None else synthetic_store_offers())
    payload = {
        "catalogo": compact["catalogo"],   # columnar: ~45% smaller file (web/js/dados.js expands it)
        "ofertas": compact["ofertas"],
        "atlas": atlas_payload,
        "aparencia": {"framework": framework},
        "estado_inicial": initial_state,
    }

    return (
        "<!doctype html>\n"
        '<html lang="pt-BR">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">\n'
        '<meta name="theme-color" content="#fbfbfd">\n'
        '<meta name="format-detection" content="telephone=no">\n'
        "<title>comerBem: cozinha sem desperd\u00edcio</title>\n"
        f"<style>{combined_css}</style>\n"
        "</head>\n"
        "<body>\n"
        f'<div class="ch" data-mode="html" data-framework="{framework}" '
        'data-theme="light" data-payload="ch-dados" data-instancia="html"></div>\n'
        f"<script>{tema_js}</script>\n"
        f'<script type="application/json" id="ch-dados">{_safe_json_for_script(payload)}</script>\n'
        f"<script>{combined_js}</script>\n"
        "</body>\n"
        "</html>\n"
    )


def export_standalone_html(
    output_path: str | pathlib.Path,
    web_dir: pathlib.Path | str | None = None,
    framework: str = "lumen",
    store: MemoryStore | SQLiteStore | None = None,
    catalog: dict[str, Any] | None = None,
    exemplo_se_vazio: bool = True,
) -> pathlib.Path:
    """Write the standalone offline HTML application to `output_path`."""
    html = build_standalone_html(
        web_dir=web_dir,
        framework=framework,
        store=store,
        catalog=catalog,
        exemplo_se_vazio=exemplo_se_vazio,
    )
    target = pathlib.Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(html, encoding="utf-8")
    return target.resolve()


def export_stock_csv(
    store: MemoryStore | SQLiteStore,
    output_path: str | pathlib.Path,
    catalog: dict[str, Any] | None = None,
) -> pathlib.Path:
    """Export active household lots with effective expiry and normalized unit price to CSV."""
    cat = catalog or load_catalog()
    ing_map = {g["id"]: g for g in cat["ingredientes"]}
    ref = today_br().isoformat()

    target = pathlib.Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "id",
        "ingrediente_id",
        "nome",
        "quantidade",
        "unidade_base",
        "local",
        "validade_efetiva",
        "preco_total",
        "preco_unitario_display",
        "unidade_display",
        "referencia",
    ]
    with target.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for lot in store.state()["lotes"]:
            if lot.get("status") != "ativo" or int(lot.get("excluido") or 0) == 1:
                continue
            ing = ing_map.get(lot["ingrediente_id"], {"nome": lot["ingrediente_id"], "unidade_base": "un"})
            norm = estimate_lot_unit_price(lot, cat)
            writer.writerow(
                {
                    "id": lot["id"],
                    "ingrediente_id": lot["ingrediente_id"],
                    "nome": ing["nome"],
                    "quantidade": lot["quantidade"],
                    "unidade_base": ing["unidade_base"],
                    "local": lot.get("local", "geladeira"),
                    "validade_efetiva": effective_expiry(lot, ing) or "",
                    "preco_total": "" if lot.get("preco_total") is None else lot["preco_total"],
                    "preco_unitario_display": norm.price_per_display_unit if norm else "",
                    "unidade_display": norm.display_unit if norm else "",
                    "referencia": ref,
                }
            )
    return target.resolve()


def export_comparison_json(
    report: StoreComparisonReport,
    output_path: str | pathlib.Path,
) -> pathlib.Path:
    """Write a multi-store comparison report to JSON."""
    target = pathlib.Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(report.to_dict(), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return target.resolve()
