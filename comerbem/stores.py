"""Multi-store basket comparison and cheapest-store ranking (offline)."""

from __future__ import annotations

import itertools
import math
from typing import Any

from comerbem.models import (
    BasketItem,
    BasketLineQuote,
    SplitStoreList,
    StoreBasketSummary,
    StoreComparisonReport,
    StoreOffer,
    StoreSplitPlan,
    UnitValueRank,
)
from comerbem.normalize import convert_to_base
from comerbem.pricing import normalize_offer, rank_offers_by_unit_value


def compare_ingredient_prices(
    ingredient_id: str,
    offers: list[StoreOffer],
    catalog: dict[str, Any] | None = None,
) -> list[UnitValueRank]:
    """Compare all offers for a single ingredient ranked by normalized unit price."""
    matching = [o for o in offers if o.ingrediente_id == ingredient_id]
    return rank_offers_by_unit_value(matching, catalog=catalog)


def _best_quote(
    ingredient_id: str,
    ingredient_name: str,
    base_qty: float,
    base_unit: str,
    candidates: list[StoreOffer],
    catalog: dict[str, Any],
) -> BasketLineQuote:
    """The store's offer that minimizes total pack cost for the requested quantity."""
    offer, norm, packs = min(
        (
            (o, norm, max(1, math.ceil(base_qty / norm.base_quantity)))
            for o in candidates
            for norm in (normalize_offer(o, catalog=catalog),)
        ),
        key=lambda tup: (round(tup[2] * tup[0].preco, 2), tup[1].price_per_base_unit, tup[0].id),
    )
    return BasketLineQuote(
        ingrediente_id=ingredient_id,
        ingrediente_nome=ingredient_name,
        requested_base_qty=round(base_qty, 4),
        base_unit=base_unit,
        offer=offer,
        packs_needed=packs,
        pack_cost=round(packs * offer.preco, 2),
        proportional_cost=round(base_qty * norm.price_per_base_unit, 2),
        price_per_display_unit=norm.price_per_display_unit,
        display_unit=norm.display_unit,
    )


