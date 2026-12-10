"""Catalog maintenance: add ingredients (and recipes) by name, always asking for classification.

``python3 -m comerbem catalogo adicionar "Tucumã em conserva"``:

1. the name is normalized and compared with every name/synonym in the catalog; an exact
   match is reported (nothing to add);
2. similar items are shown; if the new name is the *same food* as one of them, it is saved
   as a synonym of that item (so it matches from now on); if it is a *variant* (e.g. the
   frozen version) it is created and linked with ``equivale_a`` (counts as the base item in
   recipes and plans);
3. for a new item the classification is always asked (category, base unit, storage, shelf
   life, days after opening, pantry staple, synonyms, optional nutrition), with defaults
   suggested from the most similar existing items.

Rows are appended to the CSVs with ``origem=manual``; SQLite databases reseed automatically
(the catalog version hash changes). Use ``--dados DIR`` to edit a copy of the data folder.
"""

from __future__ import annotations

import csv
import pathlib
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Callable

from comerbem.meals import DATA_DIR, NUTRIENTS, load_catalog, match_ingredient_ranked
from comerbem.normalize import convert_to_base, normalize_term, strip_particles

Ask = Callable[[str], str]
Say = Callable[[str], None]

ARMAZENAMENTOS = ("geladeira", "freezer", "despensa", "fruteira")
UNIDADES_BASE = ("g", "ml", "un")
TIPOS_RECEITA = ("prato_unico", "mistura", "base", "guarnicao", "salada", "cafe_lanche")
ORIGEM_MANUAL = "manual"

# Words that carry classification hints regardless of neighbours.
_HINTS: list[tuple[tuple[str, ...], dict[str, Any]]] = [
    (("congelado", "congelada", "congelados", "congeladas"), {"armazenamento": "freezer", "validade_padrao_dias": 180}),
    (("polpa",), {"categoria_id": "congelados", "armazenamento": "freezer", "validade_padrao_dias": 365}),
    (("suco", "nectar", "refrigerante", "bebida", "cha", "agua"), {"categoria_id": "bebidas"}),
    (("molho", "tempero", "pimenta"), {"categoria_id": "temperos_molhos"}),
    (("queijo", "iogurte", "leite", "requeijao", "manteiga"), {"categoria_id": "laticinios_ovos", "armazenamento": "geladeira"}),
    (("farinha", "feijao", "arroz", "lentilha", "graos"), {"categoria_id": "graos_farinhas", "armazenamento": "despensa"}),
    (("conserva", "lata"), {"categoria_id": "enlatados", "armazenamento": "despensa", "validade_padrao_dias": 730}),
]
_LIQUID_WORDS = ("suco", "nectar", "leite", "bebida", "molho", "oleo", "azeite", "vinagre", "agua", "refrigerante", "xarope")


def slug(text: str) -> str:
    s = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[^a-z0-9]+", "_", s).strip("_")
    return s if s and s[0].isalpha() else f"x_{s}"


@dataclass
class Suggestion:
    """Classification proposed for a new name, plus the items it was inferred from."""

    categoria_id: str
    unidade_base: str
    armazenamento: str
    validade_padrao_dias: int
    aberto_dias: int | None
    basico: bool
    vizinhos: list[dict[str, Any]] = field(default_factory=list)
    parecidos: list[dict[str, Any]] = field(default_factory=list)  # possible same food (match scores)


