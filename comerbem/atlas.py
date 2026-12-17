"""Deep-Time World Cuisine Atlas (300,000 BCE - 2026 CE) with Latin America & Brazil focus.

Pure Python 3.11+ stdlib module operating 100% offline over curated Public Domain and CC0
archaeobotanical, historical cookbook, and heirloom density datasets in ``comerbem/data/atlas/``.
"""

from __future__ import annotations

import datetime as dt
import heapq
import json
import math
import pathlib
from collections import defaultdict, deque
from functools import lru_cache
from typing import Any

from comerbem.meals import load_catalog, planning_id
from comerbem.normalize import effective_expiry, today_br, urgency_score

ATLAS_DATA_DIR = pathlib.Path(__file__).resolve().parent / "data" / "atlas"

HOP_FIDELITY_DECAY = 0.96
REVERSE_FIDELITY_FACTOR = 0.96
DIJKSTRA_HOP_PENALTY = 0.04

VALID_REGION_GROUPS = frozenset({"brazil", "latin_america", "africa", "europe", "asia", "middle_east"})
VALID_ORIGIN_WORLDS = frozenset({"new_world", "old_world", "cosmopolitan", "paleo_wild"})

VOLUME_TO_ML: dict[str, float] = {
    "ml": 1.0,
    "l": 1000.0,
    "tsp": 4.92892159375,
    "tbsp": 14.78676478125,
    "fl_oz": 29.5735295625,
    "cup": 236.5882365,
    "pint": 473.176473,
}

MASS_TO_G: dict[str, float] = {
    "g": 1.0,
    "kg": 1000.0,
    "oz": 28.349523125,
    "lb": 453.59237,
}

COUNT_UNITS: frozenset[str] = frozenset(
    {"piece", "clove", "sprig", "leaf", "pod", "pinch", "bunch", "stalk", "sheet", "whole"}
)

UNIT_ALIASES: dict[str, str] = {
    "milliliter": "ml",
    "milliliters": "ml",
    "millilitre": "ml",
    "millilitres": "ml",
    "liter": "l",
    "liters": "l",
    "litre": "l",
    "litres": "l",
    "teaspoon": "tsp",
    "teaspoons": "tsp",
    "tsps": "tsp",
    "tablespoon": "tbsp",
    "tablespoons": "tbsp",
    "tbsps": "tbsp",
    "floz": "fl_oz",
    "fl oz": "fl_oz",
    "fluid_oz": "fl_oz",
    "cups": "cup",
    "pints": "pint",
    "pt": "pint",
    "gram": "g",
    "grams": "g",
    "kilogram": "kg",
    "kilograms": "kg",
    "ounce": "oz",
    "ounces": "oz",
    "pound": "lb",
    "pounds": "lb",
    "lbs": "lb",
    "pieces": "piece",
    "cloves": "clove",
    "sprigs": "sprig",
    "leaves": "leaf",
    "pods": "pod",
    "pinches": "pinch",
    "bunches": "bunch",
    "stalks": "stalk",
    "sheets": "sheet",
}

CULINARY_FRACTIONS: tuple[tuple[float, str], ...] = (
    (0.0, ""),
    (0.125, "1/8"),
    (0.25, "1/4"),
    (1.0 / 3.0, "1/3"),
    (0.5, "1/2"),
    (2.0 / 3.0, "2/3"),
    (0.75, "3/4"),
    (1.0, "1"),
)


