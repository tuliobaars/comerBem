"""Budget- & macro-constrained weekly optimizer: unit, scenario, property and exhaustive tests."""

from __future__ import annotations

import datetime as dt
import itertools
import json
import pathlib
import random
import socket
import statistics
import threading
import urllib.error
import urllib.request

import pytest

from comerbem.cli import EXIT_INFEASIBLE
from comerbem.cli import main as cli_main
from comerbem.fixtures import synthetic_household_operations, synthetic_store_offers
from comerbem.i18n import MESSAGES, resolve_lang, t
from comerbem.meals import (
    _PlanModel,
    _better,
    _build_meal_options,
    _collect_plan_lots,
    build_default_week_slots,
    cost_recipe,
    format_optimized_plan,
    ingredient_unit_prices,
    load_catalog,
    optimize_weekly_plan,
    plan_request,
)
from comerbem.models import PLAN_MACROS, PlanConstraints
from comerbem.receipts import format_preview, parse_receipt_text
from comerbem.server import create_server
from comerbem.storage import MemoryStore, apply_op_once, dispatch_message

HOJE = "2026-11-11"
REPO = pathlib.Path(__file__).resolve().parent.parent
FULL_CAT = load_catalog()
# Algorithmic properties are tested on the 23 curated core recipes (origem=nucleo): small enough
# for exhaustive checks and hand-derived expectations. The full catalog is used by CLI/HTTP tests.
CAT = {**FULL_CAT, "receitas": [r for r in FULL_CAT["receitas"] if r["origem"] == "nucleo"]}
OFFERS = synthetic_store_offers()


def _seeded_store() -> MemoryStore:
    store = MemoryStore()
    for op in synthetic_household_operations(HOJE):
        apply_op_once(store, op)
    return store


@pytest.fixture(scope="module")
def store() -> MemoryStore:
    return _seeded_store()


def _plan(store, constraints=None, **kwargs):
    kwargs.setdefault("today", HOJE)
    kwargs.setdefault("catalog", CAT)
    kwargs.setdefault("offers", OFFERS)
    return optimize_weekly_plan(store, people=kwargs.pop("people", 2), constraints=constraints, **kwargs)


_MACRO_CACHE: dict[str, tuple[float, ...]] = {}


def _component_macros(recipe_id: str) -> tuple[float, ...]:
    if recipe_id not in _MACRO_CACHE:
        per = cost_recipe(recipe_id, servings=1, catalog=CAT).nutrition_per_serving()
        _MACRO_CACHE[recipe_id] = tuple(per[n] for n in PLAN_MACROS)
    return _MACRO_CACHE[recipe_id]


def independent_check(result: dict, cons: PlanConstraints) -> list[str]:
    """Recompute nutrition from the catalog and verify every constraint/hard rule.

    Returns the list of violated soft constraints (codes); asserts hard rules directly.
    """
    plan = result["plano"]
    # hard rules
    mains = [e["receita"] for e in plan]
    for rid in set(filter(None, mains)):
        assert mains.count(rid) <= cons.max_repeticoes, rid
    if cons.sem_repetir_seguidas:
        for a, b in zip(mains, mains[1:]):
            assert a is None or a != b, (a, b)
    free = mains.count(None)
    # totals consistency
    assert result["totais"]["custo_compras"] == pytest.approx(sum(e["custo_compras"] for e in plan), abs=0.06)
    assert result["totais"]["refeicoes_livres"] == free
    assert sum(item["quantidade"] for item in result["lista_compras"]) == pytest.approx(
        sum(result["compras"].values()), abs=0.5
    )
    # independent nutrition per person per day
    per_day: dict[str, list[float]] = {}
    slots_per_day: dict[str, int] = {}
    free_days: set[str] = set()
    for e in plan:
        slots_per_day[e["data"]] = slots_per_day.get(e["data"], 0) + 1
        tot = per_day.setdefault(e["data"], [0.0] * len(PLAN_MACROS))
        if e["receita"] is None:
            free_days.add(e["data"])
            continue
        assert e["componentes"][0] == e["receita"]
        for comp in e["componentes"]:
            for k, v in enumerate(_component_macros(comp)):
                tot[k] += v
        for k, macro in enumerate(PLAN_MACROS):
            assert e[macro] == pytest.approx(sum(_component_macros(c)[k] for c in e["componentes"]), abs=0.1)
    full_size = max(slots_per_day.values())
    for row in result["dias"]:
        for k, macro in enumerate(PLAN_MACROS):
            assert row[macro] == pytest.approx(per_day[row["data"]][k], abs=0.2)
    violated = []
    if cons.orcamento is not None and result["totais"]["custo_compras"] > cons.orcamento + 0.01:
        violated.append("orcamento")
    for macro, period, lo, hi in cons.bounds():
        k = PLAN_MACROS.index(macro)
        if period == "semana":
            v = sum(d[k] for d in per_day.values())
            if lo is not None and v < lo - 0.1:
                violated.append(f"{macro}_semana_min")
            if hi is not None and v > hi + 0.1:
                violated.append(f"{macro}_semana_max")
            continue
        for day, tot in per_day.items():
            full = slots_per_day[day] == full_size and day not in free_days
            if lo is not None and full and tot[k] < lo - 0.1:
                violated.append(f"{macro}_dia_min")
            if hi is not None and tot[k] > hi + 0.1:
                violated.append(f"{macro}_dia_max")
    if free > cons.max_livres:
        violated.append("variedade")
    return sorted(set(violated))


