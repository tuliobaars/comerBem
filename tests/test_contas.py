"""Multi-user mode: accounts, households, sessions, invites, HTTP auth and per-person attribution."""

from __future__ import annotations

import http.cookiejar
import json
import socket
import threading
import urllib.error
import urllib.request

import pytest

from comerbem.cli import main as cli_main
from comerbem.contas import (
    AccountStore,
    AuthError,
    TooManyAttempts,
    hash_password,
    normalize_invite,
    verify_password,
)
from comerbem.server import COOKIE, create_server
from comerbem.storage import SQLiteStore

FAST = 2_000  # PBKDF2 iterations in tests (production default: 600 000)


@pytest.fixture()
def contas(tmp_path):
    acc = AccountStore(tmp_path / "contas.db", iterations=FAST)
    yield acc
    acc.close()


# ---------------------------------------------------------------------------
# AccountStore
# ---------------------------------------------------------------------------


def test_password_hashing_is_salted_and_verifiable() -> None:
    a, b = hash_password("segredo123", 1000), hash_password("segredo123", 1000)
    assert a != b and a.startswith("pbkdf2_sha256$1000$")
    assert verify_password("segredo123", a) and not verify_password("segredo124", a)
    assert not verify_password("x", "lixo") and not verify_password("x", "md5$1$a$b")


def test_first_account_creates_the_household_then_invites_are_required(contas) -> None:
    ana, casa, papel = contas.register("Ana Lima", " Ana@Example.com ", "senha-boa-1")
    assert papel == "dono" and ana["email"] == "ana@example.com" and casa["nome"] == "Casa de Ana"
    with pytest.raises(AuthError, match="convite"):
        contas.register("Bruno", "bruno@example.com", "senha-boa-2")
    with pytest.raises(AuthError, match="já existe"):
        contas.register("Outra Ana", "ANA@example.com", "senha-boa-1", convite=None)
    inv = contas.create_invite(casa["id"], ana["id"])
    assert len(normalize_invite(inv["codigo"])) == 8 and "-" in inv["codigo"]
    bruno, casa_b, papel_b = contas.register("Bruno", "bruno@example.com", "senha-boa-2", convite=inv["codigo"].lower())
    assert casa_b["id"] == casa["id"] and papel_b == "membro"
    with pytest.raises(AuthError, match="inválido ou expirado"):  # single use
        contas.register("Chen", "chen@example.com", "senha-boa-3", convite=inv["codigo"])
    with pytest.raises(AuthError, match="dono"):
        contas.create_invite(casa["id"], bruno["id"])
    assert [m["nome"] for m in contas.members(casa["id"])] == ["Ana Lima", "Bruno"]


@pytest.mark.parametrize("nome, email, senha, msg", [
    ("", "a@example.com", "12345678", "nome"), ("Ana", "sem-arroba", "12345678", "e-mail"),
    ("Ana", "a@example.com", "curta", "pelo menos 8"),
])
def test_registration_validates_input(contas, nome, email, senha, msg) -> None:
    with pytest.raises(AuthError, match=msg):
        contas.register(nome, email, senha)


def test_login_sessions_and_throttling(contas) -> None:
    ana, casa, _ = contas.register("Ana", "ana@example.com", "senha-boa-1")
    assert contas.authenticate("ANA@example.com", "senha-boa-1")["id"] == ana["id"]
    for _ in range(2):
        with pytest.raises(AuthError, match="incorretos"):
            contas.authenticate("ana@example.com", "errada")
    with pytest.raises(AuthError, match="incorretos"):  # unknown e-mail: same message
        contas.authenticate("ninguem@example.com", "errada")
    token = contas.create_session(ana["id"])
    sess = contas.session(token)
    assert sess.usuario["id"] == ana["id"] and sess.casa["id"] == casa["id"] and sess.papel == "dono"
    assert contas.session("token-falso") is None and contas.session(None) is None
    # the token itself is never stored
    assert token not in json.dumps([dict(r) for r in contas.conn.execute("SELECT * FROM sessoes")])
    contas.end_session(token)
    assert contas.session(token) is None
    for _ in range(3):
        with pytest.raises(AuthError):
            contas.authenticate("ana@example.com", "errada")
    with pytest.raises(TooManyAttempts):
        contas.authenticate("ana@example.com", "senha-boa-1")  # locked even with the right password


