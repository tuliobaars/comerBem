"""Gamification rules (comerbem/conquistas.py) and Python <-> JS parity of the gamification and of
the device-side store split (web/js/core.js: progresso, dividirCesta)."""

from __future__ import annotations

import datetime as dt
import json
import pathlib
import random
import shutil
import subprocess

import pytest

from comerbem.conquistas import (
    CONQUISTAS,
    LIMITE_ENTRADA_DIA,
    META_DIARIA_PADRAO,
    XP_A_TEMPO,
    XP_ENTRADA,
    XP_REFEICAO,
    dia_br,
    household_progress,
    progresso,
)
from comerbem.exemplo import showcase_operations
from comerbem.exporter import client_catalog, client_offers
from comerbem.fixtures import synthetic_store_offers
from comerbem.meals import load_catalog
from comerbem.models import BasketItem
from comerbem.storage import MemoryStore, apply_op_once
from comerbem.stores import split_basket


HARNESS = pathlib.Path(__file__).resolve().parent / "web_harness.js"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node não instalado")
HOJE = "2026-11-11"


def mov(k: int, tipo: str, t: str, a_tempo=None, refeicao=None, valor=None) -> dict:
    return {"id": f"op{k}:{'e' if tipo == 'entrada' else 'b'}", "tipo": tipo, "criado_em": t, "a_tempo": a_tempo,
            "refeicao_id": refeicao, "valor_estimado": valor}


def test_brazil_dates_from_timestamps() -> None:
    assert dia_br("2026-11-11T02:59:00Z") == "2026-11-10"  # 23:59 in Brasília
    assert dia_br("2026-11-11T03:00:00Z") == "2026-11-11"
    assert dia_br("2026-11-11T23:30:00-03:00") == "2026-11-11"
    assert dia_br("2026-11-11") == "2026-11-11" and dia_br("2026-11-11T01:00:00") == "2026-11-11"  # naive: as written
    assert dia_br(None) is None


def test_xp_rules_caps_and_meals() -> None:
    t = f"{HOJE}T15:00:00Z"
    movs = [mov(k, "entrada", t) for k in range(8)]  # 8 items registered: capped at 10 XP
    movs += [mov(10, "consumo", t, a_tempo=True, refeicao="r1", valor=4.5), mov(11, "consumo", t, a_tempo=True, refeicao="r1", valor=1.25),
             mov(12, "consumo", t, a_tempo=False), mov(13, "descarte", t)]
    p = progresso({"movimentos": movs}, HOJE)
    assert p["xp"] == LIMITE_ENTRADA_DIA + 2 * XP_A_TEMPO + XP_REFEICAO == 35
    assert p["xp_hoje"] == 35 and p["meta_hoje"] and p["meta_diaria"] == META_DIARIA_PADRAO
    e = p["estatisticas"]
    assert (e["entradas"], e["refeicoes"], e["a_tempo"], e["consumos"], e["descartes"]) == (8, 1, 2, 3, 1)
    assert e["valor_salvo"] == 5.75 and e["aproveitamento"] == 0.5
    assert 8 * XP_ENTRADA > LIMITE_ENTRADA_DIA


