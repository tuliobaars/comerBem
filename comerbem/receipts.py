"""PT-BR supermarket receipt & pantry free-text parser (100% offline).

Turns messy pasted text into a *previewable* list of stock items and then into
idempotent ``lote.salvar`` operations for the existing operation log.

Two input styles are supported (auto-detected):

* ``recibo`` -- printed supermarket slips / NFC-e ("cupom fiscal") copied as text,
  e.g. ``001 7891234567895 ARROZ TIPO 1 5KG 1 UN X 22,90 22,90``, weighed items
  (``1,235 KG X 5,99``), two-line layouts, discounts, cancelled items, totals and
  payment/fiscal noise. Pasted NFC-e consultation HTML is also accepted.
* ``despensa`` -- free pantry notes, e.g. ``- 2 pacotes de macarrão 500g``,
  ``leite 3x1L (val 20/11)``, ``meia dúzia de ovos``, ``Freezer: frango 1,5kg``.

Workflow: :func:`parse_receipt_text` (preview, nothing written) ->
optional :func:`apply_adjustments` (user corrections) -> :func:`build_lot_operations`
-> :func:`import_receipt_text` (applies with ``apply_op_once``; re-importing the
same text on the same purchase date is a no-op because ids are content-derived).
"""

from __future__ import annotations

import copy
import datetime as dt
import re
from collections import Counter
from typing import Any

from comerbem.i18n import resolve_lang, t
from comerbem.meals import load_catalog, match_ingredient_ranked
from comerbem.models import (
    IgnoredLine,
    ReceiptItem,
    ReceiptMatchCandidate,
    ReceiptParseResult,
    StoreOffer,
)
from comerbem.normalize import (
    add_days,
    convert_to_base,
    effective_expiry,
    extract_dates,
    is_valid_ean,
    normalize_term,
    parse_date_br,
    parse_nfce_html,
    parse_num_br,
    parse_pack_size,
    strip_accents,
    today_br,
)
from comerbem.pricing import normalize_offer

MODES: tuple[str, ...] = ("auto", "recibo", "despensa")
IMPORTABLE_STATUSES: tuple[str, ...] = ("pronto", "revisar")
LOCAIS: tuple[str, ...] = ("geladeira", "freezer", "despensa", "fruteira")

# Matching confidence bands (scores come from match_ingredient_ranked).
SCORE_ALTA = 0.8
SCORE_MEDIA = 0.7
AMBIGUITY_GAP = 0.03
MAX_SPLIT_PACKS = 48
# Real slip/note lines are < 100 chars. Longer lines (pasted dumps) are skipped: this also
# bounds regex cost, since normalize.parse_pack_size is quadratic on long digit runs.
MAX_LINE_LEN = 300

# ---------------------------------------------------------------------------
# Vocabulary
# ---------------------------------------------------------------------------

_NUM_WORDS: dict[str, float] = {
    "um": 1, "uma": 1, "dois": 2, "duas": 2, "tres": 3, "quatro": 4, "cinco": 5,
    "seis": 6, "sete": 7, "oito": 8, "nove": 9, "dez": 10, "onze": 11, "doze": 12,
    "meio": 0.5, "meia": 0.5,
}

# Folded (accent-free, lowercase) unit words -> catalog unit code.
# ``None`` = generic package ("pacote", "caixa", ...) whose size must come from elsewhere.
_MEASURE_WORDS: dict[str, str] = {
    "kg": "kg", "kgs": "kg", "kilo": "kg", "kilos": "kg", "quilo": "kg", "quilos": "kg",
    "g": "g", "gr": "g", "grs": "g", "grama": "g", "gramas": "g",
    "l": "l", "lt": "l", "lts": "l", "litro": "l", "litros": "l",
    "ml": "ml", "mls": "ml", "mililitro": "ml", "mililitros": "ml",
}
_COUNT_WORDS: dict[str, str | None] = {
    "un": "un", "und": "un", "unid": "un", "unidade": "un", "unidades": "un",
    "pc": "un", "pcs": "un", "peca": "un", "pecas": "un",
    "dz": "dz", "duzia": "dz", "duzias": "dz",
    "pe": "pe", "pes": "pe", "maco": "maco", "macos": "maco",
    "cabeca": "cabeca", "cabecas": "cabeca", "dente": "dente", "dentes": "dente",
    "fatia": "fatia", "fatias": "fatia", "folha": "folha", "folhas": "folha",
    "tablete": "tablete", "tabletes": "tablete",
    "lata": "lata", "latas": "lata", "caixinha": "caixinha", "caixinhas": "caixinha",
    "pacote": "pacote", "pacotes": "pacote", "pct": "pacote", "pcts": "pacote",
    "pote": "pote", "potes": "pote", "potinho": "pote", "potinhos": "pote",
    "bandeja": "bandeja", "bandejas": "bandeja", "bdj": "bandeja",
    "garrafa": "garrafa", "garrafas": "garrafa",
    "sache": "sache", "saches": "sache", "sachet": "sache",
    "caixa": None, "caixas": None, "cx": None, "cxs": None,
    "saco": None, "sacos": None, "saquinho": None, "saquinhos": None,
    "vidro": None, "vidros": None, "fardo": None, "fardos": None, "fd": None,
    "kit": None, "kits": None, "embalagem": None, "embalagens": None,
    "rede": None, "redes": None,
}
_UNIT_WORDS: dict[str, str | None] = {**_COUNT_WORDS, **_MEASURE_WORDS}
_UNIT_ALT = "|".join(sorted(map(re.escape, _UNIT_WORDS), key=len, reverse=True))
_COUNT_ALT = "|".join(sorted(map(re.escape, _COUNT_WORDS), key=len, reverse=True))
_NUMWORD_ALT = "|".join(sorted(_NUM_WORDS, key=len, reverse=True))

# Units that are "natural pieces" for a g/ml ingredient (in preference order) when
# the note only says "2 cebolas" or "1 alface".
_NATURAL_UNITS: tuple[str, ...] = (
    "un", "pe", "maco", "cabeca", "tablete", "lata", "caixinha", "pacote", "pote",
    "bandeja", "garrafa", "sache",
)
# Units that denote a sealed package (used for per-package lot splitting).
_PACKAGE_UNITS: frozenset[str] = frozenset(
    {"lata", "caixinha", "pacote", "pote", "bandeja", "garrafa", "sache", "tablete"}
)

_LOCATION_WORDS: dict[str, str] = {
    "freezer": "freezer", "congelador": "freezer", "geladeira": "geladeira",
    "refrigerador": "geladeira", "despensa": "despensa", "armario": "despensa",
    "fruteira": "fruteira",
}

# Receipt abbreviations (folded lowercase tokens). Applied as an *extra* matching
# variant; the unexpanded text is always tried as well.
_ABBREVIATIONS: dict[str, str] = {
    "fgo": "frango", "frgo": "frango", "frg": "frango", "fran": "frango",
    "qjo": "queijo", "qj": "queijo", "qje": "queijo",
    "lte": "leite", "crn": "carne", "cne": "carne", "moid": "moida", "moida": "moida",
    "integ": "integral", "intg": "integral", "int": "integral",
    "desn": "desnatado", "trad": "tradicional", "tradic": "tradicional",
    "cong": "congelado", "congel": "congelado", "resf": "resfriado",
    "muss": "mussarela", "mus": "mussarela", "mucar": "mucarela", "mozz": "mozzarella",
    "parm": "parmesao", "req": "requeijao", "reqj": "requeijao", "requeij": "requeijao",
    "marg": "margarina", "mant": "manteiga", "iog": "iogurte", "nat": "natural",
    "bco": "branco", "bca": "branca", "vde": "verde", "ext": "extrato", "extr": "extrato",
    "mol": "molho", "mlh": "molho", "tom": "tomate", "tomat": "tomate",
    "mac": "macarrao", "macar": "macarrao", "macarr": "macarrao",
    "esp": "espaguete", "espag": "espaguete", "az": "azeite", "azeit": "azeite",
    "acuc": "acucar", "refin": "refinado", "far": "farinha", "farin": "farinha",
    "trig": "trigo", "feij": "feijao", "fj": "feijao", "carioc": "carioca",
    "bat": "batata", "ceb": "cebola", "ban": "banana", "bana": "banana", "pta": "prata",
    "lim": "limao", "mand": "mandioca", "cen": "cenoura", "lasan": "lasanha",
    "salsic": "salsicha", "ling": "linguica", "lingu": "linguica", "calab": "calabresa",
    "pres": "presunto", "mort": "mortadela", "bisc": "biscoito", "biscoit": "biscoito",
    "franc": "frances", "tp": "tipo", "bov": "bovina", "sui": "suina", "suin": "suina",
}

# Tokens that never help matching (units, packaging, hints, filler).
_DROP_TOKENS: frozenset[str] = frozenset(
    set(_UNIT_WORDS)
    | {
        "x", "c", "r", "aprox", "aproximadamente", "cerca", "mais", "menos", "ou",
        "val", "validade", "vence", "venc", "vencimento", "vcto", "vto", "ate", "aberto",
        "aberta", "abertos", "abertas", "ja", "hoje", "amanha", "dia", "dias", "sem",
        "emb", "pt", "sc", "bd", "la", "gf", "und", "unit", "vl", "qtd", "qtde",
        "pack", "leve", "pague", "promo", "promocao", "oferta", "cod", "codigo",
        "tipo",
    }
    | set(_LOCATION_WORDS)
)

# Weak qualifiers: an extra matching variant without them lets "peito fgo resf" hit
# "peito de frango" exactly instead of the longer contained synonym "frango resfriado".
_QUALIFIERS: frozenset[str] = frozenset(
    {
        "resfriado", "resfriada", "congelado", "congelada", "temperado", "temperada",
        "fresco", "fresca", "limpo", "limpa", "fatiado", "fatiada", "picado", "picada",
        "granel", "selecionado", "selecionada", "premium", "grande", "grandes", "pequeno",
        "pequena", "medio", "media", "especial", "kg",
    }
)