class CatalogFiles:
    """Read/append the catalog CSVs of a data folder."""

    def __init__(self, data_dir: pathlib.Path | str | None = None) -> None:
        self.dir = pathlib.Path(data_dir) if data_dir else DATA_DIR

    def read(self, name: str) -> tuple[list[str], list[dict[str, str]]]:
        with (self.dir / name).open(encoding="utf-8", newline="") as fh:
            reader = csv.DictReader(fh)
            rows = list(reader)
            return list(reader.fieldnames or []), rows

    def write(self, name: str, fields: list[str], rows: list[dict[str, str]]) -> None:
        tmp = self.dir / f".{name}.tmp"
        with tmp.open("w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=fields, lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
        tmp.replace(self.dir / name)  # atomic on the same filesystem

    def catalog(self) -> dict[str, Any]:
        from comerbem.meals import _load_catalog_cached

        _load_catalog_cached.cache_clear()  # files may have just changed
        return load_catalog(self.dir)


def _terms(row: dict[str, Any]) -> list[str]:
    return [row["nome"]] + [t.strip() for t in str(row.get("sinonimos") or "").split(";") if t.strip()]


def find_existing(name: str, catalog: dict[str, Any]) -> dict[str, Any] | None:
    """Ingredient whose name or synonym equals `name` after normalization (and particle stripping)."""
    target, target_stripped = normalize_term(name), strip_particles(normalize_term(name))
    for ing in catalog["ingredientes"]:
        for term in _terms(ing):
            n = normalize_term(term)
            if n == target or strip_particles(n) == target_stripped:
                return ing
    return None


def suggest(name: str, catalog: dict[str, Any], k: int = 8) -> Suggestion:
    """Propose a classification from the most similar existing items (token overlap) + word hints."""
    words = strip_particles(normalize_term(name)).split()
    tokens, head_word = set(words), (words[0] if words else "")
    ranked: list[tuple[float, dict[str, Any]]] = []
    for ing in catalog["ingredientes"]:
        best = 0.0
        for term in _terms(ing):
            other = set(strip_particles(normalize_term(term)).split())
            if not other:
                continue
            inter = tokens & other
            if inter:
                # head-noun bonus: the first word usually names the food ("Polpa de ...", "Queijo ...")
                head = 0.5 if head_word in other else 0.0
                best = max(best, len(inter) / len(tokens | other) + head)
        if best > 0:
            ranked.append((best, ing))
    ranked.sort(key=lambda t: (-t[0], t[1]["id"]))
    neighbours = [ing for _, ing in ranked[:k]]

    def vote(key: str, default: Any) -> Any:
        values = [ing[key] for ing in neighbours if ing.get(key) not in (None, "")]
        return Counter(values).most_common(1)[0][0] if values else default

    guess: dict[str, Any] = {
        "categoria_id": vote("categoria_id", "basicos"),
        "unidade_base": vote("unidade_base", "g"),
        "armazenamento": vote("armazenamento", "despensa"),
        "validade_padrao_dias": int(vote("validade_padrao_dias", 30)),
        "aberto_dias": vote("aberto_dias", None),
        "basico": False,
    }
    words = set(normalize_term(name).split())
    for keys, hint in _HINTS:
        if words & set(keys):
            guess.update(hint)
    if words & set(_LIQUID_WORDS) and guess["unidade_base"] == "g" and not words & {"po", "polpa"}:
        guess["unidade_base"] = "ml"
    by_id = {g["id"]: g for g in catalog["ingredientes"]}
    # candidates for "same food / variant": matcher hits, then the closest token neighbours
    candidates: dict[str, dict[str, Any]] = {}
    for m in match_ingredient_ranked(name, catalog=catalog, limit=5):
        if m["escore"] >= 0.5 and m["id"] in by_id:
            candidates[m["id"]] = {"id": m["id"], "nome": by_id[m["id"]]["nome"], "escore": m["escore"]}
    for score, ing in ranked[:3]:
        if len(candidates) >= 5:
            break
        candidates.setdefault(ing["id"], {"id": ing["id"], "nome": ing["nome"], "escore": round(min(score, 1.0) * 0.5, 2)})
    return Suggestion(
        vizinhos=[{"id": g["id"], "nome": g["nome"], "categoria_id": g["categoria_id"]} for g in neighbours[:5]],
        parecidos=list(candidates.values()),
        **guess,
    )


# ---------------------------------------------------------------------------
# writing
# ---------------------------------------------------------------------------


def add_synonym(files: CatalogFiles, ingredient_id: str, term: str) -> None:
    fields, rows = files.read("ingredientes.csv")
    for row in rows:
        if row["id"] == ingredient_id:
            current = [t.strip() for t in row["sinonimos"].split(";") if t.strip()]
            if normalize_term(term) not in {normalize_term(t) for t in current + [row["nome"]]}:
                current.append(term.strip())
            row["sinonimos"] = "; ".join(current)
            files.write("ingredientes.csv", fields, rows)
            return
    raise KeyError(f"ingrediente desconhecido: {ingredient_id}")


def validate_new_ingredient(row: dict[str, Any], catalog: dict[str, Any]) -> list[str]:
    errors = []
    cats = {c["id"] for c in catalog["categorias"]}
    ids = {g["id"] for g in catalog["ingredientes"]}
    if not row["nome"].strip():
        errors.append("nome vazio")
    if row["id"] in ids:
        errors.append(f"id já existe: {row['id']}")
    if row["categoria_id"] not in cats:
        errors.append(f"categoria desconhecida: {row['categoria_id']} (use {', '.join(sorted(cats))})")
    if row["unidade_base"] not in UNIDADES_BASE:
        errors.append("unidade base deve ser g, ml ou un")
    if row["armazenamento"] not in ARMAZENAMENTOS:
        errors.append(f"armazenamento deve ser {', '.join(ARMAZENAMENTOS)}")
    if int(row["validade_padrao_dias"]) <= 0:
        errors.append("validade padrão deve ser > 0 dias")
    if row["aberto_dias"] not in ("", None) and int(row["aberto_dias"]) <= 0:
        errors.append("dias após aberto deve ser > 0 (ou vazio)")
    if row.get("equivale_a") and row["equivale_a"] not in ids:
        errors.append(f"equivale_a desconhecido: {row['equivale_a']}")
    if row.get("equivale_a"):
        base = next(g for g in catalog["ingredientes"] if g["id"] == row["equivale_a"])
        if base["unidade_base"] != row["unidade_base"]:
            errors.append(f"variante precisa da mesma unidade base que {base['nome']} ({base['unidade_base']})")
    existing = find_existing(row["nome"], catalog)
    if existing is not None:
        errors.append(f"nome já existe no catálogo: {existing['nome']} ({existing['id']})")
    for syn in [s for s in row["sinonimos"].split(";") if s.strip()]:
        other = find_existing(syn, catalog)
        if other is not None:
            errors.append(f"sinônimo '{syn.strip()}' já pertence a {other['nome']} ({other['id']})")
    return errors


def append_ingredient(files: CatalogFiles, data: dict[str, Any]) -> str:
    """Validate and append a new ingredient row (origem=manual). Returns the new id."""
    catalog = files.catalog()
    fields, rows = files.read("ingredientes.csv")
    ing_id = data.get("id") or slug(data["nome"])
    base_id, n = ing_id, 2
    while ing_id in {r["id"] for r in rows}:
        ing_id, n = f"{base_id}_{n}", n + 1
    nut = data.get("nutricao") or {}
    row = {f: "" for f in fields}
    row.update({
        "id": ing_id,
        "nome": data["nome"].strip(),
        "categoria_id": data["categoria_id"],
        "unidade_base": data["unidade_base"],
        "armazenamento": data["armazenamento"],
        "validade_padrao_dias": str(int(data["validade_padrao_dias"])),
        "aberto_dias": "" if data.get("aberto_dias") in (None, "") else str(int(data["aberto_dias"])),
        "basico": "1" if data.get("basico") else "0",
        "sinonimos": "; ".join(s.strip() for s in data.get("sinonimos", []) if s.strip()),
        "equivale_a": data.get("equivale_a") or "",
        "peso_un_g": "" if data["unidade_base"] != "un" else f"{float(data.get('peso_un_g') or 50):g}",
        "origem": ORIGEM_MANUAL,
        "fonte_nutricional": "usuario" if nut else "",
        **{f"{n}_100": (f"{float(nut[n]):g}" if n in nut else "") for n in NUTRIENTS},
    })
    if nut and set(nut) != set(NUTRIENTS):
        missing = sorted(set(NUTRIENTS) - set(nut))
        raise ValueError(f"nutrição incompleta (faltam {', '.join(missing)}); deixe tudo vazio para usar a estimativa da categoria")
    errors = validate_new_ingredient(row, catalog)
    if errors:
        raise ValueError("; ".join(errors))
    rows.append(row)
    files.write("ingredientes.csv", fields, rows)
    return ing_id


def append_conversion(files: CatalogFiles, ingredient_id: str, unit: str, qtd_base: float, note: str = "") -> None:
    fields, rows = files.read("conversoes.csv")
    if any(r["ingrediente_id"] == ingredient_id and r["unidade"] == unit for r in rows):
        return
    rows.append({"ingrediente_id": ingredient_id, "unidade": unit, "qtd_base": f"{qtd_base:g}",
                 "observacao": (note + " (manual)").strip()})
    files.write("conversoes.csv", fields, rows)


# ---------------------------------------------------------------------------
# interactive flows (input/print injected: testable, also usable from other UIs)
# ---------------------------------------------------------------------------


def _ask_choice(ask: Ask, question: str, options: tuple[str, ...] | list[str], default: str) -> str:
    while True:
        answer = ask(f"{question} [{'/'.join(options)}] ({default}): ").strip().lower()
        if not answer:
            return default
        if answer in options:
            return answer
        matches = [o for o in options if o.startswith(answer)]
        if len(matches) == 1:
            return matches[0]


def _ask_int(ask: Ask, question: str, default: int | None, allow_empty: bool = False) -> int | None:
    while True:
        shown = "" if default is None else str(default)
        answer = ask(f"{question} ({shown or 'vazio'}): ").strip()
        if not answer:
            if default is not None or allow_empty:
                return default
            continue
        if answer in ("-", "0") and allow_empty:
            return None
        if answer.isdigit() and int(answer) > 0:
            return int(answer)


def _ask_yes(ask: Ask, question: str, default: bool) -> bool:
    answer = ask(f"{question} [{'S/n' if default else 's/N'}]: ").strip().lower()
    if not answer:
        return default
    return answer[0] in ("s", "y")


def add_ingredient_interactive(
    name: str,
    files: CatalogFiles | None = None,
    ask: Ask = input,
    say: Say = print,
    defaults: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Recognize `name`; save it as synonym/variant/new item. Always asks for classification."""
    files = files or CatalogFiles()
    catalog = files.catalog()
    name = re.sub(r"\s+", " ", name).strip()
    if not name:
        raise ValueError("informe um nome")
    existing = find_existing(name, catalog)
    if existing is not None:
        say(f"«{name}» já está no catálogo: {existing['nome']} ({existing['id']}). Nada a fazer.")
        return {"acao": "existente", "id": existing["id"]}

    sug = suggest(name, catalog)
    equivale_a = None
    if sug.parecidos:
        say(f"«{name}» parece com:")
        for k, item in enumerate(sug.parecidos, start=1):
            say(f"  {k}) {item['nome']} ({item['id']})")
        pick = ask("É o MESMO alimento que algum destes? número para salvar como sinônimo, Enter para não: ").strip()
        if pick.isdigit() and 1 <= int(pick) <= len(sug.parecidos):
            target = sug.parecidos[int(pick) - 1]
            add_synonym(files, target["id"], name)
            say(f"Salvo: «{name}» agora é sinônimo de {target['nome']} ({target['id']}).")
            return {"acao": "sinonimo", "id": target["id"]}
        pick = ask("É uma VARIANTE de algum (ex.: versão congelada, orgânica)? número, Enter para não: ").strip()
        if pick.isdigit() and 1 <= int(pick) <= len(sug.parecidos):
            equivale_a = sug.parecidos[int(pick) - 1]["id"]
            base = next(g for g in catalog["ingredientes"] if g["id"] == equivale_a)
            sug.unidade_base = base["unidade_base"]
            sug.categoria_id, sug.armazenamento = base["categoria_id"], base["armazenamento"]
            words = set(normalize_term(name).split())
            for keys, hint in _HINTS:  # the variant's own words win ("... congelado" -> freezer)
                if words & set(keys):
                    for key in ("armazenamento", "validade_padrao_dias"):
                        if key in hint:
                            setattr(sug, key, hint[key])
    if sug.vizinhos:
        say("Itens semelhantes (base das sugestões): " + ", ".join(v["nome"] for v in sug.vizinhos[:4]))

    d = {**{k: getattr(sug, k) for k in ("categoria_id", "unidade_base", "armazenamento", "validade_padrao_dias",
                                          "aberto_dias", "basico")}, **(defaults or {})}
    say(f"Classificação de «{name}» (Enter aceita a sugestão entre parênteses):")
    cats = tuple(sorted(c["id"] for c in catalog["categorias"]))
    categoria = _ask_choice(ask, "  Categoria", cats, d["categoria_id"])
    unidade = _ask_choice(ask, "  Unidade base", UNIDADES_BASE, d["unidade_base"]) if not equivale_a else d["unidade_base"]
    armazenamento = _ask_choice(ask, "  Onde guardar", ARMAZENAMENTOS, d["armazenamento"])
    validade = _ask_int(ask, "  Validade típica fechado (dias)", d["validade_padrao_dias"])
    aberto = _ask_int(ask, "  Dias após aberto (vazio = não se aplica)", d["aberto_dias"], allow_empty=True)
    basico = _ask_yes(ask, "  É básico de despensa (sal, óleo...)? ", bool(d["basico"]))
    sinonimos = [s.strip() for s in ask("  Sinônimos separados por vírgula (opcional): ").split(",") if s.strip()]
    peso = None
    if unidade == "un":
        peso = _ask_int(ask, "  Peso aproximado de 1 unidade em g", 50)
    nutricao: dict[str, float] = {}
    if not _ask_yes(ask, "  Usar nutrição estimada pela categoria?", True):
        for n in NUTRIENTS:
            while True:
                raw = ask(f"    {n} por 100 {'g' if unidade == 'g' else unidade}: ").strip().replace(",", ".")
                try:
                    nutricao[n] = float(raw)
                    break
                except ValueError:
                    continue
    data = {"nome": name, "categoria_id": categoria, "unidade_base": unidade, "armazenamento": armazenamento,
            "validade_padrao_dias": validade, "aberto_dias": aberto, "basico": basico, "sinonimos": sinonimos,
            "equivale_a": equivale_a, "peso_un_g": peso, "nutricao": nutricao}
    say(f"Resumo: {name} · {categoria} · {unidade} · {armazenamento} · {validade} dias"
        + (f" · aberto {aberto} dias" if aberto else "") + (f" · conta como {equivale_a}" if equivale_a else ""))
    if not _ask_yes(ask, "Salvar?", True):
        say("Cancelado.")
        return {"acao": "cancelado"}
    new_id = append_ingredient(files, data)
    say(f"Salvo: {name} ({new_id}).")
    return {"acao": "novo", "id": new_id}


# ---------------------------------------------------------------------------
# recipes
# ---------------------------------------------------------------------------

_RECIPE_UNITS: list[tuple[str, str]] = [
    (r"x[ií]caras?( de ch[aá])?", "xic"), (r"colher(es)? de sopa|c\.? ?sopa|csp", "c_sopa"),
    (r"colher(es)? de sobremesa", "c_sobremesa"), (r"colher(es)? de ch[aá]|c\.? ?ch[aá]|cch", "c_cha"),
    (r"colher(es)? de caf[eé]", "c_cafe"), (r"copos? americanos?", "copo_americano"), (r"pitadas?", "pitada"),
    (r"dentes?", "dente"), (r"cabe[cç]as?", "cabeca"), (r"ma[cç]os?", "maco"), (r"fatias?", "fatia"), (r"folhas?", "folha"),
    (r"latas?", "lata"), (r"caixinhas?", "caixinha"), (r"tabletes?", "tablete"), (r"p[eé]s?", "pe"),
    (r"kg|quilos?", "kg"), (r"g|gramas?", "g"), (r"ml|mililitros?", "ml"), (r"l|litros?", "l"), (r"d[uú]zias?", "dz"),
    (r"unidades?|un", "un"),
]
_FRACTIONS = {"meia": 0.5, "meio": 0.5, "um": 1, "uma": 1, "dois": 2, "duas": 2, "tres": 3, "três": 3}


def parse_recipe_line(line: str) -> tuple[float, str, str, bool]:
    """'2 xícaras de arroz' -> (2, 'xic', 'arroz', optional). '(opcional)' marks optional lines."""
    text = line.strip().strip("-•* ").strip()
    optional = bool(re.search(r"\(?opcional\)?", text, re.I))
    text = re.sub(r"\(?opcional\)?", "", text, flags=re.I).strip()
    if re.search(r"a gosto$", text, re.I):
        return 0.0, "a_gosto", re.sub(r"\s*a gosto$", "", text, flags=re.I), optional
    m = re.match(r"^(\d+/\d+|\d+(?:[.,]\d+)?|meia|meio|uma?|duas|dois|tr[eê]s)(?![\w/])\s*", text, re.I)
    qty = 1.0
    if m:
        raw = m.group(1).lower()
        if "/" in raw:
            a, b = raw.split("/")
            qty = int(a) / int(b)
        else:
            qty = _FRACTIONS.get(raw, None) or float(raw.replace(",", "."))
        text = text[m.end():]
        unit = "un"
        for pattern, code in _RECIPE_UNITS:
            mu = re.match(rf"^({pattern})\b\.?\s*", text, re.I)
            if mu:
                unit = code
                text = text[mu.end():]
                break
        text = re.sub(r"^(de|do|da|dos|das)\s+", "", text, flags=re.I)
        return qty, unit, text.strip(), optional
    return qty, "un", text, optional


def add_recipe_interactive(
    text: str,
    files: CatalogFiles | None = None,
    ask: Ask = input,
    say: Say = print,
) -> dict[str, Any]:
    """First line 'Nome | tipo | porções' (tipo/porções asked if missing), then one ingredient per line."""
    files = files or CatalogFiles()
    lines = [l for l in text.strip().splitlines() if l.strip()]
    if len(lines) < 2:
        raise ValueError("informe o nome da receita na 1ª linha e os ingredientes nas seguintes")
    head = [p.strip() for p in lines[0].split("|")]
    nome = head[0]
    catalog = files.catalog()
    rec_id = slug(nome)
    if any(r["id"] == rec_id for r in catalog["receitas"]):
        raise ValueError(f"receita já existe: {rec_id}")
    tipo = head[1] if len(head) > 1 and head[1] in TIPOS_RECEITA else _ask_choice(ask, "Tipo da receita", TIPOS_RECEITA, "prato_unico")
    porcoes = int(head[2]) if len(head) > 2 and head[2].isdigit() else _ask_int(ask, "Porções", 4)
    parsed: list[dict[str, Any]] = []
    for raw in lines[1:]:
        qty, unit, what, optional = parse_recipe_line(raw)
        matches = [m for m in match_ingredient_ranked(what, catalog=catalog, limit=3) if m["escore"] >= 0.6]
        by_id = {g["id"]: g for g in catalog["ingredientes"]}
        ing_id = None
        if matches and matches[0]["escore"] >= 0.9:
            ing_id = matches[0]["id"]
        else:
            say(f"«{raw.strip()}»: ingrediente «{what}»")
            for k, m in enumerate(matches, start=1):
                say(f"  {k}) {by_id[m['id']]['nome']} ({m['id']})")
            pick = ask("  Escolha um número, 'n' para cadastrar novo ingrediente, Enter para pular: ").strip().lower()
            if pick.isdigit() and 1 <= int(pick) <= len(matches):
                ing_id = matches[int(pick) - 1]["id"]
            elif pick == "n":
                result = add_ingredient_interactive(what, files, ask, say)
                catalog = files.catalog()
                ing_id = result.get("id")
            if ing_id is None:
                say("  linha pulada")
                continue
        try:
            convert_to_base(qty, unit, ing_id, catalog)
        except ValueError:
            ing = next(g for g in catalog["ingredientes"] if g["id"] == ing_id)
            grams = _ask_int(ask, f"  Quantos {ing['unidade_base']} tem 1 {unit} de {ing['nome']}?", None)
            append_conversion(files, ing_id, unit, float(grams), "medida caseira")
            catalog = files.catalog()
        parsed.append({"ingrediente_id": ing_id, "quantidade": qty, "unidade": unit, "opcional": int(optional)})
    if not parsed:
        raise ValueError("nenhum ingrediente reconhecido")
    say(f"Resumo: {nome} · {tipo} · {porcoes} porções · {len(parsed)} ingredientes")
    if not _ask_yes(ask, "Salvar receita?", True):
        return {"acao": "cancelado"}
    fields, rows = files.read("receitas.csv")
    rows.append({"id": rec_id, "nome": nome, "tipo": tipo, "porcoes": str(porcoes), "origem": ORIGEM_MANUAL})
    files.write("receitas.csv", fields, rows)
    fields, rows = files.read("receita_ingredientes.csv")
    rows.extend({"receita_id": rec_id, "ingrediente_id": p["ingrediente_id"], "quantidade": f"{p['quantidade']:g}",
                 "unidade": p["unidade"], "opcional": str(p["opcional"])} for p in parsed)
    files.write("receita_ingredientes.csv", fields, rows)
    say(f"Receita salva: {nome} ({rec_id}).")
    return {"acao": "receita", "id": rec_id, "ingredientes": parsed}


def check_catalog(files: CatalogFiles | None = None) -> tuple[list[str], dict[str, int]]:
    """Consistency checks used by ``catalogo verificar`` and the test-suite."""
    files = files or CatalogFiles()
    catalog = files.catalog()
    problems: list[str] = []
    owner: dict[str, str] = {}
    stripped_owner: dict[str, str] = {}
    for ing in catalog["ingredientes"]:
        for term in dict.fromkeys(normalize_term(t) for t in _terms(ing)):
            if not term:
                continue
            if owner.setdefault(term, ing["id"]) != ing["id"]:
                problems.append(f"nome/sinônimo '{term}' em {owner[term]} e {ing['id']}")
            st = strip_particles(term)
            if stripped_owner.setdefault(st, ing["id"]) != ing["id"] and owner.get(term) == ing["id"]:
                problems.append(f"'{term}' é indistinguível de um termo de {stripped_owner[st]} (partículas)")
        if ing.get("equivale_a") and ing.get("planejar_como") == ing["id"]:
            problems.append(f"{ing['id']}: equivale_a {ing['equivale_a']} ignorado (inexistente ou unidade diferente)")
    for rec in catalog["receitas"]:
        if not rec["ingredientes"]:
            problems.append(f"receita sem ingredientes: {rec['id']}")
        for line in rec["ingredientes"]:
            try:
                convert_to_base(float(line["quantidade"]), line["unidade"], line["ingrediente_id"], catalog)
            except (ValueError, KeyError) as exc:
                problems.append(f"{rec['id']}: {exc}")
    stats = {"ingredientes": len(catalog["ingredientes"]), "receitas": len(catalog["receitas"]),
             "conversoes": len(catalog["conversoes"])}
    return problems, stats