def test_streaks_today_open_and_best_run() -> None:
    day = lambda n: (dt.date.fromisoformat(HOJE) + dt.timedelta(days=n)).isoformat()
    cooked = lambda k, n: mov(k, "consumo", f"{day(n)}T20:00:00Z", a_tempo=True, refeicao=f"r{k}")  # 20 XP = goal
    movs = [cooked(k, n) for k, n in enumerate([-10, -9, -8, -7, -6, -4, -3, -2, -1])]
    p = progresso({"movimentos": movs}, HOJE)
    assert p["sequencia"] == 4 and not p["meta_hoje"]  # today is still open: the streak counts up to yesterday
    assert p["melhor_sequencia"] == 5 and p["dias_na_meta"] == 9
    p2 = progresso({"movimentos": movs + [cooked(99, 0)]}, HOJE)
    assert p2["sequencia"] == 5 and p2["meta_hoje"]
    p3 = progresso({"movimentos": movs}, day(1))  # a missed day breaks it
    assert p3["sequencia"] == 0
    by_id = {c["id"]: c for c in p["conquistas"]}
    assert by_id["embalou"]["ganha"] and by_id["embalou"]["dia"] == day(-8)
    assert not by_id["semana_de_fogo"]["ganha"] and by_id["semana_de_fogo"]["progresso"] == 5
    # the week strip is Monday..Sunday around today
    assert [d["dia"] for d in p["semana"]][0] == "2026-11-09" and p["semana"][2]["hoje"]
    assert len(p["atividade"]) == 126 and p["atividade"][-1]["dia"] == HOJE and len(p["dias"]) == 14


def test_custom_daily_goal_from_config() -> None:
    movs = [mov(1, "consumo", f"{HOJE}T20:00:00Z", a_tempo=True, refeicao="r")]
    assert progresso({"movimentos": movs}, HOJE)["meta_hoje"]
    assert not progresso({"movimentos": movs, "config": {"meta_xp_diaria": 30}}, HOJE)["meta_hoje"]


def test_per_person_attribution_and_household_total() -> None:
    t = f"{HOJE}T15:00:00Z"
    movs = [mov(1, "entrada", t), mov(2, "consumo", t, a_tempo=True, refeicao="ra"), mov(3, "consumo", t, a_tempo=True, refeicao="rb")]
    autoria = [{"op_id": "op1", "usuario_id": "ana"}, {"op_id": "op2", "usuario_id": "ana"}, {"op_id": "op3", "usuario_id": "bia"}]
    estado = {"movimentos": movs}
    ana = progresso(estado, HOJE, usuario="ana", autoria=autoria, membros=2)
    bia = progresso(estado, HOJE, usuario="bia", autoria=autoria, membros=2)
    casa = progresso(estado, HOJE, membros=2)
    assert (ana["xp"], bia["xp"], casa["xp"]) == (22, 20, 42)
    assert next(c for c in ana["conquistas"] if c["id"] == "em_familia")["ganha"]
    assert progresso(estado, HOJE, usuario="chen", autoria=autoria)["xp"] == 0


def test_example_household_has_a_month_of_history() -> None:
    store = MemoryStore()
    for op in showcase_operations(HOJE):
        apply_op_once(store, op)
    p = household_progress(store, HOJE)["eu"]
    assert p["sequencia"] >= 7 and p["ganhas"] >= 8 and p["nivel"]["indice"] >= 3
    assert 0 < p["estatisticas"]["descartes"] < p["estatisticas"]["a_tempo"]


def test_achievement_list_is_consistent() -> None:
    ids = [c[0] for c in CONQUISTAS]
    assert len(ids) == len(set(ids)) == 15
    p = progresso({"movimentos": []}, HOJE)
    assert p["ganhas"] == 0 and p["xp"] == 0 and p["estatisticas"]["aproveitamento"] is None


# ---------------------------------------------------------------------------
# Python <-> JS parity (Node harness)
# ---------------------------------------------------------------------------


