"""Catalog loading, ingredient matching, FEFO meal planning, meal costing & nutrition."""

from __future__ import annotations

import csv
import datetime as dt
import math
import pathlib
from functools import lru_cache
from typing import Any, Callable

from comerbem.models import (
    NUTRIENTS,
    PLAN_MACROS,
    MealCostBreakdown,
    MealIngredientCost,
    NutritionProfile,
    StoreOffer,
)
from comerbem.normalize import (
    add_days,
    catalog_index,
    convert_to_base,
    effective_expiry,
    levenshtein_distance,
    normalize_term,
    strip_particles,
    today_br,
    urgency_score,
)
from comerbem.pricing import estimate_lot_unit_price, rank_offers_by_unit_value

DATA_DIR = pathlib.Path(__file__).resolve().parent / "data"

# ---------- Nutrition data (approximate, synthetic v2) ----------
# Values per 100 g / 100 ml, or per 1 unit for ingredients counted in 'un' (e.g. one egg).
# Approximations in the range of public food-composition tables (TACO/USDA-like figures),
# rounded and simplified: good enough to compare dishes, NOT a medical or dietary prescription reference.
# Column order follows NUTRIENTS.
NUTRITION_SOURCE = "tabela_sintetica_v2"

_Row = tuple[float, float, float, float, float, float, float, float, float]

#                       kcal   prot  carb  fat   fib  sugar  sat  Na(mg) chol(mg)
_CATEGORY_DEFAULTS: dict[str, _Row] = {
    "frutas":           (55.0, 0.8, 13.5, 0.2, 2.2, 10.0, 0.05, 1.0, 0.0),
    "verduras_legumes": (28.0, 1.6, 5.2, 0.2, 2.4, 2.5, 0.05, 15.0, 0.0),
    "carnes":           (195.0, 22.0, 0.0, 11.5, 0.0, 0.0, 4.5, 65.0, 75.0),
    "peixes":           (135.0, 21.5, 0.0, 5.2, 0.0, 0.0, 1.2, 70.0, 55.0),
    "frios":            (245.0, 17.0, 1.5, 19.0, 0.0, 1.0, 7.0, 1200.0, 65.0),
    "laticinios_ovos":  (140.0, 9.5, 4.5, 9.5, 0.0, 4.0, 6.0, 300.0, 30.0),
    "padaria":          (275.0, 8.2, 52.0, 3.8, 2.5, 5.0, 1.0, 500.0, 0.0),
    "graos_farinhas":   (345.0, 10.5, 68.0, 2.2, 6.0, 1.5, 0.4, 5.0, 0.0),
    "massas":           (350.0, 11.5, 71.0, 1.6, 2.8, 2.5, 0.3, 6.0, 0.0),
    "enlatados":        (75.0, 2.5, 12.0, 1.5, 2.5, 3.0, 0.3, 350.0, 0.0),
    "temperos_molhos":  (45.0, 1.2, 8.5, 0.8, 1.2, 4.0, 0.1, 1000.0, 0.0),
    "basicos":          (120.0, 1.0, 25.0, 0.5, 0.5, 10.0, 0.1, 50.0, 0.0),
    "bebidas":          (42.0, 0.5, 9.8, 0.1, 0.1, 9.0, 0.02, 5.0, 0.0),
    "doces":            (310.0, 3.0, 68.0, 3.5, 1.5, 55.0, 2.0, 60.0, 5.0),
    "congelados":       (180.0, 5.0, 25.0, 6.0, 2.0, 3.0, 2.0, 250.0, 10.0),
}
_FALLBACK_ROW: _Row = (120.0, 3.0, 20.0, 2.0, 1.5, 3.0, 0.5, 100.0, 0.0)

def nutrition_for_ingredient(ing: dict[str, Any]) -> NutritionProfile:
    """Nutrition per 100 g/ml (or per unit for 'un' ingredients).

    Values come from the ``<nutriente>_100`` columns of ingredientes.csv. Rows without them
    (e.g. freshly added items) fall back to the category default, scaled to a ~60 g unit for
    'un' ingredients, and are labelled ``estimado_categoria``.
    """
    values = [ing.get(f"{n}_100") for n in NUTRIENTS]
    if all(v not in (None, "") for v in values):
        row = tuple(float(v) for v in values)
        source = str(ing.get("fonte_nutricional") or NUTRITION_SOURCE)
    else:
        row = _CATEGORY_DEFAULTS.get(ing.get("categoria_id", ""), _FALLBACK_ROW)
        if ing.get("unidade_base") == "un":
            row = tuple(round(v * 0.6, 2) for v in row)
        source = "estimado_categoria"
    kcal, prot, carb, fat, fib, sugar, sat, sodium, chol = row
    return NutritionProfile(
        kcal_100=kcal,
        proteina_100=prot,
        carbo_100=carb,
        gordura_100=fat,
        fibra_100=fib,
        acucar_100=sugar,
        gordura_sat_100=sat,
        sodio_100=sodium,
        colesterol_100=chol,
        fonte_nutricional=source,
    )