# ---------------------------------------------------------------------------
# Constraint model, prices, meal options
# ---------------------------------------------------------------------------


def test_constraints_parsing_and_validation() -> None:
    c = PlanConstraints.from_dict(
        {"orcamento": "1.234,56", "proteina_dia_min": "80", "kcal_semana_max": 12000,
         "acompanhamentos": "arroz_branco", "sem_repetir_seguidas": "false", "max_livres": "1"}
    )
    assert c.orcamento == pytest.approx(1234.56)
    assert c.acompanhamentos == ("arroz_branco",) and c.sem_repetir_seguidas is False and c.max_livres == 1
    assert c.bounds() == [("proteina", "dia", 80.0, None), ("kcal", "semana", None, 12000.0)]
    assert PlanConstraints.from_dict({"acompanhamentos": ""}).acompanhamentos == ()
    assert PlanConstraints.from_dict(c.to_dict()) == c  # round-trip
    for bad, match in [
        ({"proteina_min": 80}, "desconhecida"),
        ({"kcal_dia_min": 2000, "kcal_dia_max": 1500}, "kcal_dia_min"),
        ({"orcamento": -1}, "negativo"),
        ({"gordura_semana_max": -5}, "negativos"),
        ({"max_repeticoes": 0}, "max_repeticoes"),
        ({"orcamento": "muito"}, "inválido"),
        ({"tipos": []}, "tipo"),
    ]:
        with pytest.raises(ValueError, match=match):
            PlanConstraints.from_dict(bad)


def test_every_ingredient_gets_a_price_with_honest_source(store) -> None:
    prices = ingredient_unit_prices(CAT, OFFERS, store)
    assert set(prices) == {g["id"] for g in CAT["ingredientes"]}
    assert {src for _, src in prices.values()} <= {"oferta", "historico", "categoria", "global"}
    # offer price = best normalized unit value (arroz 5 kg at Atacado Sul)
    best_arroz = min(o.preco / (o.quantidade * 1000) for o in OFFERS if o.ingrediente_id == "arroz_branco")
    assert prices["arroz_branco"] == (pytest.approx(best_arroz, rel=1e-4), "oferta")
    # alcatra has no offer: median of priced meats (g)
    meats = [p for ing, (p, src) in prices.items() if src in ("oferta", "historico")
             and next(g for g in CAT["ingredientes"] if g["id"] == ing)["categoria_id"] == "carnes"]
    assert prices["alcatra"] == (pytest.approx(statistics.median(meats)), "categoria")
    assert all(p > 0 for p, _ in prices.values())


