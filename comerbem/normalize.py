"""Text, date, barcode, scale-label, NFC-e, pack-size, and unit normalization.

Faithful Python 3.11+ port of R/core_texto.R, R/core_datas.R, R/core_codigos.R,
R/core_unidades.R, R/core_validade.R, R/nfce_sc.R (offline parsing), and
R/planilha.R parsing helpers, plus pack-size parsing for unit price normalization.
"""

from __future__ import annotations

import calendar
import datetime as dt
import os
import re
from typing import Any
from zoneinfo import ZoneInfo

from comerbem.models import PackSize

# Explicit Portuguese accent map (matches R/core_texto.R and JS NFD stripping)
_ACCENT_FROM = (
    "\u00e1\u00e0\u00e2\u00e3\u00e4\u00e9\u00e8\u00ea\u00eb\u00ed\u00ec\u00ee\u00ef"
    "\u00f3\u00f2\u00f4\u00f5\u00f6\u00fa\u00f9\u00fb\u00fc\u00e7\u00f1"
    "\u00c1\u00c0\u00c2\u00c3\u00c4\u00c9\u00c8\u00ca\u00cb\u00cd\u00cc\u00ce\u00cf"
    "\u00d3\u00d2\u00d4\u00d5\u00d6\u00da\u00d9\u00db\u00dc\u00c7\u00d1"
)
_ACCENT_TO = "aaaaaeeeeiiiiooooouuuucnAAAAAEEEEIIIIOOOOOUUUUCN"
_ACCENT_TABLE = str.maketrans(_ACCENT_FROM, _ACCENT_TO)

_PARTICLES_RE = re.compile(r" (de|da|do|das|dos|d|com|em|e|a|o|para) ")


def strip_accents(text: str) -> str:
    """Remove Portuguese diacritics without relying on OS locale."""
    return str(text).translate(_ACCENT_TABLE)


def normalize_term(text: str) -> str:
    """Lowercase, strip accents, replace non-alphanumerics with single spaces."""
    cleaned = strip_accents(text).lower()
    cleaned = re.sub(r"[^a-z0-9]+", " ", cleaned)
    return re.sub(r" +", " ", cleaned).strip()


def strip_particles(text: str) -> str:
    """Remove Portuguese prepositions/articles for tolerant receipt matching."""
    result = f" {text} "
    for _ in range(2):
        result = _PARTICLES_RE.sub(" ", result)
    return re.sub(r" +", " ", result).strip()


def normalize_ocr(text: str) -> str:
    """Normalize OCR noise (full-width punctuation, VAL/LOTE glitches, O->0, I/L->1)."""
    s = (
        str(text)
        .replace("\uff0c", ",")
        .replace("\uff0e", ".")
        .replace("\uff1a", ":")
        .replace("\uff0f", "/")
    )
    s = strip_accents(s).upper()
    s = re.sub(r"\bVAL\s*[JIL1|/\\]?\s*LOTE", "VAL/LOTE", s)
    s = re.sub(r"(\d)\s*['`\u00b4\\|]\s*(?=\d)", r"\1/", s)
    s = re.sub(r"(?<=\d)O(?=\d)", "0", s)
    s = re.sub(r"(?<=\d)[IL](?=\d)", "1", s)
    return s


def levenshtein_distance(a: str, b: str, max_dist: int = 2) -> int:
    """Levenshtein edit distance with early cutoff (for short OCR words)."""
    if abs(len(a) - len(b)) > max_dist:
        return max_dist + 1
    prev = list(range(len(b) + 1))
    for i, ch_a in enumerate(a, start=1):
        curr = [i]
        row_min = i
        for j, ch_b in enumerate(b, start=1):
            cost = 0 if ch_a == ch_b else 1
            val = min(prev[j] + 1, curr[j - 1] + 1, prev[j - 1] + cost)
            curr.append(val)
            if val < row_min:
                row_min = val
        if row_min > max_dist:
            return max_dist + 1
        prev = curr
    return prev[-1]


# ---------- Brazilian numbers & sheet dates ----------


def parse_num_br(value: Any) -> float | None:
    """Parse Brazilian numbers ('1,5', '1.234,56') and dot decimals ('1.5')."""
    if value is None:
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    s = str(value).strip()
    if not s:
        return None
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    cleaned = re.sub(r"[^0-9.+-]", "", s)
    if not cleaned:
        return None
    try:
        return float(cleaned)
    except ValueError:
        return None


