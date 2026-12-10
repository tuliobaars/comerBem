"""CLI, local HTTP server, standalone HTML export, and offline frontend hygiene tests."""

from __future__ import annotations

import json
import pathlib
import re
import threading
import urllib.request

import pytest

from comerbem.cli import main as cli_main
from comerbem.exporter import build_standalone_html, export_standalone_html
from comerbem.server import create_server
from comerbem.storage import create_sample_photo

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
WEB_DIR = REPO_ROOT / "web"


def test_cli_end_to_end_offline(tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "cli.db"
    assert cli_main(["--db", str(db), "seed-demo", "--hoje", "2026-11-11"]) == 0
    out = capsys.readouterr().out
    assert "Dados sintéticos carregados" in out

    assert cli_main(["--db", str(db), "stock", "--json"]) == 0
    stock_rows = json.loads(capsys.readouterr().out)
    assert len(stock_rows) >= 10

    assert cli_main(["--db", str(db), "compare", "--json"]) == 0
    cmp_data = json.loads(capsys.readouterr().out)
    assert cmp_data["cheapest_store"] == "Atacado Sul"
    assert len(cmp_data["stores"]) == 4

    assert cli_main(["--db", str(db), "meal-cost", "nhoque_ao_sugo", "--porcoes", "2", "--json"]) == 0
    meal_data = json.loads(capsys.readouterr().out)
    assert meal_data["receita_id"] == "nhoque_ao_sugo"
    assert meal_data["cost_per_serving"] > 0
    assert meal_data["kcal_per_serving"] > 0

    assert cli_main(["--db", str(db), "plan", "--pessoas", "2", "--json"]) == 0
    plan_data = json.loads(capsys.readouterr().out)
    assert plan_data["metodo"] == "guloso"

    html_out = tmp_path / "offline.html"
    assert cli_main(["--db", str(db), "export-html", "-o", str(html_out)]) == 0
    assert html_out.exists() and html_out.stat().st_size > 10_000
    capsys.readouterr()

    json_out = tmp_path / "state.json"
    assert cli_main(["--db", str(db), "export-json", "-o", str(json_out)]) == 0
    assert "estado" in json.loads(json_out.read_text(encoding="utf-8"))
    capsys.readouterr()

    csv_out = tmp_path / "stock.csv"
    assert cli_main(["--db", str(db), "export-csv", "-o", str(csv_out)]) == 0
    assert "validade_efetiva" in csv_out.read_text(encoding="utf-8")
    capsys.readouterr()

    assert cli_main(["parse-date", "VAL: 19/01/2027", "--hoje", "2026-11-11"]) == 0
    assert json.loads(capsys.readouterr().out)["validade"] == "2027-01-19"

    assert cli_main(["parse-ean", "2065840014899"]) == 0
    ean_data = json.loads(capsys.readouterr().out)
    assert ean_data["valido"] is True
    assert ean_data["balanca"]["preco_total"] == pytest.approx(14.89)

    assert cli_main(["parse-pack", "3x240g"]) == 0
    pack_data = json.loads(capsys.readouterr().out)
    assert pack_data["base_quantity"] == pytest.approx(720.0)

    jpg = create_sample_photo(tmp_path / "photo.jpg")
    assert cli_main(["strip-metadata", str(jpg), "--verificar"]) == 0
    assert json.loads(capsys.readouterr().out)[str(jpg)]["gps"] is True
    assert cli_main(["strip-metadata", str(jpg)]) == 0
    capsys.readouterr()
    assert cli_main(["strip-metadata", str(jpg), "--verificar"]) == 0
    assert "gps" not in json.loads(capsys.readouterr().out)[str(jpg)]


def test_local_http_server_endpoints(tmp_path: pathlib.Path) -> None:
    srv = create_server(db_path=tmp_path / "srv.db", host="127.0.0.1", port=0, web_dir=WEB_DIR)
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"

    def _get(path: str) -> tuple[int, str, bytes]:
        with urllib.request.urlopen(f"{base}{path}", timeout=5) as resp:
            return resp.status, resp.headers.get("Content-Type", ""), resp.read()

    def _post(path: str, payload: dict) -> dict:
        req = urllib.request.Request(
            f"{base}{path}",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            return json.loads(resp.read().decode("utf-8"))

    try:
        status, ctype, html_bytes = _get("/")
        assert status == 200
        assert "text/html" in ctype
        assert b"comerBem" in html_bytes

        status, _, css_bytes = _get("/css/10-lumen.css")
        assert status == 200
        assert b"--ch-acento" in css_bytes

        _, _, health_raw = _get("/api/health")
        assert json.loads(health_raw)["offline"] is True

        _, _, boot_raw = _get("/api/bootstrap")
        boot = json.loads(boot_raw)
        assert boot["ok"] is True
        assert len(boot["catalogo"]["ingredientes"]) >= 200
        assert len(boot["ofertas"]) >= 100

        loaded = _post("/api/fixtures/load", {"hoje": "2026-11-11"})
        assert loaded["ok"] is True
        assert loaded["aplicadas"] >= 15

        cmp_resp = _post("/api/stores/compare", {})
        assert cmp_resp["ok"] is True
        assert cmp_resp["comparacao"]["cheapest_store"] == "Atacado Sul"

        meal_resp = _post("/api/meals/cost", {"receita_id": "nhoque_ao_sugo", "porcoes": 2})
        assert meal_resp["ok"] is True
        assert meal_resp["custo"]["cost_per_serving"] > 0

        plan_resp = _post("/api/plan/weekly", {"pessoas": 2})
        assert plan_resp["ok"] is True
        assert plan_resp["plano"]["metodo"] == "guloso"

        op_resp = _post(
            "/api/op",
            {
                "id": "http-op-1",
                "op": "compras.salvar",
                "t": "2026-11-11T12:00:00Z",
                "args": {"item": {"id": "hc1", "descricao": "Tainha fresca"}},
            },
        )
        assert op_resp["ok"] is True
        assert op_resp["aplicada"] is True
    finally:
        srv.shutdown()
        srv.server_close()
        srv.store.close()


def test_web_frontend_is_100_percent_offline_with_preserved_tokens(tmp_path: pathlib.Path) -> None:
    external_url_re = re.compile(r"https?://", re.IGNORECASE)
    for asset in WEB_DIR.rglob("*"):
        if asset.is_file() and asset.suffix in (".html", ".css", ".js"):
            content = asset.read_text(encoding="utf-8")
            assert not external_url_re.search(content), f"External URL found in {asset}"
            assert "fonts.googleapis" not in content
            assert "cdn." not in content

    lumen_css = (WEB_DIR / "css/10-lumen.css").read_text(encoding="utf-8")
    neue_css = (WEB_DIR / "css/20-neue.css").read_text(encoding="utf-8")
    assert "--ch-acento: #6d28d9" in lumen_css
    assert "--ch-bg: #fbfbfd" in lumen_css
    assert "--ch-acento: #0a6f66" in neue_css
    assert "--ch-bg: #090d11" in neue_css

    # Standalone HTML export has inline CSS, JS, base64 fonts, catalog, and zero external URLs
    exported = export_standalone_html(tmp_path / "standalone.html", web_dir=WEB_DIR)
    html = exported.read_text(encoding="utf-8")
    assert 'id="ch-dados"' in html
    assert "data:font/woff2;base64," in html
    assert "Mercado Norte" in html
    assert "Atacado Sul" in html
    assert not external_url_re.search(html)
    assert len(build_standalone_html(web_dir=WEB_DIR, framework="neue")) > 10_000
