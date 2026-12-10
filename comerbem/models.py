"""Domain models for comerBem (pure Python 3.11+ stdlib dataclasses)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(slots=True)
class Category:
    """Supermarket section and display ordering for ingredients."""

    id: str
    nome: str
    secao_mercado: str
    ordem: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class Unit:
    """Measurement unit with optional base conversion factor."""

    codigo: str
    nome_singular: str
    nome_plural: str
    abreviacao: str
    tipo: str  # massa | volume | contagem | especifica | qualitativa
    fator_base: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class NutritionProfile:
    """Nutritional metadata per 100g / 100ml / 1 unit of an ingredient."""

    kcal_100: float
    proteina_100: float
    carbo_100: float = 0.0
    gordura_100: float = 0.0
    fibra_100: float = 0.0
    acucar_100: float = 0.0  # g
    gordura_sat_100: float = 0.0  # g
    sodio_100: float = 0.0  # mg
    colesterol_100: float = 0.0  # mg
    fonte_nutricional: str = "tabela_sintetica_v2"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class Ingredient:
    """Catalog ingredient with shelf-life defaults and nutritional profile."""

    id: str
    nome: str
    categoria_id: str
    unidade_base: str  # g | ml | un
    armazenamento: str  # geladeira | freezer | despensa | fruteira
    validade_padrao_dias: int
    aberto_dias: int | None = None
    basico: bool = False
    sinonimos: list[str] = field(default_factory=list)
    nutrition: NutritionProfile | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "id": self.id,
            "nome": self.nome,
            "categoria_id": self.categoria_id,
            "unidade_base": self.unidade_base,
            "armazenamento": self.armazenamento,
            "validade_padrao_dias": self.validade_padrao_dias,
            "aberto_dias": self.aberto_dias,
            "basico": 1 if self.basico else 0,
            "sinonimos": "; ".join(self.sinonimos),
        }
        if self.nutrition is not None:
            data.update(self.nutrition.to_dict())
        return data


@dataclass(slots=True)
class Conversion:
    """Ingredient-specific unit conversion to base unit."""

    ingrediente_id: str
    unidade: str
    qtd_base: float
    observacao: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class RecipeIngredient:
    """Single ingredient line inside a recipe."""

    receita_id: str
    ingrediente_id: str
    quantidade: float
    unidade: str
    opcional: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "receita_id": self.receita_id,
            "ingrediente_id": self.ingrediente_id,
            "quantidade": self.quantidade,
            "unidade": self.unidade,
            "opcional": 1 if self.opcional else 0,
        }


@dataclass(slots=True)
class Recipe:
    """Household meal recipe with serving count and ingredient lines."""

    id: str
    nome: str
    tipo: str  # prato_unico | base | mistura | guarnicao | salada | cafe_lanche
    porcoes: int
    ingredientes: list[RecipeIngredient] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "nome": self.nome,
            "tipo": self.tipo,
            "porcoes": self.porcoes,
            "ingredientes": [line.to_dict() for line in self.ingredientes],
        }


@dataclass(slots=True)
class Lot:
    """Individual package/portion tracked in household inventory with its own expiry."""

    id: str
    ingrediente_id: str
    quantidade: float
    local: str = "geladeira"
    descricao: str | None = None
    gtin: str | None = None
    quantidade_inicial: float | None = None
    data_compra: str | None = None
    validade: str | None = None
    validade_origem: str = "usuario"
    aberto_em: str | None = None
    preco_total: float | None = None
    origem: str = "manual"
    status: str = "ativo"
    criado_em: str | None = None
    atualizado_em: str | None = None
    excluido: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class Movement:
    """Immutable ledger entry for stock entry, consumption, discard, or adjustment."""

    id: str
    lote_id: str
    tipo: str  # entrada | consumo | descarte | ajuste
    quantidade: float
    criado_em: str
    motivo: str | None = None
    valor_estimado: float | None = None
    refeicao_id: str | None = None
    a_tempo: bool | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class ShoppingItem:
    """Item on the household shopping list."""

    id: str
    descricao: str
    ingrediente_id: str | None = None
    quantidade: float | None = None
    unidade: str | None = None
    origem: str | None = "manual"
    comprado: int = 0
    atualizado_em: str | None = None
    excluido: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class PackSize:
    """Parsed pack size normalized to canonical base unit (g, ml, or un)."""

    multiplier: int
    unit_quantity: float
    unit: str
    base_quantity: float
    base_unit: str  # g | ml | un
    raw_text: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class NormalizedPrice:
    """Canonical unit price for fair cross-pack and cross-store comparison."""

    total_price: float
    base_quantity: float
    base_unit: str  # g | ml | un
    price_per_base_unit: float  # BRL per g, ml, or un
    display_unit: str  # kg | L | un
    price_per_display_unit: float  # BRL per kg, L, or un
    pack_label: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class StoreOffer:
    """Synthetic offline product offer from a store."""

    id: str
    loja: str
    ingrediente_id: str
    produto: str
    embalagem: str
    quantidade: float
    unidade: str
    preco: float
    atualizado_em: str = "2026-11-11T12:00:00Z"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class UnitValueRank:
    """Store offer ranked by normalized unit value."""

    rank: int
    offer: StoreOffer
    normalized: NormalizedPrice
    savings_vs_max_pct: float
    savings_vs_median_pct: float
    is_best_value: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "rank": self.rank,
            "offer": self.offer.to_dict(),
            "normalized": self.normalized.to_dict(),
            "savings_vs_max_pct": self.savings_vs_max_pct,
            "savings_vs_median_pct": self.savings_vs_median_pct,
            "is_best_value": self.is_best_value,
        }


@dataclass(slots=True)
class BasketItem:
    """Requested ingredient and quantity for multi-store basket comparison."""

    ingrediente_id: str
    quantidade: float
    unidade: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class BasketLineQuote:
    """Single item quote inside a store basket evaluation."""

    ingrediente_id: str
    ingrediente_nome: str
    requested_base_qty: float
    base_unit: str
    offer: StoreOffer
    packs_needed: int
    pack_cost: float
    proportional_cost: float
    price_per_display_unit: float
    display_unit: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "ingrediente_id": self.ingrediente_id,
            "ingrediente_nome": self.ingrediente_nome,
            "requested_base_qty": self.requested_base_qty,
            "base_unit": self.base_unit,
            "offer": self.offer.to_dict(),
            "packs_needed": self.packs_needed,
            "pack_cost": self.pack_cost,
            "proportional_cost": self.proportional_cost,
            "price_per_display_unit": self.price_per_display_unit,
            "display_unit": self.display_unit,
        }


@dataclass(slots=True)
class StoreBasketSummary:
    """Aggregated basket quote for a single store."""

    loja: str
    total_pack_cost: float
    total_proportional_cost: float
    matched_count: int
    total_requested: int
    coverage_ratio: float
    missing_items: list[str]
    lines: list[BasketLineQuote]
    rank: int = 0
    savings_vs_most_expensive: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "loja": self.loja,
            "total_pack_cost": self.total_pack_cost,
            "total_proportional_cost": self.total_proportional_cost,
            "matched_count": self.matched_count,
            "total_requested": self.total_requested,
            "coverage_ratio": self.coverage_ratio,
            "missing_items": list(self.missing_items),
            "lines": [line.to_dict() for line in self.lines],
            "rank": self.rank,
            "savings_vs_most_expensive": self.savings_vs_most_expensive,
        }


@dataclass(slots=True)
class StoreComparisonReport:
    """Complete multi-store basket comparison report."""

    cheapest_store: str | None
    cheapest_total: float | None
    most_expensive_store: str | None
    potential_savings: float
    stores: list[StoreBasketSummary]
    cheapest_per_item: dict[str, dict[str, Any]]

    def to_dict(self) -> dict[str, Any]:
        return {
            "cheapest_store": self.cheapest_store,
            "cheapest_total": self.cheapest_total,
            "most_expensive_store": self.most_expensive_store,
            "potential_savings": self.potential_savings,
            "stores": [s.to_dict() for s in self.stores],
            "cheapest_per_item": self.cheapest_per_item,
        }


@dataclass(slots=True)
class MealIngredientCost:
    """Cost and macro contribution of one ingredient in a meal."""

    ingrediente_id: str
    nome: str
    base_quantity: float
    base_unit: str
    unit_price_source: str  # stock | store | none
    store_name: str | None
    estimated_cost: float | None
    kcal: float
    proteina_g: float
    carbo_g: float
    gordura_g: float
    fibra_g: float
    opcional: bool = False
    acucar_g: float = 0.0
    gordura_sat_g: float = 0.0
    sodio_mg: float = 0.0
    colesterol_mg: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class MealCostBreakdown:
    """Costing and nutrition summary for a recipe at a requested serving count."""

    receita_id: str
    nome: str
    tipo: str
    servings: int
    total_cost: float
    cost_per_serving: float
    priced_items: int
    total_items: int
    total_kcal: float
    kcal_per_serving: float
    total_proteina_g: float
    proteina_per_serving: float
    total_carbo_g: float
    carbo_per_serving: float
    total_gordura_g: float
    gordura_per_serving: float
    total_fibra_g: float
    fibra_per_serving: float
    ingredients: list[MealIngredientCost]
    total_acucar_g: float = 0.0
    acucar_per_serving: float = 0.0
    total_gordura_sat_g: float = 0.0
    gordura_sat_per_serving: float = 0.0
    total_sodio_mg: float = 0.0
    sodio_mg_per_serving: float = 0.0
    total_colesterol_mg: float = 0.0
    colesterol_mg_per_serving: float = 0.0

    def nutrition_per_serving(self) -> dict[str, float]:
        """Per-serving nutrition keyed by NUTRIENTS."""
        return {
            "kcal": self.kcal_per_serving,
            "proteina": self.proteina_per_serving,
            "carbo": self.carbo_per_serving,
            "gordura": self.gordura_per_serving,
            "fibra": self.fibra_per_serving,
            "acucar": self.acucar_per_serving,
            "gordura_sat": self.gordura_sat_per_serving,
            "sodio": self.sodio_mg_per_serving,
            "colesterol": self.colesterol_mg_per_serving,
        }

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["ingredients"] = [item.to_dict() for item in self.ingredients]
        data["nutricao_porcao"] = self.nutrition_per_serving()
        return data


# ---------- Receipt & pantry free-text parsing (v2) ----------


@dataclass(slots=True)
class ReceiptMatchCandidate:
    """Alternative catalog ingredient suggested for a parsed receipt/pantry line."""

    id: str
    nome: str
    escore: float
    via: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class ReceiptItem:
    """One purchased/stocked product parsed from a supermarket slip or pantry note.

    Raw quantity evidence (`contagem`, `medida`, `embalagem`, `por_embalagem`) is kept
    separately from the resolved `quantidade_base`, so the quantity can be recomputed
    when the user re-assigns the line to another ingredient during preview.
    """

    chave: str  # stable key for user adjustments: "7" or "7.2" (line 7, 2nd item)
    linha: int  # 1-based line number in the pasted text
    texto: str  # original text segment
    descricao: str  # cleaned description shown to the user
    termo: str  # normalized term used for matching / synonym learning
    ingrediente_id: str | None = None
    ingrediente_nome: str | None = None
    escore: float = 0.0
    via: str | None = None
    confianca: str = "nenhuma"  # alta | media | baixa | nenhuma
    alternativas: list[ReceiptMatchCandidate] = field(default_factory=list)
    contagem: float | None = None  # number of packages / pieces
    contagem_unidade: str | None = None  # un | dz | pe | maco | lata | ... (None = package)
    medida: float | None = None  # explicit amount (e.g. 1.235 for "1,235 KG")
    medida_unidade: str | None = None  # g | kg | ml | l
    embalagem: PackSize | None = None  # pack size found in the description
    por_embalagem: int | None = None  # "C/12" pieces per package
    embalagens: int | None = None  # resolved number of physical packages (when known)
    quantidade_base: float | None = None
    unidade_base: str | None = None
    quantidade_origem: str | None = None  # medida|embalagem|contagem|conversao|embalagem_tipica|assumida|ajuste
    preco_unitario: float | None = None
    preco_total: float | None = None
    desconto: float = 0.0
    validade: str | None = None
    validade_origem: str = "estimada"  # usuario | estimada
    validade_trecho: str | None = None
    validade_estimada: str | None = None  # effective expiry preview (catalog default when no date)
    aberto_em: str | None = None
    local: str | None = None
    local_origem: str | None = None  # texto | secao | catalogo | ajuste
    gtin: str | None = None
    seq: int | None = None  # item number printed on the receipt
    status: str = "nao_reconhecido"  # pronto|revisar|incerto|sem_quantidade|nao_reconhecido|nao_alimento|cancelado|ignorado
    avisos: list[str] = field(default_factory=list)  # computed warnings (recomputed on adjustment)
    observacoes: list[str] = field(default_factory=list)  # parse-time facts (discount, cancelled...)

    @property
    def preco_liquido(self) -> float | None:
        if self.preco_total is None:
            return None
        return round(max(0.0, self.preco_total - self.desconto), 2)

    def to_dict(self) -> dict[str, Any]:
        return {
            "chave": self.chave,
            "linha": self.linha,
            "texto": self.texto,
            "descricao": self.descricao,
            "termo": self.termo,
            "ingrediente_id": self.ingrediente_id,
            "ingrediente_nome": self.ingrediente_nome,
            "escore": self.escore,
            "via": self.via,
            "confianca": self.confianca,
            "alternativas": [alt.to_dict() for alt in self.alternativas],
            "contagem": self.contagem,
            "contagem_unidade": self.contagem_unidade,
            "medida": self.medida,
            "medida_unidade": self.medida_unidade,
            "embalagem": self.embalagem.to_dict() if self.embalagem else None,
            "por_embalagem": self.por_embalagem,
            "embalagens": self.embalagens,
            "quantidade_base": self.quantidade_base,
            "unidade_base": self.unidade_base,
            "quantidade_origem": self.quantidade_origem,
            "preco_unitario": self.preco_unitario,
            "preco_total": self.preco_total,
            "desconto": self.desconto,
            "preco_liquido": self.preco_liquido,
            "validade": self.validade,
            "validade_origem": self.validade_origem,
            "validade_trecho": self.validade_trecho,
            "validade_estimada": self.validade_estimada,
            "aberto_em": self.aberto_em,
            "local": self.local,
            "local_origem": self.local_origem,
            "gtin": self.gtin,
            "seq": self.seq,
            "status": self.status,
            "importavel": self.status in ("pronto", "revisar"),
            "avisos": list(self.avisos),
            "observacoes": list(self.observacoes),
        }


@dataclass(slots=True)
class IgnoredLine:
    """Non-product line skipped by the parser (header, total, payment, separator...)."""

    linha: int
    texto: str
    motivo: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class ReceiptParseResult:
    """Full preview of a parsed receipt or pantry note (nothing is written yet)."""

    modo: str  # recibo | despensa
    referencia: str  # "today" used for relative dates (YYYY-MM-DD)
    data_compra: str
    digest: str  # FNV-1a of normalized text + purchase date + mode (idempotent op ids)
    itens: list[ReceiptItem]
    ignoradas: list[IgnoredLine]
    emitente: str | None = None
    total_declarado: float | None = None
    idioma: str = "pt"  # language of human-readable warnings (pt | en)

    @property
    def total_itens(self) -> float:
        return round(
            sum(i.preco_liquido or 0.0 for i in self.itens if i.status != "cancelado"), 2
        )

    @property
    def conferencia(self) -> str:
        """'ok' when item prices add up to the printed total, 'divergente' otherwise."""
        if self.total_declarado is None:
            return "sem_total"
        return "ok" if abs(self.total_itens - self.total_declarado) <= 0.05 else "divergente"

    def resumo(self) -> dict[str, Any]:
        by_status: dict[str, int] = {}
        for item in self.itens:
            by_status[item.status] = by_status.get(item.status, 0) + 1
        return {
            "itens": len(self.itens),
            "importaveis": sum(1 for i in self.itens if i.status in ("pronto", "revisar")),
            "por_status": dict(sorted(by_status.items())),
            "ignoradas": len(self.ignoradas),
            "total_itens": self.total_itens,
            "total_declarado": self.total_declarado,
            "conferencia": self.conferencia,
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "modo": self.modo,
            "idioma": self.idioma,
            "referencia": self.referencia,
            "data_compra": self.data_compra,
            "digest": self.digest,
            "emitente": self.emitente,
            "total_declarado": self.total_declarado,
            "total_itens": self.total_itens,
            "conferencia": self.conferencia,
            "resumo": self.resumo(),
            "itens": [item.to_dict() for item in self.itens],
            "ignoradas": [line.to_dict() for line in self.ignoradas],
        }


# ---------- Budget- & macro-constrained weekly meal planning (v2) ----------

# Nutrients tracked per ingredient/recipe/plan (per person). sodio & colesterol are in mg.
NUTRIENTS: tuple[str, ...] = (
    "kcal", "proteina", "carbo", "gordura", "fibra", "acucar", "gordura_sat", "sodio", "colesterol",
)
NUTRIENT_UNITS: dict[str, str] = {
    "kcal": "kcal", "proteina": "g", "carbo": "g", "gordura": "g", "fibra": "g",
    "acucar": "g", "gordura_sat": "g", "sodio": "mg", "colesterol": "mg",
}
PLAN_MACROS: tuple[str, ...] = NUTRIENTS  # every nutrient can be bounded in a plan
PLAN_PERIODS: tuple[str, ...] = ("dia", "semana")


@dataclass(slots=True)
class PlanConstraints:
    """Constraints for the weekly optimizer.

    Nutrition bounds are *per person* and count only the planned meals (slots).
    Daily minimums apply to "full" days (every meal slot of the day planned); daily
    maximums apply to every day. Weekly bounds are totals over the whole horizon.
    ``orcamento`` caps the estimated spend on ingredients missing from stock.
    """

    orcamento: float | None = None
    kcal_dia_min: float | None = None
    kcal_dia_max: float | None = None
    proteina_dia_min: float | None = None
    proteina_dia_max: float | None = None
    carbo_dia_min: float | None = None
    carbo_dia_max: float | None = None
    gordura_dia_min: float | None = None
    gordura_dia_max: float | None = None
    kcal_semana_min: float | None = None
    kcal_semana_max: float | None = None
    proteina_semana_min: float | None = None
    proteina_semana_max: float | None = None
    carbo_semana_min: float | None = None
    carbo_semana_max: float | None = None
    gordura_semana_min: float | None = None
    gordura_semana_max: float | None = None
    fibra_dia_min: float | None = None
    fibra_dia_max: float | None = None
    acucar_dia_min: float | None = None
    acucar_dia_max: float | None = None
    gordura_sat_dia_min: float | None = None
    gordura_sat_dia_max: float | None = None
    sodio_dia_min: float | None = None
    sodio_dia_max: float | None = None
    colesterol_dia_min: float | None = None
    colesterol_dia_max: float | None = None
    fibra_semana_min: float | None = None
    fibra_semana_max: float | None = None
    acucar_semana_min: float | None = None
    acucar_semana_max: float | None = None
    gordura_sat_semana_min: float | None = None
    gordura_sat_semana_max: float | None = None
    sodio_semana_min: float | None = None
    sodio_semana_max: float | None = None
    colesterol_semana_min: float | None = None
    colesterol_semana_max: float | None = None
    max_repeticoes: int = 2  # times a main recipe may appear in the horizon
    sem_repetir_seguidas: bool = True  # never the same main recipe in consecutive slots
    max_livres: int = 0  # slots that may stay free (leftovers / eating out)
    peso_urgencia: float = 15.0  # R$ of value per unit of FEFO urgency rescued
    acompanhamentos: tuple[str, ...] = ("arroz_branco", "feijao_carioca")  # served with 'mistura'
    tipos: tuple[str, ...] = ("prato_unico", "mistura")

    def bounds(self) -> list[tuple[str, str, float | None, float | None]]:
        """[(macro, period, min, max)] for every macro/period with at least one bound."""
        out = []
        for period in PLAN_PERIODS:
            for macro in PLAN_MACROS:
                lo = getattr(self, f"{macro}_{period}_min")
                hi = getattr(self, f"{macro}_{period}_max")
                if lo is not None or hi is not None:
                    out.append((macro, period, lo, hi))
        return out

    def validate(self) -> None:
        if self.orcamento is not None and self.orcamento < 0:
            raise ValueError("orcamento não pode ser negativo")
        for macro, period, lo, hi in self.bounds():
            for value in (lo, hi):
                if value is not None and value < 0:
                    raise ValueError(f"{macro}_{period}: limites não podem ser negativos")
            if lo is not None and hi is not None and lo > hi:
                raise ValueError(f"{macro}_{period}_min ({lo:g}) > {macro}_{period}_max ({hi:g})")
        if self.max_repeticoes < 1:
            raise ValueError("max_repeticoes deve ser >= 1")
        if self.max_livres < 0:
            raise ValueError("max_livres não pode ser negativo")
        if self.peso_urgencia < 0:
            raise ValueError("peso_urgencia não pode ser negativo")
        if not self.tipos:
            raise ValueError("informe ao menos um tipo de receita")

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "PlanConstraints":
        """Build from JSON/CLI data; unknown keys raise (catches typos like 'proteina_min')."""
        data = dict(data or {})
        known = set(cls.__dataclass_fields__)  # type: ignore[attr-defined]
        unknown = sorted(set(data) - known)
        if unknown:
            raise ValueError(f"restrição desconhecida: {', '.join(unknown)}")
        kwargs: dict[str, Any] = {}
        for key, value in data.items():
            if value is None or (value == "" and key != "acompanhamentos"):  # '' sides = none
                continue
            if key in ("acompanhamentos", "tipos"):
                items = value.split(",") if isinstance(value, str) else list(value)
                kwargs[key] = tuple(str(v).strip() for v in items if str(v).strip())
            elif key == "sem_repetir_seguidas":
                kwargs[key] = value if isinstance(value, bool) else str(value).lower() in ("1", "true", "sim", "yes")
            elif key in ("max_repeticoes", "max_livres"):
                kwargs[key] = int(value)
            else:
                try:
                    if isinstance(value, str):
                        text = value.strip()
                        if "," in text:  # Brazilian format: "1.234,56"
                            text = text.replace(".", "").replace(",", ".")
                        kwargs[key] = float(text)
                    else:
                        kwargs[key] = float(value)
                except (TypeError, ValueError) as exc:
                    raise ValueError(f"valor inválido para {key}: {value!r}") from exc
        obj = cls(**kwargs)
        obj.validate()
        return obj

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["acompanhamentos"] = list(self.acompanhamentos)
        data["tipos"] = list(self.tipos)
        return data


# ---------- Store-splitting shopping list (v2) ----------


@dataclass(slots=True)
class SplitStoreList:
    """Sub-list for one store in a split plan, grouped by supermarket section."""

    loja: str
    linhas: list[BasketLineQuote]
    secoes: list[dict[str, Any]]  # [{"secao": "Hortifrúti", "itens": [ingrediente_id, ...]}] in aisle order
    subtotal: float  # pack cost of the items bought here
    custo_viagem: float

    def to_dict(self) -> dict[str, Any]:
        by_id = {line.ingrediente_id: line.to_dict() for line in self.linhas}
        return {
            "loja": self.loja,
            "subtotal": self.subtotal,
            "custo_viagem": self.custo_viagem,
            "total": round(self.subtotal + self.custo_viagem, 2),
            "n_itens": len(self.linhas),
            "secoes": [
                {"secao": sec["secao"], "itens": [by_id[i] for i in sec["itens"]]} for sec in self.secoes
            ],
        }


@dataclass(slots=True)
class StoreSplitPlan:
    """Cheapest way to buy a basket across at most `max_stores` stores (exact enumeration)."""

    max_stores: int
    trip_cost_brl: float
    lojas: list[SplitStoreList]
    total_itens: float  # sum of pack costs
    custo_viagens: float
    total: float  # items + trips
    itens_pedidos: int
    itens_cobertos: int
    itens_faltando: list[str]
    melhor_loja_unica: str | None
    total_loja_unica: float | None  # incl. one trip
    faltando_loja_unica: list[str]
    economia_vs_loja_unica: float | None  # None when coverage differs (not comparable)
    combinacoes_avaliadas: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "max_stores": self.max_stores,
            "trip_cost_brl": self.trip_cost_brl,
            "lojas": [s.to_dict() for s in self.lojas],
            "total_itens": self.total_itens,
            "custo_viagens": self.custo_viagens,
            "total": self.total,
            "itens_pedidos": self.itens_pedidos,
            "itens_cobertos": self.itens_cobertos,
            "itens_faltando": list(self.itens_faltando),
            "melhor_loja_unica": self.melhor_loja_unica,
            "total_loja_unica": self.total_loja_unica,
            "faltando_loja_unica": list(self.faltando_loja_unica),
            "economia_vs_loja_unica": self.economia_vs_loja_unica,
            "combinacoes_avaliadas": self.combinacoes_avaliadas,
        }