def _random_state(rng: random.Random, hoje: str) -> tuple[dict, list]:
    base = dt.date.fromisoformat(hoje)
    movs = []
    for k in range(rng.randint(0, 120)):
        d = base - dt.timedelta(days=rng.randint(-1, 60))
        fmt = rng.choice(["Z", "+00:00", "-03:00", "date", "naive"])
        hh = rng.randint(0, 23)
        t = {"Z": f"{d}T{hh:02d}:{rng.randint(0, 59):02d}:00Z", "+00:00": f"{d}T{hh:02d}:15:00.250+00:00",
             "-03:00": f"{d}T{hh:02d}:45:00-03:00", "date": str(d), "naive": f"{d}T{hh:02d}:00:00"}[fmt]
        tipo = rng.choice(["entrada", "entrada", "consumo", "consumo", "consumo", "descarte", "ajuste"])
        movs.append(mov(k, tipo, t, a_tempo=rng.choice([True, False, None]) if tipo == "consumo" else None,
                        refeicao=rng.choice([None, None, f"r{rng.randint(0, 15)}"]) if tipo == "consumo" else None,
                        valor=rng.choice([None, round(rng.uniform(0.5, 30), 2)])))
    autoria = [{"op_id": f"op{k}", "usuario_id": rng.choice(["ana", "bia"])} for k in range(len(movs)) if rng.random() < 0.8]
    config = {"meta_xp_diaria": rng.choice([None, 10, 20, 30])}
    if rng.random() < 0.5:  # editable rules (valid and invalid values), household and personal goals
        config["gamificacao"] = {"meta_diaria": rng.choice([None, 5, 25, "40", 0, True, 2.7, "x"]),
                                 "xp": {k: rng.choice([None, 0, 3, 12, "9", -1, 1001, 4.9, False])
                                        for k in ("refeicao", "a_tempo", "entrada", "limite_entrada_dia") if rng.random() < 0.7}}
        config["gamificacao:ana"] = rng.choice([{"meta_diaria": 35}, {"meta_diaria": "abc"}, [], None, {"meta_diaria": 15.2}])
    return {"movimentos": movs, "config": config}, autoria


@needs_node
def test_js_and_python_agree_on_progress_and_store_split(tmp_path) -> None:
    rng = random.Random(20261111)
    cases = []
    for _ in range(120):
        hoje = (dt.date(2026, 11, 11) + dt.timedelta(days=rng.randint(0, 400))).isoformat()
        estado, autoria = _random_state(rng, hoje)
        opts = rng.choice([{}, {"usuario": "ana", "autoria": autoria}, {"usuario": "bia", "autoria": autoria, "membros": 2}, {"membros": 3}])
        cases.append({"estado": estado, "hoje": hoje, "opcoes": opts})
    cat = load_catalog()
    offers = synthetic_store_offers()
    ids = sorted({o.ingrediente_id for o in offers})
    units = {g["id"]: g["unidade_base"] for g in cat["ingredientes"]}
    splits = []
    for _ in range(50):
        items = [{"ingrediente_id": g, "quantidade": rng.choice([1, 100, 250, 999, 1000, 2500, 6, 12]), "unidade": units[g]}
                 for g in (rng.choice(ids + ["sal", "arroz_branco"]) for _ in range(rng.randint(1, 14)))]
        splits.append({"itens": items, "max_lojas": rng.randint(1, 4), "custo_viagem": rng.choice([0, 2.5, 6, 15, 40])})
    payload = {"progresso": [{"estado": c["estado"], "hoje": c["hoje"], "opcoes": c["opcoes"]} for c in cases],
               "catalogo": client_catalog(cat), "ofertas": client_offers(offers), "dividir": splits}
    path = tmp_path / "core.json"
    path.write_text(json.dumps(payload, default=str), encoding="utf-8")
    res = subprocess.run([NODE, str(HARNESS), "core", str(path)], capture_output=True, text=True, timeout=300)
    assert res.returncode == 0, res.stderr[-3000:]
    out = json.loads(res.stdout)

    for case, js in zip(cases, out["progresso"]):
        o = case["opcoes"]
        py = progresso(case["estado"], case["hoje"], usuario=o.get("usuario"), autoria=o.get("autoria"), membros=o.get("membros", 1))
        assert js == json.loads(json.dumps(py)), case["hoje"]

    def key(plan: dict) -> dict:
        fields = ("total_itens", "custo_viagens", "total", "itens_pedidos", "itens_cobertos", "itens_faltando",
                  "melhor_loja_unica", "total_loja_unica", "faltando_loja_unica", "economia_vs_loja_unica", "combinacoes_avaliadas")
        lojas = [(l["loja"], l["subtotal"], l["total"], [(s["secao"], [(i["ingrediente_id"], i["packs_needed"], i["pack_cost"],
                  i["offer"]["embalagem"], i["offer"]["preco"], i["proportional_cost"], i["price_per_display_unit"], i["display_unit"],
                  i["requested_base_qty"]) for i in s["itens"]]) for s in l["secoes"]]) for l in plan["lojas"]]
        return json.loads(json.dumps({**{k: plan[k] for k in fields}, "lojas": lojas}))

    for case, js in zip(splits, out["dividir"]):
        py = split_basket([BasketItem(**it) for it in case["itens"]], offers, cat,
                          max_stores=case["max_lojas"], trip_cost_brl=case["custo_viagem"]).to_dict()
        assert "erro" not in js, js
        assert key(js) == key(py), case


