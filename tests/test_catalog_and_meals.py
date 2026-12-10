"""Port of test-catalogo.R and test-planejador.R + meal costing & macro tests."""

from __future__ import annotations

import json
import pathlib

import pytest

from comerbem.fixtures import synthetic_household_operations, synthetic_store_offers
from comerbem.meals import (
    cost_recipe,
    load_catalog,
    match_ingredient,
    match_ingredient_ranked,
    plan_greedy_fefo,
    plan_weekly_for_store,
    rank_recipes_by_stock_and_cost,
)
from comerbem.normalize import convert_to_base, effective_expiry, normalize_term
from comerbem.storage import MemoryStore, apply_op_once

FIXTURES = pathlib.Path(__file__).resolve().parent / "fixtures"
GOLDEN_PLANNER = json.loads((FIXTURES / "golden_planner.json").read_text(encoding="utf-8"))


def test_every_recipe_line_converts_to_base_unit() -> None:
    cat = load_catalog()
    count = 0
    for recipe in cat["receitas"]:
        for line in recipe["ingredientes"]:
            val = convert_to_base(line["quantidade"], line["unidade"], line["ingrediente_id"], cat)
            assert val >= 0
            count += 1
    assert count >= 100


def test_normalized_synonyms_do_not_collide() -> None:
    cat = load_catalog()
    owner: dict[str, str] = {}
    for ing in cat["ingredientes"]:
        terms = [ing["nome"]] + [s.strip() for s in str(ing["sinonimos"]).split(";") if s.strip()]
        for term in dict.fromkeys(normalize_term(t) for t in terms):
            if not term:
                continue
            if term in owner:
                assert owner[term] == ing["id"]
            else:
                owner[term] = ing["id"]
    assert len(owner) >= len(cat["ingredientes"])


def test_portuguese_accent_normalization_matches_js() -> None:
    assert normalize_term("Feijão-fradinho") == "feijao fradinho"
    assert normalize_term("  Açaí (polpa) ") == "acai polpa"
    assert normalize_term("Pão de queijo congelado") == "pao de queijo congelado"


def test_santa_catarina_items_and_regional_synonyms() -> None:
    cat = load_catalog()
    ids = {ing["id"] for ing in cat["ingredientes"]}
    for item_id in (
        "tainha",
        "berbigao",
        "ostra",
        "marisco",
        "pinhao",
        "nata",
        "queijo_colonial",
        "cuca",
        "chimia",
        "melado",
    ):
        assert item_id in ids
    store = MemoryStore(cat)
    assert match_ingredient(store, "bergamota") == "tangerina"
    assert match_ingredient(store, "aipim") == "mandioca"
    assert match_ingredient(store, "AIPIM DESC. KG") == "mandioca"
    # OCR fuzzy single-letter typo ("FANCETA" -> "panceta")
    ranked = match_ingredient_ranked("FANCETA CORTE SUL KG", store=store, catalog=cat)
    assert ranked and ranked[0]["id"] == "panceta"


def test_effective_expiry_and_greedy_fefo_planner_golden() -> None:
    lots = []
    for raw_lot in GOLDEN_PLANNER["lotes"]:
        lot = dict(raw_lot)
        lot["validade_efetiva"] = effective_expiry(lot, GOLDEN_PLANNER["ingredientes"][lot["ingrediente"]])
        lots.append(lot)

    ve_by_id = {lot["id"]: lot["validade_efetiva"] for lot in lots}
    for lot_id, expected_date in GOLDEN_PLANNER["esperado"]["validade_efetiva"].items():
        assert ve_by_id[lot_id] == expected_date

    result = plan_greedy_fefo(lots, GOLDEN_PLANNER["receitas"], GOLDEN_PLANNER["slots"])
    got_recipes = [entry["receita"] for entry in result["plano"]]
    assert got_recipes == GOLDEN_PLANNER["esperado"]["plano"]
    assert result["compras"] == GOLDEN_PLANNER["esperado"]["compras"]
    assert result["metodo"] == "guloso"


def test_plan_weekly_for_store_with_synthetic_household() -> None:
    store = MemoryStore()
    for op in synthetic_household_operations("2026-11-11"):
        apply_op_once(store, op)
    plan = plan_weekly_for_store(store, people=2, today="2026-11-11")
    assert plan["metodo"] == "guloso"
    assert len(plan["plano"]) == 14
    scheduled = [p for p in plan["plano"] if p["receita"] is not None]
    assert len(scheduled) >= 2


def test_meal_costing_and_macro_metadata() -> None:
    cat = load_catalog()
    offers = synthetic_store_offers()
    breakdown = cost_recipe("nhoque_ao_sugo", servings=2, offers=offers, catalog=cat)
    assert breakdown.receita_id == "nhoque_ao_sugo"
    assert breakdown.servings == 2
    assert breakdown.total_cost > 0
    assert breakdown.cost_per_serving == pytest.approx(round(breakdown.total_cost / 2, 2))
    assert breakdown.kcal_per_serving > 150
    assert breakdown.proteina_per_serving > 5
    assert breakdown.carbo_per_serving > 20
    assert breakdown.priced_items >= 2

    # Scaling servings scales total cost & total macros linearly while keeping per-serving steady
    breakdown_4 = cost_recipe("nhoque_ao_sugo", servings=4, offers=offers, catalog=cat)
    assert breakdown_4.total_kcal == pytest.approx(breakdown.total_kcal * 2, rel=0.02)
    assert breakdown_4.cost_per_serving == pytest.approx(breakdown.cost_per_serving, abs=0.05)


def test_meal_costing_prefers_active_stock_unit_price() -> None:
    store = MemoryStore()
    for op in synthetic_household_operations("2026-11-11"):
        apply_op_once(store, op)
    offers = synthetic_store_offers()
    breakdown = cost_recipe("nhoque_ao_sugo", servings=2, offers=offers, store=store)
    sources = {item.ingrediente_id: item.unit_price_source for item in breakdown.ingredients}
    assert sources["nhoque"] == "stock"
    assert sources["molho_tomate"] == "stock"


def test_rank_recipes_by_stock_and_cost() -> None:
    store = MemoryStore()
    for op in synthetic_household_operations("2026-11-11"):
        apply_op_once(store, op)
    ranked = rank_recipes_by_stock_and_cost(store=store, offers=synthetic_store_offers(), servings=2)
    assert len(ranked) == len(load_catalog()["receitas"])
    # Top-ranked recipes should have strong stock coverage
    assert ranked[0]["coverage"] > 0
    assert ranked[0]["kcal_per_serving"] > 0
