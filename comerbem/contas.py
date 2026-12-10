"""Accounts for multi-user deployments: users, households, sessions and invites (stdlib only).

``python3 -m comerbem serve --contas contas.db --host 0.0.0.0`` turns the local server into a
small multi-user server: each person logs in (e.g. from a phone on the home Wi-Fi) and sees
their household's stock, plan and shopping list.

* Every household ("casa") keeps its data in its own SQLite file (``casas/<id>.db``), with the
  exact same schema and operation log as the single-user ``comerbem.db``. The first household
  can adopt an existing single-user database, so nothing is lost when switching.
* Passwords: PBKDF2-HMAC-SHA256 (600 000 iterations by default, per-user random salt).
* Sessions: random 256-bit tokens; only their SHA-256 is stored. Cookies are HttpOnly and
  SameSite=Lax (``Secure`` when served over HTTPS, see ``--cookie-segura``).
* Invites: short codes (only their hash is stored) that expire and have a use limit.
* Login throttling: 5 wrong passwords for an e-mail lock it for 15 minutes.

Registration policy: ``convite`` (default: new accounts need an invite, except the very first
account, which creates the first household) or ``aberto`` (anyone can create a household).
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import hmac
import pathlib
import re
import secrets
import sqlite3
import threading
import uuid
from dataclasses import dataclass
from typing import Any

PBKDF2_ITERATIONS = 600_000
MIN_PASSWORD = 8
SESSION_DAYS = 30
INVITE_DAYS = 7
MAX_FAILURES = 5
LOCK_MINUTES = 15
REGISTRATION_POLICIES = ("convite", "aberto")
_INVITE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I/L
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
# Avatar colours (pairs used for a gradient by the web app)
AVATAR_COLORS = ("violeta", "azul", "verde", "laranja", "rosa", "ciano")

SCHEMA = """
CREATE TABLE IF NOT EXISTS usuarios (
  id TEXT PRIMARY KEY, email TEXT NOT NULL UNIQUE, nome TEXT NOT NULL, senha TEXT NOT NULL,
  cor TEXT NOT NULL, criado_em TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS casas (
  id TEXT PRIMARY KEY, nome TEXT NOT NULL, arquivo TEXT NOT NULL, criado_em TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS membros (
  casa_id TEXT NOT NULL REFERENCES casas(id) ON DELETE CASCADE,
  usuario_id TEXT NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
  papel TEXT NOT NULL CHECK (papel IN ('dono', 'membro')), entrou_em TEXT NOT NULL,
  PRIMARY KEY (casa_id, usuario_id));
CREATE TABLE IF NOT EXISTS sessoes (
  token_hash TEXT PRIMARY KEY, usuario_id TEXT NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
  casa_id TEXT NOT NULL REFERENCES casas(id) ON DELETE CASCADE,
  criado_em TEXT NOT NULL, expira_em TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS convites (
  codigo_hash TEXT PRIMARY KEY, casa_id TEXT NOT NULL REFERENCES casas(id) ON DELETE CASCADE,
  criado_por TEXT NOT NULL, criado_em TEXT NOT NULL, expira_em TEXT NOT NULL,
  usos_restantes INTEGER NOT NULL CHECK (usos_restantes >= 0));
CREATE TABLE IF NOT EXISTS falhas_login (email TEXT PRIMARY KEY, n INTEGER NOT NULL, desde TEXT NOT NULL);
"""


class AuthError(ValueError):
    """Wrong credentials, missing permission or invalid invite (message is safe to show)."""


class TooManyAttempts(AuthError):
    """Login locked for a while after repeated failures."""


@dataclass(frozen=True)
class Session:
    usuario: dict[str, Any]
    casa: dict[str, Any]
    papel: str


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0)


def _iso(value: dt.datetime) -> str:
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(value: str) -> dt.datetime:
    return dt.datetime.fromisoformat(value.replace("Z", "+00:00"))


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def hash_password(password: str, iterations: int = PBKDF2_ITERATIONS) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return "pbkdf2_sha256${}${}${}".format(
        iterations, base64.b64encode(salt).decode(), base64.b64encode(digest).decode()
    )


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, iterations, salt_b64, digest_b64 = stored.split("$")
        if algo != "pbkdf2_sha256":
            return False
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(digest_b64)
        got = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, int(iterations))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(got, expected)


def normalize_email(email: str) -> str:
    return str(email or "").strip().lower()


def normalize_invite(code: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(code or "").upper())


def format_invite(code: str) -> str:
    return f"{code[:4]}-{code[4:]}"


class AccountStore:
    """Users, households, memberships, sessions and invites in one SQLite file."""

    def __init__(
        self,
        path: str | pathlib.Path,
        casas_dir: str | pathlib.Path | None = None,
        registro: str = "convite",
        iterations: int = PBKDF2_ITERATIONS,
        primeira_casa_db: str | pathlib.Path | None = None,
    ) -> None:
        if registro not in REGISTRATION_POLICIES:
            raise ValueError(f"registro deve ser {' ou '.join(REGISTRATION_POLICIES)}")
        self.path = str(path)
        base = pathlib.Path(self.path).resolve().parent if self.path != ":memory:" else pathlib.Path.cwd()
        self.casas_dir = pathlib.Path(casas_dir) if casas_dir else base / "casas"
        self.registro = registro
        self.iterations = int(iterations)
        self.primeira_casa_db = str(primeira_casa_db) if primeira_casa_db else None
        if self.path != ":memory:":
            pathlib.Path(self.path).resolve().parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path, isolation_level=None, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        if self.path != ":memory:":
            self.conn.execute("PRAGMA journal_mode = WAL")
        self.conn.executescript(SCHEMA)
        self.lock = threading.RLock()
        self._dummy: str | None = None

    @property
    def _dummy_hash(self) -> str:
        """A throwaway hash: unknown e-mails cost the same time as real ones (no enumeration by timing)."""
        if self._dummy is None:
            self._dummy = hash_password(secrets.token_hex(8), self.iterations)
        return self._dummy

    # ------------------------------------------------------------------ helpers

    def close(self) -> None:
        self.conn.close()

    def _tx(self, fn: Any) -> Any:
        with self.lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                out = fn()
                self.conn.execute("COMMIT")
                return out
            except Exception:
                self.conn.execute("ROLLBACK")
                raise

    def _user_row(self, user_id: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT id, email, nome, cor, criado_em FROM usuarios WHERE id = ?", (user_id,)).fetchone()
        return dict(row) if row else None

    def _casa_row(self, casa_id: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT id, nome, arquivo, criado_em FROM casas WHERE id = ?", (casa_id,)).fetchone()
        return dict(row) if row else None

    def user_count(self) -> int:
        return int(self.conn.execute("SELECT COUNT(*) FROM usuarios").fetchone()[0])

    def household_path(self, casa_id: str) -> pathlib.Path:
        casa = self._casa_row(casa_id)
        if casa is None:
            raise KeyError(f"casa desconhecida: {casa_id}")
        return pathlib.Path(casa["arquivo"])

    # ------------------------------------------------------------------ registration

    def _validate_new_user(self, nome: str, email: str, senha: str) -> tuple[str, str]:
        nome = re.sub(r"\s+", " ", str(nome or "")).strip()
        email = normalize_email(email)
        if not nome or len(nome) > 60:
            raise AuthError("informe um nome (até 60 caracteres)")
        if not _EMAIL_RE.match(email) or len(email) > 120:
            raise AuthError("e-mail inválido")
        if len(str(senha or "")) < MIN_PASSWORD:
            raise AuthError(f"a senha precisa de pelo menos {MIN_PASSWORD} caracteres")
        if len(senha) > 256:
            raise AuthError("senha longa demais")
        return nome, email

    def _create_household(self, nome: str, now: str) -> dict[str, Any]:
        casa_id = uuid.uuid4().hex[:12]
        first = self.conn.execute("SELECT COUNT(*) FROM casas").fetchone()[0] == 0
        arquivo = self.primeira_casa_db if first and self.primeira_casa_db else str(self.casas_dir / f"{casa_id}.db")
        self.conn.execute("INSERT INTO casas (id, nome, arquivo, criado_em) VALUES (?, ?, ?, ?)", (casa_id, nome, arquivo, now))
        return {"id": casa_id, "nome": nome, "arquivo": arquivo, "criado_em": now}

    def register(
        self,
        nome: str,
        email: str,
        senha: str,
        convite: str | None = None,
        casa_nome: str | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any], str]:
        """Create an account. Returns (user, household, role).

        With a valid invite the user joins that household as ``membro``; otherwise a new
        household is created with the user as ``dono`` (allowed for the first account or when
        the registration policy is ``aberto``).
        """
        nome, email = self._validate_new_user(nome, email, senha)
        pw_hash = hash_password(senha, self.iterations)  # slow: outside the transaction

        def run() -> tuple[dict[str, Any], dict[str, Any], str]:
            now = _iso(_now())
            if self.conn.execute("SELECT 1 FROM usuarios WHERE email = ?", (email,)).fetchone():
                raise AuthError("já existe uma conta com este e-mail")
            casa: dict[str, Any] | None = None
            papel = "dono"
            if convite:
                casa = self._consume_invite(convite, now)
                papel = "membro"
            elif self.registro != "aberto" and self.user_count() > 0:
                raise AuthError("cadastro só com convite: peça um código a quem já usa o comerBem na sua casa")
            user_id = uuid.uuid4().hex[:12]
            cor = AVATAR_COLORS[self.user_count() % len(AVATAR_COLORS)]
            self.conn.execute(
                "INSERT INTO usuarios (id, email, nome, senha, cor, criado_em) VALUES (?, ?, ?, ?, ?, ?)",
                (user_id, email, nome, pw_hash, cor, now),
            )
            if casa is None:
                casa = self._create_household(casa_nome or f"Casa de {nome.split(' ')[0]}", now)
            self.conn.execute(
                "INSERT INTO membros (casa_id, usuario_id, papel, entrou_em) VALUES (?, ?, ?, ?)",
                (casa["id"], user_id, papel, now),
            )
            return {"id": user_id, "email": email, "nome": nome, "cor": cor, "criado_em": now}, casa, papel

        return self._tx(run)

    # ------------------------------------------------------------------ login & sessions

    def _check_lock(self, email: str) -> None:
        row = self.conn.execute("SELECT n, desde FROM falhas_login WHERE email = ?", (email,)).fetchone()
        if row and row["n"] >= MAX_FAILURES:
            if _now() - _parse(row["desde"]) < dt.timedelta(minutes=LOCK_MINUTES):
                raise TooManyAttempts(f"muitas tentativas: tente de novo em {LOCK_MINUTES} minutos")
            self.conn.execute("DELETE FROM falhas_login WHERE email = ?", (email,))

    def _register_failure(self, email: str) -> None:
        row = self.conn.execute("SELECT n, desde FROM falhas_login WHERE email = ?", (email,)).fetchone()
        now = _now()
        if row is None or now - _parse(row["desde"]) >= dt.timedelta(minutes=LOCK_MINUTES):
            self.conn.execute("INSERT OR REPLACE INTO falhas_login (email, n, desde) VALUES (?, 1, ?)", (email, _iso(now)))
        else:
            self.conn.execute("UPDATE falhas_login SET n = n + 1 WHERE email = ?", (email,))

    def authenticate(self, email: str, senha: str) -> dict[str, Any]:
        """Return the user for valid credentials; raises AuthError (generic message) otherwise."""
        email = normalize_email(email)
        with self.lock:
            self._check_lock(email)
            row = self.conn.execute("SELECT id, senha FROM usuarios WHERE email = ?", (email,)).fetchone()
        ok = verify_password(str(senha or ""), row["senha"] if row else self._dummy_hash) and row is not None
        with self.lock:
            if not ok:
                self._register_failure(email)
                raise AuthError("e-mail ou senha incorretos")
            self.conn.execute("DELETE FROM falhas_login WHERE email = ?", (email,))
            return self._user_row(row["id"])  # type: ignore[return-value]

    def households_of(self, user_id: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT c.id, c.nome, m.papel FROM membros m JOIN casas c ON c.id = m.casa_id "
            "WHERE m.usuario_id = ? ORDER BY m.entrou_em, c.id",
            (user_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def create_session(self, user_id: str, casa_id: str | None = None, days: int = SESSION_DAYS) -> str:
        casas = self.households_of(user_id)
        if not casas:
            raise AuthError("conta sem casa")
        if casa_id is None:
            casa_id = casas[0]["id"]
        elif casa_id not in {c["id"] for c in casas}:
            raise AuthError("você não participa desta casa")
        token = secrets.token_urlsafe(32)
        now = _now()
        with self.lock:
            self.conn.execute("DELETE FROM sessoes WHERE expira_em < ?", (_iso(now),))
            self.conn.execute(
                "INSERT INTO sessoes (token_hash, usuario_id, casa_id, criado_em, expira_em) VALUES (?, ?, ?, ?, ?)",
                (_sha256(token), user_id, casa_id, _iso(now), _iso(now + dt.timedelta(days=days))),
            )
        return token

    def session(self, token: str | None) -> Session | None:
        if not token or len(token) > 200:
            return None
        with self.lock:
            row = self.conn.execute(
                "SELECT s.usuario_id, s.casa_id, s.expira_em, m.papel FROM sessoes s "
                "JOIN membros m ON m.casa_id = s.casa_id AND m.usuario_id = s.usuario_id WHERE s.token_hash = ?",
                (_sha256(token),),
            ).fetchone()
            if row is None:
                return None
            if _parse(row["expira_em"]) < _now():
                self.conn.execute("DELETE FROM sessoes WHERE token_hash = ?", (_sha256(token),))
                return None
            user = self._user_row(row["usuario_id"])
            casa = self._casa_row(row["casa_id"])
        if user is None or casa is None:
            return None
        return Session(usuario=user, casa=casa, papel=row["papel"])

    def switch_household(self, token: str, casa_id: str) -> Session:
        sess = self.session(token)
        if sess is None:
            raise AuthError("sessão expirada")
        if casa_id not in {c["id"] for c in self.households_of(sess.usuario["id"])}:
            raise AuthError("você não participa desta casa")
        with self.lock:
            self.conn.execute("UPDATE sessoes SET casa_id = ? WHERE token_hash = ?", (casa_id, _sha256(token)))
        return self.session(token)  # type: ignore[return-value]

    def end_session(self, token: str | None) -> None:
        if token:
            with self.lock:
                self.conn.execute("DELETE FROM sessoes WHERE token_hash = ?", (_sha256(token),))

    def change_password(self, user_id: str, atual: str, nova: str) -> None:
        row = self.conn.execute("SELECT senha FROM usuarios WHERE id = ?", (user_id,)).fetchone()
        if row is None or not verify_password(str(atual or ""), row["senha"]):
            raise AuthError("senha atual incorreta")
        self.set_password(user_id, nova)

    def set_password(self, user_id: str, nova: str) -> None:
        """Set a new password and end every session of the user (also used by the CLI reset)."""
        if len(str(nova or "")) < MIN_PASSWORD:
            raise AuthError(f"a senha precisa de pelo menos {MIN_PASSWORD} caracteres")
        pw_hash = hash_password(nova, self.iterations)
        with self.lock:
            self.conn.execute("UPDATE usuarios SET senha = ? WHERE id = ?", (pw_hash, user_id))
            self.conn.execute("DELETE FROM sessoes WHERE usuario_id = ?", (user_id,))

    def user_by_email(self, email: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT id FROM usuarios WHERE email = ?", (normalize_email(email),)).fetchone()
        return self._user_row(row["id"]) if row else None

    # ------------------------------------------------------------------ households & invites

    def members(self, casa_id: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT u.id, u.nome, u.email, u.cor, m.papel, m.entrou_em FROM membros m JOIN usuarios u ON u.id = m.usuario_id "
            "WHERE m.casa_id = ? ORDER BY m.entrou_em, u.nome",
            (casa_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def create_invite(self, casa_id: str, by_user: str, days: int = INVITE_DAYS, usos: int = 1) -> dict[str, Any]:
        papel = self.conn.execute(
            "SELECT papel FROM membros WHERE casa_id = ? AND usuario_id = ?", (casa_id, by_user)
        ).fetchone()
        if papel is None or papel["papel"] != "dono":
            raise AuthError("só quem é dono da casa pode convidar")
        if not 1 <= int(usos) <= 20 or not 1 <= int(days) <= 30:
            raise AuthError("convite: usos entre 1 e 20, validade entre 1 e 30 dias")
        code = "".join(secrets.choice(_INVITE_ALPHABET) for _ in range(8))
        now = _now()
        expira = _iso(now + dt.timedelta(days=int(days)))
        with self.lock:
            self.conn.execute(
                "INSERT INTO convites (codigo_hash, casa_id, criado_por, criado_em, expira_em, usos_restantes) VALUES (?, ?, ?, ?, ?, ?)",
                (_sha256(code), casa_id, by_user, _iso(now), expira, int(usos)),
            )
        return {"codigo": format_invite(code), "expira_em": expira, "usos": int(usos)}

    def _consume_invite(self, code: str, now: str) -> dict[str, Any]:
        row = self.conn.execute(
            "SELECT casa_id, expira_em, usos_restantes FROM convites WHERE codigo_hash = ?",
            (_sha256(normalize_invite(code)),),
        ).fetchone()
        if row is None or row["usos_restantes"] <= 0 or row["expira_em"] < now:
            raise AuthError("convite inválido ou expirado")
        self.conn.execute(
            "UPDATE convites SET usos_restantes = usos_restantes - 1 WHERE codigo_hash = ?",
            (_sha256(normalize_invite(code)),),
        )
        casa = self._casa_row(row["casa_id"])
        if casa is None:
            raise AuthError("convite inválido ou expirado")
        return casa

    def join_with_invite(self, user_id: str, code: str) -> dict[str, Any]:
        """An existing account joins another household."""
        def run() -> dict[str, Any]:
            casa = self._consume_invite(code, _iso(_now()))
            if self.conn.execute(
                "SELECT 1 FROM membros WHERE casa_id = ? AND usuario_id = ?", (casa["id"], user_id)
            ).fetchone():
                raise AuthError("você já participa desta casa")
            self.conn.execute(
                "INSERT INTO membros (casa_id, usuario_id, papel, entrou_em) VALUES (?, ?, 'membro', ?)",
                (casa["id"], user_id, _iso(_now())),
            )
            return casa

        return self._tx(run)

    def remove_member(self, casa_id: str, user_id: str, by_user: str) -> None:
        def run() -> None:
            me = self.conn.execute(
                "SELECT papel FROM membros WHERE casa_id = ? AND usuario_id = ?", (casa_id, by_user)
            ).fetchone()
            if me is None or (me["papel"] != "dono" and user_id != by_user):
                raise AuthError("só quem é dono da casa pode remover outras pessoas")
            target = self.conn.execute(
                "SELECT papel FROM membros WHERE casa_id = ? AND usuario_id = ?", (casa_id, user_id)
            ).fetchone()
            if target is None:
                raise AuthError("esta pessoa não participa da casa")
            owners = self.conn.execute(
                "SELECT COUNT(*) FROM membros WHERE casa_id = ? AND papel = 'dono'", (casa_id,)
            ).fetchone()[0]
            if target["papel"] == "dono" and owners <= 1:
                raise AuthError("a casa precisa de pelo menos um dono")
            self.conn.execute("DELETE FROM membros WHERE casa_id = ? AND usuario_id = ?", (casa_id, user_id))
            self.conn.execute("DELETE FROM sessoes WHERE casa_id = ? AND usuario_id = ?", (casa_id, user_id))

        self._tx(run)

    def summary(self) -> list[dict[str, Any]]:
        """Households with their members (for the CLI)."""
        out = []
        for casa in self.conn.execute("SELECT id, nome, arquivo FROM casas ORDER BY criado_em, id").fetchall():
            out.append({**dict(casa), "membros": self.members(casa["id"])})
        return out