def test_password_change_ends_other_sessions(contas) -> None:
    ana, _, _ = contas.register("Ana", "ana@example.com", "senha-boa-1")
    token = contas.create_session(ana["id"])
    with pytest.raises(AuthError, match="atual"):
        contas.change_password(ana["id"], "errada", "nova-senha-1")
    contas.change_password(ana["id"], "senha-boa-1", "nova-senha-1")
    assert contas.session(token) is None
    assert contas.authenticate("ana@example.com", "nova-senha-1")


def test_households_switch_and_member_removal(tmp_path) -> None:
    acc = AccountStore(tmp_path / "c.db", iterations=FAST, registro="aberto")
    try:
        ana, casa_a, _ = acc.register("Ana", "ana@example.com", "senha-boa-1")
        bia, casa_b, _ = acc.register("Bia", "bia@example.com", "senha-boa-2")  # open registration: own household
        assert casa_a["id"] != casa_b["id"]
        inv = acc.create_invite(casa_b["id"], bia["id"], usos=2)
        acc.join_with_invite(ana["id"], inv["codigo"])
        assert {c["id"] for c in acc.households_of(ana["id"])} == {casa_a["id"], casa_b["id"]}
        token = acc.create_session(ana["id"], casa_a["id"])
        assert acc.switch_household(token, casa_b["id"]).casa["id"] == casa_b["id"]
        with pytest.raises(AuthError, match="dono"):
            acc.remove_member(casa_b["id"], bia["id"], ana["id"])
        acc.remove_member(casa_b["id"], ana["id"], bia["id"])
        assert acc.session(token) is None  # session in the household she left is gone
        with pytest.raises(AuthError, match="pelo menos um dono"):
            acc.remove_member(casa_b["id"], bia["id"], bia["id"])
        assert pathlib_name(acc.household_path(casa_a["id"])) == f"{casa_a['id']}.db"
    finally:
        acc.close()


def pathlib_name(path) -> str:
    return path.name


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------


class Client:
    def __init__(self, base: str) -> None:
        self.base = base
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))

    def call(self, path: str, body: dict | None = None, headers: dict | None = None, raw: bytes | None = None):
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        hdrs = {"Content-Type": "application/json"} if data is not None else {}
        hdrs.update(headers or {})
        req = urllib.request.Request(self.base + path, data=data, headers=hdrs, method="POST" if data is not None else "GET")
        try:
            with self.opener.open(req, timeout=60) as resp:
                return resp.status, json.loads(resp.read() or b"{}"), resp.headers
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read() or b"{}"), exc.headers


@pytest.fixture()
def multi(tmp_path):
    acc = AccountStore(tmp_path / "contas.db", iterations=FAST)
    srv = create_server(host="127.0.0.1", port=0, contas=acc)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}", srv
    srv.shutdown()
    srv.server_close()
    srv.close_stores()


