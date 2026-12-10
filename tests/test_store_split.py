"""Store-splitting shopping list: exactness, 1-store equivalence, 2-store savings, trip-cost collapse."""

from __future__ import annotations

import itertools
import json
import random
import threading
import urllib.error
import urllib.request

import pytest

from comerbem.cli import main as cli_main
from comerbem.fixtures import synthetic_default_basket, synthetic_store_offers
from comerbem.meals import load_catalog
from comerbem.models import BasketItem as B
from comerbem.models import StoreOffer
from comerbem.normalize import convert_to_base
from comerbem.server import create_server
from comerbem.storage import MemoryStore, apply_op_once, dispatch_message
from comerbem.stores import compare_basket, split_basket

CAT = load_catalog()
OFFERS = synthetic_store_offers()
STAPLES = [B("arroz_branco", 5, "kg"), B("feijao_carioca", 2, "kg"), B("oleo_soja", 900, "ml"),
           B("leite_uht", 6, "l"), B("macarrao_espaguete", 1, "kg")]
PRODUCE = [B("tomate", 1, "kg"), B("batata", 2, "kg"), B("cebola", 1, "kg"), B("alface", 300, "g"),
           B("banana_prata", 1, "kg"), B("cenoura", 500, "g")]
MIXED = STAPLES + PRODUCE
PRICED = sorted({o.ingrediente_id for o in OFFERS})


def _random_basket(rng: random.Random, n: int) -> list[B]:
    units = {g["id"]: g["unidade_base"] for g in CAT["ingredientes"]}
    return [B(i, rng.choice([1, 2, 3]) * (500 if units[i] in ("g", "ml") else 6), units[i]) for i in rng.sample(PRICED, n)]


def _brute_force(basket: list[B], offers: list[StoreOffer], max_stores: int, trip: float) -> tuple[int, float]:
    """Every item -> store assignment (incl. 'not bought'): (missing, min total)."""
    plan1 = split_basket(basket, offers, CAT, max_stores=len({o.loja for o in offers}))  # for pack costs per store
    stores = sorted({o.loja for o in offers})
    cost: dict[tuple[str, str], float] = {}
    for s in stores:
        p = split_basket(basket, [o for o in offers if o.loja == s], CAT, max_stores=1)
        for sl in p.lojas:
            for line in sl.linhas:
                cost[(s, line.ingrediente_id)] = line.pack_cost
    ids = list(dict.fromkeys(b.ingrediente_id for b in basket))
    best = None
    for assign in itertools.product(stores + [None], repeat=len(ids)):
        if any(a is not None and (a, i) not in cost for a, i in zip(assign, ids)):
            continue
        used = {a for a in assign if a}
        if len(used) > max_stores:
            continue
        missing = sum(1 for a in assign if a is None)
        total = round(sum(cost[(a, i)] for a, i in zip(assign, ids) if a) + trip * len(used), 2)
        if best is None or (missing, total) < best:
            best = (missing, total)
    assert plan1.itens_pedidos == len(ids)
    return best


@pytest.mark.parametrize("basket", [synthetic_default_basket(), MIXED, STAPLES, PRODUCE], ids=["padrao", "misto", "secos", "hortifruti"])
@pytest.mark.parametrize("trip", [0.0, 7.5])
def test_one_store_split_equals_cheapest_single_store(basket, trip) -> None:
    report = compare_basket(basket, OFFERS, CAT)
    plan = split_basket(basket, OFFERS, CAT, max_stores=1, trip_cost_brl=trip)
    assert [s.loja for s in plan.lojas] == [report.cheapest_store]
    assert plan.total_itens == pytest.approx(report.cheapest_total)
    assert plan.total == pytest.approx(report.cheapest_total + trip)
    assert plan.melhor_loja_unica == report.cheapest_store
    assert plan.economia_vs_loja_unica == 0.0
    assert plan.combinacoes_avaliadas == 4