def parse_date_br(value: Any) -> str | None:
    """Parse dd/mm/yyyy, YYYY-MM-DD, or spreadsheet serial days since 1899-12-30."""
    if value is None:
        return None
    s = str(value).strip()
    if not s:
        return None
    m_br = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})$", s)
    if m_br:
        d = _valid_date(int(m_br.group(3)), int(m_br.group(2)), int(m_br.group(1)))
        return d.isoformat() if d else None
    if re.match(r"^\d{4}-\d{2}-\d{2}", s):
        iso_part = s[:10]
        try:
            return dt.date.fromisoformat(iso_part).isoformat()
        except ValueError:
            return None
    if re.match(r"^\d{5}(\.\d+)?$", s):
        days = int(float(s))
        return (dt.date(1899, 12, 30) + dt.timedelta(days=days)).isoformat()
    return None


# ---------- Dates on labels (exact parity with R/core_datas.R & JS core) ----------

_MONTHS: dict[str, int] = {
    "JAN": 1,
    "FEV": 2,
    "FEB": 2,
    "MAR": 3,
    "ABR": 4,
    "APR": 4,
    "MAI": 5,
    "MAY": 5,
    "JUN": 6,
    "JUL": 7,
    "AGO": 8,
    "AUG": 8,
    "SET": 9,
    "SEP": 9,
    "OUT": 10,
    "OCT": 10,
    "NOV": 11,
    "DEZ": 12,
    "DEC": 12,
}
_MONTH_RE = "|".join(_MONTHS.keys())

_ANCHORS: list[tuple[str, re.Pattern[str]]] = [
    (
        "validade",
        re.compile(
            r"\b(VALIDADE|VALID|VAL|V[BRE8]L|VAI|VENCIMENTO|VENC|V(?=\s*[:.]\s*\d)|"
            r"CONSUMIR\s+(PREFERENCIALMENTE\s+)?(ATE|ANTES)|BEST\s+BEFORE|EXP(IRY|IRA)?|"
            r"SCAD(ENZA)?|DA\s+CONSUMARSI)\b"
        ),
    ),
    (
        "fabricacao",
        re.compile(
            r"\b(FABRICACAO|FABRICADO|FABR|FAB|PRODUCAO|PROD|EMBALADO(\s+EM)?|EMB|F(?=\s*:))\b"
        ),
    ),
    ("pesagem", re.compile(r"\bPESAG\w*")),
    ("lote", re.compile(r"\b(LOTE|LOT|L(?=\s*:))\b")),
]


def _valid_date(year: int, month: int, day: int) -> dt.date | None:
    try:
        return dt.date(year, month, day)
    except ValueError:
        return None


def _last_day_of_month(year: int, month: int) -> dt.date | None:
    if not (1 <= month <= 12) or year < 1:
        return None
    try:
        last_day = calendar.monthrange(year, month)[1]
        return dt.date(year, month, last_day)
    except ValueError:
        return None


def _year4(raw: str) -> int:
    return 2000 + int(raw) if len(raw) == 2 else int(raw)


