"""Comprehensive unit/pack price normalization and multi-store basket comparison tests."""

from __future__ import annotations

import pytest

from comerbem.fixtures import SYNTHETIC_STORES, synthetic_default_basket, synthetic_store_offers
from comerbem.meals import load_catalog
from comerbem.models import BasketItem, StoreOffer
from comerbem.pricing import (
    estimate_lot_unit_price,
    normalize_pack_price,
    normalize_unit_price,
    rank_offers_by_unit_value,
)
from comerbem.stores import compare_basket, compare_ingredient_prices, find_cheapest_store


def test_normalize_unit_price_across_mass_volume_count() -> None:
    cat = load_catalog()
    p_g = normalize_unit_price(12.50, 500, "g", ingredient_id="nhoque", catalog=cat)
    assert p_g.base_unit == "g"
    assert p_g.display_unit == "kg"
    assert p_g.price_per_display_unit == pytest.approx(25.00)

    p_kg = normalize_unit_price(25.00, 1.0, "kg", ingredient_id="nhoque", catalog=cat)
    assert p_kg.price_per_base_unit == pytest.approx(p_g.price_per_base_unit)

    p_ml = normalize_unit_price(4.50, 500, "ml", ingredient_id="leite_uht", catalog=cat)
    assert p_ml.display_unit == "L"
    assert p_ml.price_per_display_unit == pytest.approx(9.00)

    p_dz = normalize_unit_price(12.00, 1, "dz", ingredient_id="ovo", catalog=cat)
    assert p_dz.base_unit == "un"
    assert p_dz.base_quantity == pytest.approx(12.0)
    assert p_dz.price_per_display_unit == pytest.approx(1.00)


def test_normalize_pack_price_multipacks() -> None:
    single = normalize_pack_price(4.20, "240 g")
    multipack = normalize_pack_price(10.50, "3x240g")
    assert multipack.base_quantity == pytest.approx(720.0)
    assert multipack.price_per_display_unit < single.price_per_display_unit
    assert multipack.price_per_display_unit == pytest.approx(14.58)

    drinks = normalize_pack_price(21.00, "6 x 350 ml")
    assert drinks.base_quantity == pytest.approx(2100.0)
    assert drinks.display_unit == "L"
    assert drinks.price_per_display_unit == pytest.approx(10.00)

    with pytest.raises(ValueError):
        normalize_pack_price(10.0, "pacote generico")
    with pytest.raises(ValueError):
        normalize_unit_price(-1.0, 500, "g")
    with pytest.raises(ValueError):
        normalize_unit_price(5.0, 0, "g")


def test_rank_offers_by_unit_value_handles_different_pack_sizes() -> None:
    cat = load_catalog()
    offers = synthetic_store_offers()
    ranked = compare_ingredient_prices("molho_tomate", offers, catalog=cat)
    assert len(ranked) >= 4
    assert ranked[0].is_best_value is True
    assert ranked[0].rank == 1
    assert ranked[0].savings_vs_max_pct > 0
    # Verify monotonic non-decreasing unit price
    unit_prices = [r.normalized.price_per_base_unit for r in ranked]
    assert unit_prices == sorted(unit_prices)

    # Incompatible units raise ValueError
    mixed = [
        StoreOffer("m1", "Mercado Norte", "arroz_branco", "Arroz 1kg", "1 kg", 1, "kg", 6.0),
        StoreOffer("m2", "Super Centro", "leite_uht", "Leite 1L", "1 L", 1, "l", 5.0),
    ]
    with pytest.raises(ValueError, match="incompatíveis"):
        rank_offers_by_unit_value(mixed)


def test_compare_basket_synthetic_stores_staples_vs_produce() -> None:
    cat = load_catalog()
    offers = synthetic_store_offers()

    # Staples-heavy basket should be cheapest at Atacado Sul
    staples = synthetic_default_basket()
    report = compare_basket(staples, offers, cat)
    assert report.cheapest_store == "Atacado Sul"
    assert report.cheapest_total is not None and report.cheapest_total > 0
    assert report.potential_savings > 0
    assert {s.loja for s in report.stores} == set(SYNTHETIC_STORES)
    assert all(s.matched_count == len(staples) for s in report.stores)
    assert report.stores[0].loja == "Atacado Sul"
    assert report.stores[0].total_pack_cost <= report.stores[-1].total_pack_cost

    # Produce-heavy basket should be cheapest at Feira Exemplo
    produce = [
        BasketItem("tomate", 2.0, "kg"),
        BasketItem("batata", 2.0, "kg"),
        BasketItem("cebola", 1.0, "kg"),
        BasketItem("alface", 600.0, "g"),
        BasketItem("banana_prata", 2.0, "kg"),
        BasketItem("tainha", 1.0, "kg"),
    ]
    produce_report = compare_basket(produce, offers, cat)
    assert produce_report.cheapest_store == "Feira Exemplo"
    best = find_cheapest_store(produce, offers, cat)
    assert best is not None and best.loja == "Feira Exemplo"
    assert best.savings_vs_most_expensive > 0


def test_compare_basket_handles_partial_coverage_and_lot_unit_price() -> None:
    cat = load_catalog()
    offers = [
        StoreOffer("o1", "Mercado Norte", "arroz_branco", "Arroz 1kg", "1 kg", 1, "kg", 6.50),
        StoreOffer("o2", "Mercado Norte", "feijao_preto", "Feijão 1kg", "1 kg", 1, "kg", 8.50),
        StoreOffer("o3", "Super Centro", "arroz_branco", "Arroz 1kg", "1 kg", 1, "kg", 5.90),
    ]
    basket = [
        BasketItem("arroz_branco", 1.0, "kg"),
        BasketItem("feijao_preto", 1.0, "kg"),
    ]
    report = compare_basket(basket, offers, cat)
    # Complete-coverage store ranks ahead of partial-coverage store
    assert report.stores[0].loja == "Mercado Norte"
    assert report.stores[0].matched_count == 2
    assert report.stores[1].loja == "Super Centro"
    assert report.stores[1].missing_items == ["feijao_preto"]

    lot_price = estimate_lot_unit_price(
        {"ingrediente_id": "panceta", "quantidade": 282, "quantidade_inicial": 482, "preco_total": 14.89},
        cat,
    )
    assert lot_price is not None
    assert lot_price.display_unit == "kg"
    assert lot_price.price_per_display_unit == pytest.approx(30.89, abs=0.05)
