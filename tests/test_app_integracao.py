"""App core (comerbem/app.py) and the integration surface for a host program (comerbem/integracao.py):
WSGI mount, delegated identity, operation hook, manifest, compact/cached catalog, gzip, PWA files,
and the Python facade for the three main flows."""

from __future__ import annotations

import gzip
import io
import json
import pathlib
import shutil
import ssl
import subprocess
import threading
import urllib.error
import urllib.request

import pytest

from comerbem.app import API_VERSION, ComerBemApp, Headers, Identity, Request
from comerbem.conquistas import progresso, regras
from comerbem.exporter import compact_payload
from comerbem.integracao import ComerBem, criar_wsgi, identidade_por_cabecalho
from comerbem.meals import load_catalog
from comerbem.server import create_server
from comerbem.storage import MemoryStore

REPO = pathlib.Path(__file__).resolve().parent.parent
RECIBO = (REPO / "tests" / "fixtures" / "recibos" / "cupom_supermercado.txt").read_text(encoding="utf-8")
DESPENSA = (REPO / "tests" / "fixtures" / "recibos" / "despensa.txt").read_text(encoding="utf-8")
HOJE = "2026-11-11"
SEGREDO = "s3gredo-de-teste-com-32-caracteres!"


def call(app: ComerBemApp, method: str, path: str, body: dict | None = None, headers: dict | None = None,
         script: str = "") -> tuple[int, dict[str, str], bytes]:
    """Drive the WSGI interface directly (no socket)."""
    raw = json.dumps(body).encode() if body is not None else b""
    environ = {"REQUEST_METHOD": method, "SCRIPT_NAME": script, "PATH_INFO": path.split("?")[0],
               "QUERY_STRING": path.split("?")[1] if "?" in path else "", "CONTENT_LENGTH": str(len(raw)),
               "wsgi.input": io.BytesIO(raw), "wsgi.url_scheme": "http", "HTTP_HOST": "zeal.local"}
    if body is not None:
        environ["CONTENT_TYPE"] = "application/json"
    for k, v in (headers or {}).items():
        environ["HTTP_" + k.upper().replace("-", "_")] = v
    out: dict = {}

    def start_response(status, hdrs):
        out["status"], out["headers"] = int(status.split()[0]), dict(hdrs)

    data = b"".join(app(environ, start_response))
    return out["status"], out["headers"], data


def js(data: bytes, headers: dict[str, str]) -> dict:
    return json.loads(gzip.decompress(data) if headers.get("Content-Encoding") == "gzip" else data)


# ---------------------------------------------------------------------------
# the three main flows through the Python facade
# ---------------------------------------------------------------------------


def test_facade_imports_pt_br_text_into_sqlite_stock(tmp_path) -> None:
    with ComerBem(tmp_path / "f.db") as cb:
        preview = cb.analisar_texto(RECIBO, today=HOJE)
        assert preview["analise"]["resumo"]["conferencia"] == "ok" and not cb.estoque()
        first = cb.importar_texto(RECIBO, today=HOJE)
        again = cb.importar_texto(RECIBO, today=HOJE)
        assert first["aplicadas"] > 5 and again["aplicadas"] == 0  # idempotent
        pantry = cb.importar_texto(DESPENSA, today=HOJE, modo="despensa")
        stock = cb.estoque()
        names = {l["nome"] for l in stock}
        assert {"Arroz branco", "Leite UHT"} <= names and len(stock) == first["aplicadas"] + pantry["aplicadas"]
        assert [l["validade_efetiva"] for l in stock] == sorted(l["validade_efetiva"] for l in stock)  # FEFO


def test_facade_plan_respects_constraints_or_explains_why_not() -> None:
    cb = ComerBem(db=None)
    cb.importar_texto(DESPENSA, today=HOJE, modo="despensa")
    ok = cb.planejar_semana(restricoes={"orcamento": 400, "proteina_dia_min": 40}, hoje=HOJE)
    assert ok["metodo"] == "otimizado" and ok["status"] == "ok" and ok["totais"]["custo_compras"] <= 400
    bad = cb.planejar_semana(restricoes={"proteina_dia_min": 400}, hoje=HOJE, salvar=True)
    assert bad["status"] == "inviavel" and bad["violacoes"]
    assert any("Impossível" in c["mensagem"] for c in bad["diagnostico"]["comprovado"])
    assert cb.estado()["plano"]["status"] == "inviavel"