# Household defaults for bare generic words that the catalog only knows in specific
# forms. Applied only when nothing better matches; flagged for review ("revisar").
GENERIC_DEFAULTS: dict[str, str] = {
    "leite": "leite_uht",
    "frango": "frango_inteiro",
    "macarrao": "macarrao_espaguete",
    "queijo": "queijo_mucarela",
    "pao": "pao_frances",
    "farinha": "farinha_trigo",
    "linguica": "linguica_toscana",
}
GENERIC_SCORE = 0.72

_NON_FOOD_RE = re.compile(
    r"\b(sacolas?|sacolinhas?|sacos?\s+(?:de\s+)?lixo|detergente|sabao|sabonete|amaciante|"
    r"papel\s+(?:higienico|toalha|aluminio)|guardanapos?|shampoo|xampu|condicionador|"
    r"desodorante|creme\s+dental|pasta\s+de\s+dente|escovas?\s+(?:de\s+)?dente|esponjas?|"
    r"agua\s+sanitaria|alvejante|desinfetante|limpador|multiuso|fraldas?|absorventes?|"
    r"racao|pilhas?|lampadas?|fosforos?|carvao|filme\s+pvc|inseticida|cotonetes?|"
    r"lustra\s+moveis|palha\s+de\s+aco)\b"
)

# ---------------------------------------------------------------------------
# Dates & hints
# ---------------------------------------------------------------------------

_MONTH_NUM: dict[str, int] = {
    "jan": 1, "fev": 2, "mar": 3, "abr": 4, "mai": 5, "jun": 6,
    "jul": 7, "ago": 8, "set": 9, "out": 10, "nov": 11, "dez": 12,
}
_MONTH_WORDS = (
    r"jan(?:eiro)?|fev(?:ereiro)?|mar(?:co)?|abr(?:il)?|mai(?:o)?|jun(?:ho)?|"
    r"jul(?:ho)?|ago(?:sto)?|set(?:embro)?|out(?:ubro)?|nov(?:embro)?|dez(?:embro)?"
)
_DATE_EXPR = (
    r"(?:\d{4}-\d{2}-\d{2}"
    r"|\d{1,2}[/.\-]\d{1,2}(?:[/.\-]\d{2,4})?(?![\d/])"
    r"|\d{1,2}/\d{4}"
    rf"|\d{{1,2}}\s*(?:de\s+)?(?:{_MONTH_WORDS})(?![a-z])\.?(?:\s*(?:de\s+)?\d{{4}}|\s*/\s*\d{{2,4}})?"
    rf"|(?:{_MONTH_WORDS})(?![a-z])\.?\s*[/\-]?\s*\d{{2,4}})"
)
_REL_EXPR = (
    r"(?:hoje|depois\s+de\s+amanha|amanha"
    r"|(?:em\s+|daqui\s+a\s+)?(?:\d{1,3}|um|uma|dois|duas|tres|quatro|cinco|seis|sete|oito|nove|dez)"
    r"\s+(?:dias?|semanas?|mes(?:es)?)"
    r"|dia\s+\d{1,2}(?![\d/])"
    r"|(?:n[oa]\s+)?(?:segunda|terca|quarta|quinta|sexta|sabado|domingo)(?:\s*-?\s*feira)?)"
)
_EXPIRY_RE = re.compile(
    r"(?<![a-z])\(?\s*(?:validade\s+ate|consumir\s+ate|usar\s+ate|val(?:idade)?|vencimento|"
    r"vence(?:\s+em)?|venc|vcto|vto|ate|exp)\s*[:.\-]?\s*"
    rf"(?P<expr>{_DATE_EXPR}|{_REL_EXPR})\s*\)?"
)
_BARE_DATE_RE = re.compile(
    r"\(?(?<![\d/.,])(?P<expr>\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}(?:/\d{2,4})?)(?![\d/.,])"
    r"(?!\s*(?:kg|g|gr|l|ml|lt|de|x)\b)\)?"
)
_OPENED_RE = re.compile(
    r"(?<![a-z])\(?(?:ja\s+)?(?:aberto|aberta|abertos|abertas|abri)(?![a-z])"
    r"(?:\s*(?:em|dia|no\s+dia)?\s*(?P<expr>" + _DATE_EXPR + r"|anteontem|ontem|hoje|ha\s+\d{1,3}\s+dias?))?\)?"
)
_LOCATION_RE = re.compile(
    r"(?<![a-z])\(?(?:n[oa]s?\s+|-\s*)?(?P<loc>freezer|congelador|geladeira|refrigerador|despensa|armario|fruteira)(?![a-z])\)?"
)
_FROZEN_RE = re.compile(r"(?<![a-z])congelad[oa]s?(?![a-z])")
_PRICE_HINT_RE = re.compile(
    r"(?:(?<![a-z])(?:paguei|custou|por)\s+)?r?\$\s*(?P<v>\d{1,4}(?:\.\d{3})*(?:,\d{1,2})?|\d+(?:\.\d{1,2})?)"
    r"|(?<![a-z])(?:paguei|custou)\s+(?P<v2>\d+(?:,\d{1,2})?)"
)
_TRAILING_PRICE_RE = re.compile(r"(?<![\d/.,])(?P<v>\d{1,4},\d{2})\s*$")
_PER_PACK_RE = re.compile(r"(?<![a-z])(?:c/|com)\s*(?P<n>\d{1,3})(?:\s*(?:un|und|unid|unidades|ovos))?(?![\d])")

_WEEKDAYS: dict[str, int] = {
    "segunda": 0, "terca": 1, "quarta": 2, "quinta": 3, "sexta": 4, "sabado": 5, "domingo": 6,
}

# ---------------------------------------------------------------------------
# Receipt structure
# ---------------------------------------------------------------------------

_PRICE = r"\d{1,3}(?:\.\d{3})+,\d{2}|\d+[.,]\d{2}"
_QTY = r"\d{1,4}(?:[.,]\d{1,3})?"
_RECEIPT_UNITS = r"UNID|UND|UN|KG|GR|G|LT|L|ML|PCT|PC|CX|BDJ|BD|DZ|FD|PT|SC|LA|GF|VD"
_TAX = r"(?:\s+(?:[A-Z]{1,2}\d{0,2}(?:[.,]\d{1,2})?%?|\d{1,2}(?:[.,]\d{1,2})?%))?"
_TAIL_X_RE = re.compile(
    rf"(?<![\w.,/])(?P<qtd>{_QTY})\s*(?P<un>{_RECEIPT_UNITS})?\.?\s*[X\*]\s*(?:R\$\s*)?"
    rf"(?P<unit>{_PRICE}|\d+[.,]\d{{3}})(?![\d])(?!\s*(?:KG|G|L|ML|LT)\b)"
    rf"(?:\s*=?\s*(?:R\$\s*)?(?P<total>-?(?:{_PRICE})))?{_TAX}\s*$"
)
_TAIL_UN_RE = re.compile(
    rf"(?<![\w.,/])(?P<qtd>{_QTY})\s*(?P<un>{_RECEIPT_UNITS})\.?\s+(?:R\$\s*)?(?P<unit>{_PRICE}|\d+[.,]\d{{3}})"
    rf"\s+(?:R\$\s*)?(?P<total>{_PRICE}){_TAX}\s*$"
)
_TAIL_NFCE_RE = re.compile(
    rf"QTDE\.?\s*:?\s*(?P<qtd>{_QTY})\s+UN\s*:?\s*(?P<un>[A-Z]{{1,4}})\s+VL\.?\s*UNIT\.?\s*:?\s*(?P<unit>{_PRICE}|\d+[.,]\d{{3}})"
    rf"(?:\s+VL\.?\s*TOTAL\s*:?\s*(?P<total>{_PRICE}))?\s*$"
)
_TAIL_PRICE_RE = re.compile(rf"(?<![\w.,/])(?:R\$\s*)?(?P<total>{_PRICE}){_TAX}\s*$")
_MEASURE_RECEIPT_UNITS: dict[str, str] = {"KG": "kg", "G": "g", "GR": "g", "L": "l", "LT": "l", "ML": "ml"}
_PREFIX_RE = re.compile(
    r"^\s*(?:(?P<seq>\d{1,3})\s+)?(?P<cod>\d{4,14})\s+(?=\S)"
    r"|^\s*(?P<seq2>\d{1,3})\s+(?=(?!(?:" + _RECEIPT_UNITS + r"|X)\b)[A-Z]{2})"
)
_CODE_PAREN_RE = re.compile(r"\(\s*C[O]DIGO\s*:?\s*(?P<cod>\d{1,14})\s*\)")