def test_api_requires_login_and_isolates_households(multi, tmp_path) -> None:
    base, srv = multi
    anon = Client(base)
    status, body, _ = anon.call("/api/bootstrap")
    assert status == 401 and body["login"] and body["primeiro_usuario"] and body["registro"] == "convite"
    assert anon.call("/api/op", {"id": "x", "op": "config.salvar", "args": {"chave": "a", "valor": 1}})[0] == 401
    assert anon.call("/api/health")[0] == 200
    req = urllib.request.urlopen(base + "/", timeout=30)  # static files are public (no data in them), strict CSP
    assert req.status == 200 and "script-src 'self'" in req.headers["Content-Security-Policy"]
    ana = Client(base)
    status, me, headers = ana.call("/api/auth/registrar", {"nome": "Ana", "email": "ana@example.com", "senha": "senha-boa-1"})
    assert status == 200 and me["papel"] == "dono"
    cookie = headers["Set-Cookie"]
    assert f"{COOKIE}=" in cookie and "HttpOnly" in cookie and "SameSite=Lax" in cookie and "Secure" not in cookie
    status, boot, _ = ana.call("/api/bootstrap")
    assert status == 200 and boot["sessao"]["usuario"]["nome"] == "Ana" and boot["capacidades"]["contas"]
    op = {"id": "op-1", "op": "compras.salvar", "t": "2026-11-11T12:00:00Z",
          "args": {"item": {"id": "i1", "ingrediente_id": "tomate", "descricao": "Tomate", "quantidade": 500, "unidade": "g"}}}
    status, res, _ = ana.call("/api/op", op)
    assert status == 200 and res["aplicada"] and [c["id"] for c in res["estado"]["compras"]] == ["i1"]
    # an invite brings Bruno into the same household: he sees the list (e.g. on his phone)
    status, inv, _ = ana.call("/api/casa/convite", {})
    assert status == 200
    bruno = Client(base)
    status, me_b, _ = bruno.call("/api/auth/registrar", {"nome": "Bruno", "email": "bruno@example.com", "senha": "senha-boa-2",
                                                          "convite": inv["codigo"]})
    assert status == 200 and me_b["casa"]["id"] == me["casa"]["id"] and me_b["papel"] == "membro"
    assert [c["descricao"] for c in bruno.call("/api/state")[1]["estado"]["compras"]] == ["Tomate"]
    assert bruno.call("/api/casa/convite", {})[0] == 403  # only owners invite
    # someone registering without an invite is refused; a wrong password is a 401
    assert Client(base).call("/api/auth/registrar", {"nome": "X", "email": "x@example.com", "senha": "senha-boa-3"})[0] == 400
    assert Client(base).call("/api/auth/entrar", {"email": "ana@example.com", "senha": "errada"})[0] == 401
    # attribution: the op was recorded as Ana's
    store = SQLiteStore(srv.contas.household_path(me["casa"]["id"]))
    try:
        assert [(a["op_id"], a["usuario_id"], a["ref"]) for a in store.authorship()] == [("op-1", me["usuario"]["id"], "i1")]
    finally:
        store.close()
    # logout kills the session
    assert ana.call("/api/auth/sair", {})[0] == 200
    assert ana.call("/api/state")[0] == 401


def test_csrf_guards_and_body_limits(multi) -> None:
    base, _ = multi
    ana = Client(base)
    ana.call("/api/auth/registrar", {"nome": "Ana", "email": "ana@example.com", "senha": "senha-boa-1"})
    op = json.dumps({"id": "op-x", "op": "config.salvar", "t": "2026-11-11T12:00:00Z", "args": {"chave": "a", "valor": 1}}).encode()
    assert ana.call("/api/op", raw=op, headers={"Content-Type": "text/plain"})[0] == 415  # a cross-site form can't send JSON
    assert ana.call("/api/op", raw=op, headers={"Origin": "http://malicioso.example"})[0] == 403
    assert ana.call("/api/op", raw=op, headers={"Origin": base})[0] == 200
    # a huge body is refused from its Content-Length, before reading it
    host, port = base.rsplit("/", 1)[1].split(":")
    with socket.create_connection((host, int(port)), timeout=30) as sock:
        sock.sendall(b"POST /api/receipts/parse HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\n"
                     b"Content-Length: 7340032\r\n\r\n")
        assert sock.recv(64).startswith(b"HTTP/1.0 413")


def test_progress_endpoint_ranks_household_members(multi) -> None:
    base, _ = multi
    ana = Client(base)
    ana.call("/api/auth/registrar", {"nome": "Ana", "email": "ana@example.com", "senha": "senha-boa-1"})
    inv = ana.call("/api/casa/convite", {})[1]
    bruno = Client(base)
    bruno.call("/api/auth/registrar", {"nome": "Bruno", "email": "bruno@example.com", "senha": "senha-boa-2", "convite": inv["codigo"]})
    hoje = "2026-11-11"

    def lot(client, k, who):
        t = f"{hoje}T12:0{k}:00Z"
        client.call("/api/op", {"id": f"{who}-e{k}", "op": "lote.salvar", "t": t, "args": {"lote": {
            "id": f"{who}-l{k}", "ingrediente_id": "tomate", "quantidade": 300, "local": "geladeira",
            "validade": "2026-11-15", "validade_origem": "rotulo", "preco_total": 3.0, "origem": "manual"}}})
        client.call("/api/op", {"id": f"{who}-b{k}", "op": "lote.baixar", "t": t, "args": {
            "id": f"{who}-l{k}", "quantidade": 300, "tipo": "consumo", "validade_efetiva": "2026-11-15",
            "refeicao_id": f"{who}-r{k}"}})

    for k in range(2):
        lot(ana, k, "ana")
    lot(bruno, 0, "bruno")
    status, prog, _ = ana.call(f"/api/progresso?hoje={hoje}")
    assert status == 200
    assert prog["eu"]["xp"] == 2 * (2 + 5 + 15) and prog["casa"]["xp"] == 3 * (2 + 5 + 15)
    assert [m["nome"] for m in prog["membros"]] == ["Ana", "Bruno"] and prog["membros"][0]["eu"]
    assert next(c for c in prog["eu"]["conquistas"] if c["id"] == "em_familia")["ganha"]
    status, prog_b, _ = bruno.call(f"/api/progresso?hoje={hoje}")
    assert prog_b["eu"]["xp"] == 22 and prog_b["membros"][1]["eu"]


