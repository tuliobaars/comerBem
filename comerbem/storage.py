"""SQLite and in-memory storage, idempotent operations, 3-way sync, and lossless metadata removal.

Faithful Python 3.11+ port of R/operacoes.R, R/repo_memoria.R, R/repo_sqlite.R,
R/core_sync.R, R/planilha.R (offline merge), R/visao.R (visao_validar),
R/metadados.R, and R/app.R (ch_despachar / estado_para_cliente).
"""

from __future__ import annotations

import copy
import datetime as dt
import hashlib
import json
import math
import os
import pathlib
import re
import sqlite3
import struct
import uuid
from typing import Any, Callable
from zoneinfo import ZoneInfo

from comerbem.fixtures import build_synthetic_jpeg_with_gps, synthetic_store_offers
from comerbem.meals import (
    DATA_DIR,
    cost_recipe,
    load_catalog,
    match_ingredient,
    plan_weekly_for_store,
)
from comerbem.models import BasketItem, StoreOffer
from comerbem.normalize import (
    consult_nfce_offline,
    effective_expiry,
    env_setting,
    extract_dates,
    is_valid_ean,
    normalize_term,
    parse_date_br,
    parse_num_br,
    today_br,
)
from comerbem.stores import compare_basket

ABA_CAMPOS: tuple[str, ...] = (
    "id",
    "item",
    "ingrediente_id",
    "quantidade",
    "unidade",
    "local",
    "validade",
    "aberto_em",
    "validade_efetiva",
    "preco_total",
    "atualizado_em",
    "excluido",
)

SYNC_CAMPOS: tuple[str, ...] = (
    "item",
    "quantidade",
    "unidade",
    "local",
    "validade",
    "aberto_em",
    "preco_total",
    "excluido",
)

COLS_LOTE: tuple[str, ...] = (
    "id",
    "ingrediente_id",
    "gtin",
    "descricao",
    "quantidade",
    "quantidade_inicial",
    "local",
    "data_compra",
    "validade",
    "validade_origem",
    "aberto_em",
    "preco_total",
    "origem",
    "status",
    "criado_em",
    "atualizado_em",
    "excluido",
)

COLS_MOV: tuple[str, ...] = (
    "id",
    "lote_id",
    "tipo",
    "quantidade",
    "motivo",
    "valor_estimado",
    "refeicao_id",
    "a_tempo",
    "criado_em",
)

COLS_COMPRA: tuple[str, ...] = (
    "id",
    "ingrediente_id",
    "descricao",
    "quantidade",
    "unidade",
    "origem",
    "comprado",
    "atualizado_em",
    "excluido",
)

COLS_SOBRA: tuple[str, ...] = (
    "id",
    "receita_id",
    "descricao",
    "porcoes",
    "feita_em",
    "validade",
    "local",
    "status",
    "atualizado_em",
    "excluido",
)


def _round_half_up(x: float, digits: int) -> float:
    """Match JavaScript Math.round(x * 10^digits) / 10^digits (not banker's rounding)."""
    factor = 10**digits
    return math.floor(x * factor + 0.5) / factor


def _day_br(iso_timestamp: str) -> str:
    """Convert an ISO-8601 UTC timestamp to YYYY-MM-DD in the household's Brazil timezone."""
    clean = re.sub(r"\.\d+", "", str(iso_timestamp))
    if clean.endswith("Z"):
        clean = clean[:-1] + "+00:00"
    parsed = dt.datetime.fromisoformat(clean)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    zone = env_setting("TZ") or "America/Sao_Paulo"
    return parsed.astimezone(ZoneInfo(zone)).date().isoformat()


def _utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _split_sql_statements(sql: str) -> list[str]:
    cleaned = re.sub(r"--[^\n]*", "", sql)
    parts = [p.strip() for p in re.split(r";\s*\n", cleaned) if p.strip()]
    return parts


# ---------- In-memory store ----------


class MemoryStore:
    """In-memory household store with the exact same contract as SQLiteStore."""

    def __init__(self, catalog: dict[str, Any] | None = None) -> None:
        self._catalog = catalog or load_catalog()
        self._lotes: dict[str, dict[str, Any]] = {}
        self._movs: list[dict[str, Any]] = []
        self._compras: dict[str, dict[str, Any]] = {}
        self._plano: dict[str, Any] | None = None
        self._sobras: dict[str, dict[str, Any]] = {}
        self._produtos: dict[str, dict[str, Any]] = {}
        self._aprendidos: dict[str, str] = {}
        self._config: dict[str, Any] = {}
        self._ops: set[str] = set()
        self._base: dict[str, list[dict[str, str]]] = {}
        self._offers: list[StoreOffer] = synthetic_store_offers()

    def lot(self, lot_id: str) -> dict[str, Any] | None:
        found = self._lotes.get(lot_id)
        return copy.deepcopy(found) if found is not None else None

    def save_lot(self, lot: dict[str, Any]) -> None:
        self._lotes[lot["id"]] = copy.deepcopy(lot)

    def insert_movement(self, mov: dict[str, Any]) -> None:
        self._movs.append(copy.deepcopy(mov))

    def shopping_item(self, item_id: str) -> dict[str, Any] | None:
        found = self._compras.get(item_id)
        return copy.deepcopy(found) if found is not None else None

    def save_shopping_item(self, item: dict[str, Any]) -> None:
        self._compras[item["id"]] = copy.deepcopy(item)

    def plan(self) -> dict[str, Any] | None:
        return copy.deepcopy(self._plano) if self._plano is not None else None

    def save_plan(self, plan: dict[str, Any]) -> None:
        self._plano = copy.deepcopy(plan)

    def leftover(self, leftover_id: str) -> dict[str, Any] | None:
        found = self._sobras.get(leftover_id)
        return copy.deepcopy(found) if found is not None else None

    def save_leftover(self, leftover: dict[str, Any]) -> None:
        self._sobras[leftover["id"]] = copy.deepcopy(leftover)

    def save_config(self, key: str, value: Any) -> None:
        self._config[key] = copy.deepcopy(value)

    def save_product(
        self,
        gtin: str,
        ingredient_id: str | None,
        description: str | None = None,
        pack_qty: float | None = None,
    ) -> None:
        self._produtos[gtin] = {
            "ingrediente_id": ingredient_id,
            "descricao": description,
            "qtd_embalagem": pack_qty,
            "fonte": "usuario",
        }

    def lookup_product(self, gtin: str) -> dict[str, Any] | None:
        prod = self._produtos.get(gtin)
        return copy.deepcopy(prod) if prod is not None else None

    def learn_synonym(self, term: str, ingredient_id: str) -> None:
        self._aprendidos[term] = ingredient_id

    def clear_household_data(self) -> None:
        self._lotes = {}
        self._movs = []
        self._compras = {}
        self._plano = None
        self._sobras = {}
        self._base = {}

    def op_applied(self, op_id: str) -> bool:
        return op_id in self._ops

    def get_meta(self, key: str) -> str | None:
        return getattr(self, "_meta", {}).get(key)

    def set_meta(self, key: str, value: str) -> None:
        if not hasattr(self, "_meta"):
            self._meta: dict[str, str] = {}
        self._meta[key] = value

    def record_op(self, op_id: str, op_name: str) -> None:
        self._ops.add(op_id)

    def transaction(self, fn: Callable[[], Any]) -> Any:
        snapshot = (
            copy.deepcopy(self._lotes),
            copy.deepcopy(self._movs),
            copy.deepcopy(self._compras),
            copy.deepcopy(self._plano),
            copy.deepcopy(self._sobras),
            copy.deepcopy(self._produtos),
            copy.deepcopy(self._aprendidos),
            copy.deepcopy(self._config),
            set(self._ops),
            copy.deepcopy(self._base),
        )
        try:
            return fn()
        except Exception:
            (
                self._lotes,
                self._movs,
                self._compras,
                self._plano,
                self._sobras,
                self._produtos,
                self._aprendidos,
                self._config,
                self._ops,
                self._base,
            ) = snapshot
            raise

    def sync_base(self, tab: str) -> list[dict[str, str]]:
        return copy.deepcopy(self._base.get(tab, []))

    def save_sync_base(self, tab: str, rows: list[dict[str, str]]) -> None:
        self._base[tab] = copy.deepcopy(rows)

    def store_offers(self) -> list[StoreOffer]:
        return list(self._offers)

    def save_store_offers(self, offers: list[StoreOffer]) -> None:
        self._offers = list(offers)

    def state(self, months_history: int = 3) -> dict[str, Any]:
        return {
            "lotes": [copy.deepcopy(v) for v in self._lotes.values()],
            "movimentos": copy.deepcopy(self._movs),
            "compras": [copy.deepcopy(v) for v in self._compras.values()],
            "plano": copy.deepcopy(self._plano),
            "sobras": [copy.deepcopy(v) for v in self._sobras.values()],
            "produtos": copy.deepcopy(self._produtos),
            "aprendidos": copy.deepcopy(self._aprendidos),
            "config": copy.deepcopy(self._config),
        }

    def record_author(self, operation: dict[str, Any], usuario_id: str) -> None:
        if not hasattr(self, "_autoria"):
            self._autoria: dict[str, dict[str, Any]] = {}
        self._autoria.setdefault(operation["id"], {
            "op_id": operation["id"], "usuario_id": usuario_id, "op": operation.get("op", ""),
            "ref": op_ref(operation), "t": operation.get("t") or _utc_now_iso()})

    def authorship(self) -> list[dict[str, Any]]:
        rows = list(getattr(self, "_autoria", {}).values())
        return sorted((dict(r) for r in rows), key=lambda r: (r["t"], r["op_id"]))

    def activity_state(self) -> dict[str, Any]:
        return {"movimentos": copy.deepcopy(self._movs), "config": copy.deepcopy(self._config),
                "plano": copy.deepcopy(self._plano)}

    def close(self) -> None:
        return None