_DATE_PATTERNS: list[dict[str, Any]] = [
    {
        "formato": "AAAA-MM-DD",
        "re": re.compile(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)"),
        "fn": lambda m: _valid_date(int(m.group(1)), int(m.group(2)), int(m.group(3))),
        "compacto": False,
        "fim_do_mes": False,
        "so_ancorado": False,
    },
    {
        "formato": "DD/MM/AAAA",
        "re": re.compile(r"(?<!\d)(\d{1,2})[/.\- ]{1,2}(\d{1,2})[/.\- ]{1,2}(\d{4})(?!\d)"),
        "fn": lambda m: _valid_date(int(m.group(3)), int(m.group(2)), int(m.group(1))),
        "compacto": False,
        "fim_do_mes": False,
        "so_ancorado": False,
    },
    {
        "formato": "DD/MM/AA",
        "re": re.compile(r"(?<!\d)(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{2})(?!\d)"),
        "fn": lambda m: _valid_date(2000 + int(m.group(3)), int(m.group(2)), int(m.group(1))),
        "compacto": False,
        "fim_do_mes": False,
        "so_ancorado": False,
    },
    {
        "formato": "DD MMM AAAA",
        "re": re.compile(
            rf"(?<![A-Z\d])(\d{{1,2}})[/.\- ]{{0,2}}({_MONTH_RE})[A-Z]*\.?[/.\- ]{{0,2}}(\d{{4}}|\d{{2}})(?!\d)"
        ),
        "fn": lambda m: _valid_date(_year4(m.group(3)), _MONTHS[m.group(2)], int(m.group(1))),
        "compacto": False,
        "fim_do_mes": False,
        "so_ancorado": False,
    },
    {
        "formato": "MMM/AAAA",
        "re": re.compile(
            rf"(?<![A-Z\d])({_MONTH_RE})[A-Z]*\.?[/.\- ]{{0,2}}(\d{{4}}|\d{{2}})(?!\d)"
        ),
        "fn": lambda m: _last_day_of_month(_year4(m.group(2)), _MONTHS[m.group(1)]),
        "compacto": False,
        "fim_do_mes": True,
        "so_ancorado": False,
    },
    {
        "formato": "MM/AAAA",
        "re": re.compile(r"(?<![\d/.\-])(\d{1,2})[/.\-](\d{4})(?![\d/.\-])"),
        "fn": lambda m: _last_day_of_month(int(m.group(2)), int(m.group(1))),
        "compacto": False,
        "fim_do_mes": True,
        "so_ancorado": False,
    },
    {
        "formato": "DDMMAAAA",
        "re": re.compile(r"(?<![\d/.\-])(?<!\d:)(\d{2})(\d{2})(20\d{2})(?![\d/.\-:])"),
        "fn": lambda m: _valid_date(int(m.group(3)), int(m.group(2)), int(m.group(1))),
        "compacto": True,
        "fim_do_mes": False,
        "so_ancorado": False,
    },
    {
        "formato": "DDMMAA",
        "re": re.compile(r"(?<![\d/.\-])(?<!\d:)(\d{2})(\d{2})(\d{2})(?=\d{2}:\d{2})"),
        "fn": lambda m: _valid_date(2000 + int(m.group(3)), int(m.group(2)), int(m.group(1))),
        "compacto": True,
        "fim_do_mes": False,
        "so_ancorado": False,
    },
    {
        "formato": "DDMMAA",
        "re": re.compile(r"(?<![\d/.\-])(?<!\d:)(\d{2})(\d{2})(\d{2})(?![\d/.\-:])"),
        "fn": lambda m: _valid_date(2000 + int(m.group(3)), int(m.group(2)), int(m.group(1))),
        "compacto": True,
        "fim_do_mes": False,
        "so_ancorado": False,
    },
    {
        "formato": "MMAAAA",
        "re": re.compile(r"(?<![\d/.\-])(?<!\d:)(0[1-9]|1[0-2])(20\d{2})(?![\d/.\-:])"),
        "fn": lambda m: _last_day_of_month(int(m.group(2)), int(m.group(1))),
        "compacto": True,
        "fim_do_mes": True,
        "so_ancorado": True,
    },
]


def _anchor_for(lines: list[str], line_idx: int, col: int) -> str | None:
    best_type: str | None = None
    best_end = -1
    for kind, pattern in _ANCHORS:
        for m in pattern.finditer(lines[line_idx]):
            end = m.end()
            if end <= col and col - end <= 25 and end > best_end:
                best_type = kind
                best_end = end
    if best_type is not None or line_idx == 0:
        return best_type
    first_type: str | None = None
    first_idx: int | None = None
    prev_line = lines[line_idx - 1]
    for kind, pattern in _ANCHORS:
        m = pattern.search(prev_line)
        if m is not None and (first_idx is None or m.start() < first_idx):
            first_type = kind
            first_idx = m.start()
    return first_type