def _read_json(path: pathlib.Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


@lru_cache(maxsize=4)
def _load_atlas_cached(data_dir_str: str) -> dict[str, Any]:
    d = pathlib.Path(data_dir_str)
    return {
        "coastlines": _read_json(d / "coastlines_110m.json"),
        "epochs": _read_json(d / "epochs.json"),
        "pins": _read_json(d / "regions_pins.json"),
        "dishes": _read_json(d / "dishes_corpus.json"),
        "ingredients": _read_json(d / "ingredients_atlas.json"),
        "substitutions": _read_json(d / "substitutions_atlas.json"),
    }


def load_atlas(data_dir: pathlib.Path | str | None = None) -> dict[str, Any]:
    """Load the offline deep-time atlas corpus from JSON files."""
    resolved = str(pathlib.Path(data_dir).resolve()) if data_dir else str(ATLAS_DATA_DIR.resolve())
    return _load_atlas_cached(resolved)


def _indexes(bundle: dict[str, Any]) -> dict[str, Any]:
    epochs_by_id = {e["id"]: e for e in bundle["epochs"]}
    pins_by_id = {p["id"]: p for p in bundle["pins"]}
    ings_by_id = {i["id"]: i for i in bundle["ingredients"]}
    dishes_by_id = {d["id"]: d for d in bundle["dishes"]}
    dishes_by_pin: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for dish in bundle["dishes"]:
        dishes_by_pin[dish["pin_id"]].append(dish)
    return {
        "epochs_by_id": epochs_by_id,
        "pins_by_id": pins_by_id,
        "ings_by_id": ings_by_id,
        "dishes_by_id": dishes_by_id,
        "dishes_by_pin": dishes_by_pin,
    }


def validate_atlas_corpus(
    bundle: dict[str, Any] | None = None,
    catalog: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate structural integrity, deep-time span, counts, and catalog mappings."""
    data = bundle or load_atlas()
    cat = catalog or load_catalog()
    cat_ids = {ing["id"] for ing in cat["ingredientes"]}

    epochs = data.get("epochs", [])
    pins = data.get("pins", [])
    dishes = data.get("dishes", [])
    ings = data.get("ingredients", [])
    subs = data.get("substitutions", [])
    coast = data.get("coastlines", {})

    if len(epochs) != 9:
        raise ValueError(f"Expected 9 epochs, found {len(epochs)}")
    min_year = min(int(e["start_year"]) for e in epochs)
    max_year = max(int(e["end_year"]) for e in epochs)
    if min_year > -300000 or max_year < 2026:
        raise ValueError(f"Epoch span {min_year}..{max_year} does not cover -300000..2026")

    if len(pins) < 28:
        raise ValueError(f"Expected >= 28 pins, found {len(pins)}")
    if len(dishes) < 55:
        raise ValueError(f"Expected >= 55 dishes, found {len(dishes)}")
    if len(ings) < 180:
        raise ValueError(f"Expected >= 180 ingredients, found {len(ings)}")
    if len(subs) < 120:
        raise ValueError(f"Expected >= 120 substitutions, found {len(subs)}")
    if not coast.get("rings"):
        raise ValueError("Coastlines dataset contains no coordinate rings")

    epoch_ids = {e["id"] for e in epochs}
    pin_ids: set[str] = set()
    for p in pins:
        pid = p["id"]
        if pid in pin_ids:
            raise ValueError(f"Duplicate pin id: {pid}")
        pin_ids.add(pid)
        if p.get("epoch_id") not in epoch_ids:
            raise ValueError(f"Pin {pid} references unknown epoch_id {p.get('epoch_id')}")
        if p.get("region_group") not in VALID_REGION_GROUPS:
            raise ValueError(f"Pin {pid} has invalid region_group {p.get('region_group')}")
        lat, lon = float(p["lat"]), float(p["lon"])
        if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
            raise ValueError(f"Pin {pid} has invalid coordinates ({lat}, {lon})")

    ing_ids: set[str] = set()
    mapped_count = 0
    for ing in ings:
        iid = ing["id"]
        if iid in ing_ids:
            raise ValueError(f"Duplicate ingredient id: {iid}")
        ing_ids.add(iid)
        if ing.get("origin_world") not in VALID_ORIGIN_WORLDS:
            raise ValueError(f"Ingredient {iid} has invalid origin_world {ing.get('origin_world')}")
        cbid = ing.get("comerbem_id")
        if cbid is not None:
            if cbid not in cat_ids:
                raise ValueError(f"Ingredient {iid} maps to unknown comerbem_id '{cbid}'")
            mapped_count += 1

    dish_ids: set[str] = set()
    for d in dishes:
        did = d["id"]
        if did in dish_ids:
            raise ValueError(f"Duplicate dish id: {did}")
        dish_ids.add(did)
        if d.get("pin_id") not in pin_ids:
            raise ValueError(f"Dish {did} references unknown pin_id {d.get('pin_id')}")
        if d.get("epoch_id") not in epoch_ids:
            raise ValueError(f"Dish {did} references unknown epoch_id {d.get('epoch_id')}")
        for line in d.get("ingredients", []):
            if line["ingredient_id"] not in ing_ids:
                raise ValueError(f"Dish {did} references unknown ingredient {line['ingredient_id']}")

    sub_ids: set[str] = set()
    for s in subs:
        sid = s["id"]
        if sid in sub_ids:
            raise ValueError(f"Duplicate substitution id: {sid}")
        sub_ids.add(sid)
        if s["source_ingredient_id"] not in ing_ids or s["target_ingredient_id"] not in ing_ids:
            raise ValueError(f"Substitution {sid} references unknown ingredient")
        if float(s["ratio"]) <= 0:
            raise ValueError(f"Substitution {sid} has non-positive ratio")
        fid = float(s["fidelity_score"])
        if not (0.0 < fid <= 1.0):
            raise ValueError(f"Substitution {sid} has invalid fidelity_score {fid}")

    return {
        "ok": True,
        "epochs": len(epochs),
        "pins": len(pins),
        "dishes": len(dishes),
        "ingredients": len(ings),
        "substitutions": len(subs),
        "coastline_rings": len(coast["rings"]),
        "comerbem_mapped": mapped_count,
        "min_year": min_year,
        "max_year": max_year,
    }


def list_epochs(bundle: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Return the 9 chronological epochs from 300,000 BCE to 2026 CE."""
    data = bundle or load_atlas()
    return sorted(data["epochs"], key=lambda e: int(e["order"]))


def list_pins(
    epoch_id: str | None = None,
    region_group: str | None = None,
    focus_latam: bool = False,
    search: str | None = None,
    year: int | None = None,
    bundle: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Filter geographic culinary pins by epoch, region group, LatAm/Brazil focus, or search."""
    data = bundle or load_atlas()
    idx = _indexes(data)
    q = (search or "").strip().lower()
    out: list[dict[str, Any]] = []
    for pin in data["pins"]:
        if epoch_id and pin.get("epoch_id") != epoch_id:
            continue
        if region_group and pin.get("region_group") != region_group:
            continue
        if focus_latam and pin.get("region_group") not in ("brazil", "latin_america"):
            continue
        if year is not None:
            if not (int(pin["start_year"]) <= year <= int(pin["end_year"])):
                continue
        if q:
            hay = " ".join(
                [
                    pin.get("name", ""),
                    pin.get("region", ""),
                    pin.get("summary", ""),
                    " ".join(pin.get("staple_crops", ())),
                ]
            ).lower()
            if q not in hay:
                continue
        enriched = dict(pin)
        enriched["dishes_count"] = len(idx["dishes_by_pin"].get(pin["id"], ()))
        out.append(enriched)
    return out


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance between two WGS84 coordinates in kilometers."""
    r = 6371.0
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * (math.sin(dl / 2.0) ** 2)
    return 2.0 * r * math.asin(min(1.0, math.sqrt(a)))


def nearest_pins(
    lat: float,
    lon: float,
    epoch_id: str | None = None,
    region_group: str | None = None,
    focus_latam: bool = False,
    limit: int = 5,
    bundle: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Return the nearest culinary pins to `(lat, lon)` using Haversine tuning distance."""
    candidates = list_pins(
        epoch_id=epoch_id,
        region_group=region_group,
        focus_latam=focus_latam,
        bundle=bundle,
    )
    ranked: list[tuple[float, dict[str, Any]]] = []
    for pin in candidates:
        dist = haversine_km(lat, lon, float(pin["lat"]), float(pin["lon"]))
        item = dict(pin)
        item["distance_km"] = round(dist, 2)
        ranked.append((dist, item))
    ranked.sort(key=lambda pair: (pair[0], pair[1]["id"]))
    return [item for _, item in ranked[: max(1, limit)]]


# ---------------------------------------------------------------------------
# Substitution Graph Engine (Dijkstra & BFS with HOP_FIDELITY_DECAY = 0.96)
# ---------------------------------------------------------------------------


def _build_adjacency(
    ingredients_by_id: dict[str, dict[str, Any]],
    edges: list[dict[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    adj: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for edge in edges:
        src = edge["source_ingredient_id"]
        dst = edge["target_ingredient_id"]
        if src not in ingredients_by_id or dst not in ingredients_by_id:
            continue
        ratio = float(edge["ratio"])
        fid = float(edge["fidelity_score"])
        adj[src].append(
            {
                "edge_id": edge["id"],
                "source_id": src,
                "target_id": dst,
                "ratio": ratio,
                "ratio_basis": edge.get("ratio_basis", "mass"),
                "fidelity_score": fid,
                "flavor_notes": edge.get("flavor_notes", ""),
                "texture_notes": edge.get("texture_notes", ""),
                "culinary_adjustments": edge.get("culinary_adjustments", ""),
                "reversed_edge": False,
            }
        )
        if edge.get("bidirectional") and ratio > 0:
            inv_ratio = round(1.0 / ratio, 6)
            rev_fid = max(0.1, round(fid * REVERSE_FIDELITY_FACTOR, 4))
            adj[dst].append(
                {
                    "edge_id": f"{edge['id']}:rev",
                    "source_id": dst,
                    "target_id": src,
                    "ratio": inv_ratio,
                    "ratio_basis": edge.get("ratio_basis", "mass"),
                    "fidelity_score": rev_fid,
                    "flavor_notes": f"Reverse substitution: {edge.get('flavor_notes', '')}",
                    "texture_notes": edge.get("texture_notes", ""),
                    "culinary_adjustments": edge.get("culinary_adjustments", ""),
                    "reversed_edge": True,
                }
            )
    return adj


def _resolve_ingredient_id(key: str, ingredients_by_id: dict[str, dict[str, Any]]) -> str | None:
    if key in ingredients_by_id:
        return key
    low = key.strip().lower()
    for iid, ing in ingredients_by_id.items():
        if (
            low == iid.lower()
            or low == str(ing.get("slug", "")).lower()
            or low == str(ing.get("name", "")).lower()
            or low == str(ing.get("historical_name", "")).lower()
        ):
            return iid
    return None


def _matches_dietary(
    ing: dict[str, Any],
    required_dietary: tuple[str, ...] | list[str] = (),
    exclude_allergens: tuple[str, ...] | list[str] = (),
    *,
    modern_only: bool = False,
) -> bool:
    if modern_only and ing.get("is_historical"):
        return False
    flags = {str(f).lower() for f in ing.get("dietary_flags", ())}
    for req in required_dietary:
        if str(req).lower() not in flags:
            return False
    allergens = {str(a).lower() for a in ing.get("allergens", ())}
    for excl in exclude_allergens:
        if str(excl).lower() in allergens:
            return False
    return True


def _build_sub_path(
    source_id: str,
    arcs: tuple[dict[str, Any], ...],
    ings_by_id: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    src_ing = ings_by_id[source_id]
    dst_id = arcs[-1]["target_id"]
    dst_ing = ings_by_id[dst_id]

    compound_ratio = 1.0
    raw_fidelity = 1.0
    bases: set[str] = set()
    flavor_parts: list[str] = []
    texture_parts: list[str] = []
    adj_parts: list[str] = []
    steps: list[dict[str, Any]] = []

    for arc in arcs:
        s_ing = ings_by_id[arc["source_id"]]
        t_ing = ings_by_id[arc["target_id"]]
        steps.append(
            {
                "edge_id": arc["edge_id"],
                "source_id": arc["source_id"],
                "source_name": s_ing["name"],
                "target_id": arc["target_id"],
                "target_name": t_ing["name"],
                "ratio": arc["ratio"],
                "ratio_basis": arc["ratio_basis"],
                "fidelity_score": arc["fidelity_score"],
                "flavor_notes": arc["flavor_notes"],
                "texture_notes": arc["texture_notes"],
                "culinary_adjustments": arc["culinary_adjustments"],
                "reversed_edge": arc["reversed_edge"],
            }
        )
        compound_ratio *= arc["ratio"]
        raw_fidelity *= arc["fidelity_score"]
        bases.add(arc["ratio_basis"])
        if arc["flavor_notes"]:
            flavor_parts.append(arc["flavor_notes"])
        if arc["texture_notes"]:
            texture_parts.append(arc["texture_notes"])
        if arc["culinary_adjustments"]:
            adj_parts.append(arc["culinary_adjustments"])

    hops = len(steps)
    decayed = raw_fidelity * (HOP_FIDELITY_DECAY ** max(0, hops - 1))
    fidelity = max(0.01, min(1.0, decayed))
    ratio_basis = next(iter(bases)) if len(bases) == 1 else "mixed"

    return {
        "source_id": source_id,
        "source_name": src_ing["name"],
        "target_id": dst_id,
        "target_name": dst_ing["name"],
        "target_comerbem_id": dst_ing.get("comerbem_id"),
        "steps": steps,
        "compound_ratio": round(compound_ratio, 4),
        "ratio_basis": ratio_basis,
        "fidelity_score": round(fidelity, 4),
        "hops": hops,
        "target_is_historical": bool(dst_ing.get("is_historical")),
        "target_dietary_flags": list(dst_ing.get("dietary_flags", ())),
        "target_allergens": list(dst_ing.get("allergens", ())),
        "combined_flavor_notes": " -> ".join(dict.fromkeys(flavor_parts)),
        "combined_texture_notes": " -> ".join(dict.fromkeys(texture_parts)),
        "combined_adjustments": " | ".join(dict.fromkeys(adj_parts)),
    }


def find_substitutions(
    source_key: str,
    *,
    target_key: str | None = None,
    required_dietary: tuple[str, ...] | list[str] = (),
    exclude_allergens: tuple[str, ...] | list[str] = (),
    modern_only: bool = False,
    max_hops: int = 4,
    limit: int = 10,
    mode: str = "dijkstra",
    bundle: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Find best direct and multi-hop substitutions via Dijkstra or BFS."""
    data = bundle or load_atlas()
    ings_by_id = {i["id"]: i for i in data["ingredients"]}
    source_id = _resolve_ingredient_id(source_key, ings_by_id)
    if source_id is None or max_hops < 1:
        return []

    adj = _build_adjacency(ings_by_id, data["substitutions"])

    if mode == "bfs" and target_key is None:
        queue: deque[tuple[str, tuple[dict[str, Any], ...]]] = deque([(source_id, ())])
        visited_depth: dict[str, int] = {source_id: 0}
        discovered: dict[str, dict[str, Any]] = {}
        while queue:
            node_id, arcs = queue.popleft()
            depth = len(arcs)
            if depth >= max_hops:
                continue
            neighbors = sorted(adj.get(node_id, ()), key=lambda a: (-a["fidelity_score"], a["target_id"]))
            for arc in neighbors:
                nxt = arc["target_id"]
                next_depth = depth + 1
                if nxt in visited_depth and visited_depth[nxt] < next_depth:
                    continue
                new_arcs = arcs + (arc,)
                if nxt not in visited_depth:
                    visited_depth[nxt] = next_depth
                    queue.append((nxt, new_arcs))
                ing = ings_by_id[nxt]
                if _matches_dietary(ing, required_dietary, exclude_allergens, modern_only=modern_only):
                    cand = _build_sub_path(source_id, new_arcs, ings_by_id)
                    cur = discovered.get(nxt)
                    if cur is None or (cand["hops"] == cur["hops"] and cand["fidelity_score"] > cur["fidelity_score"]):
                        discovered[nxt] = cand
        results = list(discovered.values())
        results.sort(key=lambda p: (p["hops"], -p["fidelity_score"], p["target_name"]))
        return results[:limit]

    target_id: str | None = None
    if target_key is not None:
        target_id = _resolve_ingredient_id(target_key, ings_by_id)
        if target_id is None or target_id == source_id:
            return []

    pq: list[tuple[float, int, int, str, frozenset[str], tuple[dict[str, Any], ...]]] = []
    counter = 0
    heapq.heappush(pq, (0.0, 0, counter, source_id, frozenset({source_id}), ()))
    best_cost_to_node: dict[str, float] = {source_id: 0.0}
    found_by_target: dict[str, dict[str, Any]] = {}
    target_paths: list[dict[str, Any]] = []

    while pq:
        cost, hops, _, node_id, visited, arcs = heapq.heappop(pq)
        if arcs:
            if target_id is None:
                if node_id not in found_by_target:
                    ing = ings_by_id[node_id]
                    if _matches_dietary(ing, required_dietary, exclude_allergens, modern_only=modern_only):
                        found_by_target[node_id] = _build_sub_path(source_id, arcs, ings_by_id)
            elif node_id == target_id:
                ing = ings_by_id[node_id]
                if _matches_dietary(ing, required_dietary, exclude_allergens, modern_only=modern_only):
                    target_paths.append(_build_sub_path(source_id, arcs, ings_by_id))
                    if len(target_paths) >= limit:
                        break
                continue

        if hops >= max_hops:
            continue

        for arc in adj.get(node_id, ()):
            nxt = arc["target_id"]
            if nxt in visited:
                continue
            edge_cost = -math.log(max(arc["fidelity_score"], 0.01)) + DIJKSTRA_HOP_PENALTY
            new_cost = cost + edge_cost
            if target_id is None:
                prev = best_cost_to_node.get(nxt)
                if prev is not None and new_cost >= prev + 1e-9:
                    continue
                best_cost_to_node[nxt] = new_cost
            counter += 1
            heapq.heappush(pq, (new_cost, hops + 1, counter, nxt, visited | {nxt}, arcs + (arc,)))

    paths = target_paths if target_id is not None else list(found_by_target.values())
    paths.sort(key=lambda p: (-p["fidelity_score"], p["hops"], p["target_name"]))
    return paths[:limit]


def generate_recipe_plan(
    dish_or_id: str | dict[str, Any],
    *,
    required_dietary: tuple[str, ...] | list[str] = (),
    exclude_allergens: tuple[str, ...] | list[str] = (),
    prefer_modern: bool = True,
    max_hops: int = 4,
    bundle: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Generate a full ingredient-by-ingredient substitution plan for an atlas dish."""
    data = bundle or load_atlas()
    idx = _indexes(data)
    dish = idx["dishes_by_id"][dish_or_id] if isinstance(dish_or_id, str) else dish_or_id
    ings_by_id = idx["ings_by_id"]

    items: list[dict[str, Any]] = []
    warnings: list[str] = []
    sub_count = 0
    unresolved = 0
    weighted_fid = 0.0
    total_wt = 0.0

    for line in dish.get("ingredients", ()):
        ing = ings_by_id.get(line["ingredient_id"])
        if ing is None:
            continue
        wt = 0.4 if line.get("optional") else 1.0
        total_wt += wt
        violates = not _matches_dietary(ing, required_dietary, exclude_allergens)
        needs_modern = prefer_modern and bool(ing.get("is_historical"))
        if not violates and not needs_modern:
            items.append(
                {
                    "original_ingredient_id": ing["id"],
                    "original_ingredient_name": ing["name"],
                    "original_amount": line["amount"],
                    "original_unit": line["unit"],
                    "role": line.get("role", "base"),
                    "status": "keep",
                    "reason": "Satisfies modern availability and dietary constraints.",
                    "chosen_path": None,
                    "alternatives": [],
                    "substituted_amount": line["amount"],
                    "substituted_unit": line["unit"],
                }
            )
            weighted_fid += wt
            continue

        paths = find_substitutions(
            ing["id"],
            required_dietary=required_dietary,
            exclude_allergens=exclude_allergens,
            modern_only=prefer_modern,
            max_hops=max_hops,
            limit=5,
            bundle=data,
        )
        if not paths and prefer_modern:
            paths = find_substitutions(
                ing["id"],
                required_dietary=required_dietary,
                exclude_allergens=exclude_allergens,
                modern_only=False,
                max_hops=max_hops,
                limit=5,
                bundle=data,
            )
        if paths:
            chosen = paths[0]
            sub_count += 1
            sub_amt = round(float(line["amount"]) * float(chosen["compound_ratio"]), 3)
            items.append(
                {
                    "original_ingredient_id": ing["id"],
                    "original_ingredient_name": ing["name"],
                    "original_amount": line["amount"],
                    "original_unit": line["unit"],
                    "role": line.get("role", "base"),
                    "status": "substituted",
                    "reason": "Adapted via substitution graph.",
                    "chosen_path": chosen,
                    "alternatives": paths[1:4],
                    "substituted_amount": sub_amt,
                    "substituted_unit": line["unit"],
                }
            )
            weighted_fid += wt * float(chosen["fidelity_score"])
            if chosen["hops"] > 1:
                warnings.append(f"{ing['name']} -> {chosen['target_name']} ({chosen['hops']} hops)")
        else:
            unresolved += 1
            items.append(
                {
                    "original_ingredient_id": ing["id"],
                    "original_ingredient_name": ing["name"],
                    "original_amount": line["amount"],
                    "original_unit": line["unit"],
                    "role": line.get("role", "base"),
                    "status": "unresolved",
                    "reason": "No matching substitution found.",
                    "chosen_path": None,
                    "alternatives": [],
                    "substituted_amount": None,
                    "substituted_unit": None,
                }
            )

    overall = weighted_fid / total_wt if total_wt > 0 else 1.0
    return {
        "dish_id": dish["id"],
        "dish_name": dish["name"],
        "required_dietary": list(required_dietary),
        "exclude_allergens": list(exclude_allergens),
        "prefer_modern": prefer_modern,
        "items": items,
        "overall_fidelity": round(max(0.0, min(1.0, overall)), 4),
        "substituted_count": sub_count,
        "unresolved_count": unresolved,
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------
# Metric / Imperial Density-Aware Dish Scaler
# ---------------------------------------------------------------------------


def _normalize_unit(unit: str) -> str:
    cleaned = str(unit).strip().lower()
    return UNIT_ALIASES.get(cleaned, cleaned)


def _unit_dimension(unit: str) -> str:
    u = _normalize_unit(unit)
    if u in VOLUME_TO_ML:
        return "volume"
    if u in MASS_TO_G:
        return "mass"
    if u in COUNT_UNITS:
        return "count"
    raise ValueError(f"Unsupported culinary unit: '{unit}'")


def _format_fraction(value: float, *, allow_eighths: bool = True) -> str:
    if value <= 0:
        return "0"
    whole = int(math.floor(value))
    rem = value - whole
    candidates = CULINARY_FRACTIONS if allow_eighths else tuple(c for c in CULINARY_FRACTIONS if c[1] != "1/8")
    best_val, best_lbl = min(candidates, key=lambda pair: abs(pair[0] - rem))
    if best_val >= 1.0:
        return str(whole + 1)
    if best_lbl == "":
        if whole == 0:
            return "1/8" if allow_eighths else "1/4"
        return str(whole)
    return f"{whole} {best_lbl}" if whole > 0 else best_lbl


def _format_metric_mass(grams: float) -> str:
    if grams >= 1000.0:
        return f"{round(grams / 1000.0, 2):g} kg"
    if grams >= 10.0:
        return f"{round(grams)} g"
    if grams >= 1.0:
        r = round(grams, 1)
        return f"{int(r)} g" if r.is_integer() else f"{r:.1f} g"
    return f"{round(grams, 2):g} g"


def _format_metric_volume(ml: float) -> str:
    if ml >= 1000.0:
        return f"{round(ml / 1000.0, 2):g} L"
    if ml >= 10.0:
        return f"{round(ml)} ml"
    r = round(ml, 1)
    return f"{int(r)} ml" if r.is_integer() else f"{r:.1f} ml"


def _format_imperial_volume(ml: float) -> str:
    if ml <= 0:
        return "0 tsp"
    tsp = ml / VOLUME_TO_ML["tsp"]
    if tsp < 3.0:
        return f"{_format_fraction(tsp)} tsp"
    tbsp = ml / VOLUME_TO_ML["tbsp"]
    if tbsp < 4.0:
        return f"{_format_fraction(tbsp, allow_eighths=False)} tbsp"
    cups = ml / VOLUME_TO_ML["cup"]
    if cups < 4.0:
        lbl = _format_fraction(cups, allow_eighths=False)
        unit_lbl = "cup" if lbl in {"1/4", "1/3", "1/2", "2/3", "3/4", "1"} else "cups"
        return f"{lbl} {unit_lbl}"
    pints = ml / VOLUME_TO_ML["pint"]
    lbl = _format_fraction(pints, allow_eighths=False)
    return f"{lbl} {'pint' if lbl == '1' else 'pints'}"


def _format_imperial_mass(grams: float) -> str:
    if grams <= 0:
        return "0 oz"
    oz = grams / MASS_TO_G["oz"]
    if oz >= 16.0:
        lbs = int(oz // 16.0)
        rem_oz = round(oz - lbs * 16.0, 1)
        if rem_oz >= 15.95:
            lbs += 1
            rem_oz = 0.0
        if rem_oz < 0.2:
            return f"{lbs} lb"
        rem_text = f"{int(rem_oz)}" if rem_oz.is_integer() else f"{rem_oz:.1f}"
        return f"{lbs} lb {rem_text} oz"
    if oz >= 1.0:
        return f"{round(oz * 4) / 4.0:g} oz"
    return f"{round(oz, 2):g} oz"


def _format_count(amount: float, unit: str) -> str:
    u = _normalize_unit(unit)
    rounded = round(amount * 2) / 2.0
    if rounded <= 0:
        rounded = 0.5
    if rounded.is_integer():
        num_str = str(int(rounded))
    else:
        whole = int(math.floor(rounded))
        num_str = f"{whole} 1/2" if whole > 0 else "1/2"
    if abs(rounded - 1.0) < 1e-6 or u in {"g", "kg", "ml", "l", "oz", "fl_oz", "tsp", "tbsp"}:
        plural = u.replace("_", " ")
    else:
        irregular = {"leaf": "leaves", "pinch": "pinches", "bunch": "bunches"}
        plural = irregular.get(u, f"{u}s")
    return f"{num_str} {plural}"


def scale_dish(
    dish_or_id: str | dict[str, Any],
    *,
    target_servings: float | None = None,
    multiplier: float | None = None,
    bundle: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Scale an atlas dish using ingredient density (g/ml) and unit weights to Metric + Imperial."""
    data = bundle or load_atlas()
    idx = _indexes(data)
    dish = idx["dishes_by_id"][dish_or_id] if isinstance(dish_or_id, str) else dish_or_id
    ings_by_id = idx["ings_by_id"]

    if target_servings is not None and multiplier is not None:
        raise ValueError("Specify either target_servings or multiplier, not both.")
    base_servings = int(dish.get("base_servings", 4))
    if target_servings is not None:
        if target_servings <= 0:
            raise ValueError("target_servings must be positive.")
        mult = float(target_servings) / float(base_servings)
        eff_servings = float(target_servings)
    elif multiplier is not None:
        if multiplier <= 0:
            raise ValueError("multiplier must be positive.")
        mult = float(multiplier)
        eff_servings = float(base_servings) * mult
    else:
        mult = 1.0
        eff_servings = float(base_servings)

    scaled_items: list[dict[str, Any]] = []
    total_grams = 0.0
    total_ml = 0.0

    for line in dish.get("ingredients", ()):
        ing = ings_by_id.get(line["ingredient_id"])
        ing_name = ing["name"] if ing else line["ingredient_id"]
        unit = _normalize_unit(line["unit"])
        dim = _unit_dimension(unit)
        scaled_amt = float(line["amount"]) * mult

        grams: float | None = None
        milliliters: float | None = None
        density = float(ing["density_g_per_ml"]) if ing and ing.get("density_g_per_ml") else None
        unit_wt = float(ing["unit_weight_g"]) if ing and ing.get("unit_weight_g") else None

        if dim == "mass":
            grams = scaled_amt * MASS_TO_G[unit]
            if density:
                milliliters = grams / density
        elif dim == "volume":
            milliliters = scaled_amt * VOLUME_TO_ML[unit]
            if density:
                grams = milliliters * density
        else:
            if unit_wt:
                grams = scaled_amt * unit_wt
                if density:
                    milliliters = grams / density

        if grams is not None:
            total_grams += grams
        if milliliters is not None:
            total_ml += milliliters

        cat = ing.get("category", "") if ing else ""
        if dim == "count":
            ct = _format_count(scaled_amt, unit)
            if grams is not None:
                metric_display = f"{ct} (~{_format_metric_mass(grams)})"
                imperial_display = f"{ct} (~{_format_imperial_mass(grams)})"
            else:
                metric_display = ct
                imperial_display = ct
        elif dim == "volume" and milliliters is not None:
            metric_display = _format_metric_volume(milliliters)
            if grams is not None:
                metric_display = f"{metric_display} ({_format_metric_mass(grams)})"
            imperial_display = _format_imperial_volume(milliliters)
        elif dim == "mass" and grams is not None:
            metric_display = _format_metric_mass(grams)
            if milliliters is not None and grams < 60.0 and cat in {"spice", "herb", "condiment", "aromatic"}:
                imperial_display = f"{_format_imperial_volume(milliliters)} ({_format_imperial_mass(grams)})"
            elif milliliters is not None and cat in {"grain", "legume", "nut_seed"}:
                imperial_display = f"{_format_imperial_mass(grams)} (~{_format_imperial_volume(milliliters)})"
            else:
                imperial_display = _format_imperial_mass(grams)
        else:
            metric_display = f"{round(scaled_amt, 2):g} {unit}"
            imperial_display = metric_display

        scaled_items.append(
            {
                "ingredient_id": line["ingredient_id"],
                "ingredient_name": ing_name,
                "comerbem_id": ing.get("comerbem_id") if ing else None,
                "origin_world": ing.get("origin_world") if ing else None,
                "role": line.get("role", "base"),
                "preparation": line.get("preparation", ""),
                "optional": bool(line.get("optional")),
                "original_amount": float(line["amount"]),
                "original_unit": unit,
                "scaled_amount": round(scaled_amt, 4),
                "scaled_unit": unit,
                "grams": round(grams, 2) if grams is not None else None,
                "milliliters": round(milliliters, 2) if milliliters is not None else None,
                "metric_display": metric_display,
                "imperial_display": imperial_display,
                "density_used": density,
            }
        )

    return {
        "dish_id": dish["id"],
        "dish_name": dish["name"],
        "base_servings": base_servings,
        "target_servings": round(eff_servings, 2),
        "multiplier": round(mult, 4),
        "ingredients": scaled_items,
        "total_estimated_grams": round(total_grams, 1),
        "total_estimated_milliliters": round(total_ml, 1),
    }


# ---------------------------------------------------------------------------
# Side-by-Side Era / Pin Comparison
# ---------------------------------------------------------------------------


def _pin_lineage_counts(pin_id: str, idx: dict[str, Any]) -> dict[str, int]:
    counts = {"new_world": 0, "old_world": 0, "cosmopolitan": 0, "paleo_wild": 0}
    seen_ings: set[str] = set()
    for dish in idx["dishes_by_pin"].get(pin_id, ()):
        for line in dish.get("ingredients", ()):
            iid = line["ingredient_id"]
            if iid in seen_ings:
                continue
            seen_ings.add(iid)
            ing = idx["ings_by_id"].get(iid)
            if ing:
                ow = ing.get("origin_world", "cosmopolitan")
                counts[ow] = counts.get(ow, 0) + 1
    return counts


def compare_pins(
    pin_a: str,
    pin_b: str,
    bundle: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compare two geographic/historical culinary pins side by side."""
    data = bundle or load_atlas()
    idx = _indexes(data)
    if pin_a not in idx["pins_by_id"]:
        raise KeyError(f"Unknown pin_a: {pin_a}")
    if pin_b not in idx["pins_by_id"]:
        raise KeyError(f"Unknown pin_b: {pin_b}")
    pa = idx["pins_by_id"][pin_a]
    pb = idx["pins_by_id"][pin_b]

    ings_a = {
        line["ingredient_id"]
        for dish in idx["dishes_by_pin"].get(pin_a, ())
        for line in dish.get("ingredients", ())
    }
    ings_b = {
        line["ingredient_id"]
        for dish in idx["dishes_by_pin"].get(pin_b, ())
        for line in dish.get("ingredients", ())
    }
    shared_ing_ids = sorted(ings_a & ings_b)
    shared_ingredients = [
        {"id": iid, "name": idx["ings_by_id"][iid]["name"], "origin_world": idx["ings_by_id"][iid]["origin_world"]}
        for iid in shared_ing_ids
        if iid in idx["ings_by_id"]
    ]
    mid_a = (int(pa["start_year"]) + int(pa["end_year"])) / 2.0
    mid_b = (int(pb["start_year"]) + int(pb["end_year"])) / 2.0

    return {
        "pin_a": pa,
        "pin_b": pb,
        "distance_km": round(haversine_km(float(pa["lat"]), float(pa["lon"]), float(pb["lat"]), float(pb["lon"])), 1),
        "year_gap_years": round(abs(mid_b - mid_a)),
        "shared_staples": sorted(set(pa.get("staple_crops", ())) & set(pb.get("staple_crops", ()))),
        "shared_techniques": sorted(set(pa.get("key_techniques", ())) & set(pb.get("key_techniques", ()))),
        "shared_ingredients": shared_ingredients,
        "lineage_a": _pin_lineage_counts(pin_a, idx),
        "lineage_b": _pin_lineage_counts(pin_b, idx),
        "dishes_a": [{"id": d["id"], "name": d["name"], "name_pt": d.get("name_pt", d["name"])} for d in idx["dishes_by_pin"].get(pin_a, ())],
        "dishes_b": [{"id": d["id"], "name": d["name"], "name_pt": d.get("name_pt", d["name"])} for d in idx["dishes_by_pin"].get(pin_b, ())],
    }


# ---------------------------------------------------------------------------
# Pantry-to-Atlas Expiring-Lot Rescue Bridge
# ---------------------------------------------------------------------------


def _extract_active_lots(
    lots_or_store: Any,
    catalog: dict[str, Any],
    ref_day: dt.date,
) -> list[dict[str, Any]]:
    raw_lots = (
        lots_or_store.state().get("lotes", [])
        if hasattr(lots_or_store, "state")
        else list(lots_or_store or [])
    )
    ing_map = {g["id"]: g for g in catalog["ingredientes"]}
    active: list[dict[str, Any]] = []
    for lot in raw_lots:
        if lot.get("status", "ativo") != "ativo" or int(lot.get("excluido") or 0) == 1:
            continue
        qty = float(lot.get("quantidade", lot.get("qtd", 1.0)) or 0.0)
        if qty <= 0:
            continue
        raw_ing_id = lot.get("ingrediente_id") or lot.get("ingrediente")
        if not raw_ing_id:
            continue
        cat_ing = ing_map.get(raw_ing_id)
        if cat_ing and str(cat_ing.get("basico")) == "1":
            continue
        eff = lot.get("validade_efetiva") or (effective_expiry(lot, cat_ing) if cat_ing else lot.get("validade"))
        days_left = (dt.date.fromisoformat(str(eff)[:10]) - ref_day).days if eff else 14
        if days_left < 0:
            continue
        plan_id = planning_id(raw_ing_id, catalog) if cat_ing else raw_ing_id
        active.append(
            {
                "lot_id": lot.get("id", ""),
                "comerbem_id": raw_ing_id,
                "planning_id": plan_id,
                "nome": (cat_ing or {}).get("nome") or lot.get("descricao") or raw_ing_id,
                "quantidade": qty,
                "validade_efetiva": eff,
                "days_left": days_left,
                "urgency": urgency_score(days_left),
            }
        )
    return active


def match_pantry_to_atlas(
    lots: Any,
    catalog: dict[str, Any] | None = None,
    *,
    today: str | dt.date | None = None,
    epoch_id: str | None = None,
    region_group: str | None = None,
    lineage: str | None = None,
    focus_latam: bool = False,
    limit: int = 12,
    bundle: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Rank historical & world dishes by FEFO expiring-lot rescue via direct + 1-2 hop bridges."""
    data = bundle or load_atlas()
    cat = catalog or load_catalog()
    ref_day = (
        today_br()
        if today is None
        else (today if isinstance(today, dt.date) else dt.date.fromisoformat(str(today)[:10]))
    )
    active_lots = _extract_active_lots(lots, cat, ref_day)
    if not active_lots:
        return []

    idx = _indexes(data)
    ings_by_id = idx["ings_by_id"]

    # Map comerbem_id -> atlas ingredient_ids (including planning_id fallback)
    cb_to_atlas: dict[str, list[str]] = defaultdict(list)
    for iid, ing in ings_by_id.items():
        cbid = ing.get("comerbem_id")
        if cbid:
            cb_to_atlas[cbid].append(iid)
            pid = planning_id(cbid, cat)
            if pid != cbid:
                cb_to_atlas[pid].append(iid)

    # Best active lot per atlas ingredient id (preferring lowest days_left / highest urgency)
    direct_lot_by_atlas: dict[str, dict[str, Any]] = {}
    for lot in sorted(active_lots, key=lambda l: (l["days_left"], -l["urgency"])):
        atlas_ids = list(dict.fromkeys(cb_to_atlas.get(lot["comerbem_id"], []) + cb_to_atlas.get(lot["planning_id"], [])))
        for aid in atlas_ids:
            direct_lot_by_atlas.setdefault(aid, lot)

    # Build undirected-friendly lookup from dish_ing -> pantry atlas_ids within 1-2 hops
    adj = _build_adjacency(ings_by_id, data["substitutions"])
    # Also allow reverse discovery if a historical ingredient bridges to a modern pantry item
    # (already covered by forward edges from historical -> modern in substitutions_atlas.json!)

    def best_bridge_for_dish_ing(dish_ing_id: str) -> dict[str, Any] | None:
        if dish_ing_id in direct_lot_by_atlas:
            lot = direct_lot_by_atlas[dish_ing_id]
            return {
                "kind": "direct",
                "hops": 0,
                "fidelity": 1.0,
                "lot": lot,
                "via_name": ings_by_id[dish_ing_id]["name"],
            }
        # 1-2 hop BFS from dish_ing_id to any atlas ingredient present in pantry
        q: deque[tuple[str, float, int]] = deque([(dish_ing_id, 1.0, 0)])
        seen: dict[str, int] = {dish_ing_id: 0}
        best_hit: dict[str, Any] | None = None
        best_score = -1.0
        while q:
            cur, fid, depth = q.popleft()
            if depth >= 2:
                continue
            for arc in adj.get(cur, ()):
                nxt = arc["target_id"]
                nd = depth + 1
                nfid = fid * float(arc["fidelity_score"]) * (HOP_FIDELITY_DECAY if nd > 1 else 1.0)
                if nxt in direct_lot_by_atlas:
                    lot = direct_lot_by_atlas[nxt]
                    cand_score = (lot["urgency"] + 0.3) * nfid * (0.92 if nd == 1 else 0.80)
                    if cand_score > best_score:
                        best_score = cand_score
                        best_hit = {
                            "kind": "bridged",
                            "hops": nd,
                            "fidelity": round(nfid, 4),
                            "lot": lot,
                            "via_name": ings_by_id[nxt]["name"],
                        }
                if nxt not in seen or seen[nxt] > nd:
                    seen[nxt] = nd
                    q.append((nxt, nfid, nd))
        return best_hit

    results: list[dict[str, Any]] = []
    for dish in data["dishes"]:
        pin = idx["pins_by_id"][dish["pin_id"]]
        if epoch_id and dish.get("epoch_id") != epoch_id:
            continue
        if region_group and pin.get("region_group") != region_group:
            continue
        if focus_latam and pin.get("region_group") not in ("brazil", "latin_america"):
            continue
        lines = dish.get("ingredients", [])
        if not lines:
            continue
        if lineage:
            has_lineage = any(
                ings_by_id[l["ingredient_id"]].get("origin_world") == lineage
                for l in lines
                if l["ingredient_id"] in ings_by_id
            )
            if not has_lineage:
                continue

        direct_matches: list[dict[str, Any]] = []
        bridged_matches: list[dict[str, Any]] = []
        missing_items: list[dict[str, Any]] = []
        rescued_lots: set[str] = set()
        urg_sum = 0.0
        covered_wt = 0.0

        for line in lines:
            iid = line["ingredient_id"]
            ing = ings_by_id.get(iid)
            if not ing:
                continue
            hit = best_bridge_for_dish_ing(iid)
            if hit is not None:
                lot = hit["lot"]
                rescued_lots.add(lot["lot_id"] or lot["comerbem_id"])
                if hit["kind"] == "direct":
                    covered_wt += 1.0
                    urg_sum += lot["urgency"]
                    direct_matches.append(
                        {
                            "dish_ingredient_id": iid,
                            "dish_ingredient_name": ing["name"],
                            "pantry_nome": lot["nome"],
                            "comerbem_id": lot["comerbem_id"],
                            "days_left": lot["days_left"],
                            "urgency": round(lot["urgency"], 3),
                        }
                    )
                else:
                    hop_wt = (0.92 if hit["hops"] == 1 else 0.80) * hit["fidelity"]
                    covered_wt += hop_wt
                    urg_sum += lot["urgency"] * hop_wt
                    bridged_matches.append(
                        {
                            "dish_ingredient_id": iid,
                            "dish_ingredient_name": ing["name"],
                            "pantry_nome": lot["nome"],
                            "comerbem_id": lot["comerbem_id"],
                            "via_name": hit["via_name"],
                            "hops": hit["hops"],
                            "fidelity": hit["fidelity"],
                            "days_left": lot["days_left"],
                        }
                    )
            else:
                missing_items.append(
                    {
                        "ingredient_id": iid,
                        "name": ing["name"],
                        "amount": line["amount"],
                        "unit": line["unit"],
                        "comerbem_id": ing.get("comerbem_id"),
                    }
                )

        if not direct_matches and not bridged_matches:
            continue

        coverage = covered_wt / float(len(lines))
        rescue_score = round(coverage * 1.5 + urg_sum * 2.2 + 0.25 * len(rescued_lots), 4)
        results.append(
            {
                "dish_id": dish["id"],
                "dish_name": dish["name"],
                "dish_name_pt": dish.get("name_pt", dish["name"]),
                "pin_id": pin["id"],
                "pin_name": pin["name"],
                "epoch_id": dish["epoch_id"],
                "region_group": pin["region_group"],
                "score": rescue_score,
                "coverage": round(coverage, 3),
                "urgency_score": round(urg_sum, 3),
                "rescue_count": len(rescued_lots),
                "direct_matches": direct_matches,
                "bridged_matches": bridged_matches,
                "missing_ingredients": missing_items,
            }
        )

    results.sort(key=lambda r: (-r["score"], -r["coverage"], r["dish_id"]))
    return results[: max(1, limit)]


def client_atlas_payload(bundle: dict[str, Any] | None = None) -> dict[str, Any]:
    """Return a compact Atlas payload suitable for /api/atlas/bootstrap and standalone HTML."""
    data = bundle or load_atlas()
    return {
        "coastlines": data["coastlines"],
        "epochs": data["epochs"],
        "pins": data["pins"],
        "dishes": data["dishes"],
        "ingredients": data["ingredients"],
        "substitutions": data["substitutions"],
    }
