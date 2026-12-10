"""Nutrition data v2, goals, dish badges (Python <-> JS parity), web goals UI via Node, and the rename."""

from __future__ import annotations

import html.parser
import json
import os
import pathlib
import shutil
import subprocess
import sys
import threading
import urllib.request
import warnings

import pytest

from comerbem.cli import main as cli_main
from comerbem.fixtures import synthetic_household_operations
from comerbem.meals import (
    GOAL_PRESETS,
    cost_recipe,
    goals_to_constraints,
    load_catalog,
    meal_components,
    meal_nutrition,
    meal_weight_g,
    nutrition_badges,
    optimize_weekly_plan,
    recipe_nutrition,
    validate_goals,
)
from comerbem.models import NUTRIENTS, PlanConstraints
from comerbem.server import create_server
from comerbem.storage import MemoryStore, apply_op_once

REPO = pathlib.Path(__file__).resolve().parent.parent
HARNESS = REPO / "tests" / "web_harness.js"
CAT = load_catalog()
HOJE = "2026-11-11"
MAIN_DISHES = [r["id"] for r in CAT["receitas"] if r["tipo"] in ("prato_unico", "mistura")]
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node not installed")


def _seeded_store() -> MemoryStore:
    store = MemoryStore()
    for op in synthetic_household_operations(HOJE):
        apply_op_once(store, op)
    return store


def _badges(recipe_id: str, goals=None, meals_per_day: int = 2) -> list[str]:
    n = meal_nutrition(meal_components(recipe_id, CAT), CAT)
    return [b["codigo"] for b in nutrition_badges(n, goals, meals_per_day)]


# ---------------------------------------------------------------------------
# Nutrition data & recipe nutrition
# ---------------------------------------------------------------------------


def test_every_ingredient_has_all_nutrients_and_fixed_category_mapping() -> None:
    ing = {g["id"]: g for g in CAT["ingredientes"]}
    for g in ing.values():
        for n in NUTRIENTS:
            assert isinstance(g[f"{n}_100"], float) and g[f"{n}_100"] >= 0, (g["id"], n)
        # curated core rows vs. family-profile approximations for the expanded catalog
        expected = "tabela_sintetica_v2" if g["origem"] == "nucleo" else "perfil_familia_aproximado"
        assert g["fonte_nutricional"] == expected, g["id"]
    # previously these silently fell back to a generic 120 kcal profile
    assert ing["acucar_refinado"]["acucar_100"] == pytest.approx(99.8)
    assert ing["doce_de_leite"]["kcal_100"] == pytest.approx(306.0)
    assert ing["milho_lata"]["sodio_100"] == pytest.approx(350.0)  # 'enlatados' category default
    assert ing["acai"]["kcal_100"] == pytest.approx(180.0)  # 'congelados' category default
    assert ing["sal"]["sodio_100"] == pytest.approx(38758.0)
    assert ing["ovo"]["colesterol_100"] == pytest.approx(186.0)  # per unit


def test_cost_recipe_exposes_all_nutrients_per_serving() -> None:
    b = cost_recipe("frango_grelhado", servings=2, catalog=CAT)
    per = b.nutrition_per_serving()
    assert set(per) == set(NUTRIENTS)
    raw = recipe_nutrition("frango_grelhado", CAT)
    for n in NUTRIENTS:
        assert per[n] == pytest.approx(raw[n], abs=0.6 if n in ("sodio", "colesterol") else 0.06)
    assert per["sodio"] > 1000  # 1 tsp salt for 2 servings
    data = b.to_dict()
    assert data["nutricao_porcao"] == per
    assert {"acucar_g", "gordura_sat_g", "sodio_mg", "colesterol_mg"} <= set(data["ingredients"][0])


