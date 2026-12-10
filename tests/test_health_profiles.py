"""Health-authority profiles (comerbem/saude.py + `saude` CLI) and per-100 g "alto em" badges."""

from __future__ import annotations

import json
import pathlib
import shutil

import pytest

from comerbem import saude
from comerbem.cli import main as cli_main
from comerbem.meals import (
    DEFAULT_GOAL_PRESET,
    GOAL_PRESETS,
    load_catalog,
    meal_components,
    meal_nutrition,
    meal_weight_g,
    nutrition_badges,
    recipe_weight_g,
    validate_goals,
)
from comerbem.storage import MemoryStore, SQLiteStore, apply_op_once

CAT = load_catalog()
PERFIS = saude.PERFIS_DIR


def _profile(**over) -> dict:
    base = {
        "id": "teste", "nome": "Perfil de teste", "autoridade": "Autoridade X",
        "publicacoes": [{"ref": "p1", "titulo": "Guia", "orgao": "Órgão", "ano": 2024, "url": "https://exemplo.invalid/guia"}],
        "energia_referencia_kcal": {"valor": 2000, "ref": "p1"},
        "metas_diarias": {
            "sodio": {"max": 2000, "unidade": "mg", "ref": "p1"},
            "acucar": {"max_pct_energia": 10, "ref": "p1"},
            "proteina": {"min_g_por_kg": 0.8, "ref": "p1", "usar_no_plano": True},
            "fibra": {"min": 25, "ref": "p1"},
        },
        "selos_100g": {"sodio": {"alto_em": 600, "ref": "p1"}},
        "verificado": False, "verificado_por": None, "verificado_em": None,
    }
    base.update(over)
    return base


@pytest.fixture()
def pasta(tmp_path) -> pathlib.Path:
    target = tmp_path / "perfis"
    shutil.copytree(PERFIS, target)
    return target


# ---------------------------------------------------------------------------
# validation
# ---------------------------------------------------------------------------


def test_shipped_profiles_are_valid_unverified_drafts() -> None:
    listed = saude.list_profiles()
    assert {p["id"] for p in listed} >= {"oms_adultos", "anvisa_rotulagem_frontal"}
    for p in listed:
        prof = saude.load_profile(p["id"])
        rep = saude.validate_profile(prof)
        assert rep.ok, (p["id"], rep.erros)
        # nobody has checked them against the publications yet: no links, not verified
        assert not prof["verificado"] and any("sem url" in a for a in rep.avisos)
        assert any("RASCUNHO" in n for n in prof["notas"])


def test_template_is_valid_but_cannot_be_applied_until_filled() -> None:
    template = json.loads((PERFIS / saude.TEMPLATE).read_text(encoding="utf-8"))
    assert saude.validate_profile(template).ok
    rep = saude.validate_profile(template, for_apply=True)
    assert not rep.ok and any("pendente" in e for e in rep.erros)
    with pytest.raises(ValueError, match="perfil inválido"):
        saude.profile_to_goals(template, peso_kg=70)


@pytest.mark.parametrize("change, fragment", [
    ({"publicacoes": []}, "cite pelo menos uma publicação"),
    ({"metas_diarias": {"xyz": {"max": 1, "ref": "p1"}}}, "nutriente desconhecido"),
    ({"metas_diarias": {"sodio": {"max": 1, "ref": "outra"}}}, "'ref' deve citar"),
    ({"metas_diarias": {"sodio": {"max": -5, "ref": "p1"}}}, "valor inválido"),
    ({"metas_diarias": {"sodio": {"max_pct_energia": 5, "ref": "p1"}}}, "% da energia só vale"),
    ({"metas_diarias": {"fibra": {"min_g_por_kg": 1, "ref": "p1"}}}, "g/kg só está previsto"),
    ({"metas_diarias": {"sodio": {"max": 2, "unidade": "g", "ref": "p1"}}}, "unidade do app é mg"),
    ({"selos_100g": {"sodio": {"alto_em": 0, "ref": "p1"}}}, "alto_em: valor inválido"),
    ({"verificado": True}, "verificado=true exige"),
    ({"nome": ""}, "campo obrigatório vazio: nome"),
])
def test_validation_catches_common_mistakes(change: dict, fragment: str) -> None:
    rep = saude.validate_profile(_profile(**change))
    assert not rep.ok and any(fragment in e for e in rep.erros), rep.erros