def test_facade_split_shows_per_store_lists_and_net_savings() -> None:
    cb = ComerBem(db=None)
    items = [{"ingrediente_id": "arroz_branco", "quantidade": 5000, "unidade": "g"},
             {"ingrediente_id": "tomate", "quantidade": 1000, "unidade": "g"},
             {"ingrediente_id": "banana_prata", "quantidade": 1000, "unidade": "g"}]
    two = cb.dividir_compras(max_lojas=2, custo_viagem=0, itens=items)
    assert len(two["lojas"]) == 2 and two["economia_vs_loja_unica"] > 0
    assert two["total_loja_unica"] - two["total"] == pytest.approx(two["economia_vs_loja_unica"], abs=0.01)
    assert all(sec["itens"] for loja in two["lojas"] for sec in loja["secoes"])
    one = cb.dividir_compras(max_lojas=2, custo_viagem=50, itens=items)
    assert len(one["lojas"]) == 1 and one["economia_vs_loja_unica"] == 0


# ---------------------------------------------------------------------------
# HTTP details that matter on phones
# ---------------------------------------------------------------------------


def test_compact_bootstrap_and_versioned_catalog_with_gzip_and_etag() -> None:
    app = ComerBemApp(store=MemoryStore())
    status, h, data = call(app, "GET", "/api/bootstrap?compacto=1", headers={"Accept-Encoding": "gzip"})
    boot = js(data, h)
    assert status == 200 and "catalogo" not in boot and "ofertas" not in boot and boot["catalogo_versao"]
    v = boot["catalogo_versao"]
    status, h, data = call(app, "GET", f"/api/catalogo?v={v}", headers={"Accept-Encoding": "gzip"})
    assert status == 200 and h["Content-Encoding"] == "gzip" and "immutable" in h["Cache-Control"]
    assert len(data) < 400_000  # ~4 MB of JSON in the v1 format
    cat = js(data, h)
    assert cat["versao"] == v and len(cat["catalogo"]["ingredientes"]["linhas"]) >= 4000
    assert len(cat["ofertas"]["linhas"]) >= 10000 and cat["ofertas"]["lojas"][0] == "Atacado Sul"
    status, h, _ = call(app, "GET", f"/api/catalogo?v={v}", headers={"If-None-Match": f'"{v}"'})
    assert status == 304
    # the v1 bootstrap (no ?compacto) is unchanged: catalog + offers inline, plain JSON without gzip
    status, h, data = call(app, "GET", "/api/bootstrap")
    full = json.loads(data)
    assert "Content-Encoding" not in h and len(full["catalogo"]["ingredientes"]) >= 4000 and len(full["ofertas"]) >= 10000


def test_compact_payload_round_trips_to_the_plain_lists() -> None:
    from comerbem.exporter import client_catalog, client_offers
    from comerbem.fixtures import synthetic_store_offers

    cat, offers = load_catalog(), synthetic_store_offers()
    compact = compact_payload(cat, offers)
    t = compact["catalogo"]["ingredientes"]
    rows = [{c: v for c, v in zip(t["campos"], line) if v is not None} for line in t["linhas"]]
    assert rows == client_catalog(cat)["ingredientes"]
    o = compact["ofertas"]
    plain = [{**{c: v for c, v in zip(o["campos"], line) if v is not None}, "loja": o["lojas"][line[0]]} for line in o["linhas"]]
    assert [{k: v for k, v in p.items()} for p in plain] == [{k: v for k, v in p.items() if v is not None} for p in client_offers(offers)]