# ---------- SQLite store ----------


def seed_catalog(
    conn: sqlite3.Connection,
    data_dir: pathlib.Path | str | None = None,
) -> bool:
    """Seed catalog CSVs into SQLite idempotently using UPSERT (preserves learned synonyms)."""
    folder = pathlib.Path(data_dir) if data_dir else DATA_DIR
    cat = load_catalog(folder)
    hasher = hashlib.md5()
    for csv_file in sorted(folder.glob("*.csv")):  # any catalog edit (recipes, conversions...) reseeds
        hasher.update(csv_file.name.encode())
        hasher.update(csv_file.read_bytes())
    version = f"{len(cat['ingredientes'])} {hasher.hexdigest()}"

    row = conn.execute("SELECT valor FROM meta WHERE chave = 'catalogo'").fetchone()
    if row is not None and row[0] == version:
        return False

    def _upsert(table: str, cols: list[str], key_cols: list[str], rows: list[list[Any]]) -> None:
        if not rows:
            return
        rest = [c for c in cols if c not in key_cols]
        placeholders = ",".join("?" for _ in cols)
        conflict_cols = ",".join(key_cols)
        if rest:
            update_clause = "UPDATE SET " + ", ".join(f"{c} = excluded.{c}" for c in rest)
        else:
            update_clause = "NOTHING"
        sql = (
            f"INSERT INTO {table} ({','.join(cols)}) VALUES ({placeholders}) "
            f"ON CONFLICT ({conflict_cols}) DO {update_clause}"
        )
        conn.executemany(sql, rows)

    # Explicit transaction: with isolation_level=None, `with conn:` would autocommit every row
    # (thousands of fsyncs for the expanded catalog).
    own_tx = not conn.in_transaction
    if own_tx:
        conn.execute("BEGIN")
    try:
        _upsert(
            "categorias",
            ["id", "nome", "secao_mercado", "ordem"],
            ["id"],
            [[c["id"], c["nome"], c["secao_mercado"], c["ordem"]] for c in cat["categorias"]],
        )
        _upsert(
            "unidades",
            ["codigo", "nome_singular", "nome_plural", "abreviacao", "tipo", "fator_base"],
            ["codigo"],
            [
                [
                    u["codigo"],
                    u["nome_singular"],
                    u["nome_plural"],
                    u["abreviacao"],
                    u["tipo"],
                    u["fator_base"],
                ]
                for u in cat["unidades"]
            ],
        )
        _upsert(
            "ingredientes",
            [
                "id",
                "nome",
                "categoria_id",
                "unidade_base",
                "armazenamento",
                "validade_padrao_dias",
                "aberto_dias",
                "basico",
                "kcal_100",
                "proteina_100",
                "fonte_nutricional",
            ],
            ["id"],
            [
                [
                    g["id"],
                    g["nome"],
                    g["categoria_id"],
                    g["unidade_base"],
                    g["armazenamento"],
                    g["validade_padrao_dias"],
                    g["aberto_dias"],
                    int(g["basico"]),
                    g.get("kcal_100"),
                    g.get("proteina_100"),
                    g.get("fonte_nutricional"),
                ]
                for g in cat["ingredientes"]
            ],
        )

        # Preserve learned/user synonyms; refresh seed synonyms cleanly
        conn.execute("DELETE FROM ingrediente_sinonimos WHERE origem = 'seed'")
        seen_norm: set[str] = set()
        syn_rows: list[tuple[str, str, str, str]] = []
        for g in cat["ingredientes"]:
            terms = [g["nome"]] + [
                s.strip() for s in str(g.get("sinonimos", "")).split(";") if s.strip()
            ]
            for term in dict.fromkeys(terms):
                norm = normalize_term(term)
                if not norm or norm in seen_norm:
                    continue
                seen_norm.add(norm)
                syn_rows.append((norm, term, g["id"], "seed"))
        conn.executemany(
            "INSERT OR IGNORE INTO ingrediente_sinonimos "
            "(sinonimo_norm, sinonimo, ingrediente_id, origem) VALUES (?, ?, ?, ?)",
            syn_rows,
        )

        _upsert(
            "conversoes",
            ["ingrediente_id", "unidade", "qtd_base", "observacao"],
            ["ingrediente_id", "unidade"],
            [
                [c["ingrediente_id"], c["unidade"], c["qtd_base"], c.get("observacao") or None]
                for c in cat["conversoes"]
            ],
        )
        _upsert(
            "receitas",
            ["id", "nome", "tipo", "porcoes"],
            ["id"],
            [[r["id"], r["nome"], r["tipo"], r["porcoes"]] for r in cat["receitas"]],
        )
        ri_rows = [
            [
                line["receita_id"],
                line["ingrediente_id"],
                line["quantidade"],
                line["unidade"],
                int(line["opcional"]),
            ]
            for r in cat["receitas"]
            for line in r["ingredientes"]
        ]
        _upsert(
            "receita_ingredientes",
            ["receita_id", "ingrediente_id", "quantidade", "unidade", "opcional"],
            ["receita_id", "ingrediente_id"],
            ri_rows,
        )
        conn.execute(
            "INSERT OR REPLACE INTO meta (chave, valor) VALUES ('catalogo', ?)",
            (version,),
        )
        if own_tx:
            conn.execute("COMMIT")
    except Exception:
        if own_tx:
            conn.execute("ROLLBACK")
        raise
    return True