# ---------------------------------------------------------------------------
# conversion to the app's goals
# ---------------------------------------------------------------------------


def test_whole_day_values_become_goals_for_the_planned_meals() -> None:
    goals, limits, notes = saude.profile_to_goals(_profile(), fracao=0.6, peso_kg=70)
    assert goals["sodio"] == {"min": None, "max": 1200.0, "planejar": False}      # 2000 mg x 0.6
    assert goals["acucar"] == {"min": None, "max": 30.0, "planejar": False}       # 10% of 2000 kcal / 4 kcal/g = 50 g x 0.6
    assert goals["proteina"] == {"min": 33.6, "max": None, "planejar": True}      # 0.8 g/kg x 70 kg x 0.6
    assert goals["fibra"]["min"] == 15.0
    assert limits == {"sodio": 600.0}
    assert any("10% de 2000 kcal" in n for n in notes) and any("70 kg" in n for n in notes)
    validate_goals(goals)  # accepted by the app as-is
    full_day, _, _ = saude.profile_to_goals(_profile(), fracao=1, peso_kg=70)
    assert full_day["sodio"]["max"] == 2000


def test_per_kg_goals_need_the_weight_and_fraction_must_be_sane() -> None:
    with pytest.raises(ValueError, match="--peso"):
        saude.profile_to_goals(_profile())
    for bad in (0, 1.5, -1):
        with pytest.raises(ValueError, match="fracao"):
            saude.profile_to_goals(_profile(), fracao=bad, peso_kg=70)


def test_applying_requires_verification_and_merges_with_current_goals() -> None:
    with pytest.raises(ValueError, match="ainda não foi conferido"):
        saude.apply_operations(_profile(), peso_kg=70)
    current = {"kcal": {"min": 1000, "max": 1500, "planejar": True}, "sodio": {"max": 1500, "planejar": True}}
    ops = saude.apply_operations(_profile(), peso_kg=70, permitir_nao_verificado=True, agora="2026-11-11T10:00:00Z",
                                 metas_atuais=current)
    values = {op["args"]["chave"]: op["args"]["valor"] for op in ops}
    assert values["metas"]["kcal"] == current["kcal"]                                 # not covered: kept
    assert values["metas"]["sodio"] == {"min": None, "max": 1200.0, "planejar": True}  # replaced, flag kept
    assert values["selos_100g"] == {"sodio": 600.0}
    assert values["perfil_saude"]["verificado"] is False and values["perfil_saude"]["publicacoes"][0]["url"]
    # nothing saved yet -> the default preset is the base
    ops = saude.apply_operations(_profile(), peso_kg=70, permitir_nao_verificado=True, agora="2026-11-11T10:00:00Z")
    metas = ops[0]["args"]["valor"]
    assert set(metas) == set(GOAL_PRESETS[DEFAULT_GOAL_PRESET]) and metas["sodio"]["max"] == 1200.0
    store = MemoryStore()
    assert all(apply_op_once(store, op) for op in ops)
    assert not any(apply_op_once(store, op) for op in ops)  # idempotent
    assert store.state()["config"]["selos_100g"] == {"sodio": 600.0}


def test_verification_needs_links_and_a_person(pasta) -> None:
    with pytest.raises(ValueError, match="sem url"):
        saude.mark_verified("oms_adultos", "Fulana", folder=pasta)
    with pytest.raises(ValueError, match="--por"):
        saude.mark_verified("oms_adultos", "  ", folder=pasta)
    path = pasta / "teste.json"
    path.write_text(json.dumps(_profile(), ensure_ascii=False), encoding="utf-8")
    prof = saude.mark_verified("teste", "Fulana de Tal", folder=pasta, date="2026-11-11")
    assert (prof["verificado"], prof["verificado_por"], prof["verificado_em"]) == (True, "Fulana de Tal", "2026-11-11")
    assert saude.validate_profile(saude.load_profile("teste", pasta)).ok
    assert saude.apply_operations(saude.load_profile("teste", pasta), peso_kg=60)  # no override needed now