def compare_basket(
    basket_items: list[BasketItem],
    offers: list[StoreOffer],
    catalog: dict[str, Any],
) -> StoreComparisonReport:
    """Evaluate a shopping basket across every store and rank stores by coverage & cost.

    For each store and each requested basket item:
    - Picks the store's best unit-value offer for that ingredient.
    - Computes both pack cost (integer packs needed to satisfy requested quantity)
      and proportional cost (exact requested quantity * normalized unit price).
    - Ranks complete-coverage stores first by total pack cost, then partial-coverage stores.
    - Also reports the single cheapest store per item (reference lookup, not store-splitting).
    """
    ing_map = {g["id"]: g for g in catalog["ingredientes"]}
    stores_seen = sorted({o.loja for o in offers})

    # Pre-index offers by (store, ingredient_id)
    by_store_ing: dict[tuple[str, str], list[StoreOffer]] = {}
    by_ing: dict[str, list[StoreOffer]] = {}
    for offer in offers:
        by_store_ing.setdefault((offer.loja, offer.ingrediente_id), []).append(offer)
        by_ing.setdefault(offer.ingrediente_id, []).append(offer)

    # Precompute normalized requested quantities in base units
    normalized_basket: list[tuple[BasketItem, float, str, str]] = []
    for item in basket_items:
        ing = ing_map.get(item.ingrediente_id)
        if ing is None:
            raise KeyError(f"ingrediente desconhecido na cesta: {item.ingrediente_id}")
        base_qty = convert_to_base(item.quantidade, item.unidade, item.ingrediente_id, catalog)
        if base_qty <= 0:
            continue
        normalized_basket.append((item, base_qty, ing["unidade_base"], ing["nome"]))

    total_requested = len(normalized_basket)
    cheapest_per_item: dict[str, dict[str, Any]] = {}
    for item, base_qty, base_unit, ing_name in normalized_basket:
        ranked_all = rank_offers_by_unit_value(by_ing.get(item.ingrediente_id, []), catalog=catalog)
        if ranked_all:
            best = ranked_all[0]
            packs = max(1, math.ceil(base_qty / best.normalized.base_quantity))
            cheapest_per_item[item.ingrediente_id] = {
                "ingrediente_id": item.ingrediente_id,
                "ingrediente_nome": ing_name,
                "loja": best.offer.loja,
                "produto": best.offer.produto,
                "embalagem": best.offer.embalagem,
                "preco_embalagem": best.offer.preco,
                "packs_needed": packs,
                "pack_cost": round(packs * best.offer.preco, 2),
                "price_per_display_unit": best.normalized.price_per_display_unit,
                "display_unit": best.normalized.display_unit,
                "savings_vs_max_pct": best.savings_vs_max_pct,
            }

    summaries: list[StoreBasketSummary] = []
    for store_name in stores_seen:
        lines: list[BasketLineQuote] = []
        missing: list[str] = []
        total_pack = 0.0
        total_prop = 0.0

        for item, base_qty, base_unit, ing_name in normalized_basket:
            candidates = by_store_ing.get((store_name, item.ingrediente_id), [])
            if not candidates:
                missing.append(item.ingrediente_id)
                continue
            quote = _best_quote(item.ingrediente_id, ing_name, base_qty, base_unit, candidates, catalog)
            total_pack += quote.pack_cost
            total_prop += quote.proportional_cost
            lines.append(quote)

        matched = len(lines)
        coverage = round(matched / total_requested, 4) if total_requested > 0 else 0.0
        summaries.append(
            StoreBasketSummary(
                loja=store_name,
                total_pack_cost=round(total_pack, 2),
                total_proportional_cost=round(total_prop, 2),
                matched_count=matched,
                total_requested=total_requested,
                coverage_ratio=coverage,
                missing_items=missing,
                lines=lines,
            )
        )

    # Sort: highest coverage first, then lowest pack cost, then lowest proportional cost
    summaries.sort(
        key=lambda s: (
            -s.matched_count,
            s.total_pack_cost,
            s.total_proportional_cost,
            s.loja,
        )
    )

    comparable = [s for s in summaries if s.matched_count == total_requested and total_requested > 0]
    if not comparable:
        comparable = [s for s in summaries if s.matched_count > 0]

    max_cost = max((s.total_pack_cost for s in comparable), default=0.0)
    for idx, summary in enumerate(summaries, start=1):
        summary.rank = idx
        if summary in comparable and max_cost > 0:
            summary.savings_vs_most_expensive = round(max_cost - summary.total_pack_cost, 2)
        else:
            summary.savings_vs_most_expensive = 0.0

    cheapest_store = comparable[0].loja if comparable else None
    cheapest_total = comparable[0].total_pack_cost if comparable else None
    most_expensive = max(comparable, key=lambda s: s.total_pack_cost).loja if comparable else None
    potential_savings = (
        round(max_cost - cheapest_total, 2)
        if comparable and cheapest_total is not None
        else 0.0
    )

    return StoreComparisonReport(
        cheapest_store=cheapest_store,
        cheapest_total=cheapest_total,
        most_expensive_store=most_expensive,
        potential_savings=potential_savings,
        stores=summaries,
        cheapest_per_item=cheapest_per_item,
    )


def find_cheapest_store(
    basket_items: list[BasketItem],
    offers: list[StoreOffer],
    catalog: dict[str, Any],
) -> StoreBasketSummary | None:
    """Return the top-ranked (cheapest complete) store summary for the basket."""
    report = compare_basket(basket_items, offers, catalog)
    return report.stores[0] if report.stores and report.stores[0].matched_count > 0 else None