_DISCOUNT_RE = re.compile(
    rf"^\s*(?P<kind>DESCONTO|ACRESCIMO|DESC|ACRESC)\.?(?![A-Z])(?:\s*(?:S/|SOBRE)?\s*ITEM\s*(?P<seq>\d{{1,3}}))?.*?(?P<v>-?(?:{_PRICE}))\s*-?\s*$"
)
_CANCEL_RE = re.compile(r"\b(?:CANCELAD[OA]|CANCELAMENTO|ESTORNO|ESTORNADO)\b")
_ITEM_SEQ_RE = re.compile(r"\bITEM\s*(?:N[O.]?\s*)?(?P<seq>\d{1,3})\b")
_NOISE_STRONG: list[tuple[str, re.Pattern[str]]] = [
    ("pagamento", re.compile(
        r"\b(TROCO|DINHEIRO|CARTAO|CREDITO|DEBITO|PIX|VALE\s+(?:ALIMENTACAO|REFEICAO)|"
        r"FORMAS?\s+(?:DE\s+)?PAGAMENTO|VALOR\s+PAGO|PAGAMENTO|VOCE\s+ECONOMIZOU|ECONOMIA\s+TOTAL)\b")),
    ("total", re.compile(
        r"\b(SUB\s*-?\s*TOTAL|TOTAL|VALOR\s+A\s+PAGAR|QTD\.?\s*(?:TOTAL\s+DE\s+)?ITENS)\b")),
    ("fiscal", re.compile(
        r"\b(CNPJ|CPF|I\.?E\.?\s*:|INSCRICAO|CUPOM|NFC-?E|NF-?E|DANFE|DOCUMENTO\s+AUXILIAR|"
        r"CHAVE\s+DE\s+ACESSO|PROTOCOLO|SEFAZ|CONSULTE|TRIBUTOS|12\.?741|IBPT|SERIE|EMISSAO|"
        r"VIA\s+(?:DO\s+)?CONSUMIDOR|CONSUMIDOR|COO|CCF|ECF|EXTRATO|AUTORIZACAO|HOMOLOGACAO)\b")),
]
_NOISE_WEAK: list[tuple[str, re.Pattern[str]]] = [
    ("cabecalho", re.compile(
        r"\b(ITEM\s+COD|COD(?:IGO)?\.?\s+DESC|DESCRICAO|QTD\.?\s+UN|VL\.?\s*UNIT|VL\.?\s*ITEM|"
        r"OPERADOR|CAIXA|PDV|ATENDENTE|VENDEDOR|LOJA\s+\d+)\b")),
    ("mensagem", re.compile(r"\b(OBRIGAD[OA]|VOLTE\s+SEMPRE|BOAS?\s+COMPRAS|PROCON|SAC|OUVIDORIA)\b|WWW\.|HTTPS?:")),
    ("endereco", re.compile(
        r"^(?:RUA|R\.|AV\.?|AVENIDA|ROD\.?|RODOVIA|ESTRADA|AL\.|ALAMEDA|TRAVESSA|PRACA)\s|"
        r"\b(?:CEP|FONE|TEL|TELEFONE|BAIRRO)\b")),
]
_STORE_NAME_RE = re.compile(
    r"\b(LTDA|S\.?/?A|EIRELI|MERCADO|SUPERMERCADO|SUPERMERCADOS|ATACAD\w*|HIPER\w*|COMERCIO|"
    r"DISTRIBUIDORA|FEIRA|PADARIA|ACOUGUE|HORTIFRUTI|EMPORIO|MERCEARIA|SACOLAO)\b"
)
_RECEIPT_DATE_RE = re.compile(r"(?<!\d)(\d{2}/\d{2}/\d{4})(?:\s*-?\s*|\s+AS\s+)\d{2}:\d{2}")
_EMISSION_DATE_RE = re.compile(r"EMISSAO\s*:?\s*(\d{2}/\d{2}/\d{4})")

_BULLET_RE = re.compile(r"^\s*(?:[-*\u2022\u00b7\u2013\u2014>]+|\[\s*[xX\u2713]?\s*\]|\d{1,2}[.)](?=\s))\s*")
_SEPARATOR_RE = re.compile(r"^[\s\-=_*#.~+|:]*$")
_SECTION_RE = re.compile(
    r"^\s*#*\s*(?:n[oa]\s+)?(?P<loc>freezer|congelador|geladeira|refrigerador|despensa|armario|fruteira)"
    r"(?:\s*\([^)]*\))?\s*(?::\s*(?P<rest>.*)|\s*$)"
)
_TITLE_RE = re.compile(r"^[^:]{1,40}:\s*$")


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def _fold(text: str) -> str:
    """Accent-free lowercase copy with the same length as `text` (keeps span alignment)."""
    folded = strip_accents(text).lower()
    if len(folded) == len(text):
        return folded
    return "".join((strip_accents(ch).lower() or " ")[0] for ch in text)


def _blank(text: str, start: int, end: int) -> str:
    return text[:start] + " " * (end - start) + text[end:]


def _to_date(value: str | dt.date | None) -> dt.date:
    if value is None:
        return today_br()
    if isinstance(value, dt.date):
        return value
    return dt.date.fromisoformat(str(value)[:10])


def _num_word(raw: str) -> float | None:
    raw = raw.strip()
    if raw in _NUM_WORDS:
        return float(_NUM_WORDS[raw])
    if re.fullmatch(r"\d/\d", raw):
        den = int(raw[2])
        return int(raw[0]) / den if den else None
    return parse_num_br(raw)


def _clean_display(text: str) -> str:
    cleaned = re.sub(r"\(\s*\)", " ", text)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" -:;,.()[]/\t")
    cleaned = re.sub(r"^(?:de|do|da|dos|das)\s+", "", cleaned, flags=re.IGNORECASE)
    return re.sub(r"\s+(?:de|do|da|dos|das|e|com|x)$", "", cleaned, flags=re.IGNORECASE).strip()


def _infer_year(day: int, month: int, ref: dt.date, past_bias: bool = False) -> dt.date | None:
    """Resolve a day/month without year to the closest plausible date around `ref`."""
    candidates = []
    for year in (ref.year - 1, ref.year, ref.year + 1):
        try:
            candidates.append(dt.date(year, month, day))
        except ValueError:
            continue
    if not candidates:
        return None
    if past_bias:
        past = [c for c in candidates if c <= ref + dt.timedelta(days=1)]
        return max(past) if past else min(candidates)
    # Expiry: accept up to ~6 months in the past, otherwise roll forward.
    window = [c for c in candidates if -183 <= (c - ref).days <= 183]
    if window:
        return min(window, key=lambda c: abs((c - ref).days))
    return min(candidates, key=lambda c: abs((c - ref).days))


def resolve_date_expression(expr: str, ref: dt.date, past_bias: bool = False) -> dt.date | None:
    """Resolve PT-BR date expressions: dates, 'amanhã', 'em 3 dias', 'sexta', 'dia 20', '20/11'."""
    e = re.sub(r"\s+", " ", _fold(expr)).strip(" .:()")
    if not e:
        return None
    if e == "hoje":
        return ref
    if e == "amanha":
        return ref + dt.timedelta(days=1)
    if e == "depois de amanha":
        return ref + dt.timedelta(days=2)
    if e == "ontem":
        return ref - dt.timedelta(days=1)
    if e == "anteontem":
        return ref - dt.timedelta(days=2)
    m = re.fullmatch(r"ha (\d{1,3}) dias?", e)
    if m:
        return ref - dt.timedelta(days=int(m.group(1)))
    m = re.fullmatch(r"(?:em |daqui a )?(\S+) (dias?|semanas?|mes(?:es)?)", e)
    if m:
        n = _num_word(m.group(1))
        if n is None:
            return None
        mult = 1 if m.group(2).startswith("dia") else 7 if m.group(2).startswith("semana") else 30
        return ref + dt.timedelta(days=int(round(n * mult)))
    m = re.fullmatch(r"dia (\d{1,2})", e)
    if m:
        day = int(m.group(1))
        for offset in range(0, 3):
            month = (ref.month - 1 + offset) % 12 + 1
            year = ref.year + (ref.month - 1 + offset) // 12
            try:
                cand = dt.date(year, month, day)
            except ValueError:
                continue
            if cand >= ref or past_bias:
                return cand
        return None
    m = re.fullmatch(r"(?:n[oa] )?(segunda|terca|quarta|quinta|sexta|sabado|domingo)(?: ?-? ?feira)?", e)
    if m:
        delta = (_WEEKDAYS[m.group(1)] - ref.weekday()) % 7
        return ref - dt.timedelta(days=(7 - delta) % 7) if past_bias else ref + dt.timedelta(days=delta)

    # Full dates first (delegated to the label-date extractor for format parity).
    no_de = re.sub(r"\s+de\s+", " ", e)
    if re.search(r"\d{4}|\d{1,2}[/.\-]\d{1,2}[/.\-]\d{2}\b|[a-z]{3}\.?\s*[/\-]?\s*\d{2}$", no_de):
        found = extract_dates(f"VAL {no_de}", today=ref)
        if found.get("validade"):
            return dt.date.fromisoformat(found["validade"])
    m = re.fullmatch(r"(\d{1,2})[/.\-](\d{1,2})", no_de)
    if m:
        return _infer_year(int(m.group(1)), int(m.group(2)), ref, past_bias)
    m = re.fullmatch(rf"(\d{{1,2}}) ?({_MONTH_WORDS})\.?", no_de)
    if m:
        return _infer_year(int(m.group(1)), _MONTH_NUM[m.group(2)[:3]], ref, past_bias)
    return None


def _expand_abbreviations(tokens: list[str]) -> list[str]:
    out: list[str] = []
    has = set(tokens)
    for tok in tokens:
        if tok in ("pto", "pt"):
            if "frango" in has or "fgo" in has or "frg" in has:
                out.append("peito")
            elif tok == "pto":
                out.append("preto")
            continue
        out.append(_ABBREVIATIONS.get(tok, tok))
    return " ".join(out).split()


def _singular(tok: str) -> str:
    if len(tok) <= 3 or not tok.endswith("s"):
        return tok
    for suffix, repl in (("oes", "ao"), ("aes", "ao"), ("ais", "al"), ("eis", "el"),
                         ("ois", "ol"), ("ns", "m"), ("res", "r"), ("zes", "z"), ("ses", "s")):
        if tok.endswith(suffix):
            return tok[: -len(suffix)] + repl
    return tok[:-1]


def _match_terms(text: str) -> tuple[str, list[str]]:
    """Return (display term, matching variants) for a description fragment."""
    norm = normalize_term(text)
    tokens = [
        t for t in norm.split()
        if len(t) > 1 and t not in _DROP_TOKENS and not any(ch.isdigit() for ch in t)
    ]
    base = " ".join(tokens)
    expanded = " ".join(_expand_abbreviations(tokens))
    singular = " ".join(_singular(t) for t in expanded.split())
    core = " ".join(t for t in singular.split() if t not in _QUALIFIERS and _singular(t) not in _QUALIFIERS)
    variants = [v for v in dict.fromkeys((base, expanded, singular, core)) if v]
    return expanded or base, variants


# ---------------------------------------------------------------------------
# Context (catalog, synonyms, typical pack sizes)
# ---------------------------------------------------------------------------