def test_two_stores_save_on_staples_plus_produce() -> None:
    single = compare_basket(MIXED, OFFERS, CAT)
    plan = split_basket(MIXED, OFFERS, CAT, max_stores=2, trip_cost_brl=0)
    assert {s.loja for s in plan.lojas} == {"Atacado Sul", "Feira Exemplo"}
    by_store = {s.loja: {line.ingrediente_id for line in s.linhas} for s in plan.lojas}
    assert by_store["Feira Exemplo"] == {b.ingrediente_id for b in PRODUCE}
    assert by_store["Atacado Sul"] == {b.ingrediente_id for b in STAPLES}
    assert plan.total < single.cheapest_total
    assert plan.economia_vs_loja_unica == pytest.approx(single.cheapest_total - plan.total)
    assert plan.economia_vs_loja_unica > 5
    # section-grouped sub-lists in aisle order
    feira = next(s for s in plan.lojas if s.loja == "Feira Exemplo")
    assert [sec["secao"] for sec in feira.secoes] == ["Hortifrúti"]
    order = {c["secao_mercado"]: c["ordem"] for c in CAT["categorias"]}
    for sl in plan.lojas:
        ranks = [order[sec["secao"]] for sec in sl.secoes]
        assert ranks == sorted(ranks)
        assert sum(len(sec["itens"]) for sec in sl.secoes) == len(sl.linhas)
    assert plan.itens_cobertos == plan.itens_pedidos == len(MIXED) and plan.itens_faltando == []


def test_trip_cost_collapses_split_to_one_store() -> None:
    saving = split_basket(MIXED, OFFERS, CAT, max_stores=2).economia_vs_loja_unica
    below = split_basket(MIXED, OFFERS, CAT, max_stores=2, trip_cost_brl=saving - 0.01)
    above = split_basket(MIXED, OFFERS, CAT, max_stores=2, trip_cost_brl=saving + 0.01)
    assert len(below.lojas) == 2 and below.economia_vs_loja_unica == pytest.approx(0.01, abs=0.005)
    assert len(above.lojas) == 1 and above.economia_vs_loja_unica == 0.0
    assert above.lojas[0].loja == compare_basket(MIXED, OFFERS, CAT).cheapest_store
    # monotone in the trip cost: total never falls, number of stores never rises
    previous = None
    for trip in [0, 1, 2.5, 4, 5.5, saving, 8, 20]:
        plan = split_basket(MIXED, OFFERS, CAT, max_stores=3, trip_cost_brl=trip)
        if previous is not None:
            assert plan.total >= previous.total - 1e-9
            assert len(plan.lojas) <= len(previous.lojas)
        previous = plan


def test_split_is_exactly_optimal_against_brute_force() -> None:
    rng = random.Random(3)
    for _ in range(12):
        basket = _random_basket(rng, rng.randint(2, 5))
        for max_stores in (1, 2, 3):
            trip = rng.choice([0.0, 1.5, 4.0])
            plan = split_basket(basket, OFFERS, CAT, max_stores=max_stores, trip_cost_brl=trip)
            assert (len(plan.itens_faltando), plan.total) == _brute_force(basket, OFFERS, max_stores, trip)
            assert len(plan.lojas) <= max_stores


def test_more_stores_never_cost_more_and_large_max_is_fine() -> None:
    totals = [split_basket(MIXED, OFFERS, CAT, max_stores=k).total for k in (1, 2, 3, 4, 10)]
    assert totals == sorted(totals, reverse=True)
    assert split_basket(MIXED, OFFERS, CAT, max_stores=10).combinacoes_avaliadas == 15  # all subsets of 4 stores


def test_partial_coverage_is_reported_not_compared() -> None:
    offers = [
        StoreOffer("a1", "Loja A", "arroz_branco", "Arroz", "1 kg", 1.0, "kg", 5.0),
        StoreOffer("b1", "Loja B", "tomate", "Tomate", "1 kg", 1.0, "kg", 6.0),
        StoreOffer("b2", "Loja B", "arroz_branco", "Arroz", "1 kg", 1.0, "kg", 7.0),
    ]
    basket = [B("arroz_branco", 1, "kg"), B("tomate", 1, "kg"), B("pinhao", 500, "g")]
    plan = split_basket(basket, offers, CAT, max_stores=2)
    assert plan.itens_faltando == ["pinhao"] and plan.itens_cobertos == 2
    assert {s.loja: [l.ingrediente_id for l in s.linhas] for s in plan.lojas} == {"Loja A": ["arroz_branco"], "Loja B": ["tomate"]}
    assert plan.melhor_loja_unica == "Loja B" and plan.faltando_loja_unica == ["pinhao"]
    assert plan.economia_vs_loja_unica == pytest.approx(13.0 - 11.0)
    only_a = split_basket([B("arroz_branco", 1, "kg"), B("tomate", 1, "kg")], offers[:1], CAT, max_stores=2)
    assert only_a.itens_faltando == ["tomate"]


