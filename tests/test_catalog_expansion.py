"""Expanded catalog (generator + data), matcher index, variants (equivale_a), catalog maintenance
CLI, pre-loaded example and client payload compaction."""

from __future__ import annotations

import builtins
import csv
import json
import pathlib
import shutil
import subprocess
import sys
import threading
import urllib.request

import pytest

from comerbem.catalogo import (
    CatalogFiles,
    add_ingredient_interactive,
    add_recipe_interactive,
    check_catalog,
    find_existing,
    parse_recipe_line,
)
from comerbem.cli import main as cli_main
from comerbem.exemplo import EXTRA_LOTS, META_KEY, ensure_example, showcase_operations
from comerbem.exporter import build_standalone_html, client_catalog, client_offers
from comerbem.fixtures import synthetic_store_offers
from comerbem.meals import (
    _collect_synonym_pairs,
    load_catalog,
    match_ingredient,
    match_ingredient_ranked,
    optimize_weekly_plan,
    plan_weekly_for_store,
)
from comerbem.normalize import levenshtein_distance, normalize_term, strip_particles
from comerbem.server import create_server
from comerbem.storage import MemoryStore, SQLiteStore, apply_op_once

REPO = pathlib.Path(__file__).resolve().parent.parent
DATA = REPO / "comerbem" / "data"
CAT = load_catalog()
ING = {g["id"]: g for g in CAT["ingredientes"]}
HOJE = "2026-11-11"


# ---------------------------------------------------------------------------
# size, provenance and consistency of the shipped data
# ---------------------------------------------------------------------------


def test_catalog_meets_the_size_targets_with_provenance() -> None:
    origins = {g["origem"] for g in CAT["ingredientes"]}
    assert len(CAT["ingredientes"]) >= 212 * 20 and len(CAT["receitas"]) >= 23 * 10
    assert origins <= {"nucleo", "ampliado", "manual"} and {"nucleo", "ampliado"} <= origins
    assert sum(g["origem"] == "nucleo" for g in CAT["ingredientes"]) == 212
    assert sum(r["origem"] == "nucleo" for r in CAT["receitas"]) == 23
    # generated rows say where their nutrition comes from
    assert {g["fonte_nutricional"] for g in CAT["ingredientes"] if g["origem"] == "ampliado"} <= {
        "perfil_familia_aproximado", "estimado_categoria"}


def test_catalog_check_reports_no_problems() -> None:
    problems, stats = check_catalog()
    assert problems == []
    assert stats["ingredientes"] == len(CAT["ingredientes"])


def test_variants_plan_as_an_existing_item_with_the_same_unit() -> None:
    variants = [g for g in CAT["ingredientes"] if g.get("equivale_a")]
    assert len(variants) > 100
    for g in variants:
        target = ING[g["planejar_como"]]
        assert target["unidade_base"] == g["unidade_base"]
        assert not target.get("equivale_a") or target["planejar_como"] == target["id"] or target["id"] == g["planejar_como"]
    assert ING["file_de_corvina_congelado"]["planejar_como"] != "file_de_corvina_congelado"
    assert all(g["planejar_como"] == g["id"] for g in CAT["ingredientes"] if not g.get("equivale_a"))


def test_generated_offers_reference_real_items_with_compatible_units() -> None:
    offers = synthetic_store_offers()
    compatible = {"g": {"g", "kg"}, "ml": {"ml", "l"}, "un": {"un", "dz"}}
    for o in offers:
        assert o.ingrediente_id in ING, o.id
        assert o.unidade in compatible[ING[o.ingrediente_id]["unidade_base"]], (o.id, o.unidade)
        assert o.preco > 0 and o.quantidade > 0
    feira = {o.ingrediente_id for o in offers if o.loja == "Feira Exemplo" and o.id.startswith("ofa_")}
    packaged = {"enlatados", "doces", "basicos", "massas"}
    assert not {i for i in feira if ING[i]["categoria_id"] in packaged}


