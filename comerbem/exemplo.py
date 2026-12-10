"""Pre-loaded example household ("showcase"): what a fresh install starts with.

``showcase_operations(today)`` = the core synthetic household (fixtures) plus items from the
expanded catalog (variants that count as their base item), nutrition goals, a shopping list
that mixes staples and produce (so the store split has something to show) and an optimized
weekly plan saved in the same shape the web app creates. Every operation has a fixed id, so
applying it twice is a no-op (``apply_op_once``).

``ensure_example(store)`` loads it once on a fresh database and records that in the meta
table, so "Apagar tudo" (tudo.apagar) does not bring it back.
"""

from __future__ import annotations

import datetime as dt
from functools import lru_cache
from typing import Any

from comerbem.fixtures import synthetic_household_operations
from comerbem.meals import (
    GOAL_PRESETS,
    build_default_week_slots,
    goals_to_constraints,
    load_catalog,
    optimize_weekly_plan,
)
from comerbem.normalize import add_days, today_br

META_KEY = "exemplo"

# (id, ingredient, qty (base unit), place, days to expiry or None, price, description)
EXTRA_LOTS: list[tuple[str, str, float, str, int | None, float | None, str]] = [
    ("exp_01", "file_de_corvina_congelado", 800, "freezer", 90, 38.40, "Filé de corvina congelado"),
    ("exp_02", "iogurte_grego_natural", 500, "geladeira", 12, 14.90, "Iogurte grego natural"),
    ("exp_03", "queijo_coalho", 400, "geladeira", 20, 22.00, "Queijo coalho"),
    ("exp_04", "mandioca_congelada", 1000, "freezer", 150, 12.90, "Mandioca congelada"),
    ("exp_05", "feijao_carioca", 1000, "despensa", 240, 8.20, "Feijão carioca tipo 1"),
    ("exp_06", "patinho_moido", 500, "geladeira", 1, 24.90, "Patinho moído (conta como carne moída)"),
    ("exp_07", "banana_prata_organica", 700, "fruteira", 3, 9.80, "Banana-prata orgânica"),
    ("exp_08", "tomate", 800, "fruteira", 4, 7.20, "Tomate"),
    ("exp_09", "cebola", 1000, "despensa", 25, 5.90, "Cebola"),
    ("exp_10", "ovo_caipira", 12, "geladeira", 18, 16.90, "Ovos caipiras"),
    ("exp_11", "arroz_parboilizado", 1000, "despensa", 300, 6.90, "Arroz parboilizado"),
    ("exp_12", "couve", 200, "geladeira", 2, 3.50, "Couve-manteiga"),
    ("exp_13", "abobora", 1200, "despensa", 20, 8.40, "Abóbora cabotiá"),
    ("exp_14", "peito_de_frango_congelado", 1000, "freezer", 120, 21.90, "Peito de frango congelado"),
]

# (id, ingredient, qty, unit) — staples + produce: the split across stores pays off.
SHOPPING: list[tuple[str, str, float | None, str | None]] = [
    ("exc_01", "arroz_branco", 5000, "g"), ("exc_02", "feijao_preto", 1000, "g"), ("exc_03", "oleo_soja", 900, "ml"),
    ("exc_04", "leite_uht", 6000, "ml"), ("exc_05", "macarrao_espaguete", 1000, "g"), ("exc_06", "cafe_po", None, None),
    ("exc_07", "tomate", 1000, "g"), ("exc_08", "batata", 2000, "g"), ("exc_09", "alface", 300, "g"),
    ("exc_10", "banana_prata", 1000, "g"), ("exc_11", "cenoura", 500, "g"), ("exc_12", "limao", 500, "g"),
]