def test_meal_options_pair_misturas_with_sides() -> None:
    opts = {o["id"]: o for o in _build_meal_options(CAT, PlanConstraints(), 2)}
    assert {o["tipo"] for o in opts.values()} == {"prato_unico", "mistura"}
    frango = opts["frango_grelhado"]
    assert frango["componentes"] == ["frango_grelhado", "arroz_branco", "feijao_carioca"]
    expected = [sum(_component_macros(c)[k] for c in frango["componentes"]) for k in range(len(PLAN_MACROS))]
    assert list(frango["macros"]) == pytest.approx(expected, abs=0.05)
    assert opts["nhoque_ao_sugo"]["componentes"] == ["nhoque_ao_sugo"]
    assert "sal" not in frango["lines"]  # basic pantry items are never bought
    alone = {o["id"]: o for o in _build_meal_options(CAT, PlanConstraints(acompanhamentos=()), 2)}
    assert alone["frango_grelhado"]["componentes"] == ["frango_grelhado"]
    four = {o["id"]: o for o in _build_meal_options(CAT, PlanConstraints(), 4)}
    assert four["frango_grelhado"]["lines"]["peito_frango"] == pytest.approx(2 * frango["lines"]["peito_frango"])
    with pytest.raises(ValueError, match="acompanhamento"):
        _build_meal_options(CAT, PlanConstraints(acompanhamentos=("nao_existe",)), 2)
    with pytest.raises(ValueError, match="tipo"):
        _build_meal_options(CAT, PlanConstraints(tipos=("sobremesa",)), 2)


# ---------------------------------------------------------------------------
# Scenarios: feasible, tight budget, high protein, infeasible
# ---------------------------------------------------------------------------


def test_feasible_plan_meets_every_constraint(store) -> None:
    cons = PlanConstraints(orcamento=120, kcal_dia_min=1200, kcal_dia_max=1900, proteina_dia_min=70)
    result = _plan(store, cons)
    assert result["status"] == "ok" and result["violacoes"] == []
    assert result["metodo"] == "otimizado"
    assert independent_check(result, cons) == []
    assert len(result["plano"]) == 14
    assert result["totais"]["custo_compras"] <= 120
    assert all(1200 <= d["kcal"] <= 1900 and d["proteina"] >= 70 for d in result["dias"])
    # backwards-compatible keys of the greedy planner
    assert {"plano", "compras", "sobras", "metodo"} <= set(result)
    assert result["plano"][0]["slot"] == f"{HOJE}:almoco"
    assert result["diagnostico"] == {"comprovado": [], "sugestoes": []}
    json.dumps(result)


def test_fefo_priority_uses_expiring_stock_first(store) -> None:
    result = _plan(store)
    first_day = [e for e in result["plano"] if e["data"] == HOJE]
    used_lots = {u["lote"] for e in first_day for u in e["uso"]}
    # peito de frango (lot_06) and tainha (lot_13) both expire tomorrow
    assert {"lot_06", "lot_13"} <= used_lots
    assert result["totais"]["usam_estoque"] >= 10
    # Raising the FEFO weight never lowers the urgency rescued (property over weights)
    urgencies = [
        _plan(store, PlanConstraints(peso_urgencia=w))["totais"]["urgencia"] for w in (0.0, 15.0, 60.0)
    ]
    assert urgencies == sorted(urgencies)


def test_expired_stock_is_ignored() -> None:
    st = _seeded_store()
    result = _plan(st, today="2026-11-20")  # tainha/frango expired on the 12th
    used = {u["lote"] for e in result["plano"] for u in e["uso"]}
    assert "lot_06" not in used and "lot_13" not in used


def test_tight_budget_is_respected_and_monotone(store) -> None:
    unconstrained = _plan(store, objective="custo")
    floor = unconstrained["totais"]["custo_compras"]
    costs = []
    for budget in (floor + 40, floor + 15, floor + 1):
        cons = PlanConstraints(orcamento=budget, proteina_dia_min=40)
        result = _plan(store, cons)
        assert result["status"] == "ok", result["mensagens"]
        assert result["totais"]["custo_compras"] <= budget + 1e-6
        assert independent_check(result, cons) == []
        costs.append(result["totais"]["custo_compras"])
    assert costs[-1] <= costs[0] + 1e-6