def extract_dates(text: str, today: str | dt.date | None = None) -> dict[str, Any]:
    """Extract expiry, fabrication, and weighing dates from label OCR text."""
    ref = today_br() if today is None else (
        today if isinstance(today, dt.date) else dt.date.fromisoformat(str(today)[:10])
    )
    lines = re.split(r"\r?\n|\s\|\s", normalize_ocr(text))
    candidates: list[dict[str, Any]] = []

    for i, line in enumerate(lines):
        occupied: list[tuple[int, int]] = []
        for pat in _DATE_PATTERNS:
            for m in pat["re"].finditer(line):
                ini, fim = m.start(), m.end()
                if any(ini < b and fim > a for a, b in occupied):
                    continue
                d = pat["fn"](m)
                if d is None:
                    continue
                anchor = _anchor_for(lines, i, ini)
                if pat["so_ancorado"] and anchor != "validade":
                    continue
                occupied.append((ini, fim))
                if anchor == "lote":
                    continue
                candidates.append(
                    {
                        "data": d.isoformat(),
                        "formato": pat["formato"],
                        "trecho": m.group(0).strip(),
                        "linha": i,
                        "tipo": anchor or "desconhecido",
                        "compacto": pat["compacto"],
                        "fim_do_mes": pat["fim_do_mes"],
                        "dias": (d - ref).days,
                        "sem_ancora": False,
                    }
                )

    ok = [
        c
        for c in candidates
        if (
            (-365 <= c["dias"] <= 5 * 365)
            if c["tipo"] in ("validade", "desconhecido")
            else (-5 * 365 <= c["dias"] <= 1)
        )
    ]

    has_validade = any(c["tipo"] == "validade" for c in ok)
    unanchored = [c for c in ok if c["tipo"] == "desconhecido"]
    if len(unanchored) >= 2 and not has_validade:
        ordered = sorted(unanchored, key=lambda c: c["dias"])
        ordered[-1]["tipo"] = "validade"
        ordered[-1]["sem_ancora"] = True
        if ordered[0]["dias"] <= 1:
            ordered[0]["tipo"] = "fabricacao"
    elif len(unanchored) == 1 and not has_validade and unanchored[0]["dias"] >= 0:
        unanchored[0]["tipo"] = "validade"
        unanchored[0]["sem_ancora"] = True

    for c in ok:
        conf = 0.5
        if c["tipo"] == "validade" and not c["sem_ancora"]:
            conf += 0.3
        if c["sem_ancora"]:
            conf -= 0.1
        if "AAAA" in c["formato"]:
            conf += 0.1
        if c["compacto"]:
            conf -= 0.15
        if c["fim_do_mes"]:
            conf -= 0.05
        c["confianca"] = round(min(1.0, max(0.0, conf)), 2)

    vals = sorted(
        (c for c in ok if c["tipo"] == "validade"),
        key=lambda c: c["confianca"],
        reverse=True,
    )

    def _first(kind: str) -> str | None:
        for c in ok:
            if c["tipo"] == kind:
                return c["data"]
        return None

    return {
        "validade": vals[0]["data"] if vals else None,
        "confianca": vals[0]["confianca"] if vals else 0.0,
        "trecho": vals[0]["trecho"] if vals else None,
        "fabricacao": _first("fabricacao"),
        "pesagem": _first("pesagem"),
        "candidatos": ok,
    }


def vote_dates(readings: list[dict[str, Any]]) -> dict[str, Any]:
    """Fidelity-weighted voting across multiple label OCR readings."""
    votes: dict[str, dict[str, Any]] = {}
    for item in readings:
        if not item or not item.get("validade"):
            continue
        date_key = str(item["validade"])[:10]
        weight = 1.0 if item.get("peso") is None else float(item["peso"])
        conf = float(item.get("confianca", 0.0))
        entry = votes.get(date_key)
        if entry is None:
            entry = {
                "data": date_key,
                "n": 0,
                "fieis": 0,
                "soma": 0.0,
                "maxP": 0.0,
                "max": 0.0,
                "trecho": item.get("trecho"),
            }
            votes[date_key] = entry
        entry["n"] += 1
        if weight >= 1.0:
            entry["fieis"] += 1
        weighted = conf * weight
        entry["soma"] += weighted
        if weighted > entry["maxP"]:
            entry["maxP"] = weighted
        if conf > entry["max"]:
            entry["max"] = conf

    def _pick(field_name: str) -> str | None:
        for item in readings:
            if item and item.get(field_name):
                return str(item[field_name])[:10]
        return None

    if not votes:
        return {
            "validade": None,
            "confianca": 0.0,
            "votos": 0,
            "fieis": 0,
            "alternativas": [],
            "conflito": False,
            "fabricacao": _pick("fabricacao"),
            "pesagem": _pick("pesagem"),
        }

    ranked = sorted(votes.values(), key=lambda v: (-v["soma"], -v["maxP"]))
    winner = ranked[0]
    conf = min(1.0, winner["max"] + 0.05 * (winner["n"] - 1))
    rival = any(x["maxP"] >= 0.8 * winner["maxP"] for x in ranked[1:])
    if rival:
        conf = min(conf, 0.6)
    return {
        "validade": winner["data"],
        "confianca": round(conf, 2),
        "votos": winner["n"],
        "fieis": winner["fieis"],
        "trecho": winner["trecho"],
        "alternativas": [x["data"] for x in ranked[1:3]],
        "conflito": rival,
        "fabricacao": _pick("fabricacao"),
        "pesagem": _pick("pesagem"),
    }