# A month of history (so XP, streaks and achievements have something to show): on most days two
# fresh items are bought and cooked the same evening (used in time -> XP); two small discards.
HISTORY_ITEMS: list[tuple[str, float, float]] = [
    ("peito_frango", 500, 12.90), ("tomate", 400, 3.60), ("abobrinha", 300, 2.70), ("carne_moida", 500, 19.90),
    ("brocolis", 300, 5.50), ("cenoura", 400, 2.40), ("batata", 600, 3.30), ("ovo", 6, 5.40),
    ("alface", 200, 3.00), ("mamao", 800, 6.40),
]
HISTORY_DAYS = 27
HISTORY_OFF = {22, 15, 9}  # days ago without cooking (the streaks restart)
HISTORY_DISCARDS = {19: ("alface", 150, 2.25), 4: ("mamao", 400, 3.20)}


def _history_ops(today_iso: str) -> list[dict[str, Any]]:
    ops: list[dict[str, Any]] = []
    k = 0
    for ago in range(HISTORY_DAYS, 0, -1):
        day = add_days(today_iso, -ago)
        bought, cooked = f"{day}T15:00:00.000Z", f"{day}T22:30:00.000Z"
        if ago not in HISTORY_OFF:
            for j in range(2):
                ing, qty, price = HISTORY_ITEMS[k % len(HISTORY_ITEMS)]
                k += 1
                lot_id = f"hist_{ago:02d}_{j}"
                validade = add_days(day, 5)
                ops.append({"id": f"exemplo_hist_{ago:02d}_{j}_e", "op": "lote.salvar", "t": bought, "args": {"lote": {
                    "id": lot_id, "ingrediente_id": ing, "descricao": None, "quantidade": qty, "local": "geladeira",
                    "validade": validade, "validade_origem": "rotulo", "preco_total": price, "data_compra": day,
                    "origem": "exemplo"}}})
                ops.append({"id": f"exemplo_hist_{ago:02d}_{j}_b", "op": "lote.baixar", "t": cooked, "args": {
                    "id": lot_id, "quantidade": qty, "tipo": "consumo", "motivo": None, "validade_efetiva": validade,
                    "refeicao_id": f"hist_refeicao_{day}"}})
        if ago in HISTORY_DISCARDS:
            ing, qty, price = HISTORY_DISCARDS[ago]
            lot_id = f"hist_{ago:02d}_d"
            ops.append({"id": f"exemplo_hist_{ago:02d}_d_e", "op": "lote.salvar", "t": f"{add_days(day, -6)}T15:00:00.000Z",
                        "args": {"lote": {"id": lot_id, "ingrediente_id": ing, "descricao": None, "quantidade": qty,
                                          "local": "geladeira", "validade": add_days(day, -1), "validade_origem": "rotulo",
                                          "preco_total": price, "data_compra": add_days(day, -6), "origem": "exemplo"}}})
            ops.append({"id": f"exemplo_hist_{ago:02d}_d_b", "op": "lote.baixar", "t": f"{day}T20:00:00.000Z", "args": {
                "id": lot_id, "quantidade": qty, "tipo": "descarte", "motivo": "estragou", "validade_efetiva": add_days(day, -1)}})
    ops.sort(key=lambda op: (op["t"], op["id"]))
    return ops


def _op(seq: int, op: str, t: str, args: dict[str, Any]) -> dict[str, Any]:
    return {"id": f"exemplo_op_{seq:03d}", "op": op, "t": t, "args": args}