class SQLiteStore:
    """SQLite-backed household store (WAL mode, FK enforcement, idempotent ops)."""

    def __init__(
        self,
        path: str | pathlib.Path = ":memory:",
        data_dir: pathlib.Path | str | None = None,
        seed_offers: bool = True,
    ) -> None:
        self.path = str(path)
        self._data_dir = pathlib.Path(data_dir) if data_dir else DATA_DIR
        if self.path != ":memory:":
            parent = pathlib.Path(self.path).resolve().parent
            parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path, isolation_level=None, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode = WAL")
        self.conn.execute("PRAGMA synchronous = NORMAL")  # WAL: still crash-safe, far fewer fsyncs
        self.conn.execute("PRAGMA busy_timeout = 5000")
        self.conn.execute("PRAGMA foreign_keys = ON")

        exists = self.conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'meta'"
        ).fetchone()
        if exists is None:
            schema_sql = (self._data_dir / "schema.sql").read_text(encoding="utf-8")
            for stmt in _split_sql_statements(schema_sql):
                self.conn.execute(stmt)
        seed_catalog(self.conn, self._data_dir)
        # who applied each operation (multi-user server); created here so old databases get it too
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS autoria (op_id TEXT PRIMARY KEY, usuario_id TEXT NOT NULL, "
            "op TEXT NOT NULL, ref TEXT, t TEXT NOT NULL)"
        )

        self._offers_cache: list[StoreOffer] | None = None
        if seed_offers:
            self._seed_synthetic_offers()

    def _seed_synthetic_offers(self) -> None:
        """(Re)load the synthetic offers when they change (e.g. after a catalog expansion)."""
        offers = synthetic_store_offers()
        digest = hashlib.md5(
            "".join(f"{o.id}{o.ingrediente_id}{o.preco}{o.embalagem}" for o in offers).encode()
        ).hexdigest()
        row = self.conn.execute("SELECT valor FROM meta WHERE chave = 'ofertas_sinteticas'").fetchone()
        if row is not None and row[0] == digest:
            return
        self.conn.execute("BEGIN")
        try:
            self.conn.execute("DELETE FROM ofertas_lojas WHERE id LIKE 'of%'")  # synthetic ids only
            self.save_store_offers(offers)
            self.conn.execute(
                "INSERT OR REPLACE INTO meta (chave, valor) VALUES ('ofertas_sinteticas', ?)", (digest,)
            )
            self.conn.execute("COMMIT")
        except Exception:
            self.conn.execute("ROLLBACK")
            raise

    @staticmethod
    def _row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
        return dict(row) if row is not None else None

    def _write_row(self, table: str, cols: tuple[str, ...], data: dict[str, Any]) -> None:
        values = []
        for col in cols:
            val = data.get(col)
            if isinstance(val, bool):
                val = 1 if val else 0
            values.append(val)
        placeholders = ",".join("?" for _ in cols)
        self.conn.execute(
            f"INSERT OR REPLACE INTO {table} ({','.join(cols)}) VALUES ({placeholders})",
            values,
        )

    def lot(self, lot_id: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM lotes WHERE id = ?", (lot_id,)).fetchone()
        return self._row_to_dict(row)

    def save_lot(self, lot: dict[str, Any]) -> None:
        self._write_row("lotes", COLS_LOTE, lot)

    def insert_movement(self, mov: dict[str, Any]) -> None:
        self._write_row("movimentos", COLS_MOV, mov)

    def shopping_item(self, item_id: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM lista_compras WHERE id = ?", (item_id,)
        ).fetchone()
        return self._row_to_dict(row)

    def save_shopping_item(self, item: dict[str, Any]) -> None:
        self._write_row("lista_compras", COLS_COMPRA, item)

    def plan(self) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT json FROM planos ORDER BY criado_em DESC LIMIT 1"
        ).fetchone()
        return json.loads(row["json"]) if row is not None else None

    def save_plan(self, plan: dict[str, Any]) -> None:
        created = plan.get("criado_em") or _utc_now_iso()
        self.conn.execute(
            "INSERT OR REPLACE INTO planos (id, json, criado_em) VALUES (?, ?, ?)",
            (plan["id"], json.dumps(plan, ensure_ascii=False), created),
        )

    def leftover(self, leftover_id: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM sobras WHERE id = ?", (leftover_id,)).fetchone()
        return self._row_to_dict(row)

    def save_leftover(self, leftover: dict[str, Any]) -> None:
        self._write_row("sobras", COLS_SOBRA, leftover)

    def save_config(self, key: str, value: Any) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO config (chave, valor) VALUES (?, ?)",
            (key, json.dumps(value, ensure_ascii=False)),
        )

    def save_product(
        self,
        gtin: str,
        ingredient_id: str | None,
        description: str | None = None,
        pack_qty: float | None = None,
    ) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO produtos "
            "(gtin, ingrediente_id, descricao, qtd_embalagem, fonte, atualizado_em) "
            "VALUES (?, ?, ?, ?, 'usuario', ?)",
            (gtin, ingredient_id, description, pack_qty, _utc_now_iso()),
        )

    def lookup_product(self, gtin: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT ingrediente_id, descricao, qtd_embalagem, fonte FROM produtos WHERE gtin = ?",
            (gtin,),
        ).fetchone()
        return self._row_to_dict(row)

    def learn_synonym(self, term: str, ingredient_id: str) -> None:
        self.synonym_version = getattr(self, "synonym_version", 0) + 1  # invalidates the match index
        self.conn.execute(
            "INSERT OR REPLACE INTO ingrediente_sinonimos "
            "(sinonimo_norm, sinonimo, ingrediente_id, origem) VALUES (?, ?, ?, 'aprendido')",
            (term, term, ingredient_id),
        )

    def synonym_rows(self) -> list[tuple[str, str]]:
        rows = self.conn.execute(
            "SELECT sinonimo_norm, ingrediente_id FROM ingrediente_sinonimos"
        ).fetchall()
        return [(r["sinonimo_norm"], r["ingrediente_id"]) for r in rows]

    def clear_household_data(self) -> None:
        for table in ("movimentos", "lotes", "lista_compras", "planos", "sobras", "sync_base"):
            self.conn.execute(f"DELETE FROM {table}")

    def get_meta(self, key: str) -> str | None:
        row = self.conn.execute("SELECT valor FROM meta WHERE chave = ?", (key,)).fetchone()
        return row[0] if row is not None else None

    def set_meta(self, key: str, value: str) -> None:
        self.conn.execute("INSERT OR REPLACE INTO meta (chave, valor) VALUES (?, ?)", (key, value))

    def op_applied(self, op_id: str) -> bool:
        row = self.conn.execute(
            "SELECT 1 FROM ops_aplicadas WHERE op_id = ?", (op_id,)
        ).fetchone()
        return row is not None

    def record_op(self, op_id: str, op_name: str) -> None:
        self.conn.execute(
            "INSERT INTO ops_aplicadas (op_id, op, aplicada_em) VALUES (?, ?, ?)",
            (op_id, op_name, _utc_now_iso()),
        )

    def transaction(self, fn: Callable[[], Any]) -> Any:
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            res = fn()
            self.conn.execute("COMMIT")
            return res
        except Exception:
            self.conn.execute("ROLLBACK")
            raise

    def sync_base(self, tab: str) -> list[dict[str, str]]:
        rows = self.conn.execute(
            "SELECT id, hash FROM sync_base WHERE aba = ?", (tab,)
        ).fetchall()
        return [{"id": r["id"], "hash": r["hash"]} for r in rows]

    def save_sync_base(self, tab: str, rows: list[dict[str, str]]) -> None:
        now = _utc_now_iso()
        self.conn.execute("DELETE FROM sync_base WHERE aba = ?", (tab,))
        self.conn.executemany(
            "INSERT INTO sync_base (aba, id, hash, sincronizado_em) VALUES (?, ?, ?, ?)",
            [(tab, r["id"], r["hash"], now) for r in rows],
        )

    def store_offers(self) -> list[StoreOffer]:
        if self._offers_cache is not None:
            return list(self._offers_cache)
        rows = self.conn.execute("SELECT * FROM ofertas_lojas ORDER BY id").fetchall()
        self._offers_cache = [
            StoreOffer(
                id=r["id"],
                loja=r["loja"],
                ingrediente_id=r["ingrediente_id"],
                produto=r["produto"],
                embalagem=r["embalagem"],
                quantidade=float(r["quantidade"]),
                unidade=r["unidade"],
                preco=float(r["preco"]),
                atualizado_em=r["atualizado_em"],
            )
            for r in rows
        ]
        return list(self._offers_cache)

    def save_store_offers(self, offers: list[StoreOffer]) -> None:
        self._offers_cache = None
        self.conn.executemany(
            "INSERT OR REPLACE INTO ofertas_lojas "
            "(id, loja, ingrediente_id, produto, embalagem, quantidade, unidade, preco, atualizado_em) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    o.id,
                    o.loja,
                    o.ingrediente_id,
                    o.produto,
                    o.embalagem,
                    o.quantidade,
                    o.unidade,
                    o.preco,
                    o.atualizado_em,
                )
                for o in offers
            ],
        )

    def state(self, months_history: int = 3) -> dict[str, Any]:
        since = (dt.date.today() - dt.timedelta(days=31 * months_history)).isoformat()
        lotes = [
            dict(r)
            for r in self.conn.execute(
                "SELECT * FROM lotes WHERE status = 'ativo' OR atualizado_em >= ?", (since,)
            ).fetchall()
        ]
        movs = [
            dict(r)
            for r in self.conn.execute(
                "SELECT * FROM movimentos WHERE criado_em >= ?", (since,)
            ).fetchall()
        ]
        compras = [
            dict(r)
            for r in self.conn.execute(
                "SELECT * FROM lista_compras WHERE excluido = 0"
            ).fetchall()
        ]
        sobras = [
            dict(r)
            for r in self.conn.execute(
                "SELECT * FROM sobras WHERE status = 'ativa' AND excluido = 0"
            ).fetchall()
        ]
        prods = {
            r["gtin"]: {
                "ingrediente_id": r["ingrediente_id"],
                "descricao": r["descricao"],
                "qtd_embalagem": r["qtd_embalagem"],
            }
            for r in self.conn.execute(
                "SELECT gtin, ingrediente_id, descricao, qtd_embalagem FROM produtos"
            ).fetchall()
        }
        aprendidos = {
            r["sinonimo_norm"]: r["ingrediente_id"]
            for r in self.conn.execute(
                "SELECT sinonimo_norm, ingrediente_id FROM ingrediente_sinonimos WHERE origem = 'aprendido'"
            ).fetchall()
        }
        cfg = {
            r["chave"]: json.loads(r["valor"]) if r["valor"] is not None else None
            for r in self.conn.execute("SELECT chave, valor FROM config").fetchall()
        }
        return {
            "lotes": lotes,
            "movimentos": movs,
            "compras": compras,
            "plano": self.plan(),
            "sobras": sobras,
            "produtos": prods,
            "aprendidos": aprendidos,
            "config": cfg,
        }

    def record_author(self, operation: dict[str, Any], usuario_id: str) -> None:
        self.conn.execute(
            "INSERT OR IGNORE INTO autoria (op_id, usuario_id, op, ref, t) VALUES (?, ?, ?, ?, ?)",
            (operation["id"], usuario_id, operation.get("op", ""), op_ref(operation), operation.get("t") or _utc_now_iso()),
        )

    def authorship(self) -> list[dict[str, Any]]:
        return [dict(r) for r in self.conn.execute("SELECT op_id, usuario_id, op, ref, t FROM autoria ORDER BY t, op_id")]

    def activity_state(self) -> dict[str, Any]:
        """Full movement history + current plan/config (gamification needs all of it)."""
        movs = [dict(r) for r in self.conn.execute("SELECT * FROM movimentos ORDER BY criado_em, rowid")]
        for mov in movs:
            if mov.get("a_tempo") is not None:
                mov["a_tempo"] = bool(mov["a_tempo"])
        cfg = {
            r["chave"]: json.loads(r["valor"]) if r["valor"] is not None else None
            for r in self.conn.execute("SELECT chave, valor FROM config").fetchall()
        }
        return {"movimentos": movs, "config": cfg, "plano": self.plan()}

    def close(self) -> None:
        self.conn.close()