# ---------- Barcodes, scale labels, NFC-e ----------

_UF_IBGE: dict[str, str] = {
    "42": "SC",
    "41": "PR",
    "43": "RS",
    "35": "SP",
    "33": "RJ",
    "31": "MG",
    "53": "DF",
}


def is_valid_ean(code: str | int) -> bool:
    """Validate EAN/GTIN length (8, 12, 13, 14 digits) and check digit."""
    digits = re.sub(r"\D", "", str(code))
    if len(digits) not in (8, 12, 13, 14):
        return False
    nums = [int(ch) for ch in digits]
    check = nums[-1]
    body = list(reversed(nums[:-1]))
    total = sum(d * (3 if idx % 2 == 0 else 1) for idx, d in enumerate(body))
    return (10 - (total % 10)) % 10 == check


def parse_scale_barcode(
    code: str | int,
    plu: tuple[int, int] = (2, 6),
    valor: tuple[int, int] = (7, 12),
    valor_tipo: str = "preco",
) -> dict[str, Any] | None:
    """Decode prefix-2 supermarket scale EAN-13 barcode (1-based inclusive slices like R)."""
    if valor_tipo not in ("preco", "peso"):
        raise ValueError(f"valor_tipo inválido: {valor_tipo}")
    digits = re.sub(r"\D", "", str(code))
    if len(digits) != 13 or digits[0] != "2" or not is_valid_ean(digits):
        return None
    raw_val = int(digits[valor[0] - 1 : valor[1]])
    return {
        "plu": digits[plu[0] - 1 : plu[1]],
        "preco_total": raw_val / 100.0 if valor_tipo == "preco" else None,
        "peso_kg": raw_val / 1000.0 if valor_tipo == "peso" else None,
    }


def parse_nfce_key(entrada: str) -> dict[str, Any] | None:
    """Extract and validate a 44-digit Brazilian NFC-e / NF-e access key (mod-11)."""
    text = str(entrada)
    m = re.search(r"(?<!\d)(\d{44})(?!\d)", text)
    if m:
        key = m.group(1)
    else:
        digits = re.sub(r"\D", "", text)
        if len(digits) != 44:
            return None
        key = digits
    nums = [int(ch) for ch in key]
    total = 0
    weight = 2
    for idx in range(42, -1, -1):
        total += nums[idx] * weight
        weight = 2 if weight == 9 else weight + 1
    rem = total % 11
    dv = 0 if rem < 2 else 11 - rem
    uf_code = key[:2]
    return {
        "chave": key,
        "valida": dv == nums[43],
        "uf": _UF_IBGE.get(uf_code, uf_code),
        "aamm": key[2:6],
        "cnpj": key[6:20],
        "modelo": key[20:22],
        "serie": key[22:25],
        "numero": str(int(key[25:34])),
        "nfce": key[20:22] == "65",
    }


def parse_scale_text(text: str) -> dict[str, Any]:
    """Extract net weight, price per kg, and total from scale label OCR text."""
    lines = re.split(r"\r?\n", normalize_ocr(text))
    peso: float | None = None
    preco_kg: float | None = None
    total: float | None = None
    for idx, line in enumerate(lines):
        if "TARA" not in line and peso is None:
            m = re.search(r"(\d{1,3}[,.]\d{3})\s*K", line)
            if m:
                peso = parse_num_br(m.group(1))
        pk = re.search(r"R\S?\s*/\s*KG\W{0,3}(\d{1,4}[,.]\d{2})(?!\d)", line)
        if pk:
            preco_kg = parse_num_br(pk.group(1))
        if "TOTAL" in line:
            combined = line + (" " + lines[idx + 1] if idx + 1 < len(lines) else "")
            mt = re.search(r"TOTAL[^\d]*(\d{1,5}[,.]\d{2})(?!\d)", combined)
            if mt:
                total = float(mt.group(1).replace(",", "."))
    consistent: bool | None = None
    if peso is not None and preco_kg is not None and total is not None and total > 0:
        consistent = abs(peso * preco_kg - total) / total < 0.01
    return {
        "peso_kg": peso,
        "preco_kg": preco_kg,
        "total": total,
        "consistente": consistent,
    }