def test_budget_too_small_reports_cheapest_alternative(store) -> None:
    cons = PlanConstraints(orcamento=10)
    result = _plan(store, cons)
    assert result["status"] == "inviavel"
    assert [v["codigo"] for v in result["violacoes"]] == ["orcamento"]
    assert independent_check(result, cons) == ["orcamento"]
    diag = result["diagnostico"]
    # the suggestion never exceeds the cost of the plan actually shown
    assert diag["custo_minimo_com_metas"] <= result["totais"]["custo_compras"] + 1e-6
    assert any("Aumente o orçamento" in s for s in diag["sugestoes"])


def test_budget_below_provable_lower_bound() -> None:
    empty = MemoryStore()  # no stock: everything must be bought
    result = _plan(empty, PlanConstraints(orcamento=1))
    assert result["status"] == "inviavel"
    proof = next(p for p in result["diagnostico"]["comprovado"] if p["codigo"] == "orcamento")
    assert proof["obtido"] > 1
    assert proof["obtido"] <= result["totais"]["custo_compras"] + 1e-6  # it is a lower bound


def test_high_protein_plan(store) -> None:
    base = _plan(store)
    cons = PlanConstraints(proteina_dia_min=90)
    result = _plan(store, cons)
    assert result["status"] == "ok", result["mensagens"]
    assert independent_check(result, cons) == []
    assert min(d["proteina"] for d in result["dias"]) >= 90
    mean = lambda r: statistics.mean(d["proteina"] for d in r["dias"])  # noqa: E731
    assert mean(result) > mean(base)


def test_combinatorial_infeasibility_is_reported_but_not_claimed_as_proven(store) -> None:
    """>= 95 g protein/day: the best pair without frango/tainha/strogonoff is bife + berbigão
    (92.1 g), so each of 7 days needs one of those 3 recipes, but 3 x 2 repeats = 6 slots.
    Relaxation bounds cannot see this pairing argument: the optimizer must say 'inviavel'
    without listing a (false) proof for protein."""
    cons = PlanConstraints(proteina_dia_min=95)
    result = _plan(store, cons)
    assert result["status"] == "inviavel"
    assert {v["codigo"] for v in result["violacoes"]} == {"proteina_dia_min"}
    assert "proteina_dia_min" not in {p["codigo"] for p in result["diagnostico"]["comprovado"]}
    assert independent_check(result, cons) == ["proteina_dia_min"]
    assert result["diagnostico"]["faixas"]["proteina"]["possivel_por_dia"][1] >= 95
    relaxed = _plan(store, PlanConstraints(proteina_dia_min=95, max_repeticoes=3))
    assert relaxed["status"] == "ok"  # the suggested direction (more repeats) resolves it


@pytest.mark.parametrize(
    ("constraints", "proven"),
    [
        ({"proteina_dia_min": 300}, "proteina_dia_min"),  # single-day bound
        ({"proteina_dia_min": 110, "orcamento": 60}, "proteina_dia_min"),  # aggregate bound (repeat cap)
        ({"kcal_dia_max": 500}, "kcal_dia_max"),
        ({"kcal_semana_min": 20000}, "kcal_semana_min"),
        ({"gordura_semana_max": 50}, "gordura_semana_max"),
        ({"max_repeticoes": 1}, "variedade"),
    ],
)
def test_infeasible_constraints_are_proven(store, constraints, proven) -> None:
    cons = PlanConstraints.from_dict(constraints)
    result = _plan(store, cons, max_evaluations=8000)
    assert result["status"] == "inviavel"
    assert result["violacoes"], "an infeasible plan must list its violations"
    assert proven in {p["codigo"] for p in result["diagnostico"]["comprovado"]}
    assert result["diagnostico"]["sugestoes"]
    assert sorted({v["codigo"] for v in result["violacoes"]}) == independent_check(result, cons)
    assert result["mensagens"][0] == t("plan.status.inviavel", "pt")


def test_repeat_cap_shortage_leaves_reported_free_slots(store) -> None:
    result = _plan(store, PlanConstraints(max_repeticoes=1))
    assert result["totais"]["refeicoes_livres"] == 3  # 11 recipes for 14 meals
    assert result["violacoes"][0]["codigo"] == "variedade"
    assert any("max_repeticoes para 2" in s for s in result["diagnostico"]["sugestoes"])
    ok = _plan(store, PlanConstraints(max_repeticoes=1, max_livres=3))
    assert ok["status"] == "ok" and ok["totais"]["refeicoes_livres"] == 3