# ---------- Operations contract (100% parity with R/operacoes.R & JS 20-loja.js) ----------


def apply_op(store: MemoryStore | SQLiteStore, operation: dict[str, Any]) -> bool:
    """Apply a single operation deterministically to `store`."""
    op_name = operation["op"]
    op_id = operation["id"]
    args = operation.get("args") or {}
    t = operation["t"]

    if op_name == "lote.salvar":
        lot_in = dict(args["lote"])
        current = store.lot(lot_in["id"])
        if current is not None:
            merged = {**current, **lot_in}
            merged["criado_em"] = current["criado_em"]
            merged["quantidade_inicial"] = current["quantidade_inicial"]
            merged["atualizado_em"] = t
            store.save_lot(merged)
        else:
            defaults = {
                "status": "ativo",
                "excluido": 0,
                "local": "geladeira",
                "validade_origem": "usuario",
                "origem": "manual",
            }
            created = {**defaults, **lot_in}
            created["quantidade_inicial"] = lot_in["quantidade"]
            created["criado_em"] = t
            created["atualizado_em"] = t
            store.save_lot(created)
            store.insert_movement(
                {
                    "id": f"{op_id}:e",
                    "lote_id": lot_in["id"],
                    "tipo": "entrada",
                    "quantidade": lot_in["quantidade"],
                    "motivo": None,
                    "valor_estimado": lot_in.get("preco_total"),
                    "refeicao_id": None,
                    "a_tempo": None,
                    "criado_em": t,
                }
            )
    elif op_name == "lote.baixar":
        lot = store.lot(args["id"])
        if lot is None:
            raise ValueError(f"lote inexistente: {args['id']}")
        kind = args.get("tipo")
        if kind == "descarte" and not args.get("motivo"):
            raise ValueError("descarte precisa de motivo")
        q = min(float(args["quantidade"]), float(lot["quantidade"]))
        remaining = _round_half_up(float(lot["quantidade"]) - q, 6)
        if remaining <= 1e-9:
            remaining = 0.0
            lot["status"] = "descartado" if kind == "descarte" else "consumido"
        lot["quantidade"] = remaining
        lot["atualizado_em"] = t
        store.save_lot(lot)

        qi = float(lot.get("quantidade_inicial") or 0.0)
        preco = lot.get("preco_total")
        valor = (
            None
            if preco is None or not qi
            else _round_half_up(float(preco) * q / qi, 2)
        )
        eff = args.get("validade_efetiva")
        a_tempo = (_day_br(t) <= str(eff)) if (kind == "consumo" and eff) else None
        store.insert_movement(
            {
                "id": f"{op_id}:b",
                "lote_id": lot["id"],
                "tipo": kind,
                "quantidade": -q,
                "motivo": args.get("motivo"),
                "valor_estimado": valor,
                "refeicao_id": args.get("refeicao_id"),
                "a_tempo": a_tempo,
                "criado_em": t,
            }
        )
    elif op_name == "lote.abrir":
        lot = store.lot(args["id"])
        if lot is not None:
            lot["aberto_em"] = args["data"]
            lot["atualizado_em"] = t
            store.save_lot(lot)
    elif op_name == "lote.mover":
        lot = store.lot(args["id"])
        if lot is not None:
            lot["local"] = args["local"]
            if args.get("validade"):
                lot["validade"] = args["validade"]
                lot["validade_origem"] = args.get("validade_origem") or "estimada"
            lot["atualizado_em"] = t
            store.save_lot(lot)
    elif op_name == "lote.excluir":
        lot = store.lot(args["id"])
        if lot is not None:
            lot["excluido"] = 1
            lot["atualizado_em"] = t
            store.save_lot(lot)
    elif op_name == "compras.salvar":
        item = dict(args["item"])
        current = store.shopping_item(item["id"])
        merged = (
            {"comprado": 0, "excluido": 0, **item}
            if current is None
            else {**current, **item}
        )
        merged["atualizado_em"] = t
        store.save_shopping_item(merged)
    elif op_name == "compras.marcar":
        item = store.shopping_item(args["id"])
        if item is not None:
            item["comprado"] = 1 if bool(args.get("comprado")) else 0
            item["atualizado_em"] = t
            store.save_shopping_item(item)
    elif op_name == "compras.excluir":
        item = store.shopping_item(args["id"])
        if item is not None:
            item["excluido"] = 1
            item["atualizado_em"] = t
            store.save_shopping_item(item)
    elif op_name == "plano.salvar":
        plan = dict(args["plano"])
        plan["criado_em"] = t
        store.save_plan(plan)
    elif op_name == "refeicao.marcar":
        plan = store.plan()
        if plan is not None:
            for meal in plan.get("refeicoes", []):
                if meal.get("id") == args["id"]:
                    meal["status"] = args["status"]
            store.save_plan(plan)
    elif op_name == "sobra.salvar":
        sobra = dict(args["sobra"])
        current = store.leftover(sobra["id"])
        merged = (
            {"status": "ativa", "excluido": 0, "local": "geladeira", **sobra}
            if current is None
            else {**current, **sobra}
        )
        merged["atualizado_em"] = t
        store.save_leftover(merged)
    elif op_name == "sobra.baixar":
        sobra = store.leftover(args["id"])
        if sobra is not None:
            sobra["porcoes"] = max(0.0, float(sobra["porcoes"]) - float(args["porcoes"]))
            if sobra["porcoes"] <= 0:
                sobra["status"] = "descartada" if args.get("tipo") == "descarte" else "consumida"
            sobra["atualizado_em"] = t
            store.save_leftover(sobra)
    elif op_name == "config.salvar":
        store.save_config(args["chave"], args["valor"])
    elif op_name == "produto.salvar":
        store.save_product(
            args["gtin"],
            args.get("ingrediente_id"),
            args.get("descricao"),
            args.get("qtd_embalagem"),
        )
    elif op_name == "sinonimo.aprender":
        store.learn_synonym(args["termo"], args["ingrediente_id"])
    elif op_name == "tudo.apagar":
        store.clear_household_data()
    else:
        raise ValueError(f"operação desconhecida: {op_name}")
    return True


