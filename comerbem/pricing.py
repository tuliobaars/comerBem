"""Unit/weight/volume price normalization and unit-value ranking."""

from __future__ import annotations

import statistics
from typing import Any

from comerbem.models import NormalizedPrice, StoreOffer, UnitValueRank
from comerbem.normalize import (
    canonical_unit_code,
    catalog_index,
    convert_to_base,
    parse_pack_size,
)

_DISPLAY_SCALE: dict[str, tuple[str, float]] = {
    "g": ("kg", 1000.0),
    "ml": ("L", 1000.0),
    "un": ("un", 1.0),
}

_SIMPLE_FACTORS: dict[str, tuple[str, float]] = {
    "g": ("g", 1.0),
    "kg": ("g", 1000.0),
    "ml": ("ml", 1.0),
    "l": ("ml", 1000.0),
    "un": ("un", 1.0),
    "dz": ("un", 12.0),
}


def normalize_unit_price(
    price: float,
    quantity: float,
    unit: str,
    ingredient_id: str | None = None,
    catalog: dict[str, Any] | None = None,
    pack_label: str = "",
) -> NormalizedPrice:
    """Normalize a price into canonical base unit (g/ml/un) and display unit (kg/L/un)."""
    if price < 0:
        raise ValueError("preço não pode ser negativo")
    if quantity <= 0:
        raise ValueError("quantidade deve ser positiva")

    unit_code = canonical_unit_code(unit)
    base_unit: str
    base_qty: float

    if ingredient_id and catalog is not None:
        ing_map = catalog_index(catalog).ing
        if ingredient_id in ing_map:
            base_unit = ing_map[ingredient_id]["unidade_base"]
            base_qty = convert_to_base(quantity, unit_code, ingredient_id, catalog)
        elif unit_code in _SIMPLE_FACTORS:
            base_unit, factor = _SIMPLE_FACTORS[unit_code]
            base_qty = float(quantity) * factor
        else:
            raise ValueError(f"unidade desconhecida: {unit}")
    elif unit_code in _SIMPLE_FACTORS:
        base_unit, factor = _SIMPLE_FACTORS[unit_code]
        base_qty = float(quantity) * factor
    else:
        raise ValueError(f"unidade desconhecida sem catálogo: {unit}")

    if base_qty <= 0:
        raise ValueError(f"conversão resultou em quantidade base nula para {unit}")

    display_unit, scale = _DISPLAY_SCALE[base_unit]
    price_per_base = float(price) / base_qty
    price_per_display = price_per_base * scale

    return NormalizedPrice(
        total_price=round(float(price), 2),
        base_quantity=round(base_qty, 6),
        base_unit=base_unit,
        price_per_base_unit=round(price_per_base, 6),
        display_unit=display_unit,
        price_per_display_unit=round(price_per_display, 2),
        pack_label=pack_label or f"{quantity:g} {unit_code}",
    )


def normalize_pack_price(
    price: float,
    pack_text: str,
    ingredient_id: str | None = None,
    catalog: dict[str, Any] | None = None,
) -> NormalizedPrice:
    """Parse pack-size description ('2x500g', '6 x 350 ml', '1,5 kg') and compute unit price."""
    pack = parse_pack_size(pack_text)
    if pack is None:
        raise ValueError(f"não foi possível interpretar embalagem: {pack_text!r}")
    return normalize_unit_price(
        price=price,
        quantity=pack.base_quantity,
        unit=pack.base_unit,
        ingredient_id=ingredient_id,
        catalog=catalog,
        pack_label=pack.raw_text,
    )


def normalize_offer(
    offer: StoreOffer,
    catalog: dict[str, Any] | None = None,
) -> NormalizedPrice:
    """Compute canonical normalized unit price for a StoreOffer."""
    pack = parse_pack_size(offer.embalagem)
    if pack is not None and (catalog is None or offer.unidade == pack.unit):
        return normalize_unit_price(
            price=offer.preco,
            quantity=pack.base_quantity,
            unit=pack.base_unit,
            ingredient_id=offer.ingrediente_id,
            catalog=catalog,
            pack_label=offer.embalagem,
        )
    return normalize_unit_price(
        price=offer.preco,
        quantity=offer.quantidade,
        unit=offer.unidade,
        ingredient_id=offer.ingrediente_id,
        catalog=catalog,
        pack_label=offer.embalagem,
    )


def rank_offers_by_unit_value(
    offers: list[StoreOffer],
    catalog: dict[str, Any] | None = None,
) -> list[UnitValueRank]:
    """Rank comparable offers from best to worst normalized unit value."""
    if not offers:
        return []
    pairs: list[tuple[StoreOffer, NormalizedPrice]] = [
        (offer, normalize_offer(offer, catalog=catalog)) for offer in offers
    ]
    base_units = {norm.base_unit for _, norm in pairs}
    if len(base_units) > 1:
        raise ValueError(
            f"ofertas incompatíveis para comparação direta de unidade: {sorted(base_units)}"
        )

    pairs.sort(
        key=lambda item: (
            item[1].price_per_base_unit,
            item[0].preco,
            item[0].loja,
            item[0].id,
        )
    )
    unit_prices = [norm.price_per_base_unit for _, norm in pairs]
    max_price = max(unit_prices)
    median_price = statistics.median(unit_prices)

    ranked: list[UnitValueRank] = []
    best_price = pairs[0][1].price_per_base_unit
    for idx, (offer, norm) in enumerate(pairs, start=1):
        sav_max = (
            round(((max_price - norm.price_per_base_unit) / max_price) * 100.0, 2)
            if max_price > 0
            else 0.0
        )
        sav_med = (
            round(((median_price - norm.price_per_base_unit) / median_price) * 100.0, 2)
            if median_price > 0
            else 0.0
        )
        ranked.append(
            UnitValueRank(
                rank=idx,
                offer=offer,
                normalized=norm,
                savings_vs_max_pct=sav_max,
                savings_vs_median_pct=sav_med,
                is_best_value=abs(norm.price_per_base_unit - best_price) < 1e-9,
            )
        )
    return ranked


def estimate_lot_unit_price(
    lot: dict[str, Any],
    catalog: dict[str, Any],
) -> NormalizedPrice | None:
    """Estimate normalized unit price of a household lot from its initial quantity and price."""
    preco = lot.get("preco_total")
    qty_init = lot.get("quantidade_inicial") or lot.get("quantidade")
    if preco is None or not qty_init or float(qty_init) <= 0:
        return None
    ing = catalog_index(catalog).ing.get(lot.get("ingrediente_id", ""))
    base_unit = ing["unidade_base"] if ing else "un"
    return normalize_unit_price(
        price=float(preco),
        quantity=float(qty_init),
        unit=base_unit,
        ingredient_id=lot.get("ingrediente_id"),
        catalog=catalog,
    )