class _Context:
    def __init__(
        self,
        catalog: dict[str, Any],
        store: Any | None,
        offers: list[StoreOffer] | None,
        ref: dt.date,
        lang: str | None = None,
    ) -> None:
        self.lang = resolve_lang(lang)
        self.catalog = catalog
        self.store = store
        self.ref = ref
        self.ing_map: dict[str, dict[str, Any]] = {g["id"]: g for g in catalog["ingredientes"]}
        if offers is None:
            if store is not None and hasattr(store, "store_offers"):
                offers = store.store_offers()
            else:
                from comerbem.fixtures import synthetic_store_offers

                offers = synthetic_store_offers()
        self.offers = offers
        self._typical: dict[str, float] | None = None
        self._natural: dict[str, tuple[str, float]] = {}
        conv_by_ing: dict[str, dict[str, float]] = {}
        for conv in catalog.get("conversoes", []):
            conv_by_ing.setdefault(conv["ingrediente_id"], {})[conv["unidade"]] = float(conv["qtd_base"])
        for ing_id, convs in conv_by_ing.items():
            for unit in _NATURAL_UNITS:
                if unit in convs:
                    self._natural[ing_id] = (unit, convs[unit])
                    break
        self._rank_cache: dict[str, list[dict[str, Any]]] = {}
        self._syn_tokens: list[tuple[frozenset[str], int, str]] | None = None

    def typical_pack(self, ing_id: str) -> float | None:
        """Most common single-package size (base unit) among known store offers."""
        if self._typical is None:
            sizes: dict[str, list[float]] = {}
            for offer in self.offers:
                try:
                    norm = normalize_offer(offer, catalog=self.catalog)
                except (ValueError, KeyError):
                    continue
                pack = parse_pack_size(offer.embalagem)
                per_unit = norm.base_quantity / pack.multiplier if pack and pack.multiplier > 1 else norm.base_quantity
                sizes.setdefault(offer.ingrediente_id, []).append(round(per_unit, 3))
            self._typical = {}
            for key, values in sizes.items():
                counts = Counter(values)
                self._typical[key] = min(counts, key=lambda v: (-counts[v], v))
        return self._typical.get(ing_id)

    def natural_unit(self, ing_id: str) -> tuple[str, float] | None:
        return self._natural.get(ing_id)

    def _synonym_tokens(self) -> list[tuple[frozenset[str], int, str]]:
        if self._syn_tokens is None:
            from comerbem.meals import _collect_synonym_pairs

            rows = []
            for norm, ing_id in _collect_synonym_pairs(store=self.store, catalog=self.catalog):
                toks = frozenset(norm.split())
                if toks and ing_id in self.ing_map:
                    rows.append((toks, len(norm), ing_id))
            self._syn_tokens = rows
        return self._syn_tokens

    def rank(self, variants: list[str]) -> list[dict[str, Any]]:
        best: dict[str, dict[str, Any]] = {}

        def _add(cand: dict[str, Any]) -> None:
            cur = best.get(cand["id"])
            if cur is None or cand["escore"] > cur["escore"]:
                best[cand["id"]] = cand

        for variant in variants:
            if variant not in self._rank_cache:
                # A 1-edit fuzzy hit on one word of a multi-word description is weak evidence in a
                # catalog with thousands of names ("cerveja pilsen" ~ "cereja"): fuzzy only for 1 word.
                self._rank_cache[variant] = match_ingredient_ranked(
                    variant, store=self.store, catalog=self.catalog, limit=6,
                    fuzzy=len(variant.split()) < 2,
                )
            for cand in self._rank_cache[variant]:
                _add(cand)

        if not best or max(c["escore"] for c in best.values()) < SCORE_MEDIA:
            core = variants[-1] if variants else ""
            words = set(core.split())
            if len(words) == 1 and core in GENERIC_DEFAULTS and GENERIC_DEFAULTS[core] in self.ing_map:
                _add({"id": GENERIC_DEFAULTS[core], "escore": GENERIC_SCORE, "via": "generico"})
            # Reverse containment: "carne" -> every synonym containing all query words.
            if words:
                for toks, length, ing_id in self._synonym_tokens():
                    if words <= toks:
                        score = round(0.5 + 0.15 * (len(core) / length), 4)
                        _add({"id": ing_id, "escore": min(score, 0.65), "via": "sugestao"})
        return sorted(best.values(), key=lambda c: (-c["escore"], c["id"]))


# ---------------------------------------------------------------------------
# Mode detection
# ---------------------------------------------------------------------------


def _is_nfce_html(text: str) -> bool:
    return bool(re.search(r'<span class="txtTit|id="tabResult"', text))


def detect_mode(text: str) -> str:
    """Guess whether `text` is a supermarket slip ('recibo') or a pantry note ('despensa')."""
    if _is_nfce_html(text):
        return "recibo"
    score = 0
    for raw in str(text).splitlines():
        u = strip_accents(raw).upper()
        if not u.strip():
            continue
        if any(rx.search(u) for _, rx in _NOISE_STRONG):
            score += 2
        if _TAIL_X_RE.search(u) or _TAIL_UN_RE.search(u) or _TAIL_NFCE_RE.search(u):
            score += 2
        elif re.search(rf"[A-Z]{{3}}.*\s(?:{_PRICE})\s*$", u) and not re.search(r"R\$", u):
            score += 1
    return "recibo" if score >= 3 else "despensa"


# ---------------------------------------------------------------------------
# Description scanning (shared by both modes)
# ---------------------------------------------------------------------------


def _scan_hints(orig: str, work: str, ctx: _Context, item: ReceiptItem, pantry: bool) -> str:
    """Extract price/expiry/opened/location hints from `work` (folded) and blank them."""
    if pantry:
        for m in list(_PRICE_HINT_RE.finditer(work)):
            raw = m.group("v") or m.group("v2")
            value = parse_num_br(raw) if raw else None
            if value is not None and item.preco_total is None:
                item.preco_total = round(value, 2)
            work = _blank(work, m.start(), m.end())

    for m in list(_EXPIRY_RE.finditer(work)):
        resolved = resolve_date_expression(m.group("expr"), ctx.ref)
        if resolved is None:
            continue
        if item.validade is None:
            item.validade = resolved.isoformat()
            item.validade_origem = "usuario"
            item.validade_trecho = orig[m.start():m.end()].strip(" ()")
        work = _blank(work, m.start(), m.end())

    if not pantry:
        return work

    for m in list(_OPENED_RE.finditer(work)):
        expr = m.group("expr")
        opened = resolve_date_expression(expr, ctx.ref, past_bias=True) if expr else ctx.ref
        if opened is not None and item.aberto_em is None:
            item.aberto_em = min(opened, ctx.ref).isoformat()
        work = _blank(work, m.start(), m.end())

    for m in list(_LOCATION_RE.finditer(work)):
        if item.local is None:
            item.local = _LOCATION_WORDS[m.group("loc")]
            item.local_origem = "texto"
        work = _blank(work, m.start(), m.end())
    if item.local is None and _FROZEN_RE.search(work):
        item.local = "freezer"
        item.local_origem = "texto"

    if item.validade is None:
        for m in list(_BARE_DATE_RE.finditer(work)):
            resolved = resolve_date_expression(m.group("expr"), ctx.ref)
            if resolved is None:
                continue
            item.validade = resolved.isoformat()
            item.validade_origem = "usuario"
            item.validade_trecho = orig[m.start():m.end()].strip(" ()")
            work = _blank(work, m.start(), m.end())
            break

    if item.preco_total is None:
        m = _TRAILING_PRICE_RE.search(work)
        if m:
            item.preco_total = parse_num_br(m.group("v"))
            work = _blank(work, m.start(), m.end())
    return work


def _scan_pack(work: str, item: ReceiptItem) -> tuple[str, tuple[int, int] | None]:
    """Extract 'C/12' and pack sizes ('2x500g', '1,5 kg'); returns (work, pack span)."""
    span: tuple[int, int] | None = None
    m = _PER_PACK_RE.search(work)
    if m:
        item.por_embalagem = int(m.group("n"))
        span = (m.start(), m.end())
        work = _blank(work, m.start(), m.end())
    pack = parse_pack_size(work)
    if pack is not None:
        item.embalagem = pack
        idx = work.lower().find(pack.raw_text.lower())
        if idx >= 0:
            span = (min(idx, span[0]), max(idx + len(pack.raw_text), span[1])) if span else (idx, idx + len(pack.raw_text))
            work = _blank(work, idx, idx + len(pack.raw_text))
    return work, span


def _display(orig: str, work: str, keep: tuple[int, int] | None = None) -> str:
    """Original-cased text minus everything blanked in `work` (except the `keep` span)."""
    chars = []
    for idx, (o, w) in enumerate(zip(orig, work)):
        kept = keep is not None and keep[0] <= idx < keep[1]
        chars.append(o if (w != " " or o == " " or kept) else " ")
    return _clean_display("".join(chars))


_LEAD_RE = re.compile(
    rf"^\s*(?P<n>\d/\d(?=\s)|\d+(?:[.,]\d+)?|(?:{_NUMWORD_ALT})(?![a-z]))"
    rf"(?:\s*[x\u00d7](?=[\s\d]))?\s*(?:(?P<u>{_UNIT_ALT})(?![a-z]))?\s*(?:(?:de|do|da|dos|das)\s+)?"
)
_MID_RE = re.compile(
    rf"(?<![a-z\d])(?P<n>\d/\d|{_NUMWORD_ALT})\s+(?P<u>{_UNIT_ALT})(?![a-z])(?:\s+(?:de|do|da)(?![a-z]))?"
)
_TRAIL_RE = re.compile(
    rf"(?:^|\s)(?:x\s*)?(?P<n>\d{{1,3}})\s*(?:(?P<u>{_COUNT_ALT})(?![a-z]))?\s*x?\s*$"
)
_PAREN_COUNT_RE = re.compile(r"\(\s*(?:x\s*)?(?P<n>\d{1,3})\s*(?:x|un|und|unid)?\s*\)")


def _scan_pantry_quantity(work: str, item: ReceiptItem) -> tuple[str, tuple[int, int] | None]:
    m = _LEAD_RE.match(work)
    if m and (m.group("u") or re.match(r"\s*[a-z]", work[m.end():] or "")):
        n = _num_word(m.group("n"))
        unit_word = m.group("u")
        if n is not None and n > 0:
            if unit_word and unit_word in _MEASURE_WORDS:
                item.medida = n
                item.medida_unidade = _MEASURE_WORDS[unit_word]
            else:
                item.contagem = n
                item.contagem_unidade = (_COUNT_WORDS.get(unit_word) or "pacote") if unit_word else None
            work = _blank(work, 0, m.end())

    if item.medida is None and item.contagem is None:
        m = _MID_RE.search(work)
        n = _num_word(m.group("n")) if m else None
        if m and n:
            unit_word = m.group("u")
            if unit_word in _MEASURE_WORDS:
                item.medida, item.medida_unidade = n, _MEASURE_WORDS[unit_word]
            else:
                item.contagem, item.contagem_unidade = n, _COUNT_WORDS.get(unit_word) or "pacote"
            work = _blank(work, m.start(), m.end())

    span: tuple[int, int] | None = None
    if item.medida is None:
        work, span = _scan_pack(work, item)
    if item.contagem is None:
        for rx in (_PAREN_COUNT_RE, _TRAIL_RE):
            m = rx.search(work)
            if m:
                item.contagem = float(m.group("n"))
                unit_word = m.groupdict().get("u")
                if unit_word:
                    item.contagem_unidade = _COUNT_WORDS.get(unit_word) or "pacote"
                work = _blank(work, m.start(), m.end())
                break
    return work, span