def op_ref(operation: dict[str, Any]) -> str | None:
    """Id of the entity an operation touches (lot, list item, meal, plan...)."""
    args = operation.get("args") or {}
    for key in ("lote", "item", "plano", "sobra"):
        if isinstance(args.get(key), dict) and args[key].get("id"):
            return str(args[key]["id"])
    return str(args["id"]) if args.get("id") else None


def apply_op_once(store: MemoryStore | SQLiteStore, operation: dict[str, Any], usuario_id: str | None = None) -> bool:
    """Apply `operation` idempotently inside a transaction. Returns False if already applied."""

    def _run() -> bool:
        if store.op_applied(operation["id"]):
            return False
        apply_op(store, operation)
        store.record_op(operation["id"], operation["op"])
        if usuario_id:
            store.record_author(operation, usuario_id)
        return True

    return bool(store.transaction(_run))


def apply_ops_once(store: MemoryStore | SQLiteStore, operations: list[dict[str, Any]], usuario_id: str | None = None) -> int:
    """Apply many operations in ONE transaction (idempotent per id). Returns how many were new.

    Same result as calling apply_op_once for each, but one commit (SQLite) / one snapshot
    (MemoryStore) instead of one per operation: loading the example or a long receipt is fast.
    If any operation fails, none is applied.
    """

    def _run() -> int:
        n = 0
        for operation in operations:
            if store.op_applied(operation["id"]):
                continue
            apply_op(store, operation)
            store.record_op(operation["id"], operation["op"])
            if usuario_id:
                store.record_author(operation, usuario_id)
            n += 1
        return n

    return int(store.transaction(_run))


# ---------- Client state & message dispatcher (offline) ----------


def state_for_client(store: MemoryStore | SQLiteStore) -> dict[str, Any]:
    """Return normalized client snapshot with explicit numeric/boolean types and version."""
    state = store.state()
    num_keys = ("quantidade", "quantidade_inicial", "preco_total", "valor_estimado", "porcoes")

    def _coerce(row: dict[str, Any]) -> dict[str, Any]:
        out = dict(row)
        for key in num_keys:
            if key in out and out[key] is not None:
                out[key] = float(out[key])
        return out

    state["lotes"] = [_coerce(r) for r in state["lotes"]]
    movs = []
    for mov in state["movimentos"]:
        item = _coerce(mov)
        if item.get("a_tempo") is not None:
            item["a_tempo"] = bool(item["a_tempo"])
        movs.append(item)
    state["movimentos"] = movs
    state["compras"] = [_coerce(r) for r in state["compras"]]
    state["sobras"] = [_coerce(r) for r in state["sobras"]]
    state["versao"] = len(movs)
    return state