def test_free_slots_exempt_days_from_daily_minimum(store) -> None:
    cons = PlanConstraints(max_livres=2, kcal_dia_min=1300)
    result = _plan(store, cons)
    assert result["status"] == "ok", result["mensagens"]
    assert independent_check(result, cons) == []
    assert all(row["kcal"] >= 1300 for row in result["dias"] if row["completo"])
    # a day containing a free slot is not "complete" and therefore exempt from the minimum
    free_days = {e["data"] for e in result["plano"] if e["receita"] is None}
    assert all(not row["completo"] for row in result["dias"] if row["data"] in free_days)


def test_partial_first_day_is_exempt_and_warned(store) -> None:
    slots = [s for s in build_default_week_slots(HOJE, days=3) if s["id"] != f"{HOJE}:almoco"]
    cons = PlanConstraints(kcal_dia_min=1200)
    result = _plan(store, cons, slots=slots)
    first = result["dias"][0]
    assert first["completo"] is False and first["refeicoes"] == 1
    assert result["status"] == "ok"  # the 1-meal day cannot reach 1200 and is not required to
    assert any("2026-11-11" in w for w in result["avisos"])


def test_weekly_bounds_reach_exact_optimum(store) -> None:
    # Exact max weekly kcal with fat <= 300 g and cap 2 is 9624.3 (exhaustive count enumeration)
    opts = _build_meal_options(CAT, PlanConstraints(), 2)
    kcal = [o["macros"][0] for o in opts]
    fat = [o["macros"][3] for o in opts]
    best = max(
        sum(c * k for c, k in zip(counts, kcal))
        for counts in itertools.product(range(3), repeat=len(opts))
        if sum(counts) == 14 and sum(c * f for c, f in zip(counts, fat)) <= 300
    )
    cons = PlanConstraints(kcal_semana_min=round(best - 30), gordura_semana_max=300)
    result = _plan(store, cons)
    assert result["status"] == "ok", result["mensagens"]
    assert independent_check(result, cons) == []


def test_determinism(store) -> None:
    cons = PlanConstraints(orcamento=90, proteina_dia_min=75, kcal_dia_max=1800)
    a = _plan(store, cons)
    b = _plan(store, cons)
    assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def test_invalid_arguments(store) -> None:
    for kwargs, match in [
        ({"people": 0}, "pessoas"),
        ({"days": 0}, "dias"),
        ({"objective": "sabor"}, "objetivo"),
        ({"slots": [{"id": "x", "data": "31/02/2026"}]}, "Invalid isoformat|invalid"),
        ({"slots": []}, "slots"),
    ]:
        with pytest.raises(ValueError, match=match):
            _plan(store, **kwargs)


# ---------------------------------------------------------------------------
# Property tests (seeded, stdlib only)
# ---------------------------------------------------------------------------


def _random_constraints(rng: random.Random) -> PlanConstraints | None:
    data = {
        "orcamento": rng.choice([None, None, 30, 60, 90, 150]),
        "max_repeticoes": rng.choice([1, 2, 2, 3]),
        "max_livres": rng.choice([0, 0, 1, 2]),
        "sem_repetir_seguidas": rng.random() < 0.8,
        "peso_urgencia": rng.choice([0, 15, 40]),
        "acompanhamentos": rng.choice([("arroz_branco", "feijao_carioca"), ("arroz_branco",), ()]),
    }
    for macro, (lo_choices, hi_choices) in {
        "kcal": ([800, 1100, 1400], [1500, 1800, 2200]),
        "proteina": ([40, 70, 100], [120, 160]),
        "carbo": ([60, 120], [180, 260]),
        "gordura": ([20, 35], [60, 90]),
    }.items():
        if rng.random() < 0.35:
            data[f"{macro}_dia_min"] = rng.choice(lo_choices)
        if rng.random() < 0.25:
            data[f"{macro}_dia_max"] = rng.choice(hi_choices)
    if rng.random() < 0.2:
        data["kcal_semana_min"] = rng.choice([6000, 9000])
    try:
        return PlanConstraints.from_dict(data)
    except ValueError:
        return None