# ---------------------------------------------------------------------------
# Quantity / status resolution (re-run when the user re-assigns an ingredient)
# ---------------------------------------------------------------------------


def _try_convert(qty: float, unit: str, ing_id: str, cat: dict[str, Any]) -> float | None:
    try:
        value = convert_to_base(qty, unit, ing_id, cat)
    except (ValueError, KeyError):
        return None
    return value if value > 0 else None


def _resolve_quantity(item: ReceiptItem, ing: dict[str, Any], ctx: _Context) -> tuple[float | None, str | None, int | None, list[str]]:
    """Return (base quantity, origin, package count, warnings) for `item` bound to `ing`."""
    cat = ctx.catalog
    ing_id = ing["id"]
    base_unit = ing["unidade_base"]
    notes: list[str] = []
    pack = item.embalagem
    per = item.por_embalagem

    if item.medida is not None and item.medida_unidade:
        q = _try_convert(item.medida, item.medida_unidade, ing_id, cat)
        if q is not None:
            return q, "medida", None, notes
        notes.append(t("rcb.medida_incompativel", ctx.lang, qtd=item.medida, unidade=item.medida_unidade, base=base_unit))

    assumed = item.contagem is None
    n = 1.0 if assumed else float(item.contagem)
    cu = item.contagem_unidade
    whole = int(n) if abs(n - round(n)) < 1e-9 and n >= 1 else None

    # Specific pieces ("2 dentes", "1 pé", "1 dúzia") without a pack size.
    if cu and cu not in ("un", "pacote") and pack is None:
        q = _try_convert(n, cu, ing_id, cat)
        if q is not None:
            packages = whole if cu in _PACKAGE_UNITS else None
            return q, "conversao", packages, notes
        if cu not in _PACKAGE_UNITS and cu != "dz":
            notes.append(t("rcb.sem_conversao", ctx.lang, unidade=cu, nome=ing["nome"]))

    if pack is not None:
        packs = n * pack.multiplier
        packages = int(round(packs)) if abs(packs - round(packs)) < 1e-9 and packs >= 1 else None
        if pack.base_unit == base_unit:
            return n * pack.base_quantity, "embalagem", packages, notes
        if pack.base_unit == "un":
            q = _try_convert(n * pack.base_quantity, "un", ing_id, cat)
            if q is None and ctx.natural_unit(ing_id):
                q = n * pack.base_quantity * ctx.natural_unit(ing_id)[1]
            if q is not None:
                return q, "conversao", None, notes
        notes.append(t("rcb.embalagem_incompativel", ctx.lang, embalagem=pack.raw_text, base=base_unit))

    if base_unit == "un":
        if per:
            return n * per, "contagem", whole, notes
        if cu == "dz":
            return n * 12, "contagem", None, notes
        return n, ("assumida" if assumed else "contagem"), None, notes

    if per and ctx.natural_unit(ing_id):
        return n * per * ctx.natural_unit(ing_id)[1], "conversao", whole, notes

    natural = ctx.natural_unit(ing_id)
    if natural is not None and (cu in (None, "un", natural[0])):
        return n * natural[1], ("assumida" if assumed else "conversao"), None, notes

    typical = ctx.typical_pack(ing_id)
    if typical:
        notes.append(t("rcb.embalagem_tipica", ctx.lang, qtd=typical, base=base_unit))
        return n * typical, ("assumida" if assumed else "embalagem_tipica"), whole, notes

    notes.append(t("rcb.sem_quantidade", ctx.lang))
    return None, None, None, notes


def _finalize(item: ReceiptItem, ctx: _Context, data_compra: str, confirmed: bool = False) -> None:
    """Bind `item` to its ingredient: quantity, location, expiry preview, and status."""
    if item.status in ("cancelado", "nao_alimento", "ignorado"):
        return
    review: list[str] = []
    item.avisos = []
    if item.validade_origem == "estimada":  # only _finalize sets estimated dates: recompute
        item.validade = None
    if not item.ingrediente_id or item.ingrediente_id not in ctx.ing_map:
        item.ingrediente_id = None
        item.ingrediente_nome = None
        item.quantidade_base = None
        item.unidade_base = None
        item.status = "nao_reconhecido"
        item.avisos.append(t("rcb.nao_reconhecido", ctx.lang))
        return

    ing = ctx.ing_map[item.ingrediente_id]
    item.ingrediente_nome = ing["nome"]
    item.unidade_base = ing["unidade_base"]

    if item.quantidade_origem != "ajuste":
        qty, origin, packages, notes = _resolve_quantity(item, ing, ctx)
        item.quantidade_base = round(qty, 3) if qty is not None else None
        item.quantidade_origem = origin
        item.embalagens = packages
        item.avisos.extend(notes)
        if origin in ("embalagem_tipica", "assumida"):
            review.append("quantidade estimada")
            if origin == "assumida":
                item.avisos.append(t("rcb.assumida", ctx.lang))

    if item.local_origem not in ("texto", "secao", "ajuste"):
        item.local = ing["armazenamento"]
        item.local_origem = "catalogo"

    if item.validade is None and item.local == "freezer" and ing["armazenamento"] != "freezer":
        days = 90 if ing.get("categoria_id") in ("carnes", "peixes") else 60
        item.validade = add_days(data_compra, days)
        item.validade_origem = "estimada"
        item.avisos.append(t("rcb.congelado", ctx.lang, dias=days))
    item.validade_estimada = effective_expiry(
        {"validade": item.validade, "data_compra": data_compra, "aberto_em": item.aberto_em}, ing
    )
    if item.validade_estimada and item.validade_estimada < ctx.ref.isoformat():
        item.avisos.append(t("rcb.vencido", ctx.lang))
        review.append("vencido")

    if item.preco_total is not None and item.preco_unitario is not None:
        base_n = item.medida if item.medida is not None else item.contagem
        if base_n:
            expected = round(base_n * item.preco_unitario, 2)
            if abs(expected - item.preco_total) > max(0.02, 0.01 * item.preco_total):
                item.avisos.append(t("rcb.preco_difere", ctx.lang, total=item.preco_total, esperado=expected))
                review.append("preco")

    if item.via == "generico" and not confirmed:
        item.avisos.append(t("rcb.generico", ctx.lang, nome=ing["nome"]))
        review.append("generico")

    ambiguous = (
        not confirmed
        and len(item.alternativas) > 0
        and item.escore < 0.95
        and item.escore - item.alternativas[0].escore < AMBIGUITY_GAP
    )
    if ambiguous:
        item.avisos.append(t("rcb.ambiguo", ctx.lang, nome=item.alternativas[0].nome))
    if not confirmed and (item.confianca == "baixa" or ambiguous):
        item.status = "incerto"
    elif item.quantidade_base is None or item.quantidade_base <= 0:
        item.status = "sem_quantidade"
    elif review:
        item.status = "revisar"
    else:
        item.status = "pronto"


def _bind_match(item: ReceiptItem, ranked: list[dict[str, Any]], ctx: _Context) -> None:
    if not ranked:
        return
    top = ranked[0]
    item.ingrediente_id = top["id"]
    item.escore = float(top["escore"])
    item.via = top["via"]
    item.confianca = "alta" if item.escore >= SCORE_ALTA else "media" if item.escore >= SCORE_MEDIA else "baixa"
    item.alternativas = [
        ReceiptMatchCandidate(
            id=c["id"], nome=ctx.ing_map[c["id"]]["nome"], escore=float(c["escore"]), via=c["via"]
        )
        for c in ranked[1:4]
        if c["id"] in ctx.ing_map
    ]


def _match_item(item: ReceiptItem, description_work: str, ctx: _Context) -> None:
    term, variants = _match_terms(description_work)
    item.termo = term
    folded = _fold(item.texto)
    if _NON_FOOD_RE.search(folded):
        item.status = "nao_alimento"
        item.avisos.append(t("rcb.nao_alimento", ctx.lang))
        return
    _bind_match(item, ctx.rank(variants), ctx)


# ---------------------------------------------------------------------------
# Pantry notes
# ---------------------------------------------------------------------------


def _split_segments(line: str) -> list[tuple[int, str]]:
    """Split 'leite 1L, ovos 12; arroz 5kg' keeping BR decimals ('1,5kg') intact."""
    parts: list[tuple[int, str]] = []
    start = 0
    for m in re.finditer(r";|\s\|\s|(?<!\d),|,(?!\d)", line):
        parts.append((start, line[start:m.start()]))
        start = m.end()
    parts.append((start, line[start:]))
    return [(off, seg) for off, seg in parts if seg.strip()]


def _parse_pantry_segment(
    segment: str, linha: int, chave: str, ctx: _Context, section_local: str | None
) -> ReceiptItem:
    item = ReceiptItem(chave=chave, linha=linha, texto=segment.strip(), descricao="", termo="")
    orig = segment
    work = _fold(segment)
    work = _scan_hints(orig, work, ctx, item, pantry=True)
    work, pack_span = _scan_pantry_quantity(work, item)
    if item.local is None and section_local:
        item.local = section_local
        item.local_origem = "secao"
    item.descricao = _display(orig, work, keep=pack_span)
    _match_item(item, work, ctx)
    if not item.descricao and item.ingrediente_id:
        item.descricao = ctx.ing_map[item.ingrediente_id]["nome"]
    return item