def extract_gtins_from_text(text: str) -> list[str]:
    """Find valid GTIN/EAN codes inside OCR text (allowing internal spaces)."""
    found: list[str] = []
    seen: set[str] = set()
    for m in re.finditer(r"(?<!\d)(\d[\d ]{6,17}\d)(?!\d)", str(text)):
        digits = m.group(1).replace(" ", "")
        if len(digits) in (8, 12, 13, 14) and is_valid_ean(digits) and digits not in seen:
            seen.add(digits)
            found.append(digits)
    return found


def parse_nfce_html(html: str) -> list[dict[str, Any]]:
    """Parse item rows from an offline NFC-e consultation HTML document."""

    def _clean(raw: str) -> str:
        no_tags = re.sub(r"<[^>]+>", " ", raw)
        no_nbsp = re.sub(r"&nbsp;|\u00a0", " ", no_tags)
        return re.sub(r"\s+", " ", no_nbsp).strip()

    def _num(raw: str | None) -> float | None:
        if raw is None:
            return None
        return parse_num_br(re.sub(r"[^0-9,.]", "", raw))

    blocks = re.findall(
        r'<span class="txtTit[^"]*">.*?<span class="valor">[^<]*</span>',
        html,
        flags=re.DOTALL,
    )
    items: list[dict[str, Any]] = []
    for block in blocks:

        def _span(cls_re: str) -> str | None:
            m = re.search(rf'<span class="{cls_re}">(.*?)</span>', block, flags=re.DOTALL)
            return _clean(m.group(1)) if m else None

        desc = _span(r'txtTit[^"]*')
        if not desc:
            continue
        rqtd = _span("Rqtd") or ""
        run = _span("RUN") or ""
        rvl = _span("RvlUnit") or ""
        val = _span("valor") or ""
        items.append(
            {
                "descricao": desc,
                "quantidade": _num(re.sub(r"^.*?:", "", rqtd)),
                "unidade": re.sub(r"^.*?:", "", run).strip().upper(),
                "valor_unitario": _num(re.sub(r"^.*?:", "", rvl)),
                "valor": _num(val),
            }
        )
    if items:
        return items

    # Generic fallback parser
    text_lines = re.sub(r"(?i)<br\s*/?>|</tr>|</li>", "\n", html)
    text_lines = re.sub(r"&nbsp;|\u00a0", " ", re.sub(r"<[^>]+>", " ", text_lines))
    fallback: list[dict[str, Any]] = []
    pat = re.compile(
        r"^\s*(.+?)\s+\(C[o\u00f3]digo:.*?Qtde\.?:\s*([0-9.,]+)\s+UN:\s*(\w+).*?Unit\.?:\s*([0-9.,]+)\s+.*?([0-9.,]+)\s*$"
    )
    for line in text_lines.splitlines():
        m = pat.search(line)
        if m:
            fallback.append(
                {
                    "descricao": m.group(1).strip(),
                    "quantidade": _num(m.group(2)),
                    "unidade": m.group(3).strip().upper(),
                    "valor_unitario": _num(m.group(4)),
                    "valor": _num(m.group(5)),
                }
            )
    return fallback


def consult_nfce_offline(url_or_key: str, html: str | None = None) -> dict[str, Any]:
    """Validate NFC-e key and domain, and parse offline HTML without network access."""
    info = parse_nfce_key(url_or_key)
    if info is None:
        raise ValueError("QR code sem chave de acesso de 44 dígitos")
    if not info["valida"]:
        raise ValueError("chave de acesso com dígito verificador inválido")
    if html is None:
        if re.match(r"^https?://", url_or_key):
            if info["uf"] == "SC" and not re.match(
                r"^https://([a-z0-9-]+\.)*sef\.sc\.gov\.br/", url_or_key
            ):
                raise ValueError(f"endereço do QR code não é da SEFAZ-SC: {url_or_key}")
        raise ValueError("modo offline: forneça o HTML da nota para análise local")
    items = parse_nfce_html(html)
    m_emit = re.search(r'id="u20"[^>]*>\s*([^<]+)<', html, flags=re.DOTALL)
    return {
        "chave": info["chave"],
        "uf": info["uf"],
        "numero": info["numero"],
        "emitente": m_emit.group(1).strip() if m_emit else None,
        "itens": items,
        "n": len(items),
    }