def dispatch_message(
    store: MemoryStore | SQLiteStore,
    msg: dict[str, Any],
    catalog: dict[str, Any] | None = None,
    usuario_id: str | None = None,
) -> dict[str, Any]:
    """Pure offline protocol dispatcher (ported from R/app.R::ch_despachar)."""
    if msg.get("tipo") == "op":
        applied = apply_op_once(store, msg, usuario_id=usuario_id)
        return {"ok": True, "resultado": {"aplicada": applied}}

    op_name = msg.get("op")
    args = msg.get("args") or {}
    cat = catalog or load_catalog()

    if op_name == "estado.carregar":
        result = {
            "estado": state_for_client(store),
            "capacidades": {
                "servidor": True,
                "visao": False,
                "nfce": True,
                "milp": False,
                "sync": "local",
                "offline": True,
                "recibos": True,
                "otimizador": True,
            },
        }
    elif op_name in ("plano.milp", "plano.semanal"):
        people = int(args.get("pessoas") or 2)
        result = plan_weekly_for_store(store, people=people, slots=args.get("slots"), catalog=cat)
    elif op_name == "nfce.consultar":
        result = consult_nfce_offline(args.get("url") or args.get("chave") or "", html=args.get("html"))
    elif op_name == "visao.validar":
        result = validate_vision_json(
            args.get("texto", ""),
            mode=args.get("modo", "rotulo"),
            today=args.get("hoje") or today_br().isoformat(),
        )
    elif op_name == "produto.gtin":
        gtin = str(args.get("gtin") or "")
        if not is_valid_ean(gtin):
            raise ValueError("código inválido")
        found = store.lookup_product(gtin)
        result = found if found is not None else {}
    elif op_name == "lojas.comparar":
        raw_items = args.get("itens") or []
        basket = [
            BasketItem(
                ingrediente_id=it["ingrediente_id"],
                quantidade=float(it["quantidade"]),
                unidade=it["unidade"],
            )
            for it in raw_items
        ]
        result = compare_basket(basket, store.store_offers(), cat).to_dict()
    elif op_name == "lojas.dividir":
        from comerbem.stores import split_request

        result = split_request(store, args, catalog=cat)
    elif op_name == "plano.otimizar":
        from comerbem.meals import plan_request

        result = plan_request(store, {**args, "metodo": "otimizado"}, catalog=cat)
    elif op_name in ("recibo.analisar", "recibo.importar"):
        from comerbem.receipts import import_receipt_text, preview_receipt, receipt_request_kwargs

        importing = op_name == "recibo.importar"
        kwargs = receipt_request_kwargs(args, importing=importing)
        if importing:
            result = import_receipt_text(store, catalog=cat, usuario_id=usuario_id, **kwargs)
            return {"ok": True, "resultado": result, "mudou_planilha": result["aplicadas"] > 0}
        result = preview_receipt(store, catalog=cat, **kwargs)
    elif op_name == "refeicao.custo":
        result = cost_recipe(
            args["receita_id"],
            servings=args.get("porcoes"),
            offers=store.store_offers(),
            store=store,
            catalog=cat,
        ).to_dict()
    else:
        raise ValueError(f"consulta desconhecida: {op_name}")

    return {"ok": True, "resultado": result, "mudou_planilha": False}


# ---------- Three-way sync & FNV-1a (exact parity with R/core_sync.R & JS core) ----------


def fnv1a(text: str) -> str:
    """Compute FNV-1a 32-bit hash over UTF-8 bytes as 8 lowercase hex characters."""
    h = 0x811C9DC5
    for byte in str(text).encode("utf-8"):
        h ^= byte
        h = (h * 0x01000193) & 0xFFFFFFFF
    return f"{h:08x}"