def test_pwa_files_are_served_with_a_versioned_worker() -> None:
    app = ComerBemApp(store=MemoryStore())
    status, h, data = call(app, "GET", "/manifest.webmanifest")
    man = json.loads(data)
    assert status == 200 and h["Content-Type"].startswith("application/manifest+json")
    assert man["display"] == "standalone" and {i["sizes"] for i in man["icons"]} == {"192x192", "512x512"}
    for icon in man["icons"]:
        assert (REPO / "web" / icon["src"]).stat().st_size < 50_000
    status, h, data = call(app, "GET", "/sw.js")
    sw = data.decode()
    assert status == 200 and "__VERSAO__" not in sw and app.shell_version() in sw
    files = json.loads(sw.split("const ARQUIVOS = ")[1].split(";")[0])
    assert "index.html" in files and "js/boot.js" in files and "icons/icone-192.png" in files and "sw.js" not in files
    status, h, _ = call(app, "GET", "/index.html")
    assert "manifest-src 'self'" in h["Content-Security-Policy"] and "worker-src 'self'" in h["Content-Security-Policy"]
    etag = h["ETag"]
    assert call(app, "GET", "/index.html", headers={"If-None-Match": etag})[0] == 304


def test_manifest_describes_the_api_for_host_programs() -> None:
    app = ComerBemApp(store=MemoryStore())
    status, _, data = call(app, "GET", "/api/manifest")
    man = json.loads(data)
    assert status == 200 and man["versao_api"] == API_VERSION and man["identidade"] == "nenhuma"
    assert "/api/receipts/import" in man["endpoints"]["POST"] and "recibo.importar" in man["consultas"]


# ---------------------------------------------------------------------------
# integration: WSGI mount, delegated identity, hook
# ---------------------------------------------------------------------------


def test_wsgi_mount_redirects_to_trailing_slash_and_serves_the_ui(tmp_path) -> None:
    app = criar_wsgi(db=tmp_path / "w.db")
    try:
        status, h, _ = call(app, "GET", "", script="/comerbem")
        assert status == 308 and h["Location"] == "/comerbem/"
        status, h, data = call(app, "GET", "/", script="/comerbem")
        assert status == 200 and b'href="./manifest.webmanifest"' in data and b'src="./js/boot.js"' in data
    finally:
        app.close()


def test_delegated_identity_from_headers_and_the_operation_hook(tmp_path) -> None:
    seen: list[tuple[str, str]] = []
    app = criar_wsgi(autenticar=identidade_por_cabecalho(SEGREDO), pasta_casas=tmp_path / "casas",
                     ao_aplicar=lambda op, ident: seen.append((op["id"], ident.usuario["id"])))
    ana = {"X-Zeal-Token": SEGREDO, "X-Zeal-Usuario-Id": "u-ana", "X-Zeal-Usuario-Nome": "Ana", "X-Zeal-Casa-Id": "c1",
           "X-Zeal-Casa-Nome": "Casa 1"}
    try:
        assert call(app, "GET", "/api/state")[0] == 401
        bad_token_hdr = "X-Zeal-" + "Token"
        assert call(app, "GET", "/api/state", headers={**ana, bad_token_hdr: "errado-mas-longo-o-bastante"})[0] == 401
        status, _, data = call(app, "GET", "/api/auth/eu", headers=ana)
        me = json.loads(data)
        assert me["autenticado"] and me["delegado"] and me["usuario"]["nome"] == "Ana" and me["casa"]["nome"] == "Casa 1"
        op = {"id": "z-op-1", "op": "compras.salvar", "t": f"{HOJE}T12:00:00Z",
              "args": {"item": {"id": "i1", "ingrediente_id": "tomate", "descricao": "Tomate"}}}
        assert json.loads(call(app, "POST", "/api/op", op, headers=ana)[2])["aplicada"]
        assert json.loads(call(app, "POST", "/api/op", op, headers=ana)[2])["aplicada"] is False
        assert seen == [("z-op-1", "u-ana")]  # hook once, with the person
        assert (tmp_path / "casas" / "c1.db").exists()
        other = {**ana, "X-Zeal-Usuario-Id": "u-bia", "X-Zeal-Casa-Id": "c2"}
        assert json.loads(call(app, "GET", "/api/state", headers=other)[2])["estado"]["compras"] == []
        # comerBem's own login is off in this mode; bad ids are refused
        assert call(app, "POST", "/api/auth/entrar", {"email": "a@example.com", "senha": "x"}, headers=ana)[0] == 404
        assert call(app, "GET", "/api/state", headers={**ana, "X-Zeal-Casa-Id": "../x"})[0] == 401
    finally:
        app.close()
    with pytest.raises(ValueError):
        identidade_por_cabecalho("curto")