def test_single_user_mode_has_no_auth(tmp_path) -> None:
    srv = create_server(db_path=tmp_path / "s.db", host="127.0.0.1", port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        c = Client(f"http://127.0.0.1:{srv.server_address[1]}")
        assert c.call("/api/auth/eu")[1] == {"ok": True, "multiusuario": False}
        assert c.call("/api/auth/entrar", {"email": "a@example.com", "senha": "x"})[0] == 404
        status, prog, _ = c.call("/api/progresso?hoje=2026-11-11")
        assert status == 200 and prog["casa"] is None and prog["eu"]["xp"] == 0
        with urllib.request.urlopen(c.base + "/", timeout=30) as resp:
            assert resp.status == 200 and "frame-ancestors 'self'" in resp.headers["Content-Security-Policy"]
            assert resp.headers["X-Content-Type-Options"] == "nosniff"
        assert c.call("/../contas.db")[0] == 404 and c.call("/%2e%2e/pyproject.toml")[0] == 404
    finally:
        srv.shutdown()
        srv.server_close()
        srv.close_stores()


def test_existing_single_user_database_becomes_the_first_household(tmp_path) -> None:
    from comerbem.storage import apply_op_once

    db = tmp_path / "comerbem.db"
    store = SQLiteStore(db)
    apply_op_once(store, {"id": "antigo", "op": "compras.salvar", "t": "2026-11-11T12:00:00Z",
                          "args": {"item": {"id": "i0", "ingrediente_id": "cebola", "descricao": "Cebola"}}})
    store.close()
    acc = AccountStore(tmp_path / "contas.db", iterations=FAST, primeira_casa_db=db)
    srv = create_server(host="127.0.0.1", port=0, contas=acc)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        c = Client(f"http://127.0.0.1:{srv.server_address[1]}")
        c.call("/api/auth/registrar", {"nome": "Ana", "email": "ana@example.com", "senha": "senha-boa-1"})
        assert [i["descricao"] for i in c.call("/api/state")[1]["estado"]["compras"]] == ["Cebola"]
    finally:
        srv.shutdown()
        srv.server_close()
        srv.close_stores()


def test_contas_cli(tmp_path, capsys, monkeypatch) -> None:
    path = tmp_path / "contas.db"
    assert cli_main(["contas", "--contas", str(path), "listar"]) == 1  # not created yet
    acc = AccountStore(path, iterations=FAST)
    ana, casa, _ = acc.register("Ana", "ana@example.com", "senha-boa-1")
    acc.close()
    capsys.readouterr()
    assert cli_main(["contas", "--contas", str(path), "listar"]) == 0
    assert "Ana <ana@example.com> (dono)" in capsys.readouterr().out
    assert cli_main(["contas", "--contas", str(path), "convite", "ana@example.com", "--usos", "2"]) == 0
    code = capsys.readouterr().out.split(": ")[1].split(" ")[0]
    acc = AccountStore(path, iterations=FAST)
    try:
        assert acc.register("Bia", "bia@example.com", "senha-boa-2", convite=code)[1]["id"] == casa["id"]
    finally:
        acc.close()
    answers = iter(["outra-senha-9", "outra-senha-9"])
    monkeypatch.setattr("getpass.getpass", lambda prompt="": next(answers))
    assert cli_main(["contas", "--contas", str(path), "senha", "bia@example.com"]) == 0
    acc = AccountStore(path, iterations=FAST)
    try:
        assert acc.authenticate("bia@example.com", "outra-senha-9")
    finally:
        acc.close()
    assert cli_main(["contas", "--contas", str(path), "convite", "bia@example.com"]) == 1  # members can't invite