# ---------- Units & pack-size normalization ----------

_UNIT_ALIASES: dict[str, str] = {
    "g": "g",
    "gr": "g",
    "grs": "g",
    "grama": "g",
    "gramas": "g",
    "ge": "g",
    "kg": "kg",
    "kilo": "kg",
    "kilos": "kg",
    "quilo": "kg",
    "quilos": "kg",
    "ml": "ml",
    "mls": "ml",
    "mililitro": "ml",
    "mililitros": "ml",
    "l": "l",
    "lt": "l",
    "lts": "l",
    "litro": "l",
    "litros": "l",
    "un": "un",
    "und": "un",
    "unid": "un",
    "unidade": "un",
    "unidades": "un",
    "pc": "un",
    "pct": "un",
    "dz": "dz",
    "duzia": "dz",
    "duzias": "dz",
}

_DIRECT_BASE_FACTORS: dict[str, tuple[str, float]] = {
    "g": ("g", 1.0),
    "kg": ("g", 1000.0),
    "ml": ("ml", 1.0),
    "l": ("ml", 1000.0),
    "un": ("un", 1.0),
    "dz": ("un", 12.0),
}


def canonical_unit_code(unit: str) -> str:
    """Normalize common unit spellings (KG, L, mL, gr, unid, dúzia) to catalog codes."""
    raw = strip_accents(str(unit)).strip().lower()
    if raw in _UNIT_ALIASES:
        return _UNIT_ALIASES[raw]
    return raw


class CatalogIndex:
    """Dict lookups for a catalog (ingredients, units, conversions) built once per catalog."""

    __slots__ = ("ing", "uni", "conv", "rec")

    def __init__(self, catalog: dict[str, Any]) -> None:
        self.ing = {g["id"]: g for g in catalog.get("ingredientes", [])}
        self.uni = {u["codigo"]: u for u in catalog.get("unidades", [])}
        self.conv: dict[tuple[str, str], float] = {}
        for conv in catalog.get("conversoes", []):  # first match wins, as in the original scan
            self.conv.setdefault((conv["ingrediente_id"], conv["unidade"]), float(conv["qtd_base"]))
        self.rec = {r["id"]: r for r in catalog.get("receitas", [])}


_INDEXES: dict[tuple[int, int, int, int, int], tuple[dict[str, Any], CatalogIndex]] = {}


def catalog_index(catalog: dict[str, Any]) -> CatalogIndex:
    """Cached CatalogIndex. Keyed by identity + list sizes; the cache keeps the catalog alive,
    so ids are not reused while cached (catalogs with thousands of items are hot paths)."""
    key = (id(catalog), len(catalog.get("ingredientes", ())), len(catalog.get("unidades", ())),
           len(catalog.get("conversoes", ())), len(catalog.get("receitas", ())))
    hit = _INDEXES.get(key)
    if hit is not None and hit[0] is catalog:
        return hit[1]
    index = CatalogIndex(catalog)
    if len(_INDEXES) >= 32:
        _INDEXES.pop(next(iter(_INDEXES)))
    _INDEXES[key] = (catalog, index)
    return index


def convert_to_base(
    quantity: float,
    unit: str,
    ingredient_id: str,
    catalog: dict[str, Any],
) -> float:
    """Convert quantity to the ingredient's base unit (g, ml, or un)."""
    index = catalog_index(catalog)
    ing = index.ing.get(ingredient_id)
    if ing is None:
        raise KeyError(f"ingrediente desconhecido: {ingredient_id}")

    unit_code = canonical_unit_code(unit)
    conv = index.conv.get((ingredient_id, unit_code))
    if conv is not None:
        return float(quantity) * conv

    uni_map = index.uni
    if unit_code not in uni_map:
        raise ValueError(f"unidade desconhecida: {unit}")
    u = uni_map[unit_code]
    base = uni_map[ing["unidade_base"]]
    if u["tipo"] == "qualitativa":
        return 0.0
    if u["tipo"] == base["tipo"]:
        return float(quantity) * float(u["fator_base"]) / float(base["fator_base"])
    raise ValueError(
        f"sem conversão de {unit} para {ing['unidade_base']} ({ingredient_id})"
    )