def test_meal_components_and_nutrition() -> None:
    assert meal_components("frango_grelhado", CAT) == ["frango_grelhado", "arroz_branco", "feijao_carioca"]
    assert meal_components("nhoque_ao_sugo", CAT) == ["nhoque_ao_sugo"]
    assert meal_components("frango_grelhado", CAT, sides=()) == ["frango_grelhado"]
    meal = meal_nutrition(meal_components("frango_grelhado", CAT), CAT)
    parts = [recipe_nutrition(r, CAT) for r in ("frango_grelhado", "arroz_branco", "feijao_carioca")]
    for n in NUTRIENTS:
        assert meal[n] == pytest.approx(sum(p[n] for p in parts), abs=0.051)
    with pytest.raises(KeyError):
        meal_components("nao_existe", CAT)


# ---------------------------------------------------------------------------
# Goals & badges
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("recipe", "expected"),
    [
        ("frango_grelhado", {"proteina_alta", "fibra_alta", "carbo_qualidade", "sodio_alto"}),
        ("omelete_queijo", {"gordura_sat_alto", "colesterol_alto"}),
        ("macarrao_alho_oleo", {"gordura_alto"}),
        ("nhoque_ao_sugo", {"sodio_alto"}),
        ("panceta_assada", {"carbo_qualidade", "gordura_alto", "gordura_sat_alto"}),
    ],
)
def test_badges_under_default_goals(recipe, expected) -> None:
    assert set(_badges(recipe)) == expected


def test_badges_follow_the_users_goals() -> None:
    goals = json.loads(json.dumps(GOAL_PRESETS["equilibrado"]))
    assert "sodio_alto" in _badges("frango_grelhado", goals)
    goals["sodio"]["max"] = 5000  # 2500 mg per meal
    assert "sodio_alto" not in _badges("frango_grelhado", goals)
    goals["proteina"]["min"] = 150  # 75 g per meal: frango (64.8 g) is no longer "rich"
    assert "proteina_alta" not in _badges("frango_grelhado", goals)
    # one planned meal per day: the whole daily allowance goes to one dish
    assert "sodio_alto" not in _badges("nhoque_ao_sugo", None, meals_per_day=1)
    assert _badges("frango_grelhado", {}) == ["carbo_qualidade"]  # no goals: only the intrinsic badge


def test_badges_are_monotone_in_the_goals() -> None:
    """Raising a maximum never adds a negative badge; raising a minimum never adds a positive one."""
    for recipe in MAIN_DISHES:
        for nutrient in NUTRIENTS:
            base = json.loads(json.dumps(GOAL_PRESETS["equilibrado"]))
            spec = base.get(nutrient)
            if not spec:
                continue
            for bound, kind in (("max", "ruim"), ("min", "bom")):
                if spec.get(bound) is None:
                    continue
                before = _bad_or_good(recipe, base, kind)
                bigger = json.loads(json.dumps(base))
                bigger[nutrient][bound] = spec[bound] * 1.5
                if bound == "min" and bigger[nutrient].get("max") is not None:
                    bigger[nutrient]["max"] = max(bigger[nutrient]["max"], bigger[nutrient]["min"])
                assert _bad_or_good(recipe, bigger, kind) <= before, (recipe, nutrient, bound)


def _bad_or_good(recipe: str, goals: dict, kind: str) -> set[str]:
    n = meal_nutrition(meal_components(recipe, CAT), CAT)
    return {b["codigo"] for b in nutrition_badges(n, goals) if b["tipo"] == kind}


def test_goal_validation_and_constraints() -> None:
    assert validate_goals(None) == validate_goals(GOAL_PRESETS["equilibrado"])
    assert validate_goals({"sodio": {"max": "1500"}, "fibra": None}) == {"sodio": {"min": None, "max": 1500.0, "planejar": False}}
    for bad, match in [({"xyz": {"min": 1}}, "desconhecido"), ({"kcal": {"min": 2000, "max": 1000}}, "mínimo"),
                       ({"sodio": {"max": -1}}, "negativ"), ({"kcal": 5}, "inválida"), ([], "objeto")]:
        with pytest.raises(ValueError, match=match):
            validate_goals(bad)
    assert goals_to_constraints(GOAL_PRESETS["equilibrado"]) == {"kcal_dia_min": 1100.0, "kcal_dia_max": 1600.0, "proteina_dia_min": 60.0}
    assert goals_to_constraints({"sodio": {"max": 1500, "planejar": True}}) == {"sodio_dia_max": 1500.0}