def _parse_pantry(lines: list[str], ctx: _Context) -> tuple[list[ReceiptItem], list[IgnoredLine]]:
    items: list[ReceiptItem] = []
    ignored: list[IgnoredLine] = []
    section_local: str | None = None
    section_has_items = False
    for idx, raw in enumerate(lines, start=1):
        if not raw.strip():
            if section_has_items:  # a blank line closes a "Geladeira:" block
                section_local = None
            continue
        if _SEPARATOR_RE.match(raw):
            ignored.append(IgnoredLine(idx, raw.strip(), "separador"))
            continue
        body = _BULLET_RE.sub("", raw, count=1)
        folded = _fold(body)
        sec = _SECTION_RE.match(folded)
        if sec:
            section_local = _LOCATION_WORDS[sec.group("loc")]
            section_has_items = False
            rest = sec.group("rest")
            if not rest or not rest.strip():
                ignored.append(IgnoredLine(idx, raw.strip(), "secao"))
                continue
            body = body[sec.start("rest"):]
        elif folded.lstrip().startswith(("//", "#")):
            ignored.append(IgnoredLine(idx, raw.strip(), "comentario"))
            continue
        elif _TITLE_RE.match(folded):
            ignored.append(IgnoredLine(idx, raw.strip(), "titulo"))
            continue
        parsed: list[ReceiptItem] = []
        for _, seg in _split_segments(body):
            item = _parse_pantry_segment(seg, idx, "", ctx, section_local)
            if parsed and not item.termo and item.contagem is None and item.embalagem is None and item.medida is None:
                _merge_hints(parsed[-1], item)  # "queijo aberto, vence amanhã"
                continue
            parsed.append(item)
        for k, item in enumerate(parsed, start=1):
            item.chave = str(idx) if len(parsed) == 1 else f"{idx}.{k}"
        items.extend(parsed)
        section_has_items = section_has_items or bool(parsed)
    return items, ignored


def _merge_hints(target: ReceiptItem, extra: ReceiptItem) -> None:
    """Fold a hint-only segment (expiry/opened/location/price) into the previous item."""
    if target.validade is None and extra.validade is not None:
        target.validade, target.validade_origem = extra.validade, extra.validade_origem
        target.validade_trecho = extra.validade_trecho
    if target.aberto_em is None:
        target.aberto_em = extra.aberto_em
    if extra.local_origem == "texto":
        target.local, target.local_origem = extra.local, extra.local_origem
    if target.preco_total is None:
        target.preco_total = extra.preco_total
    target.texto = f"{target.texto}, {extra.texto}"


# ---------------------------------------------------------------------------
# Receipts
# ---------------------------------------------------------------------------


def _nfce_html_to_lines(html: str) -> tuple[list[str], str | None]:
    lines = []
    for it in parse_nfce_html(html):
        qty = it.get("quantidade") or 1
        unit = it.get("unidade") or "UN"
        vu = it.get("valor_unitario")
        total = it.get("valor")
        qty_txt = f"{qty:.3f}".rstrip("0").rstrip(".").replace(".", ",")
        vu_txt = f"{vu:.2f}".replace(".", ",") if vu is not None else ""
        tot_txt = f"{total:.2f}".replace(".", ",") if total is not None else ""
        lines.append(f"{it['descricao']} {qty_txt} {unit} X {vu_txt} {tot_txt}".strip())
    m = re.search(r'id="u20"[^>]*>\s*([^<]+)<', html)
    return lines, (m.group(1).strip() if m else None)


def _join_nfce_continuations(lines: list[str]) -> list[tuple[int, str]]:
    """Merge browser-copied NFC-e blocks ('(Código: …)', 'Qtde.: …', 'Vl. Total', '14,89')."""
    out: list[tuple[int, str]] = []
    for idx, raw in enumerate(lines, start=1):
        u = strip_accents(raw).upper().strip()
        cont = (
            re.match(r"^\(?\s*CODIGO\s*:", u)
            or re.match(r"^QTDE\.?\s*:", u)
            or re.match(r"^VL\.?\s*TOTAL\s*:?\s*(?:" + _PRICE + r")?\s*$", u)
            or (re.fullmatch(_PRICE, u) is not None and bool(out) and re.search(r"VL\.?\s*TOTAL\s*:?\s*$", strip_accents(out[-1][1]).upper()))
        )
        if cont and out:
            out[-1] = (out[-1][0], f"{out[-1][1]} {raw.strip()}")
        else:
            out.append((idx, raw))
    return out


def _receipt_tail(u: str) -> tuple[re.Match[str] | None, str]:
    for kind, rx in (("nfce", _TAIL_NFCE_RE), ("x", _TAIL_X_RE), ("un", _TAIL_UN_RE)):
        m = rx.search(u)
        if m:
            return m, kind
    m = _TAIL_PRICE_RE.search(u)
    if m and re.search(r"[A-Z]{2,}", u[: m.start()]):
        return m, "preco"
    return None, ""


def _apply_tail(item: ReceiptItem, m: re.Match[str], kind: str) -> None:
    gd = m.groupdict()
    total = parse_num_br(gd.get("total")) if gd.get("total") else None
    if kind == "preco":
        item.preco_total = total
        return
    qty = parse_num_br(gd["qtd"])
    unit_price = parse_num_br(gd["unit"]) if gd.get("unit") else None
    un = (gd.get("un") or "UN").upper()
    if qty is not None and qty > 0:
        if un in _MEASURE_RECEIPT_UNITS:
            item.medida = qty
            item.medida_unidade = _MEASURE_RECEIPT_UNITS[un]
        else:
            item.contagem = qty
            item.contagem_unidade = "dz" if un == "DZ" else None
    item.preco_unitario = unit_price
    if total is None and qty is not None and unit_price is not None:
        total = round(qty * unit_price, 2)
    item.preco_total = total


def _classify_receipt_line(raw: str) -> dict[str, Any]:
    """Classify one receipt line into item / description / tail / discount / noise."""
    u = strip_accents(raw).upper()
    s = u.strip()
    if not s:
        return {"kind": "vazio"}
    if _SEPARATOR_RE.match(s) or not re.search(r"[A-Z0-9]", s):
        return {"kind": "ruido", "motivo": "separador"}

    if re.search(r"\bTOTAL\b|ECONOMIZ", s) and re.match(r"^\s*DESC", s):
        return {"kind": "ruido", "motivo": "total"}
    dm = _DISCOUNT_RE.match(s)
    if dm:
        value = abs(parse_num_br(dm.group("v")) or 0.0)
        sign = -1.0 if dm.group("kind").startswith("ACRESC") else 1.0
        return {"kind": "desconto", "valor": sign * value, "seq": int(dm.group("seq")) if dm.group("seq") else None}
    if _CANCEL_RE.search(s):
        sm = _ITEM_SEQ_RE.search(s)
        return {"kind": "cancelamento", "seq": int(sm.group("seq")) if sm else None}

    for motivo, rx in _NOISE_STRONG:
        if rx.search(s) and not _TAIL_NFCE_RE.search(s):
            info: dict[str, Any] = {"kind": "ruido", "motivo": motivo}
            if motivo == "total":
                pm = re.search(rf"(?P<v>{_PRICE})\s*$", s)
                if pm and not re.search(r"QTD|ITENS|TRIBUT", s):
                    info["total"] = parse_num_br(pm.group("v"))
                    info["prioridade"] = 0 if re.search(r"PAGAR", s) else 2 if re.search(r"SUB", s) else 1
            return info

    prefix = _PREFIX_RE.match(u)
    seq: int | None = None
    code: str | None = None
    start = 0
    if prefix:
        seq_raw = prefix.group("seq") or prefix.group("seq2")
        seq = int(seq_raw) if seq_raw else None
        code = prefix.group("cod")
        start = prefix.end()
    pc = _CODE_PAREN_RE.search(u)
    if pc:
        code = code or pc.group("cod")
    body_u = " " * start + u[start:]
    if pc:
        body_u = _blank(body_u, pc.start(), pc.end())

    tail, kind = _receipt_tail(body_u)
    desc_end = tail.start() if tail else len(body_u)
    desc_u = body_u[:desc_end]
    has_desc = bool(re.search(r"[A-Z]{3,}", desc_u))

    if not tail:
        for motivo, rx in _NOISE_WEAK:
            if rx.search(s):
                return {"kind": "ruido", "motivo": motivo}
        if not has_desc:
            return {"kind": "ruido", "motivo": "sem_descricao"}
        return {"kind": "descricao", "u": u, "seq": seq, "code": code, "desc_end": desc_end, "start": start, "pc": pc}
    if not has_desc:
        if kind == "preco":
            return {"kind": "ruido", "motivo": "valor_solto"}
        return {"kind": "cauda", "tail": tail, "tail_kind": kind}
    return {
        "kind": "item", "u": u, "seq": seq, "code": code, "desc_end": desc_end,
        "start": start, "pc": pc, "tail": tail, "tail_kind": kind,
    }


def _receipt_item_from(
    info: dict[str, Any], raw: str, linha: int, ctx: _Context
) -> ReceiptItem:
    start, end = info["start"], info["desc_end"]
    orig_desc = raw[start:end]
    work = _fold(raw)[start:end]
    pc = info.get("pc")
    if pc is not None and pc.start() < end:
        a, b = max(pc.start() - start, 0), min(pc.end() - start, len(work))
        work = _blank(work, a, b)
        orig_desc = orig_desc[:a] + " " * (b - a) + orig_desc[b:]
    item = ReceiptItem(chave=str(linha), linha=linha, texto=raw.strip(), descricao="", termo="", seq=info.get("seq"))
    code = info.get("code")
    if code and len(code) in (8, 12, 13, 14) and is_valid_ean(code):
        item.gtin = code
    work = _scan_hints(orig_desc, work, ctx, item, pantry=False)
    item.descricao = _display(orig_desc, work)  # keeps the printed pack size ("ARROZ T1 5KG")
    work, _ = _scan_pack(work, item)
    _match_item(item, work, ctx)
    if info.get("tail") is not None:
        _apply_tail(item, info["tail"], info["tail_kind"])
    return item