@needs_node
def test_js_reference_matches_the_v1_golden_fixtures() -> None:
    """The web app's core.js/loja.js still produce the v1 golden results (same files the Python tests use)."""
    fixtures = pathlib.Path(__file__).resolve().parent / "fixtures"
    res = subprocess.run([NODE, str(HARNESS), "golden", str(fixtures)], capture_output=True, text=True, timeout=120)
    assert res.returncode == 0, res.stderr[-3000:]
    out = json.loads(res.stdout)
    gold = {n: json.loads((fixtures / f"golden_{n}.json").read_text(encoding="utf-8"))
            for n in ("datas", "codigos", "sync", "operacoes", "planner")}
    for case, js in zip(gold["datas"]["casos"], out["datas"]):
        assert (js["validade"], js["fabricacao"], js["pesagem"]) == (case["validade"], case["fabricacao"], case["pesagem"]), case["id"]
        if case.get("conf_min") is not None:
            assert case["conf_min"] <= js["confianca"] <= case["conf_max"], case["id"]
    for case, js in zip(gold["datas"]["votacao"], out["votacao"]):
        assert js["validade"] == case["validade"] and bool(js.get("conflito")) is bool(case["conflito"])
        assert case["conf_min"] <= js["confianca"] <= case["conf_max"]
    K = gold["codigos"]
    assert out["ean"] == [c["valido"] for c in K["ean"]]
    for case, js in zip(K["balanca"], out["balanca"]):
        assert (js or {}).get("plu") == case["plu"] and (js or {}).get("precoTotal") == case["precoTotal"]
    for case, js in zip(K["nfce"], out["nfce"]):
        assert js["valida"] is case["valida"] and all(js[k] == case[k] for k in ("uf", "numero") if case.get(k) is not None)
    for case, js in zip(K["balanca_texto"], out["balanca_texto"]):
        assert (js["pesoKg"], js["precoKg"], js["total"], js["consistente"], js["gtins"]) == (
            case["peso_kg"], case["preco_kg"], case["total"], case["consistente"], case["gtins"])
    assert out["fnv1a"] == [v["fnv1a"] for v in gold["sync"]["vetores"]]
    for case, js in zip(gold["sync"]["casos"], out["sync"]):
        assert all(js[k] == ids for k, ids in case["esperado"].items()), case["nome"]
    exp = gold["operacoes"]["esperado"]
    for table in ("lotes", "movimentos", "compras"):
        assert len(out["ops"][table]) == len(exp[table])
        for got, want in zip(out["ops"][table], exp[table]):
            assert {k: got.get(k) for k in want} == want, table
    assert out["erros"] == [gold["operacoes"]["erros"]["lote_inexistente"], gold["operacoes"]["erros"]["descarte_sem_motivo"]]
    P = gold["planner"]["esperado"]
    assert all(out["planner"]["validade_efetiva"][k] == v for k, v in P["validade_efetiva"].items())
    assert [p["receita"] for p in out["planner"]["resultado"]["plano"]] == P["plano"] and out["planner"]["resultado"]["compras"] == P["compras"]