@pytest.mark.parametrize("preset", sorted(GOAL_PRESETS))
def test_every_goal_preset_yields_a_feasible_plan_on_the_demo_household(preset) -> None:
    cons = goals_to_constraints(GOAL_PRESETS[preset])
    result = optimize_weekly_plan(_seeded_store(), 2, cons, today=HOJE)
    assert result["status"] == "ok", result["mensagens"]


def test_optimizer_handles_new_nutrients() -> None:
    store = _seeded_store()
    ok = optimize_weekly_plan(store, 2, {"sodio_dia_max": 3200}, today=HOJE)
    assert ok["status"] == "ok" and all(d["sodio"] <= 3200 for d in ok["dias"])
    impossible = optimize_weekly_plan(store, 2, {"sodio_dia_max": 100}, today=HOJE, max_evaluations=6000)
    assert impossible["status"] == "inviavel"
    assert "sodio_dia_max" in {p["codigo"] for p in impossible["diagnostico"]["comprovado"]}
    assert any("sódio" in m for m in impossible["mensagens"])
    assert PlanConstraints.from_dict({"fibra_semana_min": 100}).bounds() == [("fibra", "semana", 100.0, None)]


def test_cli_has_flags_for_every_nutrient(tmp_path, capsys) -> None:
    db = str(tmp_path / "n.db")
    assert cli_main(["--db", db, "seed-demo", "--hoje", HOJE]) == 0
    capsys.readouterr()
    assert cli_main(["--db", db, "plan", "--hoje", HOJE, "--sodio-max", "3200", "--fibra-min", "10", "--gordura-sat-max", "40", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["status"] == "ok"
    assert data["restricoes"]["sodio_dia_max"] == 3200.0 and data["restricoes"]["fibra_dia_min"] == 10.0
    assert data["restricoes"]["gordura_sat_dia_max"] == 40.0
    assert all({"sodio", "colesterol"} <= set(e) for e in data["plano"])


def test_portuguese_messages_use_brazilian_number_format() -> None:
    from comerbem.i18n import t

    assert t("plan.sugestao.orcamento", "pt", valor=1234.5).count("R$ 1.234,50") == 1
    assert "R$ 1234.50" in t("plan.sugestao.orcamento", "en", valor=1234.5)
    assert "1.090,4 kcal" in t("plan.viol.dia_min", "pt", dia="d", macro="energia", obtido=1090.4, limite=1150, unidade="kcal")


# ---------------------------------------------------------------------------
# Web: JS parity and the goals UI (Node harness; no browser needed)
# ---------------------------------------------------------------------------


def _node(*args: str, timeout: int = 120) -> dict:
    res = subprocess.run([NODE, str(HARNESS), *args], capture_output=True, text=True, timeout=timeout)
    assert res.returncode == 0, res.stderr[-3000:]
    return json.loads(res.stdout)


@needs_node
def test_js_and_python_nutrition_badges_are_identical(tmp_path) -> None:
    goal_sets = [None, GOAL_PRESETS["mais_proteina"], GOAL_PRESETS["leve"], {"sodio": {"max": 5000}}, {}]
    limits = [None, {"sodio": 600, "gordura_sat": 6, "acucar": 15}, {"sodio": 300, "kcal": 150}]
    cases = [{"receita": r, "metas": g, "refeicoes_por_dia": k, "limites_100g": limits[(i + k) % 3]}
             for i, r in enumerate(MAIN_DISHES) for g in goal_sets for k in (1, 2, 3)]
    path = tmp_path / "in.json"
    path.write_text(json.dumps({"catalogo": CAT, "casos": cases}, default=str), encoding="utf-8")
    out = _node("parity", str(path))
    assert {k: validate_goals(v) for k, v in out["presets"].items()} == {k: validate_goals(v) for k, v in GOAL_PRESETS.items()}
    assert out["padrao"] == "equilibrado"
    for case, js in zip(cases, out["casos"]):
        comps = meal_components(case["receita"], CAT)
        py = meal_nutrition(comps, CAT)
        assert js["componentes"] == comps
        assert js["nutricao"] == py, case["receita"]  # exact, same arithmetic and rounding
        weight = meal_weight_g(comps, CAT)
        assert js["peso"] == weight, case["receita"]
        assert js["selos"] == [b["codigo"] for b in nutrition_badges(py, case["metas"], case["refeicoes_por_dia"],
                                                                     case["limites_100g"], weight)]
        assert js["restricoes"] == goals_to_constraints(case["metas"])
    assert out["campos"] == {"kcal": {"min": 1100, "max": 1600, "planejar": False},
                             "proteina": {"min": 60.5, "max": None, "planejar": True},
                             "sodio": {"min": None, "max": 1500, "planejar": False}}
    assert [v["ok"] for v in out["validacao"]] == [False, False, False]


class _TagBalance(html.parser.HTMLParser):
    VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr",
            "path", "circle", "line", "rect", "polyline", "polygon", "ellipse"}

    def __init__(self) -> None:
        super().__init__()
        self.stack: list[str] = []
        self.errors: list[str] = []

    def handle_starttag(self, tag, attrs) -> None:
        if tag not in self.VOID:
            self.stack.append(tag)

    def handle_startendtag(self, tag, attrs) -> None:
        pass

    def handle_endtag(self, tag) -> None:
        if tag in self.VOID:
            return
        if not self.stack or self.stack[-1] != tag:
            self.errors.append(f"unexpected </{tag}> (open: {self.stack[-3:]})")
        else:
            self.stack.pop()


def _well_formed(markup: str) -> list[str]:
    parser = _TagBalance()
    parser.feed(markup)
    parser.close()
    return parser.errors + ([f"unclosed: {parser.stack}"] if parser.stack else [])


@needs_node
def test_web_goals_page_dish_cards_dashboard_and_server_plan(tmp_path) -> None:
    srv = create_server(db_path=tmp_path / "web.db", host="127.0.0.1", port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    req = urllib.request.Request(base + "/api/fixtures/load", data=json.dumps({"hoje": HOJE, "basico": True}).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    urllib.request.urlopen(req, timeout=30).read()
    try:
        out = _node("server", base, timeout=180)
        state = srv.store.state()
    finally:
        srv.shutdown()
        srv.server_close()
        srv.store.close()

    pages = out["html"]
    for name, markup in pages.items():
        assert _well_formed(markup) == [], name
        assert "undefined" not in markup and "NaN" not in markup, name

    # goals page: 9 nutrients, presets, live dish grid, explanation
    metas = pages["metas"]
    assert metas.count('class="ch-meta-linha"') == 9
    assert 'name="sodio_max"' in metas and 'name="proteina_min"' in metas and 'name="proteina_planejar"' in metas
    assert metas.count('class="ch-cartao ch-prato') == 24  # best matches first ...
    assert f"Ver todos ({len(MAIN_DISHES)})" in metas
    assert pages["metas_todos"].count('class="ch-cartao ch-prato') == len(MAIN_DISHES)  # ... then all
    assert "Mostrar só os 24 primeiros" in pages["metas_todos"]
    assert "Alto em" not in metas and "Metas baseadas em" not in metas
    assert "Como os selos funcionam" in metas and "Mais proteína" in metas
    assert "Metas sugeridas (ainda não salvas)" in pages["metas_sem_metas"]
    assert "Suas metas" in metas

    # plan generated through the server optimizer with the goals marked "usar no plano"
    plano = out["plano"]
    assert plano["metodo"] == "otimizado" and plano["status"] == "ok"
    assert len(plano["refeicoes"]) >= 12
    with_sides = [r for r in plano["refeicoes"] if r.get("componentes") and len(r["componentes"]) == 3]
    assert with_sides and all(r["componentes"][1:] == ["arroz_branco", "feijao_carioca"] for r in with_sides)
    assert out["avisos"][0]["msg"] == "Plano gerado dentro das metas marcadas."

    # plan screen: dish cards with macros + badges, weekly goals card
    plano_html = pages["plano"]
    assert plano_html.count('class="ch-macros"') == sum(1 for r in plano["refeicoes"] if r["receita_id"])
    assert 'ch-selo ch-selo--bom' in plano_html and 'ch-selo ch-selo--ruim' in plano_html
    assert "Metas da semana" in plano_html and "Otimizado no servidor local" in plano_html

    # dashboard (both design systems) shows the weekly goal for each nutrient
    for key in ("inicio_lumen", "inicio_neue"):
        assert "Metas da semana" in pages[key]
        assert pages[key].count('class="ch-progresso ch-progresso--') == 9
    assert "Gere o plano da semana" in pages["inicio_sem_plano"]
    lines = {l["nutriente"]: l for l in out["progresso"]["linhas"]}
    assert lines["proteina"]["min"] == 90 * out["progresso"]["dias"]
    # every full day meets the planning goals (after 14:00 today's lunch is not planned, so the
    # first day may be partial and the weekly total can fall short of goal x 7 by design)
    meals_per_day: dict[str, int] = {}
    for meal in plano["refeicoes"]:
        meals_per_day[meal["data"]] = meals_per_day.get(meal["data"], 0) + 1
    full_days = sum(1 for n in meals_per_day.values() if n == 2)
    assert lines["proteina"]["planejado"] >= 90 * full_days
    if full_days == out["progresso"]["dias"]:
        assert lines["proteina"]["estado"] == "ok" and lines["kcal"]["estado"] == "ok"

    # an unattainable planning goal is reported on the plan screen
    assert out["plano_inviavel"]["status"] == "inviavel" and out["plano_inviavel"]["metas_violadas"]
    assert "Diagnóstico do plano" in pages["plano_inviavel"] and "restrições não couberam" in pages["plano_inviavel"]
    assert "sódio" in pages["plano_inviavel"]  # the violated limit is listed
    assert "1.090" not in pages["plano_inviavel"] or "," in pages["plano_inviavel"]

    # cooking a recipe uses the variant lot (web app, FEFO) and the server records it
    assert "Patinho moído" in pages["cozinhar"]
    assert out["lote_patinho"]["quantidade"] < 1000
    assert next(l for l in state["lotes"] if l["id"] == "lote-patinho")["quantidade"] == out["lote_patinho"]["quantidade"]

    # health profile applied: banner + per-100 g "Alto em sódio" badges (same rule as Python)
    perfil = pages["metas_perfil"]
    assert "Metas baseadas em <b>Perfil de teste</b>" in perfil and "valores não conferidos" in perfil
    assert "Alto em sódio" in perfil and "por 100 g do prato" in perfil
    assert state["config"]["selos_100g"] == {"sodio": 300}

    # shopping list split between markets (server-side exact enumeration, rendered by compras.js)
    assert "Dividir a lista entre mercados" in pages["compras_antes"]
    div = out["divisao"]
    basket = out["cesta_divisao"]["itens"]
    assert {"arroz_branco", "feijao_carioca", "tomate", "banana_prata"} <= {i["ingrediente_id"] for i in basket}
    assert 1 <= len(div["lojas"]) <= 2 and div["itens_pedidos"] == len(basket)
    assert sum(len(sec["itens"]) for loja in div["lojas"] for sec in loja["secoes"]) == div["itens_cobertos"]
    assert div["ignorados"] == ["presente da vó"]
    assert div["economia_vs_loja_unica"] is None or div["economia_vs_loja_unica"] >= 0
    split_html = pages["compras_divisao"]
    assert all(loja["loja"] in split_html for loja in div["lojas"]) and "Fora do catálogo" in split_html

    # everything went through /api/op into SQLite
    assert out["pendentes_final"] == 0
    assert state["config"]["metas"]["sodio"] == {"max": 900, "planejar": True}
    assert state["plano"]["metodo"] == "otimizado"
    assert all(k.startswith("comerbem:") for k in out["local_storage_keys"])


@needs_node
def test_browser_data_saved_before_rename_is_migrated() -> None:
    out = _node("migration")
    assert out["config"] == {"pessoas": 3, "metas": {"proteina": {"min": 70}}}
    assert out["framework"] == "neue"
    assert json.loads(out["novo"])["config"]["pessoas"] == 3
    assert out["antigo_mantido"] is True


def test_exported_offline_html_includes_the_goals_page(tmp_path) -> None:
    from comerbem.exporter import export_standalone_html

    markup = export_standalone_html(tmp_path / "app.html").read_text(encoding="utf-8")
    assert "CH.telas.metas" in markup and "selosNutricionais" in markup
    assert "comer<b>Bem</b>" in markup and "comerBem" in markup


# ---------------------------------------------------------------------------
# Rename: comerHoje -> comerBem
# ---------------------------------------------------------------------------


def test_new_name_everywhere_user_facing() -> None:
    assert "comer<b>Bem</b>" in (REPO / "web/js/ui.js").read_text(encoding="utf-8")
    assert "<title>comerBem" in (REPO / "web/index.html").read_text(encoding="utf-8")
    assert (REPO / "README.md").read_text(encoding="utf-8").startswith("# comerBem")
    assert (REPO / "README.pt-BR.md").read_text(encoding="utf-8").startswith("# comerBem")
    for folder in ("web", "comerbem"):
        for f in (REPO / folder).rglob("*"):
            if f.suffix in (".py", ".js", ".html", ".css") and "__pycache__" not in f.parts:
                text = f.read_text(encoding="utf-8")
                assert "comerHoje" not in text, f
                # only the deliberate legacy fallbacks may mention the old id
                for line in text.splitlines():
                    if "comerhoje" in line.lower():
                        assert any(k in line for k in ("ANTIGA", "antiga", "LEGACY", "COMERHOJE_", "comerhoje.db", "pre-rename", "comerhoje:")), (f, line)


def test_deprecated_alias_package_and_module_entrypoint(tmp_path) -> None:
    code = ("import warnings; warnings.simplefilter('error', DeprecationWarning)\n"
            "try:\n    import comerhoje\nexcept DeprecationWarning as w:\n    print('warned', w)\n")
    res = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=REPO)
    assert "warned" in res.stdout
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        import comerhoje  # noqa: F401
        import comerhoje.meals
        import comerbem.meals
    assert comerhoje.meals is comerbem.meals
    env = {**os.environ, "PYTHONPATH": str(REPO)}
    res = subprocess.run([sys.executable, "-m", "comerhoje", "parse-pack", "2x500g"], capture_output=True, text=True, cwd=tmp_path, env=env)
    assert res.returncode == 0 and json.loads(res.stdout)["base_quantity"] == 1000.0
    assert "comerbem" in res.stderr
    res = subprocess.run([sys.executable, "-m", "comerbem", "--help"], capture_output=True, text=True, cwd=tmp_path, env=env)
    assert res.returncode == 0 and "usage: comerbem" in res.stdout


def test_legacy_database_and_env_var_are_still_honoured(tmp_path, capsys, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    assert cli_main(["--db", "comerhoje.db", "seed-demo", "--hoje", HOJE]) == 0
    capsys.readouterr()
    assert cli_main(["stock", "--json"]) == 0  # no --db: falls back to the old default file
    captured = capsys.readouterr()
    assert len(json.loads(captured.out)) == 14 and "comerhoje.db" in captured.err
    assert not (tmp_path / "comerbem.db").exists()
    monkeypatch.setenv("COMERHOJE_LANG", "en")
    assert cli_main(["compare"]) == 0
    assert "Cheapest store" in capsys.readouterr().out
    monkeypatch.setenv("COMERBEM_LANG", "pt")  # new name wins
    assert cli_main(["compare"]) == 0
    assert "Mercado mais barato" in capsys.readouterr().out