def _parse_receipt(
    lines: list[str], ctx: _Context, force_items: bool
) -> tuple[list[ReceiptItem], list[IgnoredLine], dict[str, Any]]:
    joined = _join_nfce_continuations(lines)
    infos = [(linha, raw, _classify_receipt_line(raw)) for linha, raw in joined]
    priced = [k for k, (_, _, info) in enumerate(infos) if info["kind"] in ("item", "cauda")]
    first = priced[0] if priced else (0 if force_items else len(infos))
    last = priced[-1] if priced else (len(infos) - 1 if force_items else -1)

    items: list[ReceiptItem] = []
    ignored: list[IgnoredLine] = []
    meta: dict[str, Any] = {"emitente": None, "total": None, "data": None}
    total_prio = 99
    pending: tuple[int, int, str, dict[str, Any]] | None = None  # (k, linha, raw, info)
    after_item = False  # discounts without an item number only bind right after an item

    def flush() -> None:
        nonlocal pending
        if pending is None:
            return
        k, linha, raw, info = pending
        pending = None
        if first <= k <= last + 1 and (priced or force_items):
            item = _receipt_item_from(info, raw, linha, ctx)
            if k > last and item.ingrediente_id is None:
                ignored.append(IgnoredLine(linha, raw.strip(), "rodape"))
            else:
                items.append(item)
        else:
            motivo = "cabecalho" if k < first else "rodape"
            if k < first and meta["emitente"] is None and _STORE_NAME_RE.search(info["u"]):
                meta["emitente"] = raw.strip()
                motivo = "emitente"
            ignored.append(IgnoredLine(linha, raw.strip(), motivo))

    for k, (linha, raw, info) in enumerate(infos):
        kind = info["kind"]
        u = strip_accents(raw).upper()
        if meta["data"] is None:
            dm = _RECEIPT_DATE_RE.search(u) or _EMISSION_DATE_RE.search(u)
            if dm:
                meta["data"] = parse_date_br(dm.group(1))
        if kind == "vazio":
            continue
        if kind == "descricao":
            flush()
            pending = (k, linha, raw, info)
            after_item = True
            continue
        if kind == "cauda":
            if pending is not None:
                pk, plinha, praw, pinfo = pending
                pending = None
                item = _receipt_item_from(pinfo, praw, plinha, ctx)
                _apply_tail(item, info["tail"], info["tail_kind"])
                item.texto = f"{praw.strip()} {raw.strip()}"
                items.append(item)
                after_item = True
            else:
                ignored.append(IgnoredLine(linha, raw.strip(), "valor_sem_descricao"))
            continue
        flush()
        was_after_item = after_item
        after_item = kind in ("item", "desconto")
        if kind == "item":
            items.append(_receipt_item_from(info, raw, linha, ctx))
        elif kind == "desconto":
            target = _find_receipt_item(items, info["seq"]) if (info["seq"] is not None or was_after_item) else None
            if target is None:
                ignored.append(IgnoredLine(linha, raw.strip(), "desconto_total"))
                continue
            if target is not None:
                target.desconto = round(target.desconto + info["valor"], 2)
                target.observacoes.append(t("rcb.desconto", ctx.lang, valor=info["valor"]))
            ignored.append(IgnoredLine(linha, raw.strip(), "desconto"))
        elif kind == "cancelamento":
            target = _find_receipt_item(items, info["seq"])
            if target is not None:
                target.status = "cancelado"
                target.observacoes.append(t("rcb.cancelado", ctx.lang))
            ignored.append(IgnoredLine(linha, raw.strip(), "cancelamento"))
        else:
            if "total" in info and info.get("prioridade", 99) < total_prio:
                meta["total"] = info["total"]
                total_prio = info["prioridade"]
            ignored.append(IgnoredLine(linha, raw.strip(), info["motivo"]))
    flush()
    ignored.sort(key=lambda line: line.linha)
    return items, ignored, meta


def _find_receipt_item(items: list[ReceiptItem], seq: int | None) -> ReceiptItem | None:
    live = [i for i in items if i.status != "cancelado"]
    if seq is not None:
        for item in reversed(live):
            if item.seq == seq:
                return item
    return live[-1] if live else None


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def _digest(text: str, data_compra: str, modo: str) -> str:
    from comerbem.storage import fnv1a

    norm = re.sub(r"\s+", " ", str(text)).strip().lower()
    return fnv1a(f"{modo}|{data_compra}|{norm}")


def parse_receipt_text(
    text: str,
    modo: str = "auto",
    catalog: dict[str, Any] | None = None,
    store: Any | None = None,
    offers: list[StoreOffer] | None = None,
    today: str | dt.date | None = None,
    data_compra: str | None = None,
    lang: str | None = None,
) -> ReceiptParseResult:
    """Parse a pasted supermarket slip or pantry note into a previewable result.

    Nothing is written. `store` (optional) contributes learned synonyms and store offers
    (used to estimate typical pack sizes); `today` anchors relative dates ("amanhã").
    """
    if modo not in MODES:
        raise ValueError(f"modo inválido: {modo} (use {', '.join(MODES)})")
    raw_text = str(text or "")
    if not raw_text.strip():
        raise ValueError("texto vazio: cole o cupom ou a lista da despensa")
    cat = catalog or load_catalog()
    ref = _to_date(today)
    ctx = _Context(cat, store, offers, ref, lang)
    resolved_mode = detect_mode(raw_text) if modo == "auto" else modo

    emitente: str | None = None
    total: float | None = None
    receipt_date: str | None = None
    if resolved_mode == "recibo" and _is_nfce_html(raw_text):
        lines, emitente = _nfce_html_to_lines(raw_text)
    else:
        lines = raw_text.splitlines()
    too_long = [
        IgnoredLine(idx, line[:80] + "…", "linha_longa")
        for idx, line in enumerate(lines, start=1)
        if len(line) > MAX_LINE_LEN
    ]
    lines = ["" if len(line) > MAX_LINE_LEN else line for line in lines]

    if resolved_mode == "recibo":
        items, ignored, meta = _parse_receipt(lines, ctx, force_items=(modo == "recibo"))
        emitente = emitente or meta["emitente"]
        total = meta["total"]
        receipt_date = meta["data"]
    else:
        items, ignored = _parse_pantry(lines, ctx)
    if too_long:
        ignored = sorted(ignored + too_long, key=lambda line: line.linha)

    purchase = data_compra or receipt_date
    if purchase:
        purchase = parse_date_br(purchase) or purchase
        pdate = dt.date.fromisoformat(purchase[:10])
        if not (-400 <= (pdate - ref).days <= 1):
            purchase = None
    purchase = purchase or ref.isoformat()

    for item in items:
        _finalize(item, ctx, purchase)

    return ReceiptParseResult(
        modo=resolved_mode,
        referencia=ref.isoformat(),
        data_compra=purchase,
        digest=_digest(raw_text, purchase, resolved_mode),
        itens=items,
        ignoradas=ignored,
        emitente=emitente,
        total_declarado=total,
        idioma=ctx.lang,
    )


def apply_adjustments(
    result: ReceiptParseResult,
    ajustes: dict[str, dict[str, Any]] | None,
    catalog: dict[str, Any] | None = None,
    store: Any | None = None,
    offers: list[StoreOffer] | None = None,
    lang: str | None = None,
) -> ReceiptParseResult:
    """Return a copy of `result` with user corrections applied, keyed by item `chave`.

    Supported keys per item: ``ingrediente_id``, ``quantidade`` (+ optional ``unidade``,
    default base unit), ``validade``, ``local``, ``aberto_em``, ``preco_total``,
    ``ignorar`` (skip the line) and ``confirmar`` (accept an uncertain match).
    """
    out = copy.deepcopy(result)
    if not ajustes:
        return out
    cat = catalog or load_catalog()
    ctx = _Context(cat, store, offers, _to_date(out.referencia), lang or out.idioma)
    out.idioma = ctx.lang
    by_key = {item.chave: item for item in out.itens}
    unknown = [str(k) for k in ajustes if str(k) not in by_key]
    if unknown:
        raise ValueError(f"ajuste para item inexistente: {', '.join(sorted(unknown))}")

    for key, adj in ajustes.items():
        item = by_key[str(key)]
        adj = adj or {}
        if adj.get("ignorar"):
            item.status = "ignorado"
            item.observacoes.append(t("rcb.ignorado", ctx.lang))
            continue
        confirmed = bool(adj.get("confirmar"))
        if confirmed and item.ingrediente_id and (item.status == "incerto" or item.via in ("generico", "sugestao")):
            item.via = "ajuste"  # user vouched for the match: learnable with aprender=True
        if adj.get("ingrediente_id"):
            ing_id = str(adj["ingrediente_id"])
            if ing_id not in ctx.ing_map:
                raise ValueError(f"ingrediente desconhecido: {ing_id}")
            if ing_id != item.ingrediente_id or item.status in ("nao_reconhecido", "nao_alimento", "incerto"):
                item.via = "ajuste"
            item.ingrediente_id = ing_id
            item.escore = 1.0
            item.confianca = "alta"
            confirmed = True
            if item.status in ("nao_alimento", "ignorado", "nao_reconhecido"):
                item.status = "nao_reconhecido"
        if adj.get("quantidade") is not None:
            if not item.ingrediente_id:
                raise ValueError(f"item {key}: informe ingrediente_id antes da quantidade")
            qty = parse_num_br(adj["quantidade"])
            if qty is None or qty <= 0:
                raise ValueError(f"item {key}: quantidade inválida")
            unit = adj.get("unidade") or ctx.ing_map[item.ingrediente_id]["unidade_base"]
            item.quantidade_base = round(convert_to_base(qty, unit, item.ingrediente_id, cat), 3)
            item.quantidade_origem = "ajuste"
            item.embalagens = None
        if adj.get("validade") is not None:
            val = parse_date_br(adj["validade"]) if adj["validade"] else None
            if adj["validade"] and val is None:
                resolved = resolve_date_expression(str(adj["validade"]), ctx.ref)
                val = resolved.isoformat() if resolved else None
                if val is None:
                    raise ValueError(f"item {key}: validade inválida: {adj['validade']}")
            item.validade = val
            item.validade_origem = "usuario" if val else "estimada"
        if adj.get("local"):
            if adj["local"] not in LOCAIS:
                raise ValueError(f"item {key}: local inválido: {adj['local']}")
            item.local = adj["local"]
            item.local_origem = "ajuste"
        if "aberto_em" in adj:
            item.aberto_em = parse_date_br(adj["aberto_em"]) if adj["aberto_em"] else None
        if adj.get("preco_total") is not None:
            item.preco_total = parse_num_br(adj["preco_total"])
            item.desconto = 0.0
            item.preco_unitario = None
        if item.status != "cancelado":
            item.status = "nao_reconhecido" if not item.ingrediente_id else "pronto"
        _finalize(item, ctx, out.data_compra, confirmed=confirmed)
    return out