def split_basket(
    basket_items: list[BasketItem],
    offers: list[StoreOffer],
    catalog: dict[str, Any],
    max_stores: int = 2,
    trip_cost_brl: float = 0.0,
) -> StoreSplitPlan:
    """Cheapest way to buy `basket_items` visiting at most `max_stores` stores.

    Exact: enumerates every store subset of size <= max_stores (stores are few); given a
    subset, each item is bought where its pack cost is lowest, so subsets fully determine
    the optimum. Objective, lexicographic: (1) cover as many items as possible, (2) minimize
    pack cost + trip_cost_brl x stores actually visited, (3) fewer stores, (4) store names.
    Sub-lists are grouped by supermarket section in aisle order (categorias.csv `ordem`).
    """
    if int(max_stores) < 1:
        raise ValueError("max_stores deve ser >= 1")
    if trip_cost_brl is None or float(trip_cost_brl) < 0:
        raise ValueError("trip_cost_brl não pode ser negativo")
    max_stores = int(max_stores)
    trip = round(float(trip_cost_brl), 2)
    ing_map = {g["id"]: g for g in catalog["ingredientes"]}
    cat_map = {c["id"]: c for c in catalog.get("categorias", [])}

    by_store_ing: dict[tuple[str, str], list[StoreOffer]] = {}
    for offer in offers:
        by_store_ing.setdefault((offer.loja, offer.ingrediente_id), []).append(offer)
    stores = sorted({o.loja for o in offers})

    items: list[tuple[str, float, str, str]] = []  # (ingredient_id, base_qty, base_unit, name), merged per id
    merged: dict[str, float] = {}
    for item in basket_items:
        ing = ing_map.get(item.ingrediente_id)
        if ing is None:
            raise KeyError(f"ingrediente desconhecido na cesta: {item.ingrediente_id}")
        base_qty = convert_to_base(item.quantidade, item.unidade, item.ingrediente_id, catalog)
        if base_qty > 0:
            merged[item.ingrediente_id] = merged.get(item.ingrediente_id, 0.0) + base_qty
    for ing_id, qty in merged.items():
        items.append((ing_id, qty, ing_map[ing_id]["unidade_base"], ing_map[ing_id]["nome"]))

    # quotes[store][ingredient_id] = best line in that store (pack cost)
    quotes: dict[str, dict[str, BasketLineQuote]] = {s: {} for s in stores}
    for store in stores:
        for ing_id, qty, unit, name in items:
            cands = by_store_ing.get((store, ing_id))
            if cands:
                quotes[store][ing_id] = _best_quote(ing_id, name, qty, unit, cands, catalog)

    def evaluate(subset: tuple[str, ...]) -> tuple[tuple[Any, ...], dict[str, str], list[str]]:
        choice: dict[str, str] = {}
        missing: list[str] = []
        items_cost = 0.0
        for ing_id, _, _, _ in items:
            best = None
            for store in subset:  # subset is sorted: ties go to the alphabetically first store
                q = quotes[store].get(ing_id)
                if q is not None and (best is None or q.pack_cost < quotes[best][ing_id].pack_cost - 1e-9):
                    best = store
            if best is None:
                missing.append(ing_id)
            else:
                choice[ing_id] = best
                items_cost += quotes[best][ing_id].pack_cost
        used = sorted(set(choice.values()))
        total = round(items_cost + trip * len(used), 2)
        return (len(missing), total, len(used), tuple(used)), choice, missing

    best_key: tuple[Any, ...] | None = None
    best_choice: dict[str, str] = {}
    best_missing: list[str] = []
    evaluated = 0
    for k in range(1, min(max_stores, len(stores)) + 1):
        for subset in itertools.combinations(stores, k):
            evaluated += 1
            key, choice, missing = evaluate(subset)
            if best_key is None or key < best_key:
                best_key, best_choice, best_missing = key, choice, missing

    single_key: tuple[Any, ...] | None = None
    single_missing: list[str] = []
    single_store: str | None = None
    for store in stores:
        key, _, missing = evaluate((store,))
        if single_key is None or key < single_key:
            single_key, single_missing, single_store = key, missing, store

    section_order = {cid: (c.get("ordem", 99), c.get("secao_mercado", "Outros")) for cid, c in cat_map.items()}
    store_lists: list[SplitStoreList] = []
    for store in sorted(set(best_choice.values())):
        lines = [quotes[store][i] for i in merged if best_choice.get(i) == store]
        sections: dict[str, tuple[int, list[str]]] = {}
        for line in sorted(lines, key=lambda ln: (section_order.get(ing_map[ln.ingrediente_id]["categoria_id"], (99, ""))[0], ln.ingrediente_nome)):
            order, name = section_order.get(ing_map[line.ingrediente_id]["categoria_id"], (99, "Outros"))
            sections.setdefault(name, (order, []))[1].append(line.ingrediente_id)
        store_lists.append(
            SplitStoreList(
                loja=store,
                linhas=lines,
                secoes=[{"secao": name, "itens": ids} for name, (_, ids) in sorted(sections.items(), key=lambda kv: (kv[1][0], kv[0]))],
                subtotal=round(sum(line.pack_cost for line in lines), 2),
                custo_viagem=trip,
            )
        )
    store_lists.sort(key=lambda s: (-s.subtotal, s.loja))

    items_total = round(sum(s.subtotal for s in store_lists), 2)
    trips_total = round(trip * len(store_lists), 2)
    total = round(items_total + trips_total, 2)
    single_total = single_key[1] if single_key is not None and single_key[0] < len(items) else None
    comparable = single_key is not None and single_key[0] == len(best_missing)
    return StoreSplitPlan(
        max_stores=max_stores,
        trip_cost_brl=trip,
        lojas=store_lists,
        total_itens=items_total,
        custo_viagens=trips_total,
        total=total,
        itens_pedidos=len(items),
        itens_cobertos=len(items) - len(best_missing),
        itens_faltando=best_missing,
        melhor_loja_unica=single_store if single_total is not None else None,
        total_loja_unica=single_total,
        faltando_loja_unica=single_missing,
        economia_vs_loja_unica=round(single_total - total, 2) if comparable and single_total is not None else None,
        combinacoes_avaliadas=evaluated,
    )