def test_generator_is_deterministic_and_keeps_manual_rows(tmp_path) -> None:
    work = tmp_path / "repo"
    shutil.copytree(REPO / "scripts", work / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(REPO / "comerbem", work / "comerbem", ignore=shutil.ignore_patterns("__pycache__"))
    files = ("ingredientes.csv", "receitas.csv", "receita_ingredientes.csv", "conversoes.csv", "ofertas_ampliadas.csv")

    res = subprocess.run([sys.executable, "scripts/gerar_catalogo_ampliado.py"], cwd=work, capture_output=True,
                         text=True, timeout=120)
    assert res.returncode == 0, res.stderr
    for name in files:  # regenerating the shipped data is byte-identical
        assert (work / "comerbem" / "data" / name).read_bytes() == (DATA / name).read_bytes(), name

    # an item added by a person survives regeneration
    data = work / "comerbem" / "data"
    with (data / "ingredientes.csv").open(encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        fields, rows = reader.fieldnames, list(reader)
    manual = {f: "" for f in fields}
    manual.update({"id": "tucuma_teste", "nome": "Tucumã de teste", "categoria_id": "frutas", "unidade_base": "g",
                   "armazenamento": "geladeira", "validade_padrao_dias": "5", "basico": "0", "origem": "manual"})
    with (data / "ingredientes.csv").open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows + [manual])
    res = subprocess.run([sys.executable, "scripts/gerar_catalogo_ampliado.py"], cwd=work, capture_output=True,
                         text=True, timeout=120)
    assert res.returncode == 0, res.stderr
    assert "tucuma_teste,Tucumã de teste" in (data / "ingredientes.csv").read_text(encoding="utf-8")
    res = subprocess.run([sys.executable, "scripts/gerar_catalogo_ampliado.py", "--verificar"], cwd=work,
                         capture_output=True, text=True, timeout=120)
    assert res.returncode == 0 and "4289" in res.stdout


# ---------------------------------------------------------------------------
# matcher index == the original linear scan
# ---------------------------------------------------------------------------


def _linear_ranked(text: str, catalog: dict, limit: int = 5) -> list[dict]:
    """The pre-index algorithm (v1), kept here as the reference."""
    cleaned = strip_particles(normalize_term(text))
    if not cleaned:
        return []
    padded, words, compact = f" {cleaned} ", cleaned.split(" "), cleaned.replace(" ", "")
    scores: dict[str, dict] = {}

    def add(ing_id: str, score: float, via: str) -> None:
        cur = scores.get(ing_id)
        if cur is None or score > cur["escore"]:
            scores[ing_id] = {"id": ing_id, "escore": round(score, 4), "via": via}

    for raw, ing_id in _collect_synonym_pairs(catalog=catalog):
        syn = strip_particles(raw)
        if not syn:
            continue
        if cleaned == syn:
            add(ing_id, 0.95, "sinonimo")
        elif f" {syn} " in padded:
            add(ing_id, 0.9 * ((len(syn) / len(cleaned)) ** 0.25), "contem")
        elif len(syn) >= 7 and syn.replace(" ", "") in compact:
            add(ing_id, 0.8, "sem-espacos")
        elif " " not in syn and len(syn) >= 5:
            if any(len(w) >= 5 and levenshtein_distance(w, syn, 1) <= 1 for w in words):
                add(ing_id, 0.75, "aproximado")
    return sorted(scores.values(), key=lambda x: (-x["escore"], x["id"]))[:limit]


def _linear_single(text: str, catalog: dict) -> str | None:
    cleaned = strip_particles(normalize_term(text))
    if not cleaned:
        return None
    pairs = [(strip_particles(n), i) for n, i in _collect_synonym_pairs(catalog=catalog)]
    pairs = [(s, i) for s, i in pairs if s]
    for syn, ing_id in pairs:
        if syn == cleaned:
            return ing_id
    contained = sorted([(s, i) for s, i in pairs if f" {s} " in f" {cleaned} "], key=lambda p: len(p[0]), reverse=True)
    if contained:
        return contained[0][1]
    ranked = _linear_ranked(text, catalog, 1)
    return ranked[0]["id"] if ranked and ranked[0]["escore"] >= 0.75 else None


QUERIES = [
    "arroz", "Arroz Tio João 5kg", "feijao preto", "feijão carioquinha", "LEITE UHT INTEGRAL 1L", "tomat",
    "tomate italiano", "peito de frango congelado", "file de corvina congelado", "banana prata organica",
    "cerveja lata", "queijo mussarela fatiado", "macarraoespaguete", "polpa de acerola", "abobora cabotia",
    "iogurte grego", "refrigerante cola 2l", "cafe em po", "carne moida patinho", "batata", "batatas",
    "ovos caipira", "xyz qualquer coisa", "", "de", "azeite extra virgem", "pao frances", "manteiga com sal",
    "cebola roxa", "alho", "couve manteiga", "farinha de mandioca torrada", "sardinha em lata", "limao taiti",
]


@pytest.mark.parametrize("query", QUERIES)
def test_indexed_matcher_equals_the_linear_scan(query: str) -> None:
    assert match_ingredient_ranked(query, catalog=CAT, limit=8) == _linear_ranked(query, CAT, 8)
    assert match_ingredient(None, query, catalog=CAT) == _linear_single(query, CAT)


def test_matcher_index_sees_learned_synonyms(tmp_path) -> None:
    store = SQLiteStore(tmp_path / "m.db")
    try:
        assert match_ingredient(store, "mistura especial da casa") is None
        store.learn_synonym("mistura especial da casa", "feijao_preto")
        assert match_ingredient(store, "mistura especial da casa") == "feijao_preto"
    finally:
        store.close()


# ---------------------------------------------------------------------------
# variants count as their base item in plans
# ---------------------------------------------------------------------------


def _lot(lot_id: str, ing_id: str, qty: float, days: int) -> dict:
    return {"id": lot_id, "op": "lote.salvar", "t": "2026-11-11T10:00:00Z",
            "args": {"lote": {"id": lot_id, "ingrediente_id": ing_id, "descricao": ING[ing_id]["nome"], "quantidade": qty,
                              "local": ING[ing_id]["armazenamento"], "validade": f"2026-11-{11 + days:02d}",
                              "validade_origem": "rotulo", "data_compra": HOJE, "origem": "manual"}}}


def _plans_with(meat: str) -> tuple[list, list]:
    store = MemoryStore()
    for k, (ing, qty) in enumerate([(meat, 1000), ("batata", 1000), ("cebola", 1000), ("tomate", 1000), ("alho", 200)]):
        apply_op_once(store, _lot(f"lv{k}", ing, qty, 3))
    greedy = plan_weekly_for_store(store, people=2, catalog=CAT, today=HOJE)
    optimized = optimize_weekly_plan(store, people=2, catalog=CAT, today=HOJE)
    key = lambda plan: [(m.get("receita"), [(u["lote"], u["q"]) for u in m.get("uso", [])]) for m in plan["plano"]]
    return key(greedy), key(optimized)


def test_variant_lots_are_used_by_the_planners() -> None:
    """Stock of "Patinho moído" (equivale_a carne_moida) plans exactly like ground beef."""
    assert ING["patinho_moido"]["planejar_como"] == "carne_moida"
    greedy, optimized = _plans_with("patinho_moido")
    assert (greedy, optimized) == _plans_with("carne_moida")
    assert any("lv0" in [lot for lot, _ in uses] for _, uses in greedy)
    assert any("lv0" in [lot for lot, _ in uses] for _, uses in optimized)


# ---------------------------------------------------------------------------
# catalog maintenance (catalogo adicionar / adicionar-receita / verificar)
# ---------------------------------------------------------------------------


@pytest.fixture()
def data_copy(tmp_path) -> pathlib.Path:
    target = tmp_path / "dados"
    shutil.copytree(DATA, target, ignore=shutil.ignore_patterns("perfis_saude", "ofertas_ampliadas.csv"))
    yield target
    from comerbem.meals import _load_catalog_cached

    _load_catalog_cached.cache_clear()


class Script:
    """Scripted answers keyed by a fragment of the question; unknown questions get Enter."""

    def __init__(self, answers: dict[str, list[str] | str]) -> None:
        self.answers = {k: list(v) if isinstance(v, list) else [v] for k, v in answers.items()}
        self.asked: list[str] = []

    def __call__(self, question: str = "") -> str:
        self.asked.append(question)
        assert len(self.asked) < 60, "too many questions (invalid answer loop?)"
        for key, queue in self.answers.items():
            if key in question and queue:
                return queue.pop(0)
        return ""


def test_existing_name_is_recognized(data_copy) -> None:
    files = CatalogFiles(data_copy)
    ask = Script({})
    out = add_ingredient_interactive("feijão carioquinha", files, ask=ask, say=lambda s: None)
    assert out == {"acao": "existente", "id": "feijao_carioca"}
    assert ask.asked == []  # nothing to classify


def test_same_food_is_saved_as_synonym(data_copy) -> None:
    files = CatalogFiles(data_copy)
    msgs: list[str] = []
    name = "Feijão carioca tipo um"
    sug = [m["id"] for m in match_ingredient_ranked(name, catalog=files.catalog(), limit=5)]
    assert "feijao_carioca" in sug
    pick = None

    def ask(question: str) -> str:
        nonlocal pick
        if "MESMO alimento" in question:
            pick = next(i for i, line in enumerate([m for m in msgs if m.startswith("  ")], start=1) if "(feijao_carioca)" in line)
            return str(pick)
        raise AssertionError(f"unexpected question: {question}")

    out = add_ingredient_interactive(name, files, ask=ask, say=msgs.append)
    assert out == {"acao": "sinonimo", "id": "feijao_carioca"}
    assert find_existing(name, files.catalog())["id"] == "feijao_carioca"
    assert match_ingredient(None, name, catalog=files.catalog()) == "feijao_carioca"


def test_new_item_always_asks_for_classification(data_copy) -> None:
    files = CatalogFiles(data_copy)
    ask = Script({"MESMO alimento": "", "VARIANTE": "", "Categoria": "frutas", "Unidade base": "g",
                  "Onde guardar": "geladeira", "Validade": "6", "Dias após aberto": "-", "básico": "n",
                  "Sinônimos": "camapu amazônico, physalis do mato", "nutrição estimada": "s", "Salvar": "s"})
    out = add_ingredient_interactive("Camapu", files, ask=ask, say=lambda s: None)
    assert out["acao"] == "novo" and out["id"] == "camapu"
    for fragment in ("Categoria", "Unidade base", "Onde guardar", "Validade", "básico"):
        assert any(fragment in q for q in ask.asked), fragment
    cat = files.catalog()
    row = next(g for g in cat["ingredientes"] if g["id"] == "camapu")
    assert (row["categoria_id"], row["armazenamento"], row["validade_padrao_dias"], row["origem"]) == ("frutas", "geladeira", 6, "manual")
    assert match_ingredient(None, "camapu amazonico", catalog=cat) == "camapu"
    assert check_catalog(files)[0] == []


def test_variant_links_to_its_base_item(data_copy) -> None:
    files = CatalogFiles(data_copy)
    msgs: list[str] = []

    def ask(question: str) -> str:
        if "MESMO alimento" in question:
            return ""
        if "VARIANTE" in question:
            lines = [m for m in msgs if m.startswith("  ")]
            return str(next(i for i, l in enumerate(lines, start=1) if "(maxixe)" in l))
        if "Salvar" in question or "nutrição estimada" in question:
            return "s"
        return ""  # accept every suggested classification

    out = add_ingredient_interactive("Maxixe congelado", files, ask=ask, say=msgs.append)
    assert out["acao"] == "novo"
    cat = files.catalog()
    row = next(g for g in cat["ingredientes"] if g["id"] == out["id"])
    assert row["equivale_a"] == "maxixe" and row["planejar_como"] == ING["maxixe"]["planejar_como"]
    assert row["armazenamento"] == "freezer"  # the variant's own word wins over the base item


def test_recipe_lines_and_interactive_recipe(data_copy) -> None:
    assert parse_recipe_line("2 xícaras de arroz") == (2.0, "xic", "arroz", False)
    assert parse_recipe_line("1/2 cebola") == (0.5, "un", "cebola", False)
    assert parse_recipe_line("meia xícara de leite (opcional)") == (0.5, "xic", "leite", True)
    assert parse_recipe_line("sal a gosto")[1] == "a_gosto"
    files = CatalogFiles(data_copy)
    text = "Arroz de teste | prato_unico | 2\n2 xícaras de arroz\n1 cebola\n3 dentes de alho\n"
    out = add_recipe_interactive(text, files, ask=Script({"Salvar": "s"}), say=lambda s: None)
    assert out["acao"] == "receita" and [p["ingrediente_id"] for p in out["ingredientes"]] == ["arroz_branco", "cebola", "alho"]
    cat = files.catalog()
    rec = next(r for r in cat["receitas"] if r["id"] == "arroz_de_teste")
    assert rec["origem"] == "manual" and rec["porcoes"] == 2
    assert check_catalog(files)[0] == []


def test_catalog_cli_commands(data_copy, monkeypatch, capsys) -> None:
    assert cli_main(["catalogo", "verificar", "--dados", str(data_copy)]) == 0
    assert "ingredientes" in capsys.readouterr().out
    monkeypatch.setattr(builtins, "input", Script({}))
    assert cli_main(["catalogo", "adicionar", "arroz", "--dados", str(data_copy)]) == 0
    assert "já está no catálogo" in capsys.readouterr().out
    answers = Script({"Categoria": "frutas", "Unidade base": "un", "Peso": "80", "Salvar": "s"})
    monkeypatch.setattr(builtins, "input", answers)
    assert cli_main(["catalogo", "adicionar", "Cubiu", "--dados", str(data_copy)]) == 0
    assert "Salvo: Cubiu (cubiu)" in capsys.readouterr().out
    row = next(g for g in CatalogFiles(data_copy).catalog()["ingredientes"] if g["id"] == "cubiu")
    assert row["unidade_base"] == "un" and float(row["peso_un_g"]) == 80
    monkeypatch.setattr(builtins, "input", Script({}))
    assert cli_main(["catalogo", "adicionar", "cubiu", "--dados", str(data_copy)]) == 0  # now existing
    assert "já está no catálogo" in capsys.readouterr().out
    assert cli_main(["catalogo", "verificar", "--dados", str(data_copy)]) == 0


# ---------------------------------------------------------------------------
# pre-loaded example
# ---------------------------------------------------------------------------


def test_example_is_loaded_once_and_not_after_wiping(tmp_path) -> None:
    store = SQLiteStore(tmp_path / "ex.db")
    try:
        n = ensure_example(store, HOJE)
        assert n == len(showcase_operations(HOJE))
        state = store.state()
        ids = {l["ingrediente_id"] for l in state["lotes"]}
        assert {ing for _, ing, *_ in EXTRA_LOTS} <= ids
        assert state["plano"] and state["plano"]["refeicoes"] and state["compras"]
        assert state["config"]["metas"]
        assert ensure_example(store, HOJE) == 0  # idempotent
        apply_op_once(store, {"id": "wipe", "op": "tudo.apagar", "t": "2026-11-12T00:00:00Z", "args": {}})
        assert not store.state()["lotes"]
        assert ensure_example(store, HOJE) == 0  # the user cleared it: stays empty
        assert store.get_meta(META_KEY)
    finally:
        store.close()


def test_example_never_touches_existing_household_data() -> None:
    store = MemoryStore()
    apply_op_once(store, _lot("meu", "arroz_branco", 1000, 100))
    assert ensure_example(store, HOJE) == 0
    assert [l["id"] for l in store.state()["lotes"]] == ["meu"]


def test_showcase_operations_are_deterministic() -> None:
    a, b = showcase_operations(HOJE), showcase_operations(HOJE)
    assert a == b and len({op["id"] for op in a}) == len(a)


def test_serve_and_export_use_the_example_unless_disabled(tmp_path) -> None:
    srv = create_server(db_path=tmp_path / "s.db", host="127.0.0.1", port=0, exemplo=True)
    try:
        assert srv.store.state()["lotes"]
    finally:
        srv.server_close()
        srv.store.close()
    srv = create_server(db_path=tmp_path / "vazio.db", host="127.0.0.1", port=0)
    try:
        assert not srv.store.state()["lotes"]  # library default: no example
    finally:
        srv.server_close()
        srv.store.close()
    with_example = build_standalone_html()
    empty = build_standalone_html(exemplo_se_vazio=False)
    assert "exemplo_op_001" in with_example and "exemplo_op_001" not in empty


def test_fixtures_endpoint_loads_example_or_basic_household(tmp_path) -> None:
    srv = create_server(db_path=tmp_path / "f.db", host="127.0.0.1", port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"

    def post(body: dict) -> dict:
        req = urllib.request.Request(base + "/api/fixtures/load", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        return json.loads(urllib.request.urlopen(req, timeout=60).read())

    try:
        basic = post({"hoje": HOJE, "basico": True})
        assert basic["aplicadas"] > 0 and not basic["estado"]["config"].get("metas")
        full = post({"hoje": HOJE})
        assert full["estado"]["config"].get("metas") and full["estado"]["plano"]
    finally:
        srv.shutdown()
        srv.server_close()
        srv.store.close()


# ---------------------------------------------------------------------------
# browser payload compaction
# ---------------------------------------------------------------------------


def test_client_payload_drops_server_only_fields_without_losing_information() -> None:
    compact = client_catalog(CAT)
    assert len(compact["ingredientes"]) == len(CAT["ingredientes"])
    for full, small in zip(CAT["ingredientes"], compact["ingredientes"]):
        assert not {"fonte_nutricional", "origem", "equivale_a"} & set(small)
        assert all(v not in (None, "") for v in small.values())
        assert small["planejar_como"] == full["planejar_como"] and small["g_por_base"] == full["g_por_base"]
    assert len(json.dumps(compact)) < 0.85 * len(json.dumps(CAT, default=str))

    offers = synthetic_store_offers()
    sent = client_offers(offers)
    for offer, data in zip(offers, sent):
        assert "id" not in data and "atualizado_em" not in data
        if offer.id.startswith("ofa_"):
            # dados.js rebuilds the label as "<ingredient name> (<store>)"
            assert "produto" not in data and offer.produto == f"{ING[offer.ingrediente_id]['nome']} ({offer.loja})"
        else:
            assert data["produto"] == offer.produto