def is_importable(item: ReceiptItem, incluir_incertos: bool = False) -> bool:
    """Whether `item` should become a stock lot."""
    if item.status in IMPORTABLE_STATUSES:
        return True
    return (
        incluir_incertos
        and item.status == "incerto"
        and item.ingrediente_id is not None
        and (item.quantidade_base or 0) > 0
    )


def _split_amount(total: float, parts: int, digits: int) -> list[float]:
    each = round(total / parts, digits)
    values = [each] * (parts - 1)
    values.append(round(total - each * (parts - 1), digits))
    return values


def _slug(key: str) -> str:
    return re.sub(r"[^0-9a-z]+", "_", key.lower()).strip("_")


def build_lot_operations(
    result: ReceiptParseResult,
    incluir_incertos: bool = False,
    dividir_embalagens: bool = False,
    aprender: bool = False,
    agora: str | None = None,
) -> list[dict[str, Any]]:
    """Build idempotent ``lote.salvar`` (and optional learning) operations from a preview.

    * Ids derive from the result digest and item key, so the same text/date imports once.
    * ``dividir_embalagens`` creates one lot per physical package (FEFO per package).
    * ``aprender`` adds ``sinonimo.aprender`` for user-corrected lines and
      ``produto.salvar`` for lines with a valid (non-scale) GTIN.
    """
    t = agora or dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    origem = "nfce" if result.modo == "recibo" else "manual"
    ops: list[dict[str, Any]] = []
    for item in result.itens:
        if not is_importable(item, incluir_incertos):
            continue
        qty = float(item.quantidade_base or 0.0)
        if qty <= 0 or item.local not in LOCAIS:
            continue
        parts = 1
        if dividir_embalagens and item.embalagens and 2 <= item.embalagens <= MAX_SPLIT_PACKS:
            parts = item.embalagens
        qtys = _split_amount(qty, parts, 3)
        price = item.preco_liquido
        prices = _split_amount(price, parts, 2) if price is not None else [None] * parts
        key = _slug(item.chave)
        for k in range(parts):
            suffix = f"_{k + 1:02d}" if parts > 1 else ""
            lot = {
                "id": f"rcb_{result.digest}_{key}{suffix}",
                "ingrediente_id": item.ingrediente_id,
                "descricao": item.descricao or item.ingrediente_nome,
                "quantidade": qtys[k],
                "local": item.local,
                "validade": item.validade,
                "validade_origem": item.validade_origem if item.validade else "estimada",
                "aberto_em": item.aberto_em,
                "preco_total": prices[k],
                "data_compra": result.data_compra,
                "gtin": item.gtin,
                "origem": origem,
            }
            ops.append(
                {
                    "id": f"rcb:{result.digest}:{item.chave}" + (f":{k + 1}" if parts > 1 else ""),
                    "op": "lote.salvar",
                    "t": t,
                    "args": {"lote": lot},
                }
            )
        if aprender and item.via == "ajuste" and item.termo and len(item.termo) >= 3:
            ops.append(
                {
                    "id": f"rcb:{result.digest}:{item.chave}:sinonimo",
                    "op": "sinonimo.aprender",
                    "t": t,
                    "args": {"termo": normalize_term(item.termo), "ingrediente_id": item.ingrediente_id},
                }
            )
        if aprender and item.gtin and not item.gtin.startswith("2"):
            per_pack = None
            if item.embalagem is not None and item.embalagem.base_unit == item.unidade_base:
                per_pack = round(item.embalagem.base_quantity, 3)
            ops.append(
                {
                    "id": f"rcb:{result.digest}:{item.chave}:produto",
                    "op": "produto.salvar",
                    "t": t,
                    "args": {
                        "gtin": item.gtin,
                        "ingrediente_id": item.ingrediente_id,
                        "descricao": item.descricao,
                        "qtd_embalagem": per_pack,
                    },
                }
            )
    return ops


def import_receipt_text(
    store: Any,
    text: str,
    modo: str = "auto",
    ajustes: dict[str, dict[str, Any]] | None = None,
    incluir_incertos: bool = False,
    dividir_embalagens: bool = False,
    aprender: bool = False,
    simular: bool = False,
    today: str | dt.date | None = None,
    data_compra: str | None = None,
    agora: str | None = None,
    catalog: dict[str, Any] | None = None,
    lang: str | None = None,
    usuario_id: str | None = None,
) -> dict[str, Any]:
    """Parse, adjust, and (unless `simular`) apply the resulting operations idempotently."""
    from comerbem.storage import apply_op_once

    cat = catalog or load_catalog()
    result = parse_receipt_text(
        text, modo=modo, catalog=cat, store=store, today=today, data_compra=data_compra, lang=lang
    )
    if ajustes:
        result = apply_adjustments(result, ajustes, catalog=cat, store=store)
    ops = build_lot_operations(
        result,
        incluir_incertos=incluir_incertos,
        dividir_embalagens=dividir_embalagens,
        aprender=aprender,
        agora=agora,
    )
    applied = 0
    duplicated = 0
    if not simular:
        for op in ops:
            if apply_op_once(store, op, usuario_id=usuario_id):
                applied += 1
            else:
                duplicated += 1
    imported_keys = {op["id"].split(":")[2] for op in ops if op["op"] == "lote.salvar"}
    return {
        "analise": result.to_dict(),
        "operacoes": ops,
        "simulado": simular,
        "aplicadas": applied,
        "duplicadas": duplicated,
        "lotes": [op["args"]["lote"]["id"] for op in ops if op["op"] == "lote.salvar"],
        "puladas": [
            {"chave": i.chave, "descricao": i.descricao or i.texto, "status": i.status}
            for i in result.itens
            if i.chave not in imported_keys
        ],
    }


def preview_receipt(
    store: Any | None,
    text: str,
    modo: str = "auto",
    ajustes: dict[str, dict[str, Any]] | None = None,
    incluir_incertos: bool = False,
    dividir_embalagens: bool = False,
    aprender: bool = False,
    today: str | dt.date | None = None,
    data_compra: str | None = None,
    agora: str | None = None,
    catalog: dict[str, Any] | None = None,
    lang: str | None = None,
) -> dict[str, Any]:
    """Parse + adjust + build operations without writing anything (API preview payload)."""
    cat = catalog or load_catalog()
    result = parse_receipt_text(
        text, modo=modo, catalog=cat, store=store, today=today, data_compra=data_compra, lang=lang
    )
    if ajustes:
        result = apply_adjustments(result, ajustes, catalog=cat, store=store)
    ops = build_lot_operations(
        result,
        incluir_incertos=incluir_incertos,
        dividir_embalagens=dividir_embalagens,
        aprender=aprender,
        agora=agora,
    )
    return {"analise": result.to_dict(), "operacoes": ops}


def _flag(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "sim", "yes", "on")
    return bool(value)


def receipt_request_kwargs(body: dict[str, Any], importing: bool = False) -> dict[str, Any]:
    """Validate a JSON request body (HTTP API / dispatcher) into keyword arguments."""
    if not isinstance(body, dict):
        raise ValueError("corpo da requisição deve ser um objeto JSON")
    text = body.get("texto")
    if not isinstance(text, str) or not text.strip():
        raise ValueError("informe 'texto' com o cupom ou a lista da despensa")
    modo = body.get("modo") or "auto"
    if modo not in MODES:
        raise ValueError(f"modo inválido: {modo} (use {', '.join(MODES)})")
    ajustes = body.get("ajustes")
    if ajustes is not None and not isinstance(ajustes, dict):
        raise ValueError("'ajustes' deve ser um objeto {chave: {...}}")
    kwargs: dict[str, Any] = {
        "text": text,
        "modo": modo,
        "ajustes": {str(k): v for k, v in (ajustes or {}).items()},
        "incluir_incertos": _flag(body.get("incluir_incertos")),
        "dividir_embalagens": _flag(body.get("dividir_embalagens")),
        "aprender": _flag(body.get("aprender")),
        "today": body.get("hoje") or None,
        "data_compra": body.get("data_compra") or None,
        "agora": body.get("agora") or None,
        "lang": resolve_lang(body.get("idioma")) if body.get("idioma") else None,
    }
    if importing:
        kwargs["simular"] = _flag(body.get("simular"))
    return kwargs


def format_preview(result: ReceiptParseResult, lang: str | None = None) -> str:
    """Human-readable preview table for the CLI (PT-BR or English)."""
    lang = resolve_lang(lang or result.idioma)
    marks = {
        "pronto": "OK ", "revisar": "REV", "incerto": "?? ", "sem_quantidade": "QTD",
        "nao_reconhecido": "-- ", "nao_alimento": "NA ", "cancelado": "XX ", "ignorado": "IGN",
    }
    lines = [
        t("rcb.preview.cabecalho", lang, modo=result.modo, data=result.data_compra)
        + (f" · {result.emitente}" if result.emitente else "")
    ]
    for item in result.itens:
        qty = (
            f"{item.quantidade_base:g} {item.unidade_base}"
            if item.quantidade_base is not None and item.unidade_base
            else "?"
        )
        price = f" R$ {item.preco_liquido:.2f}" if item.preco_liquido is not None else ""
        val = item.validade or (f"~{item.validade_estimada}" if item.validade_estimada else t("rcb.preview.sem_data", lang))
        target = item.ingrediente_nome or t("rcb.preview.nao_reconhecido", lang)
        lines.append(
            f"[{marks.get(item.status, '   ')}] L{item.chave:<5} {item.descricao[:34]:<34} -> {target} · {qty}"
            f" · {item.local or '-'} · val {val}{price}"
        )
        for note in item.observacoes + item.avisos:
            lines.append(f"{'':>13}! {note}")
    res = result.resumo()
    lines.append(t("rcb.preview.resumo", lang, importaveis=res["importaveis"], itens=res["itens"], ignoradas=res["ignoradas"]))
    if result.total_declarado is not None:
        lines.append(
            t("rcb.preview.total", lang, total=result.total_declarado, soma=result.total_itens, conferencia=result.conferencia)
        )
    return "\n".join(lines)