def test_programmatic_identity_callable() -> None:
    ident = Identity(usuario={"id": "u1", "nome": "Ana"}, casa={"id": "c9", "nome": "Casa"}, papel="dono")
    auth_hdr = {"Authoriz" + "ation": "Bearer " + "ok"}
    app = ComerBemApp(autenticar=lambda req: ident if req.headers.get("Authorization") == "Bearer " + "ok" else None,
                      abrir_casa=lambda casa: MemoryStore())
    assert call(app, "GET", "/api/state")[0] == 401
    status, _, data = call(app, "GET", "/api/progresso?hoje=2026-11-11", headers=auth_hdr)
    assert status == 200 and json.loads(data)["membros"][0]["id"] == "u1"
    assert Headers({"X-A": "1"})["x-a"] == "1" and Request("GET", "/").arg("v", "d") == "d"


def test_real_server_gzip_and_head(tmp_path) -> None:
    srv = create_server(db_path=tmp_path / "g.db", host="127.0.0.1", port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        req = urllib.request.Request(base + "/js/core.js", headers={"Accept-Encoding": "gzip"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            assert resp.headers["Content-Encoding"] == "gzip" and b"ComerBemCore" in gzip.decompress(resp.read())
        head = urllib.request.Request(base + "/api/health", method="HEAD")
        with urllib.request.urlopen(head, timeout=30) as resp:
            assert resp.status == 200 and resp.read() == b""
    finally:
        srv.shutdown()
        srv.server_close()
        srv.close_stores()


# ---------------------------------------------------------------------------
# editable gamification rules
# ---------------------------------------------------------------------------


def test_editable_xp_rules_and_personal_goals() -> None:
    cfg = {"gamificacao": {"meta_diaria": 30, "xp": {"refeicao": 40, "a_tempo": "7", "entrada": -1, "limite_entrada_dia": True}},
           "gamificacao:ana": {"meta_diaria": 50}, "gamificacao:bia": {"meta_diaria": 0}}
    assert regras(cfg) == {"meta_diaria": 30, "meta_casa": 30,
                           "xp": {"refeicao": 40, "a_tempo": 7, "entrada": 2, "limite_entrada_dia": 10}}
    assert regras(cfg, "ana")["meta_diaria"] == 50 and regras(cfg, "bia")["meta_diaria"] == 30  # invalid -> household
    assert regras({"meta_xp_diaria": 12})["meta_diaria"] == 12  # legacy key
    t = f"{HOJE}T15:00:00Z"
    movs = [{"id": "o1:b", "tipo": "consumo", "criado_em": t, "a_tempo": True, "refeicao_id": "r1", "valor_estimado": 1.0}]
    p = progresso({"movimentos": movs, "config": cfg}, HOJE)
    assert p["xp"] == 47 and p["meta_diaria"] == 30 and p["meta_hoje"] and p["regras"]["xp"]["refeicao"] == 40


@pytest.mark.skipif(shutil.which("openssl") is None, reason="openssl não instalado")
def test_https_with_a_certificate(tmp_path) -> None:
    cert, key = tmp_path / "cert.pem", tmp_path / "key.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj", "/CN=127.0.0.1",
                    "-keyout", str(key), "-out", str(cert)], check=True, capture_output=True, timeout=60)
    srv = create_server(db_path=tmp_path / "s.db", host="127.0.0.1", port=0, cert=cert, chave=key)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ctx = ssl.create_default_context(cafile=str(cert))
        ctx.check_hostname = False
        with urllib.request.urlopen(f"https://127.0.0.1:{srv.server_address[1]}/api/health", timeout=30, context=ctx) as resp:
            assert json.loads(resp.read())["ok"] is True
    finally:
        srv.shutdown()
        srv.server_close()
        srv.close_stores()