def test_property_random_constraints_invariants(store) -> None:
    rng = random.Random(7)
    checked = statuses = 0
    seen = set()
    while checked < 18:
        cons = _random_constraints(rng)
        if cons is None:
            continue
        people = rng.choice([1, 2, 4])
        days = rng.choice([3, 5, 7])
        meals = rng.choice([["almoco", "jantar"], ["jantar"], ["almoco", "jantar", "lanche"]])
        result = _plan(store, cons, people=people, days=days, meals=meals, max_evaluations=5000)
        checked += 1
        seen.add(result["status"])
        assert len(result["plano"]) == days * len(meals)
        # status ok <=> no violations, and reported violations == independent recomputation
        reported = sorted({v["codigo"] for v in result["violacoes"]})
        assert reported == independent_check(result, cons)
        assert (result["status"] == "ok") == (reported == [])
        if result["status"] == "inviavel":
            assert len(result["mensagens"]) >= 2
        statuses += result["status"] == "ok"
        # stock is never over-consumed
        used: dict[str, float] = {}
        for e in result["plano"]:
            for u in e["uso"]:
                used[u["lote"]] = used.get(u["lote"], 0.0) + u["q"]
        lots = {l["id"]: l for l in store.state()["lotes"]}
        for lot_id, q in used.items():
            assert q <= float(lots[lot_id]["quantidade"]) + 1e-6
    assert seen == {"ok", "inviavel"}  # the generator exercises both outcomes


def test_exhaustive_small_horizons_never_miss_feasible_or_optimum(store) -> None:
    """4-slot horizons: compare with brute force over every assignment (~20k each)."""
    rng = random.Random(11)
    ref = dt.date.fromisoformat(HOJE)
    slots = build_default_week_slots(ref, days=2)
    prices = ingredient_unit_prices(CAT, OFFERS, store)
    lots = _collect_plan_lots(store, CAT, ref, prices)
    compared = 0
    while compared < 6:
        cons = PlanConstraints.from_dict({
            "orcamento": rng.choice([None, 15, 25, 40]),
            "kcal_dia_min": rng.choice([None, 900, 1200, 1400]),
            "kcal_dia_max": rng.choice([None, 1500, 1700]),
            "proteina_dia_min": rng.choice([None, 60, 90, 110]),
            "gordura_dia_max": rng.choice([None, 50, 70]),
            "max_repeticoes": rng.choice([1, 2]),
        })
        opts = _build_meal_options(CAT, cons, 2)
        model = _PlanModel(slots, opts, lots, prices, cons)
        best = None
        for assign in itertools.product(range(len(opts)), repeat=len(slots)):
            assign = list(assign)
            if any(assign.count(o) > cons.max_repeticoes for o in set(assign)) or not model.consecutive_ok(assign):
                continue
            score = model.score(assign)
            if _better(score, best):
                best = score
        result = _plan(store, cons, slots=slots, diagnose=False)
        index = {o["id"]: k for k, o in enumerate(opts)}
        got = _PlanModel(slots, opts, lots, prices, cons).score([index[e["receita"]] for e in result["plano"]])
        assert (got[0] <= 1e-6) == (best[0] <= 1e-6), cons  # never misses a feasible plan
        if best[0] <= 1e-6:
            assert got[1] <= best[1] + max(0.01, 0.01 * abs(best[1])), (cons, got, best)
        compared += 1


# ---------------------------------------------------------------------------
# Language toggle (EN / PT-BR)
# ---------------------------------------------------------------------------


def test_language_resolution(monkeypatch) -> None:
    assert resolve_lang("pt-BR") == "pt" and resolve_lang("en_US") == "en" and resolve_lang("EN") == "en"
    monkeypatch.setenv("COMERBEM_LANG", "en")
    assert resolve_lang(None) == "en"
    monkeypatch.delenv("COMERBEM_LANG")
    assert resolve_lang(None) == "pt"
    with pytest.raises(ValueError):
        resolve_lang("fr")


def test_message_catalog_is_complete_and_formats() -> None:
    import string

    for key, entry in MESSAGES.items():
        assert set(entry) == {"pt", "en"}, key
        fields = [{f for _, f, _, _ in string.Formatter().parse(entry[lang]) if f} for lang in ("pt", "en")]
        assert fields[0] == fields[1], f"{key}: placeholders differ between languages"