def _read_csv(path: pathlib.Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


@lru_cache(maxsize=4)
def _load_catalog_cached(data_dir_str: str) -> dict[str, Any]:
    d = pathlib.Path(data_dir_str)
    categorias = [
        {
            "id": row["id"],
            "nome": row["nome"],
            "secao_mercado": row["secao_mercado"],
            "ordem": int(row["ordem"]),
        }
        for row in _read_csv(d / "categorias.csv")
    ]
    unidades = [
        {
            "codigo": row["codigo"],
            "nome_singular": row["nome_singular"],
            "nome_plural": row["nome_plural"],
            "abreviacao": row["abreviacao"],
            "tipo": row["tipo"],
            "fator_base": None if row["fator_base"] == "" else float(row["fator_base"]),
        }
        for row in _read_csv(d / "unidades.csv")
    ]
    ingredientes: list[dict[str, Any]] = []
    for row in _read_csv(d / "ingredientes.csv"):
        ing: dict[str, Any] = {
            "id": row["id"],
            "nome": row["nome"],
            "categoria_id": row["categoria_id"],
            "unidade_base": row["unidade_base"],
            "armazenamento": row["armazenamento"],
            "validade_padrao_dias": int(row["validade_padrao_dias"]),
            "aberto_dias": None if row["aberto_dias"] == "" else int(row["aberto_dias"]),
            "basico": row["basico"],
            "sinonimos": row.get("sinonimos", ""),
            "equivale_a": row.get("equivale_a") or None,
            "peso_un_g": float(row["peso_un_g"]) if row.get("peso_un_g") else None,
            "origem": row.get("origem") or "nucleo",
        }
        nut = nutrition_for_ingredient({**ing, **{k: v for k, v in row.items() if k.endswith("_100") or k == "fonte_nutricional"}})
        ing.update(nut.to_dict())
        ingredientes.append(ing)

    _resolve_planning_ids(ingredientes)
    _set_weight_factors(ingredientes)

    conversoes = [
        {
            "ingrediente_id": row["ingrediente_id"],
            "unidade": row["unidade"],
            "qtd_base": float(row["qtd_base"]),
            "observacao": row.get("observacao", ""),
        }
        for row in _read_csv(d / "conversoes.csv")
    ]

    ri_by_recipe: dict[str, list[dict[str, Any]]] = {}
    for row in _read_csv(d / "receita_ingredientes.csv"):
        ri_by_recipe.setdefault(row["receita_id"], []).append(
            {
                "receita_id": row["receita_id"],
                "ingrediente_id": row["ingrediente_id"],
                "quantidade": float(row["quantidade"]),
                "unidade": row["unidade"],
                "opcional": row["opcional"],
            }
        )

    receitas = [
        {
            "id": row["id"],
            "nome": row["nome"],
            "tipo": row["tipo"],
            "porcoes": int(row["porcoes"]),
            "origem": row.get("origem") or "nucleo",
            "ingredientes": ri_by_recipe.get(row["id"], []),
        }
        for row in _read_csv(d / "receitas.csv")
    ]

    return {
        "categorias": categorias,
        "unidades": unidades,
        "ingredientes": ingredientes,
        "conversoes": conversoes,
        "receitas": receitas,
    }


# Approximate cooked-weight yield of dry staples (they absorb cooking water, which recipes do
# not list). Used only for per-100 g badges; everything else counts its raw weight.
COOKED_YIELD_CATEGORY = {"massas": 2.3}
COOKED_YIELD_PREFIX = {"arroz": 2.5, "feijao": 2.4, "lentilha": 2.4, "grao_de_bico": 2.2,
                       "ervilha_seca": 2.2, "quinoa": 2.7, "canjica": 2.5}
DEFAULT_UNIT_WEIGHT_G = 50.0


def _set_weight_factors(ingredientes: list[dict[str, Any]]) -> None:
    """``g_por_base``: grams of prepared dish per base unit (g, ml ~ g, un -> peso_un_g or 50 g)."""
    for ing in ingredientes:
        if ing["unidade_base"] == "un":
            try:
                factor = float(ing.get("peso_un_g") or 0) or DEFAULT_UNIT_WEIGHT_G
            except (TypeError, ValueError):
                factor = DEFAULT_UNIT_WEIGHT_G
        else:
            factor = 1.0
            if ing["unidade_base"] == "g":
                if ing.get("categoria_id") in COOKED_YIELD_CATEGORY:
                    factor = COOKED_YIELD_CATEGORY[ing["categoria_id"]]
                elif ing.get("categoria_id") == "graos_farinhas":
                    factor = next((v for k, v in COOKED_YIELD_PREFIX.items()
                                   if ing["id"] == k or ing["id"].startswith(k + "_")), 1.0)
        ing["g_por_base"] = factor


def _resolve_planning_ids(ingredientes: list[dict[str, Any]]) -> None:
    """Set ``planejar_como``: the base ingredient a variant counts as in recipes and plans.

    Follows ``equivale_a`` transitively (e.g. "Filé de corvina congelado" -> "Filé de corvina" ->
    "Corvina"); links to a different base unit or cycles are ignored (the item plans as itself).
    """
    by_id = {g["id"]: g for g in ingredientes}
    for ing in ingredientes:
        current, seen = ing, {ing["id"]}
        while current.get("equivale_a") and current["equivale_a"] in by_id and current["equivale_a"] not in seen:
            target = by_id[current["equivale_a"]]
            if target["unidade_base"] != ing["unidade_base"]:
                break
            seen.add(target["id"])
            current = target
        ing["planejar_como"] = current["id"]


def planning_id(ingredient_id: str, catalog: dict[str, Any]) -> str:
    """Base ingredient id used for recipes/plans (variants count as their base item)."""
    ing = catalog_index(catalog).ing.get(ingredient_id)
    return (ing or {}).get("planejar_como") or ingredient_id


def load_catalog(data_dir: pathlib.Path | str | None = None) -> dict[str, Any]:
    """Load the complete ingredient, unit, conversion, nutrition, and recipe catalog."""
    resolved = str(pathlib.Path(data_dir).resolve()) if data_dir else str(DATA_DIR.resolve())
    return _load_catalog_cached(resolved)


# ---------- Ingredient matching (R/planilha.R & JS core parity) ----------


def _collect_synonym_pairs(
    store: Any | None = None,
    catalog: dict[str, Any] | None = None,
) -> list[tuple[str, str]]:
    """Collect (normalized_term, ingredient_id) from store DB/learned terms + catalog."""
    pairs: list[tuple[str, str]] = []
    if store is not None and hasattr(store, "synonym_rows"):
        pairs.extend(store.synonym_rows())
    else:
        cat = catalog or load_catalog()
        for ing in cat["ingredientes"]:
            raw_terms = [ing["nome"]] + [
                s.strip() for s in str(ing.get("sinonimos", "")).split(";") if s.strip()
            ]
            seen_local: set[str] = set()
            for term in raw_terms:
                norm = normalize_term(term)
                if norm and norm not in seen_local:
                    seen_local.add(norm)
                    pairs.append((norm, ing["id"]))
        if store is not None and hasattr(store, "state"):
            learned = store.state().get("aprendidos", {})
            for term, ing_id in learned.items():
                norm = normalize_term(term)
                if norm:
                    pairs.append((norm, ing_id))
    return pairs


class _SynonymIndex:
    """Pre-normalized synonyms with candidate indexes (catalogs grow to thousands of terms).

    Same scoring as the original linear scan: for every synonym the first applicable rule of
    exact -> contained -> without spaces -> Levenshtein <= 1 is used, keeping the best score
    per ingredient. The indexes only prune synonyms that cannot satisfy any rule:
    contained => all synonym tokens appear in the query; without spaces => the synonym's first
    3 compact chars occur in the compact query; Levenshtein <= 1 => the two words share a
    0/1-deletion variant (symmetric-delete).
    """

    def __init__(self, pairs: list[tuple[str, str]]) -> None:
        self.entries: list[tuple[str, str, str]] = []  # (syn stripped, compact, ingredient id)
        self.exact: dict[str, list[int]] = {}
        self.by_token: dict[str, list[int]] = {}
        self.by_trigram: dict[str, list[int]] = {}
        self.by_delete: dict[str, list[int]] = {}
        for raw, ing_id in pairs:
            syn = strip_particles(raw)
            if not syn:
                continue
            k = len(self.entries)
            compact = syn.replace(" ", "")
            self.entries.append((syn, compact, ing_id))
            self.exact.setdefault(syn, []).append(k)
            self.by_token.setdefault(syn.split(" ")[0], []).append(k)
            if len(syn) >= 7:
                self.by_trigram.setdefault(compact[:3], []).append(k)
            if " " not in syn and len(syn) >= 5:
                for key in _deletes(syn):
                    self.by_delete.setdefault(key, []).append(k)

    def candidates(self, cleaned: str) -> set[int]:
        words = cleaned.split(" ")
        compact = cleaned.replace(" ", "")
        found: set[int] = set(self.exact.get(cleaned, ()))
        for w in set(words):
            found.update(self.by_token.get(w, ()))
        for i in range(len(compact) - 2):
            found.update(self.by_trigram.get(compact[i : i + 3], ()))
        for w in set(words):
            if len(w) >= 5:
                for key in _deletes(w):
                    found.update(self.by_delete.get(key, ()))
        return found


def _deletes(word: str) -> set[str]:
    return {word} | {word[:i] + word[i + 1 :] for i in range(len(word))}


_INDEX_CACHE: dict[Any, tuple[Any, _SynonymIndex]] = {}


def _synonym_index(store: Any | None, catalog: dict[str, Any] | None) -> _SynonymIndex:
    """Cached index for (store synonyms | catalog + learned terms); rebuilt when they change."""
    if store is not None and hasattr(store, "synonym_rows"):
        key: Any = ("store", id(store), getattr(store, "synonym_version", 0))
        owner: Any = store
    else:
        cat = catalog or load_catalog()
        learned = tuple(sorted(store.state().get("aprendidos", {}).items())) if store is not None and hasattr(store, "state") else ()
        key = ("cat", id(cat), len(cat["ingredientes"]), learned)
        owner = cat
    hit = _INDEX_CACHE.get(key)
    if hit is not None and hit[0] is owner:
        return hit[1]
    index = _SynonymIndex(_collect_synonym_pairs(store=store, catalog=catalog))
    if len(_INDEX_CACHE) >= 16:
        _INDEX_CACHE.pop(next(iter(_INDEX_CACHE)))
    _INDEX_CACHE[key] = (owner, index)  # keeping `owner` alive keeps id() unique while cached
    return index


def match_ingredient_ranked(
    text: str,
    store: Any | None = None,
    catalog: dict[str, Any] | None = None,
    limit: int = 5,
    fuzzy: bool = True,
) -> list[dict[str, Any]]:
    """Rank up to `limit` matching catalog ingredients using exact, containment, compact, and fuzzy rules.

    ``fuzzy=False`` disables the Levenshtein-1 rule (callers with multi-word text where a single
    1-edit word is weak evidence, e.g. receipt lines)."""
    cleaned = strip_particles(normalize_term(text))
    if not cleaned:
        return []
    padded = f" {cleaned} "
    words = cleaned.split(" ")
    compact = cleaned.replace(" ", "")
    index = _synonym_index(store, catalog)

    scores: dict[str, dict[str, Any]] = {}

    def _add(ing_id: str, score: float, via: str) -> None:
        cur = scores.get(ing_id)
        if cur is None or score > cur["escore"]:
            scores[ing_id] = {"id": ing_id, "escore": round(score, 4), "via": via}

    for k in index.candidates(cleaned):
        syn, syn_compact, ing_id = index.entries[k]
        if cleaned == syn:
            _add(ing_id, 0.95, "sinonimo")
        elif f" {syn} " in padded:
            _add(ing_id, 0.9 * ((len(syn) / len(cleaned)) ** 0.25), "contem")
        elif len(syn) >= 7 and syn_compact in compact:
            _add(ing_id, 0.8, "sem-espacos")
        elif fuzzy and " " not in syn and len(syn) >= 5:
            if any(len(w) >= 5 and levenshtein_distance(w, syn, 1) <= 1 for w in words):
                _add(ing_id, 0.75, "aproximado")

    ranked = sorted(scores.values(), key=lambda x: (-x["escore"], x["id"]))
    return ranked[:limit]


def match_ingredient(
    store: Any | None,
    text: str,
    catalog: dict[str, Any] | None = None,
) -> str | None:
    """Match free text to a single catalog ingredient id (parity with R/planilha.R::casar_ingrediente)."""
    cleaned = strip_particles(normalize_term(text))
    if not cleaned:
        return None
    index = _synonym_index(store, catalog)
    exact = index.exact.get(cleaned)
    if exact:
        return index.entries[exact[0]][2]
    padded = f" {cleaned} "
    contained = [k for k in sorted(index.candidates(cleaned)) if f" {index.entries[k][0]} " in padded]
    if contained:
        # longest synonym wins; ties keep the original pair order (entry position)
        best = min(contained, key=lambda k: (-len(index.entries[k][0]), k))
        return index.entries[best][2]

    ranked = match_ingredient_ranked(text, store=store, catalog=catalog, limit=1)
    if ranked and ranked[0]["escore"] >= 0.75:
        return ranked[0]["id"]
    return None


# ---------- Greedy FEFO weekly meal planner (exact parity with R/core_planejador.R) ----------


def plan_greedy_fefo(
    lots: list[dict[str, Any]],
    recipes: list[dict[str, Any]],
    slots: list[dict[str, Any]],
    peso_urgencia: float = 5.0,
    cobertura_min: float = 0.5,
    sem_repetir: int = 2,
) -> dict[str, Any]:
    """Plan meals greedily using First-Expired-First-Out (FEFO) lot consumption."""
    stock = [dict(lot) for lot in lots]
    plan: list[dict[str, Any]] = []
    compras: dict[str, float] = {}

    for slot in slots:
        slot_date = dt.date.fromisoformat(str(slot["data"])[:10])
        recent = (
            {p["receita"] for p in plan[-sem_repetir:] if p.get("receita")}
            if sem_repetir > 0
            else set()
        )
        best: dict[str, Any] | None = None

        for recipe in recipes:
            if recipe["id"] in recent:
                continue
            ing_lines = recipe.get("ingredientes", [])
            if not ing_lines:
                continue
            cobertura = 0.0
            urg = 0.0
            uso: list[dict[str, Any]] = []

            for ing in ing_lines:
                needed = float(ing["qtd"])
                falta = needed
                avail_indices = [
                    idx
                    for idx, lot in enumerate(stock)
                    if lot["ingrediente"] == ing["id"]
                    and float(lot["qtd"]) > 0
                    and lot.get("validade_efetiva")
                    and dt.date.fromisoformat(str(lot["validade_efetiva"])[:10]) >= slot_date
                ]
                avail_indices.sort(key=lambda idx: str(stock[idx]["validade_efetiva"]))
                for idx in avail_indices:
                    if falta <= 0:
                        break
                    q = min(falta, float(stock[idx]["qtd"]))
                    falta -= q
                    uso.append({"k": idx, "lote": stock[idx]["id"], "q": q})
                    days_left = (
                        dt.date.fromisoformat(str(stock[idx]["validade_efetiva"])[:10]) - slot_date
                    ).days
                    urg += (q / needed) * urgency_score(days_left)
                cobertura += (needed - falta) / needed

            cobertura /= len(ing_lines)
            score = cobertura + peso_urgencia * urg
            if cobertura >= cobertura_min and (best is None or score > best["score"] + 1e-9):
                best = {
                    "r": recipe,
                    "score": score,
                    "uso": uso,
                    "cobertura": cobertura,
                }

        if best is None:
            plan.append({"slot": slot["id"], "receita": None})
            continue

        for item in best["uso"]:
            stock[item["k"]]["qtd"] = float(stock[item["k"]]["qtd"]) - item["q"]

        for ing in best["r"]["ingredientes"]:
            used_qty = sum(
                item["q"]
                for item in best["uso"]
                if stock[item["k"]]["ingrediente"] == ing["id"]
            )
            missing = float(ing["qtd"]) - used_qty
            if missing > 1e-9:
                compras[ing["id"]] = compras.get(ing["id"], 0.0) + missing

        plan.append(
            {
                "slot": slot["id"],
                "receita": best["r"]["id"],
                "score": round(best["score"], 3),
                "cobertura": round(best["cobertura"], 2),
                "uso": [{"lote": item["lote"], "q": item["q"]} for item in best["uso"]],
            }
        )

    return {
        "plano": plan,
        "compras": compras,
        "sobras": [lot for lot in stock if float(lot["qtd"]) > 0],
        "metodo": "guloso",
    }


def build_default_week_slots(
    start_date: str | dt.date | None = None,
    days: int = 7,
    meals: list[str] | None = None,
) -> list[dict[str, str]]:
    """Build meal slot definitions for `days` starting from `start_date`."""
    start = today_br().isoformat() if start_date is None else (
        start_date.isoformat() if isinstance(start_date, dt.date) else str(start_date)[:10]
    )
    meal_types = meals or ["almoco", "jantar"]
    slots: list[dict[str, str]] = []
    for offset in range(days):
        day_iso = add_days(start, offset)
        for meal in meal_types:
            slots.append({"id": f"{day_iso}:{meal}", "data": day_iso, "refeicao": meal})
    return slots


def plan_weekly_for_store(
    store: Any,
    people: int = 2,
    slots: list[dict[str, Any]] | None = None,
    catalog: dict[str, Any] | None = None,
    today: str | dt.date | None = None,
) -> dict[str, Any]:
    """Compute a weekly FEFO plan directly from a MemoryStore or SQLiteStore."""
    cat = catalog or load_catalog()
    ref_day = today_br() if today is None else (
        today if isinstance(today, dt.date) else dt.date.fromisoformat(str(today)[:10])
    )
    ing_map = {g["id"]: g for g in cat["ingredientes"]}
    active_lots: list[dict[str, Any]] = []

    for lot in store.state()["lotes"]:
        if lot.get("status") != "ativo" or int(lot.get("excluido") or 0) == 1:
            continue
        qty = float(lot.get("quantidade") or 0.0)
        if qty <= 0:
            continue
        ing = ing_map.get(lot["ingrediente_id"])
        if ing is None or str(ing.get("basico")) == "1":
            continue
        eff = effective_expiry(lot, ing)
        if eff and dt.date.fromisoformat(eff) >= ref_day:
            active_lots.append(
                {
                    "id": lot["id"],
                    "ingrediente": ing.get("planejar_como") or lot["ingrediente_id"],
                    "qtd": qty,
                    "validade_efetiva": eff,
                }
            )

    recipes_base: list[dict[str, Any]] = []
    for recipe in cat["receitas"]:
        if recipe["tipo"] not in ("prato_unico", "mistura"):
            continue
        lines: list[dict[str, Any]] = []
        for line in recipe["ingredientes"]:
            ing = ing_map.get(line["ingrediente_id"])
            if str(line.get("opcional")) == "1" or not ing or str(ing.get("basico")) == "1":
                continue
            try:
                base_qty = convert_to_base(
                    float(line["quantidade"]), line["unidade"], line["ingrediente_id"], cat
                )
            except (ValueError, KeyError):
                base_qty = 0.0
            scaled = base_qty * float(people) / float(recipe["porcoes"])
            if scaled > 0:
                lines.append({"id": line["ingrediente_id"], "qtd": scaled})
        if lines:
            recipes_base.append({"id": recipe["id"], "ingredientes": lines})

    target_slots = slots if slots is not None else build_default_week_slots(start_date=ref_day)
    return plan_greedy_fefo(active_lots, recipes_base, target_slots)


# ---------- Meal costing & nutrition/macro computation ----------


def _macro_for_quantity(ing: dict[str, Any], base_qty: float) -> tuple[float, ...]:
    """Nutrition (in NUTRIENTS order) for `base_qty` of `ing` in its base unit."""
    divisor = 1.0 if ing["unidade_base"] == "un" else 100.0
    factor = base_qty / divisor
    return tuple(round(float(ing.get(f"{n}_100", 0.0)) * factor, 2) for n in NUTRIENTS)


def cost_recipe(
    recipe_id: str,
    servings: int | None = None,
    offers: list[StoreOffer] | None = None,
    store: Any | None = None,
    catalog: dict[str, Any] | None = None,
    include_optional: bool = False,
) -> MealCostBreakdown:
    """Calculate total and per-serving recipe cost and macro/nutrition breakdown.

    Unit price resolution order per ingredient:
    1. Active household stock lot unit price (when `store` has a priced active lot),
    2. Best unit-value offer from `offers` (synthetic store prices),
    3. None (unpriced item, still counted in nutrition).
    """
    cat = catalog or load_catalog()
    index = catalog_index(cat)
    if recipe_id not in index.rec:
        raise KeyError(f"receita desconhecida: {recipe_id}")
    recipe = index.rec[recipe_id]
    ing_map = index.ing
    target_servings = int(servings) if servings is not None else int(recipe["porcoes"])
    if target_servings <= 0:
        raise ValueError("servings deve ser positivo")
    scale = target_servings / float(recipe["porcoes"])

    # Index active lot unit prices if a store is supplied
    lot_unit_prices: dict[str, float] = {}
    if store is not None and hasattr(store, "state"):
        for lot in store.state().get("lotes", []):
            if lot.get("status") != "ativo" or int(lot.get("excluido") or 0) == 1:
                continue
            norm = estimate_lot_unit_price(lot, cat)
            if norm is not None:
                lot_unit_prices.setdefault(planning_id(lot["ingrediente_id"], cat), norm.price_per_base_unit)

    # Index best store offers by ingredient_id
    offers_by_ing: dict[str, list[StoreOffer]] = {}
    for offer in offers or []:
        offers_by_ing.setdefault(offer.ingrediente_id, []).append(offer)

    ingredients_out: list[MealIngredientCost] = []
    total_cost = 0.0
    priced_items = 0
    totals = [0.0] * len(NUTRIENTS)

    for line in recipe["ingredientes"]:
        is_opt = str(line.get("opcional")) == "1"
        if is_opt and not include_optional:
            continue
        ing = ing_map[line["ingrediente_id"]]
        base_qty = round(
            convert_to_base(float(line["quantidade"]), line["unidade"], ing["id"], cat) * scale,
            4,
        )
        amounts = _macro_for_quantity(ing, base_qty)
        for k, value in enumerate(amounts):
            totals[k] += value
        kcal, prot, carb, fat, fib, sugar, sat, sodium, chol = amounts

        unit_source = "none"
        store_name: str | None = None
        est_cost: float | None = None

        if ing["id"] in lot_unit_prices and base_qty > 0:
            unit_source = "stock"
            est_cost = round(base_qty * lot_unit_prices[ing["id"]], 2)
        elif ing["id"] in offers_by_ing and base_qty > 0:
            ranked = rank_offers_by_unit_value(offers_by_ing[ing["id"]], catalog=cat)
            if ranked:
                unit_source = "store"
                store_name = ranked[0].offer.loja
                est_cost = round(base_qty * ranked[0].normalized.price_per_base_unit, 2)

        if est_cost is not None:
            total_cost += est_cost
            priced_items += 1

        ingredients_out.append(
            MealIngredientCost(
                ingrediente_id=ing["id"],
                nome=ing["nome"],
                base_quantity=base_qty,
                base_unit=ing["unidade_base"],
                unit_price_source=unit_source,
                store_name=store_name,
                estimated_cost=est_cost,
                kcal=kcal,
                proteina_g=prot,
                carbo_g=carb,
                gordura_g=fat,
                fibra_g=fib,
                opcional=is_opt,
                acucar_g=sugar,
                gordura_sat_g=sat,
                sodio_mg=sodium,
                colesterol_mg=chol,
            )
        )

    total_cost = round(total_cost, 2)
    (total_kcal, total_prot, total_carb, total_fat, total_fib,
     total_sugar, total_sat, total_sodium, total_chol) = totals

    def _per(value: float, digits: int = 1) -> float:
        return round(value / target_servings, digits)

    return MealCostBreakdown(
        receita_id=recipe["id"],
        nome=recipe["nome"],
        tipo=recipe["tipo"],
        servings=target_servings,
        total_cost=total_cost,
        cost_per_serving=round(total_cost / target_servings, 2),
        priced_items=priced_items,
        total_items=len(ingredients_out),
        total_kcal=round(total_kcal, 1),
        kcal_per_serving=round(total_kcal / target_servings, 1),
        total_proteina_g=round(total_prot, 1),
        proteina_per_serving=round(total_prot / target_servings, 1),
        total_carbo_g=round(total_carb, 1),
        carbo_per_serving=round(total_carb / target_servings, 1),
        total_gordura_g=round(total_fat, 1),
        gordura_per_serving=round(total_fat / target_servings, 1),
        total_fibra_g=round(total_fib, 1),
        fibra_per_serving=round(total_fib / target_servings, 1),
        ingredients=ingredients_out,
        total_acucar_g=round(total_sugar, 1),
        acucar_per_serving=_per(total_sugar),
        total_gordura_sat_g=round(total_sat, 1),
        gordura_sat_per_serving=_per(total_sat),
        total_sodio_mg=round(total_sodium),
        sodio_mg_per_serving=_per(total_sodium, 0),
        total_colesterol_mg=round(total_chol),
        colesterol_mg_per_serving=_per(total_chol, 0),
    )


def rank_recipes_by_stock_and_cost(
    store: Any | None = None,
    offers: list[StoreOffer] | None = None,
    servings: int = 2,
    catalog: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Score and rank all main recipes combining FEFO stock coverage, cost per serving, and protein."""
    cat = catalog or load_catalog()
    ing_map = {g["id"]: g for g in cat["ingredientes"]}
    today = today_br()

    active_by_ing: dict[str, list[tuple[float, int]]] = {}
    if store is not None and hasattr(store, "state"):
        for lot in store.state().get("lotes", []):
            if lot.get("status") != "ativo" or int(lot.get("excluido") or 0) == 1:
                continue
            qty = float(lot.get("quantidade") or 0.0)
            ing = ing_map.get(lot["ingrediente_id"])
            if qty <= 0 or ing is None:
                continue
            eff = effective_expiry(lot, ing)
            days = (dt.date.fromisoformat(eff) - today).days if eff else 30
            if days >= 0:
                active_by_ing.setdefault(ing.get("planejar_como") or lot["ingrediente_id"], []).append((qty, days))

    ranked: list[dict[str, Any]] = []
    for recipe in cat["receitas"]:
        breakdown = cost_recipe(
            recipe["id"],
            servings=servings,
            offers=offers,
            store=store,
            catalog=cat,
        )
        non_basic = [
            item
            for item in breakdown.ingredients
            if str(ing_map[item.ingrediente_id].get("basico")) != "1" and item.base_quantity > 0
        ]
        covered = 0.0
        urgency = 0.0
        for item in non_basic:
            avail = sorted(active_by_ing.get(item.ingrediente_id, []), key=lambda pair: pair[1])
            need = item.base_quantity
            got = 0.0
            for q, days in avail:
                take = min(need - got, q)
                if take <= 0:
                    break
                got += take
                urgency += (take / need) * urgency_score(days)
            covered += got / need
        coverage = round(covered / len(non_basic), 2) if non_basic else 1.0
        ranked.append(
            {
                "receita_id": breakdown.receita_id,
                "nome": breakdown.nome,
                "tipo": breakdown.tipo,
                "servings": breakdown.servings,
                "coverage": coverage,
                "urgency": round(urgency, 3),
                "total_cost": breakdown.total_cost,
                "cost_per_serving": breakdown.cost_per_serving,
                "kcal_per_serving": breakdown.kcal_per_serving,
                "proteina_per_serving": breakdown.proteina_per_serving,
            }
        )

    ranked.sort(
        key=lambda r: (
            -(r["coverage"] + 3.0 * r["urgency"]),
            r["cost_per_serving"],
            r["receita_id"],
        )
    )
    return ranked


# ---------- Budget- & macro-constrained weekly optimizer ----------
#
# Stdlib-only local search (no MILP solver available offline):
#   * a "meal option" is a prato_unico, or a mistura served with `acompanhamentos`;
#   * hard constraints (never violated): repeat cap, no back-to-back repeats, free-slot cap;
#   * soft constraints (penalized, reported when unmet): budget, daily & weekly macro bounds;
#   * objective (R$): purchases + value of stock expiring unused - peso_urgencia x FEFO urgency;
#   * deterministic multi-start greedy construction -> coordinate descent, swaps and
#     same-day pair moves; infeasibility is proven with relaxation bounds when possible.

_PLAN_EPS = 1e-6


def _better(a: tuple[float, float], b: tuple[float, float] | None) -> bool:
    """Lexicographic (violation, objective): feasibility always dominates cost/FEFO."""
    if b is None:
        return True
    if a[0] < b[0] - _PLAN_EPS:
        return True
    return abs(a[0] - b[0]) <= _PLAN_EPS and a[1] < b[1] - _PLAN_EPS
_FAR_FUTURE = 10**7


def ingredient_unit_prices(
    catalog: dict[str, Any],
    offers: list[StoreOffer] | None = None,
    store: Any | None = None,
) -> dict[str, tuple[float, str]]:
    """R$ per base unit for every catalog ingredient with its source.

    Sources, in order: ``oferta`` (best store unit value), ``historico`` (household lot
    prices), ``categoria`` (median of priced ingredients in the same category and base
    unit), ``global`` (median for the base unit). Keeps budgets honest for recipes whose
    ingredients have no store offer.
    """
    import statistics

    ing_map = {g["id"]: g for g in catalog["ingredientes"]}
    prices: dict[str, tuple[float, str]] = {}
    by_ing: dict[str, list[StoreOffer]] = {}
    for offer in offers or []:
        by_ing.setdefault(offer.ingrediente_id, []).append(offer)
    for ing_id, group in by_ing.items():
        if ing_id not in ing_map:
            continue
        try:
            ranked = rank_offers_by_unit_value(group, catalog=catalog)
        except (ValueError, KeyError):
            continue
        if ranked:
            prices[ing_id] = (ranked[0].normalized.price_per_base_unit, "oferta")
    if store is not None and hasattr(store, "state"):
        history: dict[str, list[float]] = {}
        for lot in store.state().get("lotes", []):
            if lot.get("ingrediente_id") in prices or lot.get("ingrediente_id") not in ing_map:
                continue
            try:
                norm = estimate_lot_unit_price(lot, catalog)
            except (ValueError, KeyError):
                norm = None
            if norm is not None and norm.price_per_base_unit > 0:
                history.setdefault(lot["ingrediente_id"], []).append(norm.price_per_base_unit)
        for ing_id, values in history.items():
            prices[ing_id] = (statistics.median(values), "historico")

    by_cat: dict[tuple[str, str], list[float]] = {}
    by_unit: dict[str, list[float]] = {}
    for ing_id, (price, _) in prices.items():
        ing = ing_map[ing_id]
        by_cat.setdefault((ing["categoria_id"], ing["unidade_base"]), []).append(price)
        by_unit.setdefault(ing["unidade_base"], []).append(price)
    for ing in catalog["ingredientes"]:
        if ing["id"] in prices:
            continue
        key = (ing["categoria_id"], ing["unidade_base"])
        if by_cat.get(key):
            prices[ing["id"]] = (statistics.median(by_cat[key]), "categoria")
        elif by_unit.get(ing["unidade_base"]):
            prices[ing["id"]] = (statistics.median(by_unit[ing["unidade_base"]]), "global")
    return prices


def _recipe_macros_per_serving(recipe_id: str, catalog: dict[str, Any]) -> tuple[float, ...]:
    nutrition = cost_recipe(recipe_id, servings=1, offers=None, store=None, catalog=catalog).nutrition_per_serving()
    return tuple(nutrition[n] for n in PLAN_MACROS)


def _build_meal_options(
    catalog: dict[str, Any], constraints: Any, people: int
) -> list[dict[str, Any]]:
    rec_map = {r["id"]: r for r in catalog["receitas"]}
    ing_map = {g["id"]: g for g in catalog["ingredientes"]}
    for side in constraints.acompanhamentos:
        if side not in rec_map:
            raise ValueError(f"acompanhamento desconhecido: {side}")
    unknown_types = set(constraints.tipos) - {r["tipo"] for r in catalog["receitas"]}
    if unknown_types:
        raise ValueError(f"tipo de receita desconhecido: {', '.join(sorted(unknown_types))}")

    macro_cache: dict[str, tuple[float, float, float, float]] = {}
    options: list[dict[str, Any]] = []
    for recipe in catalog["receitas"]:
        if recipe["tipo"] not in constraints.tipos:
            continue
        components = [recipe["id"]]
        if recipe["tipo"] == "mistura":
            components += [s for s in constraints.acompanhamentos if s != recipe["id"]]
        macros = [0.0] * len(PLAN_MACROS)
        lines: dict[str, float] = {}
        for comp_id in components:
            if comp_id not in macro_cache:
                macro_cache[comp_id] = _recipe_macros_per_serving(comp_id, catalog)
            for k, value in enumerate(macro_cache[comp_id]):
                macros[k] += value
            comp = rec_map[comp_id]
            for line in comp["ingredientes"]:
                ing = ing_map.get(line["ingrediente_id"])
                if str(line.get("opcional")) == "1" or ing is None or str(ing.get("basico")) == "1":
                    continue
                try:
                    base = convert_to_base(float(line["quantidade"]), line["unidade"], ing["id"], catalog)
                except (ValueError, KeyError):
                    continue
                qty = base * float(people) / float(comp["porcoes"])
                if qty > 0:
                    lines[ing["id"]] = lines.get(ing["id"], 0.0) + qty
        options.append(
            {
                "id": recipe["id"],
                "nome": recipe["nome"],
                "tipo": recipe["tipo"],
                "componentes": components,
                "macros": tuple(round(m, 2) for m in macros),
                "lines": lines,
            }
        )
    if not options:
        raise ValueError("nenhuma receita disponível para os tipos informados")
    return options


class _PlanModel:
    """Flat arrays + a fast evaluator for candidate assignments (slot -> option index)."""

    def __init__(
        self,
        slots: list[dict[str, Any]],
        options: list[dict[str, Any]],
        lots: list[dict[str, Any]],
        prices: dict[str, tuple[float, str]],
        constraints: Any,
    ) -> None:
        self.slots = slots
        self.options = options
        self.c = constraints
        self.n = len(slots)
        self.slot_ord = [dt.date.fromisoformat(str(s["data"])[:10]).toordinal() for s in slots]
        day_keys = sorted(set(self.slot_ord))
        self.day_index = {d: k for k, d in enumerate(day_keys)}
        self.days = day_keys
        self.slot_day = [self.day_index[o] for o in self.slot_ord]
        self.day_slots: list[list[int]] = [[] for _ in day_keys]
        for s, d in enumerate(self.slot_day):
            self.day_slots[d].append(s)
        self.full_size = max(len(v) for v in self.day_slots)
        self.horizon_end = max(self.slot_ord)

        ing_ids = sorted({i for o in options for i in o["lines"]} | {lot["ingrediente"] for lot in lots})
        self.ing_index = {ing: k for k, ing in enumerate(ing_ids)}
        self.ing_ids = ing_ids
        self.price = [prices.get(ing, (0.0, "sem_preco"))[0] for ing in ing_ids]
        self.opt_lines = [
            [(self.ing_index[ing], qty) for ing, qty in sorted(o["lines"].items())] for o in options
        ]
        self.opt_macros = [o["macros"] for o in options]

        ordered = sorted(lots, key=lambda l: (l["expira_ord"], l["id"]))
        self.lots = ordered
        self.qty0 = [float(l["qtd"]) for l in ordered]
        self.expiry = [l["expira_ord"] for l in ordered]
        self.lot_value = [float(l["valor_unitario"]) for l in ordered]
        self.lots_by_ing: list[list[int]] = [[] for _ in ing_ids]
        for k, lot in enumerate(ordered):
            self.lots_by_ing[self.ing_index[lot["ingrediente"]]].append(k)
        start = min(self.slot_ord)
        self.at_risk = [k for k, e in enumerate(self.expiry) if start <= e <= self.horizon_end]
        self.bounds = [
            (PLAN_MACROS.index(macro), period, lo, hi) for macro, period, lo, hi in constraints.bounds()
        ]
        self.evaluations = 0

    # -- core simulation ---------------------------------------------------
    def simulate(self, assign: list[int | None], detail: bool = False) -> dict[str, Any]:
        qty = self.qty0[:]
        cost = 0.0
        urgency = 0.0
        day_tot = [[0.0] * len(PLAN_MACROS) for _ in self.days]
        day_free = [0] * len(self.days)
        entries: list[dict[str, Any]] | None = [] if detail else None
        for s, o in enumerate(assign):
            d = self.slot_day[s]
            if o is None:
                day_free[d] += 1
                if entries is not None:
                    entries.append({"opt": None})
                continue
            sd = self.slot_ord[s]
            slot_cost = 0.0
            slot_urg = 0.0
            uso: list[tuple[int, float]] = []
            buys: list[tuple[int, float]] = []
            for ing, need in self.opt_lines[o]:
                falta = need
                for li in self.lots_by_ing[ing]:
                    avail = qty[li]
                    if avail <= 1e-9 or self.expiry[li] < sd:
                        continue
                    q = falta if falta < avail else avail
                    qty[li] = avail - q
                    falta -= q
                    slot_urg += (q / need) / (1.0 + (self.expiry[li] - sd))
                    if entries is not None:
                        uso.append((li, q))
                    if falta <= 1e-9:
                        break
                if falta > 1e-9:
                    slot_cost += falta * self.price[ing]
                    if entries is not None:
                        buys.append((ing, falta))
            cost += slot_cost
            urgency += slot_urg
            tot = day_tot[d]
            for k, value in enumerate(self.opt_macros[o]):
                tot[k] += value
            if entries is not None:
                entries.append({"opt": o, "custo": slot_cost, "urgencia": slot_urg, "uso": uso, "compras": buys})
        waste = 0.0
        for li in self.at_risk:
            if qty[li] > 1e-9:
                waste += qty[li] * self.lot_value[li]
        return {
            "cost": cost, "urgency": urgency, "waste": waste, "day_tot": day_tot,
            "day_free": day_free, "qty": qty, "entries": entries,
        }

    def violations(self, sim: dict[str, Any]) -> list[dict[str, Any]]:
        """Structured list of soft-constraint violations for a simulation."""
        out: list[dict[str, Any]] = []
        c = self.c
        if c.orcamento is not None and sim["cost"] > c.orcamento + 0.005:
            out.append({"codigo": "orcamento", "periodo": "semana", "dia": None,
                        "limite": c.orcamento, "obtido": round(sim["cost"], 2)})
        week = [sum(t[k] for t in sim["day_tot"]) for k in range(len(PLAN_MACROS))]
        for k, period, lo, hi in self.bounds:
            macro = PLAN_MACROS[k]
            if period == "semana":
                v = week[k]
                if lo is not None and v < lo - 0.05:
                    out.append({"codigo": f"{macro}_semana_min", "periodo": "semana", "dia": None, "macro": macro, "limite": lo, "obtido": round(v, 1)})
                if hi is not None and v > hi + 0.05:
                    out.append({"codigo": f"{macro}_semana_max", "periodo": "semana", "dia": None, "macro": macro, "limite": hi, "obtido": round(v, 1)})
                continue
            for d, tot in enumerate(sim["day_tot"]):
                v = tot[k]
                full = len(self.day_slots[d]) == self.full_size and sim["day_free"][d] == 0
                day_iso = dt.date.fromordinal(self.days[d]).isoformat()
                if lo is not None and full and v < lo - 0.05:
                    out.append({"codigo": f"{macro}_dia_min", "periodo": "dia", "dia": day_iso, "macro": macro, "limite": lo, "obtido": round(v, 1)})
                if hi is not None and v > hi + 0.05:
                    out.append({"codigo": f"{macro}_dia_max", "periodo": "dia", "dia": day_iso, "macro": macro, "limite": hi, "obtido": round(v, 1)})
        return out

    def score(
        self, assign: list[int | None], weights: tuple[float, float, float] = (1.0, 1.0, 1.0)
    ) -> tuple[float, float]:
        """(normalized violation, objective R$). Compared lexicographically: constraints first.

        weights = (purchases, unused-stock value, urgency)."""
        self.evaluations += 1
        sim = self.simulate(assign)
        c = self.c
        viol = 0.0
        if c.orcamento is not None and sim["cost"] > c.orcamento:
            viol += (sim["cost"] - c.orcamento) / max(c.orcamento, 1.0)
        day_tot = sim["day_tot"]
        if self.bounds:
            week = [0.0] * len(PLAN_MACROS)
            for tot in day_tot:
                for k, value in enumerate(tot):
                    week[k] += value
            for k, period, lo, hi in self.bounds:
                if period == "semana":
                    v = week[k]
                    if lo is not None and v < lo:
                        viol += (lo - v) / max(lo, 1.0)
                    if hi is not None and v > hi:
                        viol += (v - hi) / max(hi, 1.0)
                    continue
                for d, tot in enumerate(day_tot):
                    v = tot[k]
                    if lo is not None and v < lo and sim["day_free"][d] == 0 and len(self.day_slots[d]) == self.full_size:
                        viol += (lo - v) / max(lo, 1.0)
                    if hi is not None and v > hi:
                        viol += (v - hi) / max(hi, 1.0)
        w_cost, w_waste, w_urg = weights
        objective = (
            w_cost * sim["cost"]
            + w_waste * sim["waste"]
            - w_urg * c.peso_urgencia * sim["urgency"]
        )
        return viol, objective

    # -- hard constraints --------------------------------------------------
    def allowed(self, assign: list[int | None], s: int, o: int | None, free_cap: int) -> bool:
        cur = assign[s]
        if o == cur:
            return False
        if o is None:
            return sum(1 for x in assign if x is None) + 1 <= free_cap
        if sum(1 for k, x in enumerate(assign) if x == o and k != s) >= self.c.max_repeticoes:
            return False
        if self.c.sem_repetir_seguidas:
            if s > 0 and assign[s - 1] == o:
                return False
            if s + 1 < self.n and assign[s + 1] == o:
                return False
        return True

    def consecutive_ok(self, assign: list[int | None]) -> bool:
        if not self.c.sem_repetir_seguidas:
            return True
        return all(
            assign[s] is None or assign[s] != assign[s + 1] for s in range(self.n - 1)
        )


def _plan_capacity(n_options: int, max_rep: int, no_consecutive: bool, n_slots: int) -> int:
    cap = min(n_slots, n_options * max_rep)
    if no_consecutive and n_options == 1:
        cap = min(cap, (n_slots + 1) // 2)
    return cap


def _greedy_start(
    model: _PlanModel, free_cap: int, weights: tuple[float, float, float], budget: int
) -> list[int | None]:
    assign: list[int | None] = [None] * model.n
    for s in range(model.n):
        best: tuple[float, float] | None = None
        best_o: int | None = None
        for o in range(len(model.options)):
            if not model.allowed(assign, s, o, free_cap):
                continue
            assign[s] = o
            sc = model.score(assign, weights)
            assign[s] = None
            if _better(sc, best):
                best, best_o = sc, o
        assign[s] = best_o
        if model.evaluations > budget:
            break
    # Too few recipes for the hard caps: the remaining Nones become (reported) free slots.
    return assign


PAIR_TOP_K = 10


def _top_choices(
    model: "_PlanModel",
    assign: list[int | None],
    s: int,
    choices: list[int | None],
    free_cap: int,
    weights: tuple[float, float, float],
) -> list[int | None]:
    """Current option + the PAIR_TOP_K best single replacements for slot `s`."""
    old = assign[s]
    scored: list[tuple[tuple[float, float], int, int | None]] = []
    for k, o in enumerate(choices):
        if o == old or not model.allowed(assign, s, o, free_cap):
            continue
        assign[s] = o
        scored.append((model.score(assign, weights), k, o))
        assign[s] = old
    scored.sort(key=lambda t: (t[0][0], t[0][1], t[1]))
    return [old] + [o for _, _, o in scored[:PAIR_TOP_K]]


def _local_search(
    model: _PlanModel,
    assign: list[int | None],
    free_cap: int,
    budget: int,
    weights: tuple[float, float, float] = (1.0, 1.0, 1.0),
) -> tuple[list[int | None], tuple[float, float]]:
    cur = model.score(assign, weights)
    n_opt = len(model.options)
    choices: list[int | None] = list(range(n_opt)) + ([None] if free_cap > 0 else [])
    improved = True
    while improved and model.evaluations < budget:
        improved = False
        # 1) coordinate descent: best option per slot
        for s in range(model.n):
            old = assign[s]
            best, best_o = cur, old
            for o in choices:
                if not model.allowed(assign, s, o, free_cap):
                    continue
                assign[s] = o
                sc = model.score(assign, weights)
                assign[s] = old
                if _better(sc, best):
                    best, best_o = sc, o
            if best_o != old:
                assign[s] = best_o
                cur = best
                improved = True
        # 2) swaps (reorder for FEFO / spread macros across days)
        for i in range(model.n):
            for j in range(i + 1, model.n):
                if assign[i] == assign[j] or model.evaluations >= budget:
                    continue
                assign[i], assign[j] = assign[j], assign[i]
                if model.consecutive_ok(assign):
                    sc = model.score(assign, weights)
                    if _better(sc, cur):
                        cur = sc
                        improved = True
                        continue
                assign[i], assign[j] = assign[j], assign[i]
        # 3) still infeasible: change two slots of the same day at once. Candidates are pruned to
        #    the PAIR_TOP_K best single replacements per slot (catalogs have 100+ dishes).
        if not improved and cur[0] > _PLAN_EPS:
            for day in model.day_slots:
                for a_idx in range(len(day)):
                    for b_idx in range(a_idx + 1, len(day)):
                        if model.evaluations >= budget:
                            break
                        i, j = day[a_idx], day[b_idx]
                        old_i, old_j = assign[i], assign[j]
                        top_i = _top_choices(model, assign, i, choices, free_cap, weights)
                        top_j = _top_choices(model, assign, j, choices, free_cap, weights)
                        best, best_pair = cur, (old_i, old_j)
                        for oi in top_i:
                            if oi != old_i and not model.allowed(assign, i, oi, free_cap):
                                continue
                            assign[i] = oi
                            for oj in top_j:
                                if oj == old_j and oi == old_i:
                                    continue
                                if oj != old_j and not model.allowed(assign, j, oj, free_cap):
                                    continue
                                assign[j] = oj
                                if model.consecutive_ok(assign):
                                    sc = model.score(assign, weights)
                                    if _better(sc, best):
                                        best, best_pair = sc, (oi, oj)
                                assign[j] = old_j
                            assign[i] = old_i
                        if best_pair != (old_i, old_j):
                            assign[i], assign[j] = best_pair
                            cur = best
                            improved = True
    return assign, cur


_OBJECTIVE_WEIGHTS: dict[str, tuple[float, float, float]] = {
    "equilibrio": (1.0, 1.0, 1.0),
    "custo": (1.0, 0.0, 0.0),
}
_ILS_PATIENCE = 8
_ILS_KICK = 3


def _search(
    model: _PlanModel, free_cap: int, weights: tuple[float, float, float], budget: int
) -> tuple[list[int | None], tuple[float, float], int, int]:
    """Multi-start greedy + local search, then iterated local search (seeded: deterministic)."""
    import random

    best_assign: list[int | None] | None = None
    best_score: tuple[float, float] | None = None
    starts = 0
    # Starts: the requested objective, pure cost, pure constraint satisfaction.
    for start_weights in (weights, (1.0, 0.0, 0.0), (0.0, 0.0, 0.0)):
        if model.evaluations >= budget:
            break
        start = _greedy_start(model, free_cap, start_weights, budget)
        assign, _ = _local_search(model, start, free_cap, budget, weights)
        score = model.score(assign, weights)
        starts += 1
        if _better(score, best_score):
            best_assign, best_score = assign[:], score
    assert best_assign is not None and best_score is not None

    rng = random.Random(20261111)
    choices: list[int | None] = list(range(len(model.options))) + ([None] if free_cap > 0 else [])
    rounds = 0
    stale = 0
    while model.evaluations < budget and stale < _ILS_PATIENCE:
        rounds += 1
        trial = best_assign[:]
        for s in rng.sample(range(model.n), min(_ILS_KICK, model.n)):
            allowed = [o for o in choices if model.allowed(trial, s, o, free_cap)]
            if allowed:
                trial[s] = rng.choice(allowed)
        trial, _ = _local_search(model, trial, free_cap, budget, weights)
        score = model.score(trial, weights)
        if _better(score, best_score):
            best_assign, best_score = trial, score
            stale = 0
        else:
            stale += 1
    return best_assign, best_score, starts, rounds


def _day_multiplicity(model: _PlanModel) -> int:
    """How often one recipe can appear within a single full day."""
    size = model.full_size
    per_day = (size + 1) // 2 if model.c.sem_repetir_seguidas else size
    return min(model.c.max_repeticoes, per_day)


def _top_sum(values: list[float], k: int, per_item: int, largest: bool) -> float:
    """Sum of the k largest (or smallest) values when each value may repeat `per_item` times."""
    pool = sorted(values, reverse=largest)
    total, taken = 0.0, 0
    for v in pool:
        use = min(per_item, k - taken)
        total += v * use
        taken += use
        if taken >= k:
            break
    return total if taken >= k else (total if largest else float("inf"))


def _prove_infeasible(model: _PlanModel, free_cap: int, lang: str | None) -> list[dict[str, Any]]:
    """Relaxation bounds that *prove* a constraint cannot be met by any plan."""
    from comerbem.i18n import MACRO_UNITS, macro_name, t

    proofs: list[dict[str, Any]] = []
    c = model.c
    n_opt = len(model.options)
    capacity = _plan_capacity(n_opt, c.max_repeticoes, c.sem_repetir_seguidas, model.n)
    if model.n - c.max_livres > capacity:
        proofs.append({
            "codigo": "variedade", "limite": c.max_livres, "obtido": model.n - capacity,
            "mensagem": t("plan.viol.variedade", lang, vagas=model.n - c.max_livres, capacidade=capacity,
                          opcoes=n_opt, max_rep=c.max_repeticoes),
        })
    size = model.full_size
    per_day = _day_multiplicity(model)
    full_days = sum(1 for d in model.day_slots if len(d) == size)
    filled = max(0, model.n - free_cap)
    for k, period, lo, hi in model.bounds:
        macro = PLAN_MACROS[k]
        values = [m[k] for m in model.opt_macros]
        unit = MACRO_UNITS[macro]
        name = macro_name(macro, lang)

        def _add(code: str, limit: float, got: float, key: str, **extra: Any) -> None:
            proofs.append({"codigo": code, "limite": limit, "obtido": round(got, 1),
                           "mensagem": t(key, lang, valor=got, unidade=unit, macro=name, limite=limit, **extra)})

        if period == "dia":
            if lo is not None:
                best = _top_sum(values, size, per_day, largest=True)
                if best < lo - 0.05:
                    _add(f"{macro}_dia_min", lo, best, "plan.prova.dia_min")
                else:
                    # Aggregate: every full day needs >= lo, but each recipe only repeats max_rep times.
                    binding = max(0, full_days - c.max_livres)  # each free slot can exempt one day
                    available = _top_sum(values, binding * size, c.max_repeticoes, largest=True)
                    if binding and available < lo * binding - 0.05:
                        _add(f"{macro}_dia_min", lo, available, "plan.prova.dias_min",
                             dias=binding, necessario=lo * binding, max_rep=c.max_repeticoes)
            if hi is not None and c.max_livres == 0:
                least = _top_sum(values, size, per_day, largest=False)
                if least > hi + 0.05:
                    _add(f"{macro}_dia_max", hi, least, "plan.prova.dia_max")
                else:
                    days_total = len(model.day_slots)
                    minimum = _top_sum(values, filled, c.max_repeticoes, largest=False) if filled else 0.0
                    if minimum > hi * days_total + 0.05:
                        _add(f"{macro}_dia_max", hi, minimum, "plan.prova.dias_max",
                             dias=days_total, permitido=hi * days_total, max_rep=c.max_repeticoes)
        else:
            if lo is not None:
                best = _top_sum(values, model.n, c.max_repeticoes, largest=True)
                if best < lo - 0.05:
                    _add(f"{macro}_semana_min", lo, best, "plan.prova.semana_min")
            if hi is not None:
                least = _top_sum(values, filled, c.max_repeticoes, largest=False) if filled else 0.0
                if least > hi + 0.05:
                    _add(f"{macro}_semana_max", hi, least, "plan.prova.semana_max")
    if c.orcamento is not None:
        # Each slot's cost with the *whole* stock available is a lower bound for that slot.
        per_slot = []
        for s in range(model.n):
            best_cost = float("inf")
            for o in range(n_opt):
                trial: list[int | None] = [None] * model.n
                trial[s] = o
                best_cost = min(best_cost, model.simulate(trial)["cost"])
            per_slot.append(best_cost)
        lower = sum(sorted(per_slot)[:filled])
        if lower > c.orcamento + 0.005:
            proofs.append({"codigo": "orcamento", "limite": c.orcamento, "obtido": round(lower, 2),
                           "mensagem": t("plan.prova.orcamento", lang, valor=lower, limite=c.orcamento)})
    return proofs


def _render_violation(v: dict[str, Any], lang: str | None) -> str:
    from comerbem.i18n import MACRO_UNITS, macro_name, t

    if v["codigo"] == "orcamento":
        return t("plan.viol.orcamento", lang, obtido=v["obtido"], limite=v["limite"])
    macro = v["macro"]
    kind = "min" if v["codigo"].endswith("_min") else "max"
    key = f"plan.viol.{v['periodo']}_{kind}"
    return t(key, lang, dia=v.get("dia") or "", macro=macro_name(macro, lang), obtido=v["obtido"],
             limite=v["limite"], unidade=MACRO_UNITS[macro])


def _collect_plan_lots(store: Any | None, catalog: dict[str, Any], ref: dt.date, prices: dict[str, tuple[float, str]]) -> list[dict[str, Any]]:
    ing_map = {g["id"]: g for g in catalog["ingredientes"]}
    lots: list[dict[str, Any]] = []
    if store is None or not hasattr(store, "state"):
        return lots
    for lot in store.state().get("lotes", []):
        if lot.get("status") != "ativo" or int(lot.get("excluido") or 0) == 1:
            continue
        qty = float(lot.get("quantidade") or 0.0)
        ing = ing_map.get(lot.get("ingrediente_id"))
        if qty <= 0 or ing is None or str(ing.get("basico")) == "1":
            continue
        eff = effective_expiry(lot, ing)
        if eff and dt.date.fromisoformat(eff) < ref:
            continue
        try:
            norm = estimate_lot_unit_price(lot, catalog)
        except (ValueError, KeyError):
            norm = None
        value = norm.price_per_base_unit if norm is not None else prices.get(ing["id"], (0.0, ""))[0]
        lots.append({
            "id": lot["id"], "ingrediente": ing.get("planejar_como") or ing["id"], "qtd": qty, "validade_efetiva": eff,
            "expira_ord": dt.date.fromisoformat(eff).toordinal() if eff else _FAR_FUTURE,
            "valor_unitario": value,
        })
    return lots


def _diagnose(
    model: _PlanModel,
    free_cap: int,
    capacity: int,
    violations: list[dict[str, Any]],
    constraints: Any,
    lang: str,
    rerun: Callable[[Any], dict[str, Any]],
    current_cost: float,
) -> dict[str, Any]:
    """Proofs + actionable suggestions for an infeasible plan."""
    from comerbem.i18n import MACRO_UNITS, macro_name, t
    from comerbem.models import PlanConstraints

    proofs = _prove_infeasible(model, free_cap, lang)
    codes = {v["codigo"] for v in violations}
    proven = {p["codigo"] for p in proofs}
    suggestions: list[str] = []
    out: dict[str, Any] = {"comprovado": proofs, "sugestoes": suggestions}
    base = constraints.to_dict()

    if "variedade" in codes or "variedade" in proven:
        need = model.n - constraints.max_livres
        suggestions.append(t("plan.sugestao.variedade", lang, valor=-(-need // len(model.options)),
                             livres=max(0, model.n - capacity)))

    macro_codes = sorted({v["macro"] for v in violations if v.get("macro")})
    if "orcamento" in codes:
        no_budget = rerun(PlanConstraints.from_dict({**base, "orcamento": None}))
        candidates = [no_budget["totais"]["custo_compras"]] if no_budget["status"] == "ok" else []
        if codes == {"orcamento"}:
            candidates.append(current_cost)  # the shown plan already meets every other target
        if candidates:
            out["custo_minimo_com_metas"] = min(candidates)
            suggestions.append(t("plan.sugestao.orcamento", lang, valor=min(candidates)))
        else:
            suggestions.append(t("plan.sugestao.metas_inatingiveis", lang))
        if macro_codes:
            no_targets = {k: v for k, v in base.items() if not any(k.startswith(m + "_") for m in PLAN_MACROS)}
            cheapest = rerun(PlanConstraints.from_dict({**no_targets, "orcamento": None}))
            out["custo_minimo_sem_metas"] = cheapest["totais"]["custo_compras"]
            if constraints.orcamento is not None and cheapest["totais"]["custo_compras"] > constraints.orcamento:
                suggestions.append(t("plan.sugestao.orcamento_minimo", lang, valor=cheapest["totais"]["custo_compras"]))

    if macro_codes:
        ranges: dict[str, Any] = {}
        per_day = _day_multiplicity(model)
        for macro in macro_codes:
            values = [m[PLAN_MACROS.index(macro)] for m in model.opt_macros]
            lo = _top_sum(values, model.full_size, per_day, largest=False)
            hi = _top_sum(values, model.full_size, per_day, largest=True)
            ranges[macro] = {"possivel_por_dia": [round(lo, 1), round(hi, 1)]}
            suggestions.append(t("plan.sugestao.macro", lang, macro=macro_name(macro, lang),
                                 minimo=lo, maximo=hi, unidade=MACRO_UNITS[macro]))
        out["faixas"] = ranges
    return out


def optimize_weekly_plan(
    store: Any | None = None,
    people: int = 2,
    constraints: Any = None,
    slots: list[dict[str, Any]] | None = None,
    catalog: dict[str, Any] | None = None,
    today: str | dt.date | None = None,
    offers: list[StoreOffer] | None = None,
    lang: str | None = None,
    days: int = 7,
    meals: list[str] | None = None,
    start_date: str | dt.date | None = None,
    max_evaluations: int = 40000,
    diagnose: bool = True,
    objective: str = "equilibrio",
) -> dict[str, Any]:
    """Budget- and macro-constrained weekly plan with FEFO priority and an infeasibility report.

    ``objective``: ``equilibrio`` (purchases + unused stock value - FEFO urgency, default)
    or ``custo`` (purchases only). Constraints always dominate the objective.

    Returns the greedy planner's keys (``plano``, ``compras``, ``sobras``, ``metodo``) plus
    ``status`` (ok | inviavel), ``dias`` (per-person daily nutrition), ``totais``,
    ``lista_compras``, ``violacoes``, ``diagnostico`` and human-readable ``mensagens``.
    """
    from comerbem.i18n import resolve_lang, t
    from comerbem.models import PlanConstraints

    lang = resolve_lang(lang)
    if objective not in _OBJECTIVE_WEIGHTS:
        raise ValueError(f"objetivo inválido: {objective} (use {', '.join(_OBJECTIVE_WEIGHTS)})")
    cat = catalog or load_catalog()
    if isinstance(constraints, dict) or constraints is None:
        constraints = PlanConstraints.from_dict(constraints)
    constraints.validate()
    people = int(people)
    if people < 1:
        raise ValueError("pessoas deve ser >= 1")
    ref = today_br() if today is None else (
        today if isinstance(today, dt.date) else dt.date.fromisoformat(str(today)[:10])
    )
    if slots is None:
        if days < 1:
            raise ValueError("dias deve ser >= 1")
        slots = build_default_week_slots(start_date=start_date or ref, days=days, meals=meals)
    if not slots:
        raise ValueError("nenhuma refeição para planejar (slots vazio)")
    slots = sorted(slots, key=lambda s: (str(s["data"])[:10], slots.index(s)))
    for slot in slots:
        dt.date.fromisoformat(str(slot["data"])[:10])  # raises on bad dates

    if offers is None:
        if store is not None and hasattr(store, "store_offers"):
            offers = store.store_offers()
        else:
            from comerbem.fixtures import synthetic_store_offers

            offers = synthetic_store_offers()
    prices = ingredient_unit_prices(cat, offers, store)
    options = _build_meal_options(cat, constraints, people)
    lots = _collect_plan_lots(store, cat, ref, prices)
    model = _PlanModel(slots, options, lots, prices, constraints)

    capacity = _plan_capacity(len(options), constraints.max_repeticoes, constraints.sem_repetir_seguidas, model.n)
    free_cap = max(constraints.max_livres, model.n - capacity)

    weights = _OBJECTIVE_WEIGHTS[objective]
    best_assign, best_score, starts, rounds = _search(model, free_cap, weights, max_evaluations)

    sim = model.simulate(best_assign, detail=True)
    violations = model.violations(sim)
    free_count = sum(1 for x in best_assign if x is None)
    if free_count > constraints.max_livres:
        violations.insert(0, {"codigo": "variedade", "periodo": "semana", "dia": None,
                              "limite": constraints.max_livres, "obtido": free_count})
    status = "ok" if not violations else "inviavel"

    # ---- assemble output -------------------------------------------------
    plan_entries: list[dict[str, Any]] = []
    compras: dict[str, float] = {}
    stock_value_used = 0.0
    for s, entry in enumerate(sim["entries"]):
        slot = slots[s]
        base = {"slot": slot["id"], "data": str(slot["data"])[:10], "refeicao": slot.get("refeicao")}
        o = entry["opt"]
        if o is None:
            plan_entries.append({**base, "receita": None, "nome": t("plan.livre", lang), "componentes": [],
                                 "custo_compras": 0.0, "custo_estoque": 0.0, "urgencia": 0.0, "uso": [],
                                 **{n: 0.0 for n in PLAN_MACROS}})
            continue
        opt = options[o]
        used = [{"lote": model.lots[li]["id"], "q": round(q, 3)} for li, q in entry["uso"]]
        used_value = sum(q * model.lot_value[li] for li, q in entry["uso"])
        stock_value_used += used_value
        for ing_k, q in entry["compras"]:
            ing_id = model.ing_ids[ing_k]
            compras[ing_id] = compras.get(ing_id, 0.0) + q
        plan_entries.append({
            **base, "receita": opt["id"], "nome": opt["nome"], "componentes": opt["componentes"],
            "custo_compras": round(entry["custo"], 2), "custo_estoque": round(used_value, 2),
            "urgencia": round(entry["urgencia"], 3), "uso": used,
            **dict(zip(PLAN_MACROS, opt["macros"])),
        })

    ing_map = {g["id"]: g for g in cat["ingredientes"]}
    shopping = []
    estimated: list[str] = []
    for ing_id in sorted(compras):
        price, source = prices.get(ing_id, (0.0, "sem_preco"))
        shopping.append({
            "ingrediente_id": ing_id, "nome": ing_map[ing_id]["nome"],
            "quantidade": round(compras[ing_id], 1), "unidade": ing_map[ing_id]["unidade_base"],
            "custo_estimado": round(compras[ing_id] * price, 2), "preco_origem": source,
        })
        if source in ("categoria", "global"):
            estimated.append(ing_map[ing_id]["nome"])

    day_rows = []
    partial_days = []
    for d, tot in enumerate(sim["day_tot"]):
        day_iso = dt.date.fromordinal(model.days[d]).isoformat()
        full = len(model.day_slots[d]) == model.full_size and sim["day_free"][d] == 0
        if not full:
            partial_days.append(day_iso)
        day_rows.append({
            "data": day_iso, "refeicoes": len(model.day_slots[d]) - sim["day_free"][d], "completo": full,
            **{n: round(tot[k], 1) for k, n in enumerate(PLAN_MACROS)},
        })
    week = {m: round(sum(r[m] for r in day_rows), 1) for m in PLAN_MACROS}

    at_risk = []
    for li in model.at_risk:
        left = sim["qty"][li]
        if left > 1e-9:
            lot = model.lots[li]
            at_risk.append({"lote": lot["id"], "ingrediente_id": lot["ingrediente"], "quantidade": round(left, 1),
                            "validade_efetiva": lot["validade_efetiva"], "valor": round(left * model.lot_value[li], 2)})

    remaining = [
        {"id": lot["id"], "ingrediente": lot["ingrediente"], "qtd": round(sim["qty"][k], 3),
         "validade_efetiva": lot["validade_efetiva"]}
        for k, lot in enumerate(model.lots) if sim["qty"][k] > 1e-9
    ]

    messages = [t(f"plan.status.{status}", lang)]
    for v in violations:
        if v["codigo"] == "variedade":
            v["mensagem"] = t("plan.viol.variedade", lang, vagas=model.n - constraints.max_livres,
                              capacidade=capacity, opcoes=len(options), max_rep=constraints.max_repeticoes)
        else:
            v["mensagem"] = _render_violation(v, lang)
        messages.append(v["mensagem"])
    warnings = []
    if estimated:
        warnings.append(t("plan.aviso.preco_estimado", lang, itens=", ".join(estimated)))
    if partial_days and any(p == "dia" and lo is not None for _, p, lo, _ in model.bounds):
        warnings.append(t("plan.aviso.dias_parciais", lang, dias=", ".join(partial_days)))
    if at_risk:
        names = ", ".join(sorted({ing_map[r["ingrediente_id"]]["nome"] for r in at_risk}))
        warnings.append(t("plan.em_risco", lang, itens=names))

    diagnostics: dict[str, Any] = {"comprovado": [], "sugestoes": []}
    if status == "inviavel" and diagnose:
        diagnostics = _diagnose(
            model, free_cap, capacity, violations, constraints, lang,
            rerun=lambda cons: optimize_weekly_plan(
                store=store, people=people, constraints=cons, slots=slots, catalog=cat, today=ref,
                offers=offers, lang=lang, max_evaluations=max(3000, max_evaluations // 3),
                diagnose=False, objective="custo",
            ),
            current_cost=round(sim["cost"], 2),
        )
        messages.extend(p["mensagem"] for p in diagnostics["comprovado"])
        messages.extend(diagnostics["sugestoes"])

    planned = [e for e in plan_entries if e["receita"]]
    full_rows = [r for r in day_rows if r["completo"]] or day_rows
    messages.append(t(
        "plan.resumo", lang, custo=round(sim["cost"], 2), refeicoes=len(planned),
        kcal=sum(r["kcal"] for r in full_rows) / len(full_rows),
        proteina=sum(r["proteina"] for r in full_rows) / len(full_rows),
    ))

    return {
        "metodo": "otimizado",
        "status": status,
        "idioma": lang,
        "pessoas": people,
        "restricoes": constraints.to_dict(),
        "plano": plan_entries,
        "compras": {k: round(v, 3) for k, v in sorted(compras.items())},
        "lista_compras": shopping,
        "sobras": remaining,
        "dias": day_rows,
        "semana": week,
        "totais": {
            "custo_compras": round(sim["cost"], 2),
            "custo_estoque_usado": round(stock_value_used, 2),
            "custo_total": round(sim["cost"] + stock_value_used, 2),
            "urgencia": round(sim["urgency"], 3),
            "valor_em_risco": round(sim["waste"], 2),
            "refeicoes_planejadas": len(planned),
            "refeicoes_livres": free_count,
            "usam_estoque": sum(1 for e in planned if e["uso"]),
        },
        "estoque_em_risco": at_risk,
        "violacoes": violations,
        "diagnostico": diagnostics,
        "avisos": warnings,
        "mensagens": list(dict.fromkeys(messages)),
        "objetivo": objective,
        "busca": {"avaliacoes": model.evaluations, "inicios": starts, "rodadas_ils": rounds,
                  "limite_avaliacoes": max_evaluations},
    }


def format_optimized_plan(result: dict[str, Any], lang: str | None = None) -> str:
    """Human-readable report of :func:`optimize_weekly_plan` (PT-BR or English)."""
    from comerbem.i18n import resolve_lang, t

    lang = resolve_lang(lang or result.get("idioma"))
    rec_names = {r["id"]: r["nome"] for r in load_catalog()["receitas"]}
    messages = result["mensagens"]
    lines = [messages[0]]
    lines += [f"  ! {v['mensagem']}" for v in result["violacoes"]]
    for entry in result["plano"]:
        meal = t(f"ref.{entry['refeicao']}", lang) if entry.get("refeicao") else ""
        if entry["receita"] is None:
            lines.append(f"- {entry['data']} {meal}: {t('plan.livre', lang)}")
            continue
        name = " + ".join(rec_names.get(c, c) for c in entry["componentes"])
        lines.append(t("plan.tabela.refeicao", lang, data=entry["data"], refeicao=meal, nome=name,
                       custo=entry["custo_compras"], kcal=entry["kcal"], proteina=entry["proteina"],
                       estoque=f" · {t('plan.usa_estoque', lang)}" if entry["uso"] else ""))
    lines.append(t("plan.tabela.dias", lang))
    for day in result["dias"]:
        lines.append(t("plan.tabela.dia", lang, parcial="" if day["completo"] else t("plan.tabela.parcial", lang), **{k: day[k] for k in ("data", "kcal", "proteina", "carbo", "gordura")}))
    if result["lista_compras"]:
        lines.append(t("plan.tabela.compras", lang))
        for item in result["lista_compras"]:
            mark = t("plan.tabela.estimado", lang) if item["preco_origem"] in ("categoria", "global") else ""
            lines.append(f"  {item['nome']}: {item['quantidade']:g} {item['unidade']} · R$ {item['custo_estimado']:.2f}{mark}")
    shown = {messages[0]} | {v["mensagem"] for v in result["violacoes"]}
    lines += [m for m in messages[1:] if m not in shown]
    lines += [f"({w})" for w in result["avisos"]]
    return "\n".join(lines)


def plan_request(store: Any, body: dict[str, Any], catalog: dict[str, Any] | None = None) -> dict[str, Any]:
    """Run the weekly planner from a JSON body (HTTP API / dispatcher).

    Uses the optimizer when ``metodo`` is ``otimizado`` or ``restricoes`` is given;
    otherwise the v1 greedy FEFO planner (backwards compatible).
    """
    if not isinstance(body, dict):
        raise ValueError("corpo da requisição deve ser um objeto JSON")
    method = body.get("metodo") or ("otimizado" if body.get("restricoes") is not None else "guloso")
    if method not in ("guloso", "otimizado"):
        raise ValueError(f"metodo inválido: {method} (use guloso, otimizado)")
    people = int(body.get("pessoas") or 2)
    if method == "guloso":
        return plan_weekly_for_store(store, people=people, slots=body.get("slots"), catalog=catalog, today=body.get("hoje"))
    restricoes = body.get("restricoes")
    if restricoes is not None and not isinstance(restricoes, dict):
        raise ValueError("'restricoes' deve ser um objeto")
    from comerbem.models import PlanConstraints

    meals = body.get("refeicoes")
    if isinstance(meals, str):
        meals = [m.strip() for m in meals.split(",") if m.strip()]
    return optimize_weekly_plan(
        store,
        people=people,
        constraints=PlanConstraints.from_dict(restricoes),
        slots=body.get("slots"),
        catalog=catalog,
        today=body.get("hoje"),
        lang=body.get("idioma"),
        days=int(body.get("dias") or 7),
        meals=meals,
        start_date=body.get("inicio"),
        objective=body.get("objetivo") or "equilibrio",
    )


# ---------- Nutrition goals & dish badges (exact parity with web/js/core.js) ----------
#
# Goals are per person, per day, for the *planned* meals (e.g. lunch + dinner). Each goal
# has optional "min"/"max" and "planejar" (also enforce it in the weekly optimizer; the
# others only drive badges and the dashboard). A meal's share of a daily goal is
# goal / meals_per_day. Badges compare a dish (per person) with that share:
#   + proteina_alta / fibra_alta : >= 1.25 x share of the protein / fiber minimum
#   + carbo_qualidade           : carbs >= 15 g and carbs:fiber <= 10:1 (whole-food rule of thumb)
#   - <nutriente>_alto          : above the share of any maximum (sodium, sugar, ...)

GOAL_PRESETS: dict[str, dict[str, dict[str, Any]]] = {
    "equilibrado": {
        "kcal": {"min": 1100, "max": 1600, "planejar": True},
        "proteina": {"min": 60, "planejar": True},
        "carbo": {"min": 130, "max": 220},
        "gordura": {"max": 60},
        "fibra": {"min": 18},
        "acucar": {"max": 25},
        "gordura_sat": {"max": 15},
        "sodio": {"max": 1500},
        "colesterol": {"max": 300},
    },
    "mais_proteina": {
        "kcal": {"min": 1150, "max": 1700, "planejar": True},
        "proteina": {"min": 90, "planejar": True},
        "carbo": {"min": 100, "max": 200},
        "gordura": {"max": 65},
        "fibra": {"min": 18},
        "acucar": {"max": 20},
        "gordura_sat": {"max": 15},
        "sodio": {"max": 1500},
        "colesterol": {"max": 300},
    },
    "leve": {
        "kcal": {"min": 900, "max": 1300, "planejar": True},
        "proteina": {"min": 55, "planejar": True},
        "carbo": {"min": 90, "max": 170},
        "gordura": {"max": 45},
        "fibra": {"min": 18},
        "acucar": {"max": 20},
        "gordura_sat": {"max": 12},
        "sodio": {"max": 1200},
        "colesterol": {"max": 250},
    },
}
DEFAULT_GOAL_PRESET = "equilibrado"
DEFAULT_SIDES: tuple[str, ...] = ("arroz_branco", "feijao_carioca")
POSITIVE_BADGE_FACTOR = 1.25
GOOD_CARB_MIN_G = 15.0
GOOD_CARB_MAX_RATIO = 10.0
_POSITIVE_BADGES: tuple[tuple[str, str], ...] = (("proteina", "proteina_alta"), ("fibra", "fibra_alta"))


def _round_js(x: float, digits: int = 1) -> float:
    """Half-up rounding identical to JS Math.round(x * 10^d) / 10^d (non-negative values)."""
    factor = 10**digits
    return math.floor(x * factor + 0.5) / factor


def recipe_nutrition(recipe_id: str, catalog: dict[str, Any] | None = None) -> dict[str, float]:
    """Unrounded per-serving nutrition of a recipe (optional lines excluded)."""
    cat = catalog or load_catalog()
    index = catalog_index(cat)
    if recipe_id not in index.rec:
        raise KeyError(f"receita desconhecida: {recipe_id}")
    recipe = index.rec[recipe_id]
    ing_map = index.ing
    totals = {n: 0.0 for n in NUTRIENTS}
    for line in recipe["ingredientes"]:
        if str(line.get("opcional")) == "1":
            continue
        ing = ing_map.get(line["ingrediente_id"])
        if ing is None:
            continue
        try:
            base = convert_to_base(float(line["quantidade"]), line["unidade"], ing["id"], cat)
        except (ValueError, KeyError):
            base = 0.0
        div = 1.0 if ing["unidade_base"] == "un" else 100.0
        for n in NUTRIENTS:
            totals[n] += base * float(ing.get(f"{n}_100", 0.0)) / div
    return {n: v / float(recipe["porcoes"]) for n, v in totals.items()}


def recipe_weight_g(recipe_id: str, catalog: dict[str, Any] | None = None) -> float:
    """Approximate prepared weight of one serving in grams (optional lines excluded, unrounded)."""
    cat = catalog or load_catalog()
    index = catalog_index(cat)
    if recipe_id not in index.rec:
        raise KeyError(f"receita desconhecida: {recipe_id}")
    recipe = index.rec[recipe_id]
    total = 0.0
    for line in recipe["ingredientes"]:
        if str(line.get("opcional")) == "1":
            continue
        ing = index.ing.get(line["ingrediente_id"])
        if ing is None:
            continue
        try:
            base = convert_to_base(float(line["quantidade"]), line["unidade"], ing["id"], cat)
        except (ValueError, KeyError):
            base = 0.0
        total += base * float(ing.get("g_por_base", 1.0))
    return total / float(recipe["porcoes"])


def meal_weight_g(components: list[str], catalog: dict[str, Any] | None = None) -> float:
    """Approximate weight of one person's meal (one serving of each component), 1 decimal."""
    cat = catalog or load_catalog()
    return _round_js(sum(recipe_weight_g(c, cat) for c in components))


def meal_components(recipe_id: str, catalog: dict[str, Any] | None = None, sides: tuple[str, ...] = DEFAULT_SIDES) -> list[str]:
    """A 'mistura' is served with the sides (rice & beans); other dishes stand alone."""
    cat = catalog or load_catalog()
    recipe = next((r for r in cat["receitas"] if r["id"] == recipe_id), None)
    if recipe is None:
        raise KeyError(f"receita desconhecida: {recipe_id}")
    if recipe["tipo"] != "mistura":
        return [recipe_id]
    return [recipe_id] + [s for s in sides if s != recipe_id]


def meal_nutrition(components: list[str], catalog: dict[str, Any] | None = None) -> dict[str, float]:
    """Per-person nutrition of a meal (sum of one serving of each component), 1 decimal."""
    cat = catalog or load_catalog()
    totals = {n: 0.0 for n in NUTRIENTS}
    for comp in components:
        for n, v in recipe_nutrition(comp, cat).items():
            totals[n] += v
    return {n: _round_js(v) for n, v in totals.items()}


def validate_goals(goals: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    """Normalize goals {nutrient: {min, max, planejar}}; None -> default preset."""
    if goals is None:
        goals = GOAL_PRESETS[DEFAULT_GOAL_PRESET]
    if not isinstance(goals, dict):
        raise ValueError("metas devem ser um objeto {nutriente: {min, max}}")
    out: dict[str, dict[str, Any]] = {}
    for nutrient, spec in goals.items():
        if nutrient not in NUTRIENTS:
            raise ValueError(f"nutriente desconhecido: {nutrient}")
        if spec is None:
            continue
        if not isinstance(spec, dict):
            raise ValueError(f"meta inválida para {nutrient}")
        lo, hi = spec.get("min"), spec.get("max")
        lo = None if lo in (None, "") else float(lo)
        hi = None if hi in (None, "") else float(hi)
        if (lo is not None and lo < 0) or (hi is not None and hi < 0):
            raise ValueError(f"{nutrient}: metas não podem ser negativas")
        if lo is not None and hi is not None and lo > hi:
            raise ValueError(f"{nutrient}: mínimo maior que o máximo")
        if lo is None and hi is None:
            continue
        out[nutrient] = {"min": lo, "max": hi, "planejar": bool(spec.get("planejar"))}
    return out


def nutrition_badges(
    nutrition: dict[str, float],
    goals: dict[str, Any] | None = None,
    meals_per_day: int = 2,
    limites_100g: dict[str, float] | None = None,
    peso_g: float | None = None,
) -> list[dict[str, Any]]:
    """Positive/negative badges for one dish (per person) relative to the user's goals.

    With ``limites_100g`` (e.g. from a health profile) and the meal weight ``peso_g``, adds
    ``<n>_alto_em`` when the meal has at least that much of the nutrient per 100 g.
    """
    metas = validate_goals(goals)
    per_day = max(1, int(meals_per_day))
    badges: list[dict[str, Any]] = []
    for nutrient, code in _POSITIVE_BADGES:
        lo = metas.get(nutrient, {}).get("min")
        if lo:
            share = lo / per_day
            if nutrition[nutrient] >= POSITIVE_BADGE_FACTOR * share:
                badges.append({"codigo": code, "tipo": "bom", "nutriente": nutrient,
                               "valor": nutrition[nutrient], "referencia": _round_js(share)})
    carbs, fiber = nutrition["carbo"], nutrition["fibra"]
    if carbs >= GOOD_CARB_MIN_G and fiber > 0 and carbs / fiber <= GOOD_CARB_MAX_RATIO:
        badges.append({"codigo": "carbo_qualidade", "tipo": "bom", "nutriente": "carbo",
                       "valor": carbs, "referencia": _round_js(carbs / fiber)})
    for nutrient in NUTRIENTS:
        hi = metas.get(nutrient, {}).get("max")
        if hi is None:
            continue
        share = hi / per_day
        if nutrition[nutrient] > share:
            badges.append({"codigo": f"{nutrient}_alto", "tipo": "ruim", "nutriente": nutrient,
                           "valor": nutrition[nutrient], "referencia": _round_js(share)})
    if limites_100g and peso_g and peso_g > 0:
        for nutrient in NUTRIENTS:
            limit = limites_100g.get(nutrient)
            if limit is None or float(limit) <= 0:
                continue
            per100 = nutrition[nutrient] * 100 / peso_g
            if per100 >= float(limit):
                badges.append({"codigo": f"{nutrient}_alto_em", "tipo": "ruim", "nutriente": nutrient,
                               "valor": _round_js(per100), "referencia": float(limit)})
    return badges


def goals_to_constraints(goals: dict[str, Any] | None) -> dict[str, float]:
    """Optimizer constraints (daily, per person) for goals marked 'planejar'."""
    out: dict[str, float] = {}
    for nutrient, spec in validate_goals(goals).items():
        if not spec["planejar"]:
            continue
        if spec["min"] is not None:
            out[f"{nutrient}_dia_min"] = spec["min"]
        if spec["max"] is not None:
            out[f"{nutrient}_dia_max"] = spec["max"]
    return out
