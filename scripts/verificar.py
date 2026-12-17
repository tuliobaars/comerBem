#!/usr/bin/env python3
"""Final regression helper: CLI smoke checks + negative invariants (things that must NEVER happen).

    python3 scripts/verificar.py            # everything, in a temporary folder
    python3 scripts/verificar.py --rapido   # skip the slow steps (quickstart plan, HTML export)

Prints one line per check (OK / FALHOU) and exits 1 if any check fails. Uses only the stdlib and
the installed package; nothing leaves 127.0.0.1.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
RECIBO = ROOT / "tests" / "fixtures" / "recibos" / "cupom_supermercado.txt"
HOJE = "2026-11-11"
ENV = {**os.environ, "PYTHONPATH": str(ROOT), "COMERBEM_LANG": "pt"}


class Report:
    def __init__(self) -> None:
        self.failures: list[str] = []
        self.count = 0

    def check(self, name: str, ok: bool, detail: str = "") -> None:
        self.count += 1
        print(f"{'OK     ' if ok else 'FALHOU '} {name}" + (f"  ({detail})" if detail and not ok else ""))
        if not ok:
            self.failures.append(name)


def cli(work: pathlib.Path, *args: str, stdin: str | None = None, timeout: int = 180) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", "comerbem", *args], cwd=work, env=ENV, input=stdin,
                          capture_output=True, text=True, timeout=timeout)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def http(url: str, body: dict | None = None, headers: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", **(headers or {})},
                                 method="POST" if data is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            return exc.code, json.loads(raw or b"{}")
        except json.JSONDecodeError:
            return exc.code, {}


# ---------------------------------------------------------------------------
# CLI smoke
# ---------------------------------------------------------------------------


def smoke(r: Report, work: pathlib.Path, rapido: bool) -> None:
    db = ["--db", str(work / "smoke.db")]
    res = cli(work, "--help")
    r.check("cli --help", res.returncode == 0 and "quickstart" in res.stdout and "contas" in res.stdout)
    res = subprocess.run([sys.executable, "-m", "comerhoje", "--help"], cwd=work, env=ENV, capture_output=True, text=True, timeout=60)
    r.check("alias antigo python3 -m comerhoje", res.returncode == 0 and "comerbem" in res.stderr)
    if not rapido:
        res = cli(work, *db, "quickstart", "--hoje", HOJE, "--html", str(work / "qs.html"), "--sem-servidor", timeout=300)
        r.check("quickstart --sem-servidor", res.returncode == 0 and "[5/5]" in res.stdout, res.stderr[-300:])
    else:
        res = cli(work, *db, "seed-demo", "--hoje", HOJE)
        r.check("seed-demo", res.returncode == 0, res.stderr[-300:])
    res = cli(work, *db, "stock", "--json")
    r.check("stock --json", res.returncode == 0 and isinstance(json.loads(res.stdout), list))
    res = cli(work, *db, "compare")
    r.check("compare", res.returncode == 0 and "Atacado Sul" in res.stdout)
    res = cli(work, *db, "compare", "--split", "--max-lojas", "2", "--custo-viagem", "6")
    r.check("compare --split", res.returncode == 0 and "Total R$" in res.stdout)
    res = cli(work, *db, "split-list", "--item", "arroz_branco:5:kg", "--item", "tomate:1:kg", "--json")
    r.check("split-list --json", res.returncode == 0 and json.loads(res.stdout)["itens_cobertos"] == 2)
    res = cli(work, *db, "meal-cost", "nhoque_ao_sugo", "--porcoes", "2")
    r.check("meal-cost", res.returncode == 0 and "R$" in res.stdout)
    res = cli(work, *db, "plan", "--orcamento", "150", "--proteina-min", "60", "--hoje", HOJE, "--json", timeout=300)
    r.check("plan com restrições (exit 0 ou 3)", res.returncode in (0, 3) and json.loads(res.stdout)["metodo"] == "otimizado")
    res = cli(work, *db, "parse-receipt", str(RECIBO), "--hoje", HOJE)
    r.check("parse-receipt (prévia)", res.returncode == 0)
    first = cli(work, *db, "parse-receipt", str(RECIBO), "--hoje", HOJE, "--importar", "--json")
    second = cli(work, *db, "parse-receipt", str(RECIBO), "--hoje", HOJE, "--importar", "--json")
    ok = first.returncode == 0 and second.returncode == 0
    r.check("parse-receipt --importar idempotente", ok and json.loads(first.stdout)["aplicadas"] > 0
            and json.loads(second.stdout)["aplicadas"] == 0, (first.stderr + second.stderr)[-300:])
    res = cli(work, "saude", "listar")
    r.check("saude listar", res.returncode == 0 and "oms_adultos" in res.stdout)
    res = cli(work, *db, "saude", "aplicar", "oms_adultos")
    r.check("saude aplicar recusa perfil não conferido", res.returncode == 1 and "conferido" in res.stderr)
    res = cli(work, "catalogo", "verificar")
    r.check("catalogo verificar", res.returncode == 0, res.stdout[-300:])
    res = cli(work, "contas", "--contas", str(work / "nao-existe.db"), "listar")
    r.check("contas sem banco: erro claro", res.returncode == 1 and "não existe" in res.stderr)
    for cmd, out in (("export-json", "estado.json"), ("export-csv", "estoque.csv")):
        res = cli(work, *db, cmd, "-o", str(work / out))
        r.check(cmd, res.returncode == 0 and (work / out).stat().st_size > 0)
    res = cli(work, *db, "scan-label", "--listar-exemplos", "--json")
    r.check("scan-label --listar-exemplos", res.returncode == 0 and len(json.loads(res.stdout)) >= 12)
    res = cli(work, *db, "scan-label", "--exemplo", "molho_dotmatrix_foil", "--hoje", HOJE, "--json")
    scan_data = json.loads(res.stdout) if res.returncode == 0 and res.stdout.strip() else {}
    r.check("scan-label --exemplo", res.returncode == 0 and scan_data.get("validade") == "2027-03-19")
    res = cli(work, *db, "atlas", "validate", "--json")
    r.check("atlas validate", res.returncode == 0 and json.loads(res.stdout).get("ok") is True)
    res = cli(work, *db, "atlas", "epochs", "--json")
    r.check("atlas epochs", res.returncode == 0 and len(json.loads(res.stdout)) == 9)
    res = cli(work, *db, "atlas", "pins", "--latam", "--json")
    r.check("atlas pins --latam", res.returncode == 0 and len(json.loads(res.stdout)) >= 20)
    res = cli(work, *db, "atlas", "tune", "--lat", "-22.9", "--lon", "-43.2", "--json")
    r.check("atlas tune", res.returncode == 0 and len(json.loads(res.stdout)) >= 1)
    res = cli(work, *db, "atlas", "rescue", "--latam", "--hoje", HOJE, "--json")
    r.check("atlas rescue", res.returncode == 0 and isinstance(json.loads(res.stdout), list))
    res = cli(work, *db, "atlas", "substitute", "garum", "--modern", "--json")
    r.check("atlas substitute", res.returncode == 0 and len(json.loads(res.stdout)) >= 1)
    res = cli(work, *db, "atlas", "scale", "tupi-guarani-moqueca-folha", "--servings", "6", "--json")
    r.check("atlas scale", res.returncode == 0 and json.loads(res.stdout).get("target_servings") == 6)
    res = cli(work, *db, "atlas", "compare", "tupi-guarani-costa", "colonial-bahia-reconcavo", "--json")
    r.check("atlas compare", res.returncode == 0 and json.loads(res.stdout).get("distance_km", 0) > 0)
    if not rapido:
        res = cli(work, *db, "export-html", "-o", str(work / "app.html"))
        r.check("export-html", res.returncode == 0 and (work / "app.html").stat().st_size > 100_000)
    # the real server process, single-user and multi-user
    for extra, expect_multi in (([], False), (["--contas", str(work / "contas.db")], True)):
        port = free_port()
        proc = subprocess.Popen([sys.executable, "-m", "comerbem", *db, "serve", "--port", str(port), "--sem-exemplo", *extra],
                                cwd=work, env=ENV, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            status, health = 0, {}
            for _ in range(100):
                try:
                    status, health = http(f"http://127.0.0.1:{port}/api/health")
                    break
                except (urllib.error.URLError, ConnectionError):
                    time.sleep(0.1)
            name = "serve --contas" if expect_multi else "serve"
            r.check(f"{name}: /api/health", status == 200 and health.get("multiusuario") is expect_multi)
            status, _ = http(f"http://127.0.0.1:{port}/api/state")
            r.check(f"{name}: /api/state {'exige login (401)' if expect_multi else 'aberto (200)'}",
                    status == (401 if expect_multi else 200))
            if not expect_multi:
                st_v, v_samples = http(f"http://127.0.0.1:{port}/api/vision/samples")
                r.check("serve: /api/vision/samples", st_v == 200 and len(v_samples.get("samples", [])) >= 12)
                st_a, a_boot = http(f"http://127.0.0.1:{port}/api/atlas/bootstrap")
                r.check("serve: /api/atlas/bootstrap", st_a == 200 and len(a_boot.get("atlas", {}).get("pins", [])) >= 28)
        finally:
            proc.terminate()
            proc.wait(timeout=20)


# ---------------------------------------------------------------------------
# negative invariants
# ---------------------------------------------------------------------------


def invariants(r: Report, work: pathlib.Path, rapido: bool) -> None:
    from comerbem.contas import AccountStore
    from comerbem.exemplo import showcase_operations
    from comerbem.exporter import build_standalone_html
    from comerbem.receipts import import_receipt_text
    from comerbem.server import create_server
    from comerbem.storage import SQLiteStore, apply_op_once

    store = SQLiteStore(work / "inv.db")
    try:
        ops = showcase_operations(HOJE)
        applied = sum(apply_op_once(store, op) for op in ops)
        again = sum(apply_op_once(store, op) for op in ops)
        r.check("operações idempotentes (reaplicar não muda nada)", applied == len(ops) and again == 0)
        state = store.state(months_history=1200)
        lots = {l["id"]: l for l in state["lotes"]}
        r.check("nenhum lote com quantidade negativa", all(float(l["quantidade"]) >= 0 for l in lots.values()))
        r.check("lote ativo tem quantidade > 0; consumido/descartado tem 0",
                all((float(l["quantidade"]) > 0) == (l["status"] == "ativo") for l in lots.values() if not l["excluido"]))
        movs = store.activity_state()["movimentos"]
        r.check("todo movimento aponta para um lote existente", all(m["lote_id"] in lots for m in movs))
        entradas: dict[str, int] = {}
        for m in movs:
            if m["tipo"] == "entrada":
                entradas[m["lote_id"]] = entradas.get(m["lote_id"], 0) + 1
        r.check("exatamente uma entrada por lote", set(entradas) == set(lots) and set(entradas.values()) == {1})
        r.check("a_tempo só em consumo", all(m["a_tempo"] is None for m in movs if m["tipo"] != "consumo"))
        r.check("saídas nunca positivas", all(float(m["quantidade"]) <= 0 for m in movs if m["tipo"] in ("consumo", "descarte")))
        text = RECIBO.read_text(encoding="utf-8")
        a = import_receipt_text(store, text, today=HOJE)
        b = import_receipt_text(store, text, today=HOJE)
        r.check("importar o mesmo cupom duas vezes não duplica", a["aplicadas"] > 0 and b["aplicadas"] == 0 and b["duplicadas"] == a["aplicadas"])
    finally:
        store.close()

    web = ROOT / "web"
    external = []
    for path in list(web.rglob("*.js")) + list(web.rglob("*.css")) + list(web.rglob("*.html")):
        for url in re.findall(r"https?://[^\s\"'`<>)]+", path.read_text(encoding="utf-8")):
            if not url.startswith(("http://127.0.0.1", "http://localhost")):
                external.append(f"{path.name}: {url}")
    r.check("web/ sem URLs externas", not external, "; ".join(external[:5]))
    scripts = (web / "index.html").read_text(encoding="utf-8")
    r.check("index.html sem script inline (CSP script-src 'self')", not re.search(r"<script(?![^>]*\bsrc=)[^>]*>\s*\S", scripts))
    if not rapido:
        html = build_standalone_html()
        ext = [u for u in re.findall(r"https?://[^\s\"'`<>)]+", html) if not u.startswith(("http://127.0.0.1", "http://localhost"))]
        r.check("HTML autônomo sem URLs externas", not ext, "; ".join(ext[:5]))

    # HTTP: path traversal, login required, households isolated, CSRF guards
    acc = AccountStore(work / "inv-contas.db", iterations=2_000, registro="aberto")
    srv = create_server(host="127.0.0.1", port=0, contas=acc)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        for probe in ("/../pyproject.toml", "/%2e%2e/pyproject.toml", "/js/../../comerbem/contas.py"):
            status, _ = http(base + probe)
            r.check(f"servidor não entrega {probe}", status == 404)
        r.check("API exige login", http(base + "/api/bootstrap")[0] == 401 and http(base + "/api/op", {"id": "x"})[0] == 401)

        def session(nome: str, email: str) -> dict:
            req = urllib.request.Request(base + "/api/auth/registrar", data=json.dumps(
                {"nome": nome, "email": email, "senha": "senha-boa-1"}).encode(), headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=30) as resp:
                return {"Cookie": resp.headers["Set-Cookie"].split(";")[0]}

        ana, bia = session("Ana", "ana@example.com"), session("Bia", "bia@example.com")  # open registration: 2 households
        op = {"id": "so-da-ana", "op": "compras.salvar", "t": f"{HOJE}T12:00:00Z",
              "args": {"item": {"id": "i-ana", "ingrediente_id": "tomate", "descricao": "Tomate"}}}
        http(base + "/api/op", op, ana)
        seen = [c["id"] for c in http(base + "/api/state", None, bia)[1]["estado"]["compras"]]
        r.check("uma casa não vê a lista da outra", "i-ana" not in seen)
        r.check("POST sem JSON é recusado (CSRF)", http(base + "/api/op", op, {**ana, "Content-Type": "text/plain"})[0] == 415)
        r.check("POST de outra origem é recusado (CSRF)", http(base + "/api/op", op, {**ana, "Origin": "http://malicioso.example"})[0] == 403)
        wrong = [http(base + "/api/auth/entrar", {"email": "ana@example.com", "senha": "errada"})[0] for _ in range(6)]
        r.check("senha errada repetida bloqueia o login (429)", wrong[:5] == [401] * 5 and wrong[5] == 429)
        raw = (work / "inv-contas.db").read_bytes()
        r.check("senhas e tokens não ficam em claro no banco", b"senha-boa-1" not in raw and ana["Cookie"].split("=", 1)[1].encode() not in raw)
    finally:
        srv.shutdown()
        srv.server_close()
        srv.close_stores()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--rapido", action="store_true", help="Pula o quickstart completo e a exportação HTML.")
    args = ap.parse_args()
    r = Report()
    with tempfile.TemporaryDirectory(prefix="comerbem-verificar-") as tmp:
        work = pathlib.Path(tmp)
        print("== CLI (smoke) ==")
        smoke(r, work, args.rapido)
        print("== Invariantes negativas ==")
        invariants(r, work, args.rapido)
    print(f"\n{r.count - len(r.failures)}/{r.count} verificações OK")
    return 1 if r.failures else 0


if __name__ == "__main__":
    sys.exit(main())