def test_plan_and_receipt_output_in_english(store) -> None:
    result = _plan(store, PlanConstraints(proteina_dia_min=300), lang="en", max_evaluations=6000)
    assert result["idioma"] == "en"
    assert result["mensagens"][0] == "No plan meets every constraint; showing the closest one."
    assert any("protein" in m and "Impossible" in m for m in result["mensagens"])
    report = format_optimized_plan(result)
    assert "lunch" in report and "Per day (per person):" in report and "almoço" not in report
    pt = format_optimized_plan(_plan(store, lang="pt"))
    assert "almoço" in pt and "Por dia (por pessoa):" in pt

    parsed = parse_receipt_text("iogurte natural 170g val 01/11\nleite 3x1L", today=HOJE, lang="en")
    assert "already past its expiry date" in parsed.itens[0].avisos
    assert any(a.startswith("generic term") for a in parsed.itens[1].avisos)
    assert "items ready to import" in format_preview(parsed)


# ---------------------------------------------------------------------------
# CLI, quickstart, HTTP API & dispatcher
# ---------------------------------------------------------------------------


def test_cli_plan_flags_json_exit_codes_and_greedy_compat(tmp_path, capsys) -> None:
    db = str(tmp_path / "plan.db")
    assert cli_main(["--db", db, "seed-demo", "--hoje", HOJE]) == 0
    capsys.readouterr()

    assert cli_main(["--db", db, "plan", "--pessoas", "2", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["metodo"] == "guloso"  # v1 unchanged

    assert cli_main(["--db", db, "plan", "--hoje", HOJE, "--orcamento", "120,00", "--proteina-min", "70",
                     "--kcal-max", "1900", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["metodo"] == "otimizado" and data["status"] == "ok"
    assert data["restricoes"]["orcamento"] == 120.0 and data["restricoes"]["kcal_dia_max"] == 1900.0

    code = cli_main(["--db", db, "--lang", "en", "plan", "--hoje", HOJE, "--proteina-min", "300"])
    out = capsys.readouterr().out
    assert code == EXIT_INFEASIBLE
    assert "Impossible" in out and "lunch" in out

    assert cli_main(["--db", db, "plan", "--hoje", HOJE, "--otimizar", "--dias", "2",
                     "--refeicoes", "jantar", "--acompanhamentos=", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert len(data["plano"]) == 2 and data["restricoes"]["acompanhamentos"] == []

    assert cli_main(["--db", db, "plan", "--hoje", HOJE, "--kcal-min", "2000", "--kcal-max", "1000"]) == 1
    assert "kcal_dia_min" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        cli_main(["--db", db, "plan", "--orcamento", "caro"])


def test_cli_language_toggle_for_existing_commands(tmp_path, capsys, monkeypatch) -> None:
    db = str(tmp_path / "lang.db")
    assert cli_main(["--db", db, "--lang", "en", "seed-demo", "--hoje", HOJE]) == 0
    assert capsys.readouterr().out.startswith("Synthetic data loaded")
    monkeypatch.setenv("COMERBEM_LANG", "en")
    assert cli_main(["--db", db, "compare"]) == 0
    assert "Cheapest store: Atacado Sul" in capsys.readouterr().out
    assert cli_main(["--db", db, "--lang", "pt", "compare"]) == 0  # flag beats env
    assert "Mercado mais barato: Atacado Sul" in capsys.readouterr().out


def test_quickstart_prepares_everything_and_is_idempotent(tmp_path, capsys) -> None:
    db = tmp_path / "qs.db"
    html = tmp_path / "app.html"
    args = ["--db", str(db), "quickstart", "--hoje", HOJE, "--html", str(html), "--sem-servidor"]
    assert cli_main(args) == 0
    out = capsys.readouterr().out
    for step in ("[1/5]", "[2/5]", "[3/5]", "[4/5]", "[5/5]"):
        assert step in out
    from comerbem.exemplo import showcase_operations

    n_ops = len(showcase_operations(HOJE))  # pre-loaded example: a month of history + stock, goals, list, plan
    assert f": {n_ops} operações" in out and "Atacado Sul" in out and "(ok)" in out
    assert db.exists() and html.stat().st_size > 10_000
    assert cli_main(["--lang", "en"] + args) == 0
    out = capsys.readouterr().out
    assert "0 demo operations applied (28 lots in stock)" in out


def test_quickstart_reports_busy_port(tmp_path, capsys) -> None:
    blocker = socket.socket()
    blocker.bind(("127.0.0.1", 0))
    blocker.listen(1)
    port = blocker.getsockname()[1]
    try:
        code = cli_main(["--db", str(tmp_path / "p.db"), "quickstart", "--hoje", HOJE,
                         "--html", str(tmp_path / "p.html"), "--port", str(port)])
    finally:
        blocker.close()
    assert code == 1
    assert f"--port {port + 1}" in capsys.readouterr().err


def test_http_plan_endpoint_and_dispatcher(tmp_path) -> None:
    srv = create_server(db_path=tmp_path / "api.db", host="127.0.0.1", port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"

    def _post(path: str, payload: dict) -> tuple[int, dict]:
        req = urllib.request.Request(f"{base}{path}", data=json.dumps(payload).encode(), method="POST",
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())

    try:
        assert _post("/api/fixtures/load", {"hoje": HOJE})[0] == 200
        status, greedy = _post("/api/plan/weekly", {"pessoas": 2})
        assert status == 200 and greedy["plano"]["metodo"] == "guloso"

        status, body = _post("/api/plan/weekly", {"pessoas": 2, "hoje": HOJE, "idioma": "en",
                                                  "restricoes": {"orcamento": "100", "proteina_dia_min": 70}})
        assert status == 200 and body["plano"]["status"] == "ok"
        assert body["plano"]["mensagens"][0] == "Feasible plan: all constraints met."

        status, body = _post("/api/plan/weekly", {"hoje": HOJE, "restricoes": {"proteina_dia_min": 300}})
        assert status == 200 and body["plano"]["status"] == "inviavel"  # infeasible is an answer, not an error

        status, body = _post("/api/plan/weekly", {"hoje": HOJE, "metodo": "otimizado", "dias": 2,
                                                  "refeicoes": "jantar", "objetivo": "custo"})
        assert status == 200 and len(body["plano"]["plano"]) == 2 and body["plano"]["objetivo"] == "custo"

        for bad in ({"restricoes": {"proteina_min": 1}}, {"metodo": "milp"}, {"restricoes": [1]}):
            status, err = _post("/api/plan/weekly", bad)
            assert status == 400 and err["ok"] is False

        with urllib.request.urlopen(f"{base}/api/bootstrap", timeout=10) as resp:
            assert json.loads(resp.read())["capacidades"]["otimizador"] is True
    finally:
        srv.shutdown()
        srv.server_close()
        srv.store.close()

    mem = _seeded_store()
    resp = dispatch_message(mem, {"op": "plano.otimizar", "args": {"hoje": HOJE, "restricoes": {"orcamento": 100}}})
    assert resp["ok"] is True and resp["resultado"]["metodo"] == "otimizado"
    assert plan_request(mem, {"pessoas": 2})["metodo"] == "guloso"


# ---------------------------------------------------------------------------
# README language toggle
# ---------------------------------------------------------------------------


def test_readmes_are_linked_and_only_document_real_commands() -> None:
    import re

    from comerbem.cli import build_parser

    en = (REPO / "README.md").read_text(encoding="utf-8")
    pt = (REPO / "README.pt-BR.md").read_text(encoding="utf-8")
    assert "README.pt-BR.md" in en.split("\n\n")[1] or "README.pt-BR.md" in en[:400]
    assert "README.md" in pt[:400]
    subparsers = next(a for a in build_parser()._actions if a.dest == "command")
    commands = set(subparsers.choices)
    pattern = re.compile(r"python3 -m comerbem(?: --(?:db|lang) \S+)* ([a-z-]+)")
    documented_en = set(pattern.findall(en))
    documented_pt = set(pattern.findall(pt))
    assert documented_en and documented_en <= commands
    assert documented_pt == documented_en  # both languages document the same commands
    assert "quickstart" in documented_en