def _format_js_value(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if value == round(value):
            return str(int(round(value)))
        return f"{value:.15g}"
    return str(value)


def canonical_row(row: dict[str, Any], fields: list[str] | tuple[str, ...]) -> str:
    """Join canonical field values with ASCII unit separator (\\x1f)."""
    return "\u001f".join(_format_js_value(row.get(col)) for col in fields)


def merge_three_way(
    local: list[dict[str, Any]],
    remote: list[dict[str, Any]],
    base: list[dict[str, str]] | None,
    fields: list[str] | tuple[str, ...],
) -> dict[str, list[str]]:
    """Three-way merge of local rows, remote rows, and last-sync base hashes."""
    hl = {row["id"]: fnv1a(canonical_row(row, fields)) for row in local}
    hr = {row["id"]: fnv1a(canonical_row(row, fields)) for row in remote}
    hb = {row["id"]: row["hash"] for row in (base or [])}

    ids: list[str] = list(dict.fromkeys([*hb.keys(), *hl.keys(), *hr.keys()]))
    actions: dict[str, list[str]] = {
        "nada": [],
        "push": [],
        "pull": [],
        "conflito_remoto": [],
        "excluir_local": [],
        "esquecer": [],
    }
    for row_id in ids:
        b = hb.get(row_id)
        l = hl.get(row_id)
        r = hr.get(row_id)
        if b is None:
            if l is not None and r is None:
                act = "push"
            elif l is None and r is not None:
                act = "pull"
            elif l == r:
                act = "nada"
            else:
                act = "conflito_remoto"
        elif l is not None and r is not None:
            if l == b and r == b:
                act = "nada"
            elif l != b and r == b:
                act = "push"
            elif l == b and r != b:
                act = "pull"
            elif l == r:
                act = "nada"
            else:
                act = "conflito_remoto"
        elif l is not None:
            act = "excluir_local" if l == b else "push"
        elif r is not None:
            act = "pull"
        else:
            act = "esquecer"
        actions[act].append(row_id)
    return actions


def row_from_lot(lot: dict[str, Any], catalog: dict[str, Any] | None = None) -> dict[str, Any]:
    """Convert a lot record into a flat tabular sync row."""
    cat = catalog or load_catalog()
    ing_map = {g["id"]: g for g in cat["ingredientes"]}
    ing = ing_map.get(
        lot["ingrediente_id"],
        {"nome": lot["ingrediente_id"], "unidade_base": "un", "validade_padrao_dias": 7, "aberto_dias": None},
    )
    is_deleted = int(lot.get("excluido") or 0) == 1 or (lot.get("status") or "ativo") != "ativo"
    return {
        "id": lot["id"],
        "item": ing["nome"],
        "ingrediente_id": lot["ingrediente_id"],
        "quantidade": float(lot["quantidade"]),
        "unidade": ing["unidade_base"],
        "local": lot.get("local", "geladeira"),
        "validade": lot.get("validade") or "",
        "aberto_em": lot.get("aberto_em") or "",
        "validade_efetiva": effective_expiry(lot, ing) or "",
        "preco_total": "" if lot.get("preco_total") is None else float(lot["preco_total"]),
        "atualizado_em": lot.get("atualizado_em") or "",
        "excluido": 1 if is_deleted else 0,
    }


def _normalize_remote_row(row: dict[str, Any]) -> dict[str, Any]:
    out = dict(row)
    out["quantidade"] = parse_num_br(out.get("quantidade"))
    out["preco_total"] = parse_num_br(out.get("preco_total"))
    out["validade"] = parse_date_br(out.get("validade")) or ""
    out["aberto_em"] = parse_date_br(out.get("aberto_em")) or ""
    out["excluido"] = (
        1 if re.match(r"^(1|true|verdadeiro|sim)$", str(out.get("excluido") or "").strip().lower()) else 0
    )
    if not out.get("id"):
        out["id"] = str(uuid.uuid4())
    return out


def sync_with_sheet_client(
    store: MemoryStore | SQLiteStore,
    client: dict[str, Any] | None,
    now_iso: str | None = None,
    catalog: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run an offline three-way sync against an injected sheet client (`ler` / `gravar`)."""
    if client is None:
        return {"ok": False, "mensagem": "Planilha não configurada."}
    now = now_iso or _utc_now_iso()
    cat = catalog or load_catalog()
    remote_raw = client["ler"]()
    remote_rows = [
        _normalize_remote_row(r)
        for r in remote_raw.get("linhas", [])
        if r.get("item") and str(r["item"]).strip()
    ]
    local_rows = [row_from_lot(l, cat) for l in store.state()["lotes"]]
    actions = merge_three_way(local_rows, remote_rows, store.sync_base("estoque"), SYNC_CAMPOS)
    remote_by_id = {r["id"]: r for r in remote_rows}

    received = 0
    for row_id in actions["pull"] + actions["conflito_remoto"]:
        x = remote_by_id[row_id]
        ing_id = x.get("ingrediente_id") or match_ingredient(store, x["item"], catalog=cat)
        if not ing_id:
            continue
        if x["excluido"] == 1:
            op = {"id": str(uuid.uuid4()), "op": "lote.excluir", "args": {"id": row_id}, "t": now}
        else:
            op = {
                "id": str(uuid.uuid4()),
                "op": "lote.salvar",
                "t": now,
                "args": {
                    "lote": {
                        "id": row_id,
                        "ingrediente_id": ing_id,
                        "descricao": x["item"],
                        "quantidade": x["quantidade"] if x["quantidade"] is not None else 0.0,
                        "local": x.get("local") or "geladeira",
                        "validade": x["validade"] or None,
                        "aberto_em": x["aberto_em"] or None,
                        "preco_total": x["preco_total"],
                        "origem": "planilha",
                        "validade_origem": "usuario" if x["validade"] else "estimada",
                        "data_compra": today_br().isoformat(),
                    }
                },
            }
        apply_op_once(store, op)
        received += 1

    for row_id in actions["excluir_local"]:
        apply_op_once(
            store,
            {"id": str(uuid.uuid4()), "op": "lote.excluir", "args": {"id": row_id}, "t": now},
        )

    final_rows = [row_from_lot(l, cat) for l in store.state()["lotes"]]
    writer = client.get("gravar")
    if callable(writer):
        writer(final_rows, remote_raw.get("revisao"))
    store.save_sync_base(
        "estoque",
        [{"id": r["id"], "hash": fnv1a(canonical_row(r, SYNC_CAMPOS))} for r in final_rows],
    )
    apply_op(
        store,
        {"id": str(uuid.uuid4()), "op": "config.salvar", "args": {"chave": "ultima_sync", "valor": now}, "t": now},
    )
    pushed = len(actions["push"]) if callable(writer) else 0
    conflicts = len(actions["conflito_remoto"])
    conflict_note = f", {conflicts} conflitos (valeu a planilha)" if conflicts else ""
    return {
        "ok": True,
        "recebidos": received,
        "enviados": pushed,
        "conflitos": conflicts,
        "mensagem": f"Planilha sincronizada: {received} recebidos, {pushed} enviados{conflict_note}.",
    }


# ---------- Vision JSON validation (offline, R/visao.R::visao_validar parity) ----------


def validate_vision_json(
    text: str,
    mode: str = "rotulo",
    today: str | dt.date | None = None,
) -> dict[str, Any]:
    """Validate structured JSON output from a label or fridge reader against our date parser."""
    ref = today_br() if today is None else (
        today if isinstance(today, dt.date) else dt.date.fromisoformat(str(today)[:10])
    )
    m = re.search(r"(\{.*\})", str(text), flags=re.DOTALL)
    if not m:
        raise ValueError("a IA não devolveu JSON válido")
    try:
        parsed = json.loads(m.group(1))
    except json.JSONDecodeError as exc:
        raise ValueError("a IA não devolveu JSON válido") from exc
    if not isinstance(parsed, dict):
        raise ValueError("a IA não devolveu JSON válido")

    if mode == "geladeira":
        items = [it for it in (parsed.get("itens") or []) if isinstance(it, dict) and it.get("nome")]
        return {"itens": items}

    val_raw = parsed.get("validade")
    val_date: dt.date | None = None
    if val_raw:
        try:
            val_date = dt.date.fromisoformat(str(val_raw)[:10])
        except ValueError:
            val_date = None
    if val_date is not None:
        days = (val_date - ref).days
        if days < -365 or days > 5 * 365:
            val_date = None

    conf = min(0.9, float(parsed.get("confianca") if parsed.get("confianca") is not None else 0.7))
    trecho = parsed.get("trecho")
    if val_date is not None and trecho:
        checked = extract_dates(str(trecho), today=ref)
        if checked["validade"] == val_date.isoformat():
            conf = min(0.9, conf + 0.1)
        else:
            conf = min(conf, 0.6)

    return {
        "validade": val_date.isoformat() if val_date else None,
        "fabricacao": parsed.get("fabricacao"),
        "trecho": trecho,
        "produto": parsed.get("produto"),
        "quantidade": parsed.get("quantidade"),
        "unidade": parsed.get("unidade"),
        "confianca": round(conf, 2),
    }


# ---------- Lossless JPEG & PNG metadata removal (R/metadados.R parity) ----------

_EXIF_TAG_NAMES: dict[int, str] = {
    0x0112: "orientacao",
    0x010F: "fabricante",
    0x0110: "modelo",
    0x0132: "data_hora",
    0x8825: "gps",
    0x8769: "exif_sub",
    0x0131: "software",
}


def _exif_summary(tiff: bytes) -> dict[str, Any]:
    if len(tiff) < 8:
        return {}
    endian = "<" if tiff[:2] == b"II" else ">" if tiff[:2] == b"MM" else None
    if endian is None:
        return {}
    ifd_offset = struct.unpack(f"{endian}I", tiff[4:8])[0]
    if ifd_offset + 2 > len(tiff):
        return {}
    count = struct.unpack(f"{endian}H", tiff[ifd_offset : ifd_offset + 2])[0]
    out: dict[str, Any] = {}
    for idx in range(count):
        pos = ifd_offset + 2 + idx * 12
        if pos + 12 > len(tiff):
            break
        tag = struct.unpack(f"{endian}H", tiff[pos : pos + 2])[0]
        if tag in _EXIF_TAG_NAMES:
            name = _EXIF_TAG_NAMES[tag]
            if tag == 0x0112:
                out[name] = struct.unpack(f"{endian}H", tiff[pos + 8 : pos + 10])[0]
            else:
                out[name] = True
    return out


def _minimal_orientation_exif(orientation: int) -> bytes:
    body = (
        b"Exif\x00\x00"
        b"MM\x00\x2a\x00\x00\x00\x08"
        b"\x00\x01"
        b"\x01\x12\x00\x03\x00\x00\x00\x01"
        + bytes([0, int(orientation), 0, 0])
        + b"\x00\x00\x00\x00"
    )
    return b"\xff\xe1" + struct.pack(">H", len(body) + 2) + body


def _jpeg_find_eoi_end(data: bytes, start: int) -> int:
    n = len(data)
    i = start
    while i < n - 1:
        if data[i] != 0xFF:
            i += 1
            continue
        while i < n - 1 and data[i + 1] == 0xFF:
            i += 1
        if i >= n - 1:
            break
        marker = data[i + 1]
        if marker == 0x00 or (0xD0 <= marker <= 0xD7):
            i += 2
            continue
        if marker == 0xD9:
            return i + 2
        if i + 4 <= n:
            seg_len = struct.unpack(">H", data[i + 2 : i + 4])[0]
            i = i + 2 + seg_len
        else:
            break
    return n


def _strip_jpeg(data: bytes, keep_orientation: bool = True, keep_icc: bool = True) -> dict[str, Any]:
    if len(data) < 4 or data[:2] != b"\xff\xd8":
        raise ValueError("não é um JPEG")
    n = len(data)
    kept: list[bytes] = [data[:2]]
    removed: list[str] = []
    info: dict[str, Any] = {}
    i = 2
    while i <= n - 4:
        if data[i] != 0xFF:
            raise ValueError(f"JPEG malformado perto do byte {i + 1}")
        marker = data[i + 1]
        if marker == 0xFF:
            i += 1
            continue
        if marker == 0xD9:
            kept.append(b"\xff\xd9")
            break
        seg_len = struct.unpack(">H", data[i + 2 : i + 4])[0]
        seg_end = i + 2 + seg_len
        seg = data[i:seg_end]
        sig = data[i + 4 : min(i + 16, n)]
        sig_ascii = "".join(chr(b) for b in sig if 0x20 <= b < 0x7F)

        if marker == 0xDA:  # SOS: image scan data untouched
            end = _jpeg_find_eoi_end(data, seg_end)
            kept.append(data[i:end])
            if end < n:
                removed.append(f"{n - end} bytes após o fim da imagem")
            break

        discard = False
        if marker == 0xE1:
            discard = True
            if sig.startswith(b"Exif"):
                summary = _exif_summary(data[i + 10 : seg_end])
                info.update(summary)
                if list(summary.keys()) != ["orientacao"]:
                    removed.append("Exif")
            else:
                removed.append("XMP" if "adobe" in sig_ascii.lower() else "APP1")
        elif marker == 0xE2:
            is_icc = sig.startswith(b"ICC_PROFILE")
            discard = not (is_icc and keep_icc)
            if discard:
                removed.append("ICC" if is_icc else f"APP2 {sig_ascii[:8]}")
        elif 0xE3 <= marker <= 0xEF:
            discard = True
            removed.append(f"APP{marker - 0xE0} {sig_ascii[:4]}")
        elif marker == 0xFE:
            discard = True
            removed.append("comentário")

        if not discard:
            kept.append(seg)
        i = seg_end

    output = b"".join(kept)
    orientation = info.get("orientacao")
    if keep_orientation and isinstance(orientation, int) and 2 <= orientation <= 8:
        if len(output) > 4 and output[2:4] == b"\xff\xe0":
            insert_pos = 4 + struct.unpack(">H", output[4:6])[0]
        else:
            insert_pos = 2
        output = output[:insert_pos] + _minimal_orientation_exif(orientation) + output[insert_pos:]

    return {"bytes": output, "removidos": list(dict.fromkeys(removed)), "info": info}


def _strip_png(data: bytes) -> dict[str, Any]:
    sig = b"\x89PNG\r\n\x1a\n"
    if not data.startswith(sig):
        raise ValueError("não é um PNG")
    kept: list[bytes] = [sig]
    removed: list[str] = []
    i = 8
    while i < len(data):
        chunk_len = struct.unpack(">I", data[i : i + 4])[0]
        chunk_type = data[i + 4 : i + 8].decode("latin1")
        end = i + 12 + chunk_len
        if chunk_type in ("tEXt", "zTXt", "iTXt", "eXIf", "tIME"):
            removed.append(chunk_type)
        else:
            kept.append(data[i:end])
        i = end
        if chunk_type == "IEND":
            break
    return {"bytes": b"".join(kept), "removidos": list(dict.fromkeys(removed)), "info": {}}


def inspect_jpeg_metadata(path: str | pathlib.Path) -> dict[str, Any]:
    """Read privacy-relevant Exif tags from a JPEG without modifying it."""
    data = pathlib.Path(path).read_bytes()
    if len(data) < 4 or data[:2] != b"\xff\xd8":
        return {}
    return _strip_jpeg(data)["info"]


def strip_image_metadata_bytes(data: bytes, keep_orientation: bool = True, keep_icc: bool = True) -> bytes:
    """Losslessly strip metadata from JPEG or PNG bytes in memory."""
    if data.startswith(b"\x89PNG"):
        return _strip_png(data)["bytes"]
    return _strip_jpeg(data, keep_orientation=keep_orientation, keep_icc=keep_icc)["bytes"]


def strip_image_metadata_file(
    paths: str | pathlib.Path | list[str | pathlib.Path],
    dest_dir: str | pathlib.Path | None = None,
    keep_orientation: bool = True,
    keep_icc: bool = True,
    recursive: bool = True,
) -> list[dict[str, Any]]:
    """Losslessly strip metadata from JPEG/PNG files or folders (atomic write)."""
    raw_list = [paths] if isinstance(paths, (str, pathlib.Path)) else list(paths)
    files: list[pathlib.Path] = []
    for item in raw_list:
        p = pathlib.Path(item)
        if p.is_dir():
            glob_iter = p.rglob("*") if recursive else p.glob("*")
            files.extend(sorted(f for f in glob_iter if f.suffix.lower() in (".jpg", ".jpeg", ".png")))
        else:
            files.append(p)

    out_dir = pathlib.Path(dest_dir) if dest_dir else None
    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)

    results: list[dict[str, Any]] = []
    for f in files:
        raw = f.read_bytes()
        try:
            res = _strip_png(raw) if f.suffix.lower() == ".png" else _strip_jpeg(raw, keep_orientation, keep_icc)
        except Exception as exc:
            results.append(
                {"arquivo": str(f), "antes": len(raw), "depois": None, "gps": None, "removidos": f"ERRO: {exc}"}
            )
            continue
        target = (out_dir / f.name) if out_dir is not None else f
        tmp = target.with_suffix(target.suffix + ".tmp")
        tmp.write_bytes(res["bytes"])
        tmp.replace(target)
        results.append(
            {
                "arquivo": str(f),
                "antes": len(raw),
                "depois": len(res["bytes"]),
                "gps": bool(res["info"].get("gps")),
                "removidos": ", ".join(res["removidos"]),
            }
        )
    return results


def create_sample_photo(dest_path: str | pathlib.Path, orientation: int = 6) -> pathlib.Path:
    """Write a synthetic JPEG containing fake GPS and camera metadata for offline testing."""
    target = pathlib.Path(dest_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(build_synthetic_jpeg_with_gps(orientation=orientation))
    return target


# ---------- JSON snapshot export/import ----------


def export_state_json(store: MemoryStore | SQLiteStore, output_path: str | pathlib.Path) -> pathlib.Path:
    """Export current household state and synthetic store offers to a JSON file."""
    payload = {
        "estado": state_for_client(store),
        "ofertas": [o.to_dict() for o in store.store_offers()],
        "exportado_em": _utc_now_iso(),
    }
    target = pathlib.Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return target


def import_state_json(store: MemoryStore | SQLiteStore, input_path: str | pathlib.Path) -> dict[str, int]:
    """Import lots and shopping items from a JSON snapshot into `store`."""
    data = json.loads(pathlib.Path(input_path).read_text(encoding="utf-8"))
    state = data.get("estado", data)
    now = _utc_now_iso()
    lots_imported = 0
    items_imported = 0
    for lot in state.get("lotes", []):
        apply_op_once(
            store,
            {"id": f"imp-lot-{lot['id']}", "op": "lote.salvar", "t": now, "args": {"lote": lot}},
        )
        lots_imported += 1
    for item in state.get("compras", []):
        apply_op_once(
            store,
            {"id": f"imp-shop-{item['id']}", "op": "compras.salvar", "t": now, "args": {"item": item}},
        )
        items_imported += 1
    return {"lotes": lots_imported, "compras": items_imported}