_PACK_MULTI_RE = re.compile(
    r"(?i)(?:(?P<mult>\d+)\s*[x×]\s*)?"
    r"(?P<qty>\d+(?:[.,]\d+)?)\s*"
    r"(?P<unit>kg|kilos?|quilos?|g|grs?|gramas?|ge|ml|mls?|mililitros?|l|lts?|litros?|dz|d[uú]zias?|unid(?:ades?)?|und|un)\b"
)


def parse_pack_size(text: str) -> PackSize | None:
    """Parse pack-size descriptions like '2x500g', '6 x 350 ml', '1,5 kg', '12 un', '500ge'."""
    if not text:
        return None
    s = str(text).strip()
    m = _PACK_MULTI_RE.search(s)
    if not m:
        return None
    mult = int(m.group("mult")) if m.group("mult") else 1
    qty = parse_num_br(m.group("qty"))
    if qty is None or qty <= 0 or mult <= 0:
        return None
    unit_code = canonical_unit_code(m.group("unit"))
    if unit_code not in _DIRECT_BASE_FACTORS:
        return None
    base_unit, factor = _DIRECT_BASE_FACTORS[unit_code]
    base_qty = round(mult * qty * factor, 6)
    return PackSize(
        multiplier=mult,
        unit_quantity=qty,
        unit=unit_code,
        base_quantity=base_qty,
        base_unit=base_unit,
        raw_text=m.group(0).strip(),
    )


# ---------- Timezone-safe expiry helpers ----------


def env_setting(name: str) -> str | None:
    """Read ``COMERBEM_<name>``, falling back to the pre-rename ``COMERHOJE_<name>``."""
    return os.environ.get(f"COMERBEM_{name}") or os.environ.get(f"COMERHOJE_{name}") or None


def today_br(tz_name: str | None = None) -> dt.date:
    """Return today's date in the household's Brazilian timezone."""
    zone = tz_name or env_setting("TZ") or "America/Sao_Paulo"
    return dt.datetime.now(ZoneInfo(zone)).date()


def add_days(date_iso: str | dt.date, days: int) -> str:
    """Add integer days to an ISO date string and return YYYY-MM-DD."""
    d = date_iso if isinstance(date_iso, dt.date) else dt.date.fromisoformat(str(date_iso)[:10])
    return (d + dt.timedelta(days=int(days))).isoformat()


def effective_expiry(lot: dict[str, Any], ingredient: dict[str, Any] | None = None) -> str | None:
    """Effective expiry = min(printed or estimated expiry, opened_on + aberto_dias)."""
    ing = ingredient or {}
    val_raw = lot.get("validade")
    expiry: dt.date | None = None
    if val_raw and str(val_raw).strip():
        expiry = dt.date.fromisoformat(str(val_raw)[:10])

    if expiry is None:
        purchase = lot.get("data_compra")
        default_days = ing.get("validade_padrao_dias")
        if purchase and default_days is not None and str(default_days) != "":
            expiry = dt.date.fromisoformat(str(purchase)[:10]) + dt.timedelta(
                days=int(default_days)
            )

    opened = lot.get("aberto_em")
    open_days = ing.get("aberto_dias")
    if opened and str(opened).strip() and open_days is not None and str(open_days) != "":
        limit = dt.date.fromisoformat(str(opened)[:10]) + dt.timedelta(days=int(open_days))
        if expiry is None or limit < expiry:
            expiry = limit

    return expiry.isoformat() if expiry else None


def expiry_band(days_left: int | None) -> str:
    """Classify remaining days into UI urgency bands."""
    if days_left is None:
        return "sem"
    if days_left < 0:
        return "vencido"
    if days_left <= 3:
        return "urgente"
    if days_left <= 7:
        return "atencao"
    return "ok"


def urgency_score(days_left: int) -> float:
    """FEFO urgency weight: 1 / (1 + days_left), or 0 when already expired."""
    return 0.0 if days_left < 0 else 1.0 / (1.0 + days_left)