@lru_cache(maxsize=4)
def _showcase(today_iso: str) -> tuple[dict[str, Any], ...]:
    from comerbem.storage import MemoryStore, apply_ops_once

    catalog = load_catalog()
    known = {g["id"] for g in catalog["ingredientes"]}
    t = f"{today_iso}T12:00:00.000Z"
    ops: list[dict[str, Any]] = _history_ops(today_iso) + list(synthetic_household_operations(today_iso))
    seq = 1
    for lot_id, ing, qty, local, days, price, desc in EXTRA_LOTS:
        if ing not in known:
            raise KeyError(f"exemplo: ingrediente desconhecido {ing}")
        ops.append(_op(seq, "lote.salvar", t, {"lote": {
            "id": lot_id, "ingrediente_id": ing, "descricao": desc, "quantidade": qty, "local": local,
            "validade": add_days(today_iso, days) if days is not None else None,
            "validade_origem": "rotulo" if days is not None else "estimada",
            "preco_total": price, "data_compra": add_days(today_iso, -1), "origem": "exemplo"}}))
        seq += 1
    metas = {k: dict(v) for k, v in GOAL_PRESETS["equilibrado"].items()}
    for key, value in (("pessoas", 2), ("refeicoes", ["almoco", "jantar"]), ("metas", metas)):
        ops.append(_op(seq, "config.salvar", t, {"chave": key, "valor": value}))
        seq += 1
    for item_id, ing, qty, unit in SHOPPING:
        name = next(g["nome"] for g in catalog["ingredientes"] if g["id"] == ing)
        ops.append(_op(seq, "compras.salvar", t, {"item": {
            "id": item_id, "ingrediente_id": ing, "descricao": name, "quantidade": qty, "unidade": unit,
            "origem": "exemplo"}}))
        seq += 1

    store = MemoryStore(catalog)
    apply_ops_once(store, ops)
    slots = build_default_week_slots(today_iso)
    # a smaller search budget than the interactive default: the example only needs a good, valid plan
    plan = optimize_weekly_plan(store, 2, goals_to_constraints(metas), slots=slots, catalog=catalog, today=today_iso,
                                max_evaluations=12000)
    ops.append(_op(seq, "plano.salvar", t, {"plano": saved_plan(plan, slots, 2)}))
    return tuple(ops)


def saved_plan(result: dict[str, Any], slots: list[dict[str, Any]], people: int) -> dict[str, Any]:
    """Optimizer result -> the plan object stored by ``plano.salvar`` (same shape as web/js/plano.js)."""
    by_slot = {entry["slot"]: entry for entry in result["plano"]}
    return {
        "id": f"plano_{slots[0]['data']}",
        "inicio": slots[0]["data"],
        "fim": slots[-1]["data"],
        "metodo": result.get("metodo", "otimizado"),
        "pessoas": people,
        "status": result.get("status"),
        "metas_violadas": [v["mensagem"] for v in result.get("violacoes", [])],
        "totais": result.get("totais"),
        "diagnostico": result.get("diagnostico"),
        "avisos": result.get("avisos", []),
        "refeicoes": [
            {
                "id": s["id"], "data": s["data"], "refeicao": s["refeicao"],
                "receita_id": by_slot.get(s["id"], {}).get("receita"), "status": "planejado",
                "componentes": by_slot.get(s["id"], {}).get("componentes") or None,
                "usa": [u["lote"] for u in by_slot.get(s["id"], {}).get("uso", [])],
            }
            for s in slots
        ],
        "compras": [{"id": k, "q": round(v)} for k, v in result.get("compras", {}).items()],
    }


def showcase_operations(today_iso: str | None = None) -> list[dict[str, Any]]:
    """Deterministic operations for the pre-loaded example (cached per day)."""
    return list(_showcase(today_iso or today_br().isoformat()))


def has_household_data(store: Any) -> bool:
    state = store.state()
    return bool(state.get("lotes") or state.get("movimentos") or state.get("compras") or state.get("plano"))


def ensure_example(store: Any, today_iso: str | None = None) -> int:
    """Load the example once on a fresh database. Returns the number of operations applied.

    Never touches a database that already has household data, and never re-loads after the
    user cleared everything (the meta marker stays).
    """
    from comerbem.storage import apply_ops_once

    if store.get_meta(META_KEY) is not None:
        return 0
    if has_household_data(store):
        store.set_meta(META_KEY, "dados_existentes")
        return 0
    applied = apply_ops_once(store, showcase_operations(today_iso))
    store.set_meta(META_KEY, f"carregado {dt.date.today().isoformat()}")
    return applied