def test_new_profile_starts_from_the_template(pasta) -> None:
    path = saude.new_profile("ms_guia", "Ministério da Saúde — guia", "Ministério da Saúde", folder=pasta)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["id"] == "ms_guia" and data["verificado"] is False
    assert saude.validate_profile(data).ok and not saude.validate_profile(data, for_apply=True).ok
    with pytest.raises(ValueError, match="já existe"):
        saude.new_profile("ms_guia", "x", "y", folder=pasta)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def test_saude_cli_end_to_end(pasta, tmp_path, capsys) -> None:
    db = str(tmp_path / "s.db")
    p = ["--pasta", str(pasta)]
    assert cli_main(["saude", "listar", *p]) == 0
    listing = capsys.readouterr().out
    assert "oms_adultos" in listing and "NÃO conferido" in listing
    assert cli_main(["saude", "validar", *p]) == 0
    assert "oms_adultos: ok" in capsys.readouterr().out
    assert cli_main(["saude", "mostrar", "oms_adultos", *p]) == 0
    out = capsys.readouterr().out
    assert "NÃO conferido" in out and "1200" in out
    # unverified: refused unless explicitly allowed
    assert cli_main(["--db", db, "saude", "aplicar", "oms_adultos", *p]) == 1
    assert "não foi conferido" in capsys.readouterr().err
    assert cli_main(["--db", db, "saude", "aplicar", "anvisa_rotulagem_frontal", "--permitir-nao-verificado", "--fracao", "0,5", *p]) == 0
    assert "3 operações" in capsys.readouterr().out
    store = SQLiteStore(db)
    try:
        cfg = store.state()["config"]
    finally:
        store.close()
    assert cfg["selos_100g"]["sodio"] == 600 and cfg["metas"]["sodio"]["max"] == 1000  # 2000 mg x 0.5
    assert cfg["perfil_saude"]["id"] == "anvisa_rotulagem_frontal"
    assert cli_main(["saude", "verificar", "oms_adultos", "--por", "Fulana", *p]) == 1
    assert "sem url" in capsys.readouterr().err
    assert cli_main(["saude", "novo", "meu", "--nome", "Meu", "--autoridade", "Órgão", *p]) == 0
    assert (pasta / "meu.json").exists()
    assert cli_main(["saude", "mostrar", "meu", *p]) == 1  # values still pending
    assert cli_main(["saude", "mostrar", "nao_existe", *p]) == 1


# ---------------------------------------------------------------------------
# per-100 g "alto em" badges
# ---------------------------------------------------------------------------


def test_meal_weight_counts_dry_staples_cooked() -> None:
    ing = {g["id"]: g for g in CAT["ingredientes"]}
    assert ing["arroz_branco"]["g_por_base"] == 2.5 and ing["macarrao_espaguete"]["g_por_base"] == 2.3
    unit_items = [g for g in CAT["ingredientes"] if g["unidade_base"] == "un"]
    assert all(g["g_por_base"] == (float(g.get("peso_un_g") or 0) or 50.0) for g in unit_items)
    assert ing["aveia"]["g_por_base"] == 1.0 and ing["leite_uht"]["g_por_base"] == 1.0  # raw weight
    rice = recipe_weight_g("arroz_branco", CAT)
    assert 100 < rice < 300  # one serving of cooked rice, roughly
    comps = meal_components("bife_acebolado", CAT)
    assert meal_weight_g(comps, CAT) == pytest.approx(sum(recipe_weight_g(c, CAT) for c in comps), abs=0.06)


def test_alto_em_badges_use_the_per_100g_limit() -> None:
    comps = meal_components("bife_acebolado", CAT)
    nut, weight = meal_nutrition(comps, CAT), meal_weight_g(comps, CAT)
    per100 = nut["sodio"] * 100 / weight
    codes = lambda limits: [b["codigo"] for b in nutrition_badges(nut, {}, 2, limits, weight)]
    assert "sodio_alto_em" in codes({"sodio": per100 * 0.99})
    assert "sodio_alto_em" not in codes({"sodio": per100 * 1.01})
    assert codes({"sodio": per100 * 0.99})[-1] == "sodio_alto_em"  # after the goal-based badges
    badge = next(b for b in nutrition_badges(nut, {}, 2, {"sodio": 1}, weight) if b["codigo"] == "sodio_alto_em")
    assert badge["tipo"] == "ruim" and badge["referencia"] == 1.0 and badge["valor"] == pytest.approx(per100, abs=0.06)
    # no limits or no weight -> no per-100 g badges
    assert not [b for b in nutrition_badges(nut, {}, 2, None, weight) if b["codigo"].endswith("_alto_em")]
    assert not [b for b in nutrition_badges(nut, {}, 2, {"sodio": 1}, None) if b["codigo"].endswith("_alto_em")]