def test_duplicates_are_merged_and_inputs_validated() -> None:
    plan = split_basket([B("arroz_branco", 1, "kg"), B("arroz_branco", 4000, "g")], OFFERS, CAT, max_stores=2)
    assert plan.itens_pedidos == 1
    assert plan.lojas[0].linhas[0].requested_base_qty == pytest.approx(convert_to_base(5, "kg", "arroz_branco", CAT))
    for kwargs, exc in [({"max_stores": 0}, ValueError), ({"trip_cost_brl": -1}, ValueError)]:
        with pytest.raises(exc):
            split_basket(MIXED, OFFERS, CAT, **kwargs)
    with pytest.raises(KeyError):
        split_basket([B("nao_existe", 1, "kg")], OFFERS, CAT)
    json.dumps(plan.to_dict())


def _shopping_list_store() -> MemoryStore:
    store = MemoryStore()
    items = [("c1", "arroz_branco", 5000, "g"), ("c2", "tomate", 1000, "g"), ("c3", "batata", None, None),
             ("c4", None, None, None), ("c5", "feijao_carioca", 2000, "g")]
    for k, (cid, ing, q, u) in enumerate(items):
        apply_op_once(store, {"id": f"op{k}", "op": "compras.salvar", "t": "2026-11-11T12:00:00Z",
                              "args": {"item": {"id": cid, "ingrediente_id": ing, "descricao": f"item {cid}", "quantidade": q, "unidade": u}}})
    apply_op_once(store, {"id": "op9", "op": "compras.marcar", "t": "2026-11-11T12:00:00Z", "args": {"id": "c5", "comprado": True}})
    return store


def test_dispatcher_splits_the_pending_shopping_list() -> None:
    store = _shopping_list_store()
    res = dispatch_message(store, {"op": "lojas.dividir", "args": {"max_stores": 2, "trip_cost_brl": 0}}, catalog=CAT)["resultado"]
    assert res["itens_pedidos"] == 3  # c4 has no ingredient, c5 already bought
    assert res["ignorados"] == ["item c4"]
    batata = [i for s in res["lojas"] for sec in s["secoes"] for i in sec["itens"] if i["ingrediente_id"] == "batata"][0]
    assert batata["packs_needed"] == 1  # no quantity -> one pack


def test_cli_compare_split_and_split_list(tmp_path, capsys) -> None:
    db = str(tmp_path / "s.db")
    items = sum((["--item", f"{b.ingrediente_id}:{b.quantidade}:{b.unidade}"] for b in MIXED), [])
    assert cli_main(["--db", db, "compare", "--split", "--json", *items]) == 0
    data = json.loads(capsys.readouterr().out)
    assert {s["loja"] for s in data["lojas"]} == {"Atacado Sul", "Feira Exemplo"} and data["economia_vs_loja_unica"] > 0
    assert cli_main(["--db", db, "compare", "--split", "--max-lojas", "2", "--custo-viagem", "20", *items]) == 0
    out = capsys.readouterr().out
    assert "Uma loja só já é o melhor: Atacado Sul" in out
    assert cli_main(["--db", db, "split-list"]) == 1  # empty shopping list
    assert "Lista de compras vazia" in capsys.readouterr().err
    assert cli_main(["--db", db, "seed-demo", "--hoje", "2026-11-11"]) == 0
    capsys.readouterr()
    assert cli_main(["--db", db, "--lang", "en", "split-list", "--max-lojas", "3"]) == 0
    out = capsys.readouterr().out
    assert "Best split across up to 3 store(s)" in out and "[Hortifrúti]" in out and "Total R$" in out
    assert cli_main(["--db", db, "compare", "--split", "--max-lojas", "0"]) == 1


def test_http_split_endpoint(tmp_path) -> None:
    srv = create_server(db_path=tmp_path / "h.db", host="127.0.0.1", port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"

    def _post(payload: dict) -> tuple[int, dict]:
        req = urllib.request.Request(f"{base}/api/stores/split", data=json.dumps(payload).encode(), method="POST",
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())

    try:
        itens = [{"ingrediente_id": b.ingrediente_id, "quantidade": b.quantidade, "unidade": b.unidade} for b in MIXED]
        status, body = _post({"itens": itens, "max_stores": 2, "trip_cost_brl": 0})
        assert status == 200 and len(body["divisao"]["lojas"]) == 2
        status, body = _post({"itens": itens, "max_lojas": 2, "custo_viagem": "50,00"})
        assert status == 200 and len(body["divisao"]["lojas"]) == 1
        for bad in ({"itens": itens, "max_stores": 0}, {}, {"itens": "x"}, {"itens": itens, "trip_cost_brl": "caro"}):
            status, err = _post(bad)
            assert status == 400 and err["ok"] is False
    finally:
        srv.shutdown()
        srv.server_close()
        srv.store.close()