def split_request(store: Any, body: dict[str, Any], catalog: dict[str, Any]) -> dict[str, Any]:
    """Split a basket from a JSON body (HTTP API / dispatcher).

    ``itens`` ([{ingrediente_id, quantidade, unidade}]) or, when absent, the store's pending
    shopping list (items without a quantity count as one pack; items without a catalog
    ingredient are returned under ``ignorados``). Accepts ``max_stores``/``max_lojas`` and
    ``trip_cost_brl``/``custo_viagem``.
    """
    if not isinstance(body, dict):
        raise ValueError("corpo da requisição deve ser um objeto JSON")
    max_stores = body.get("max_stores", body.get("max_lojas", 2))
    trip = body.get("trip_cost_brl", body.get("custo_viagem", 0.0))
    try:
        max_stores = int(max_stores)
        trip = float(str(trip).replace(",", ".")) if isinstance(trip, str) else float(trip)
    except (TypeError, ValueError) as exc:
        raise ValueError("max_stores e trip_cost_brl devem ser números") from exc
    ignored: list[str] = []
    raw_items = body.get("itens")
    if raw_items is not None:
        if not isinstance(raw_items, list):
            raise ValueError("'itens' deve ser uma lista")
        basket = [
            BasketItem(ingrediente_id=it["ingrediente_id"], quantidade=float(it["quantidade"]), unidade=it["unidade"])
            for it in raw_items
        ]
    else:
        basket, ignored = shopping_list_basket(store, catalog)
    if not basket:
        raise ValueError("nenhum item para dividir (lista de compras vazia)")
    plan = split_basket(basket, store.store_offers(), catalog, max_stores=max_stores, trip_cost_brl=trip)
    return {**plan.to_dict(), "ignorados": ignored}


def shopping_list_basket(store: Any, catalog: dict[str, Any]) -> tuple[list[BasketItem], list[str]]:
    """Pending shopping-list items as a basket, plus descriptions of items that cannot be priced.

    Items without a quantity count as one package (1 base unit -> the cheapest single pack).
    """
    units = {g["id"]: g["unidade_base"] for g in catalog["ingredientes"]}
    basket: list[BasketItem] = []
    ignored: list[str] = []
    for item in store.state().get("compras", []):
        if int(item.get("comprado") or 0) or int(item.get("excluido") or 0):
            continue
        ing_id = item.get("ingrediente_id")
        if not ing_id or ing_id not in units:
            ignored.append(item.get("descricao") or item["id"])
            continue
        qty = float(item.get("quantidade") or 0)
        unit = item.get("unidade")
        if qty <= 0 or not unit:
            qty, unit = 1.0, units[ing_id]
        basket.append(BasketItem(ingrediente_id=ing_id, quantidade=qty, unidade=unit))
    return basket, ignored
