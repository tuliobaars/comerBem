"""Receipt & pantry free-text parser: parsing, matching, quantities, dates, ops, CLI and HTTP API."""

from __future__ import annotations

import datetime as dt
import json
import pathlib
import threading
import urllib.error
import urllib.request

import pytest

from comerbem.cli import main as cli_main
from comerbem.meals import load_catalog
from comerbem.receipts import (
    apply_adjustments,
    build_lot_operations,
    detect_mode,
    import_receipt_text,
    is_importable,
    parse_receipt_text,
    preview_receipt,
    receipt_request_kwargs,
    resolve_date_expression,
)
from comerbem.server import create_server
from comerbem.storage import MemoryStore, SQLiteStore, dispatch_message

FIXTURES = pathlib.Path(__file__).resolve().parent / "fixtures"
CUPOM = (FIXTURES / "recibos" / "cupom_supermercado.txt").read_text(encoding="utf-8")
DESPENSA = (FIXTURES / "recibos" / "despensa.txt").read_text(encoding="utf-8")
NFCE_HTML = (FIXTURES / "nfce" / "sintetica_layout_comum.html").read_text(encoding="utf-8")
HOJE = "2026-11-11"  # a Wednesday
T = "2026-11-11T15:00:00Z"


@pytest.fixture(scope="module")
def cupom():
    return parse_receipt_text(CUPOM, today=HOJE)


@pytest.fixture(scope="module")
def despensa():
    return parse_receipt_text(DESPENSA, today=HOJE)


def _by_key(result):
    return {item.chave: item for item in result.itens}


def _one(text: str, **kwargs):
    result = parse_receipt_text(text, today=HOJE, **kwargs)
    assert len(result.itens) == 1, [i.texto for i in result.itens]
    return result.itens[0]


# ---------------------------------------------------------------------------
# Supermarket slip
# ---------------------------------------------------------------------------


def test_supermarket_slip_header_total_and_purchase_date(cupom) -> None:
    assert cupom.modo == "recibo"
    assert cupom.emitente == "SUPERMERCADO EXEMPLO LTDA"
    assert cupom.data_compra == "2026-11-10"  # from "EMISSAO:", not today
    assert cupom.referencia == HOJE
    # "VALOR A PAGAR" wins over "VALOR TOTAL"; net item sum (incl. discount) reconciles
    assert cupom.total_declarado == pytest.approx(188.74)
    assert cupom.total_itens == pytest.approx(188.74)
    assert cupom.conferencia == "ok"
    resumo = cupom.resumo()
    assert resumo["itens"] == 13
    assert resumo["importaveis"] == 10
    assert resumo["por_status"] == {
        "cancelado": 1, "nao_alimento": 1, "nao_reconhecido": 1, "pronto": 10,
    }


@pytest.mark.parametrize(
    ("chave", "ingrediente", "quantidade", "local", "preco"),
    [
        ("7", "arroz_branco", 5000, "despensa", 22.90),
        ("8", "molho_tomate", 1020, "despensa", 8.97),  # 3 x 340G
        ("9", "banana_prata", 1235, "fruteira", 7.40),  # two-line weighed item
        ("11", "leite_uht", 12000, "despensa", 57.48),  # 12 x 1L
        ("12", "ovo", 24, "geladeira", 19.80),  # 2 trays "C/12"
        ("13", "peito_frango", 850, "geladeira", 14.57),  # abbreviations + item discount
        ("17", "queijo_mucarela", 150, "geladeira", 8.90),
        ("18", "feijao_preto", 2000, "despensa", 17.20),  # "FEIJAO PTO"
        ("19", "alface", 300, "geladeira", 3.49),  # 1 UN -> 1 pé (catalog conversion)
        ("20", "tomate", 850, "fruteira", 6.79),
    ],
)
def test_supermarket_slip_items(cupom, chave, ingrediente, quantidade, local, preco) -> None:
    item = _by_key(cupom)[chave]
    assert item.status == "pronto", item.avisos
    assert item.ingrediente_id == ingrediente
    assert item.quantidade_base == pytest.approx(quantidade)
    assert item.local == local and item.local_origem == "catalogo"
    assert item.preco_liquido == pytest.approx(preco)
    assert item.validade is None and item.validade_origem == "estimada"
    assert item.validade_estimada is not None  # catalog default from purchase date


def test_supermarket_slip_codes_seq_and_descriptions(cupom) -> None:
    items = _by_key(cupom)
    arroz = items["7"]
    assert arroz.seq == 1
    assert arroz.gtin == "7891000000014"
    assert arroz.descricao == "ARROZ TIPO 1 5KG"
    assert arroz.contagem == 1 and arroz.embalagem is not None
    assert arroz.preco_unitario == pytest.approx(22.90)
    banana = items["9"]
    assert banana.medida == pytest.approx(1.235) and banana.medida_unidade == "kg"
    assert banana.quantidade_origem == "medida"
    assert "1,235 KG" in banana.texto  # merged continuation line
    assert items["13"].gtin is None and items["13"].seq == 6
    assert items["11"].embalagens == 12


def test_supermarket_slip_discount_cancel_nonfood_unmatched(cupom) -> None:
    items = _by_key(cupom)
    frango = items["13"]
    assert frango.desconto == pytest.approx(1.50)
    assert frango.preco_total == pytest.approx(16.07)
    assert any("desconto" in note for note in frango.observacoes)
    # Footer "DESCONTO R$ 1,50" is a summary, not applied to the last item again
    assert items["20"].desconto == 0.0
    assert items["21"].status == "cancelado"
    assert items["16"].status == "nao_alimento"
    assert items["15"].status == "nao_reconhecido" and items["15"].ingrediente_id is None
    assert items["15"].preco_total == pytest.approx(20.94)
    for key in ("15", "16", "21"):
        assert not is_importable(items[key], incluir_incertos=True)


def test_supermarket_slip_noise_lines_are_classified(cupom) -> None:
    motivos = {line.linha: line.motivo for line in cupom.ignoradas}
    assert motivos[1] == "emitente"
    assert motivos[2] == "fiscal"  # CNPJ
    assert motivos[3] == "endereco"
    assert motivos[4] == "fiscal"
    assert motivos[5] == "separador"
    assert motivos[6] == "cabecalho"
    assert motivos[14] == "desconto"
    assert motivos[22] == "cancelamento"
    assert motivos[24] == "total"  # QTD. TOTAL DE ITENS
    assert motivos[26] == "desconto_total"
    assert motivos[28] == "pagamento"  # CARTAO DE DEBITO
    assert motivos[29] == "pagamento"  # TROCO
    assert motivos[30] == "fiscal"  # Tributos ... 12.741
    assert motivos[33] == "mensagem"
    item_lines = {item.linha for item in cupom.itens}
    assert not item_lines & set(motivos)  # no line is both an item and noise


def test_receipt_alternative_layouts_and_thousands_separator() -> None:
    text = (
        "ATACADO SUL S/A\n"
        "CUPOM FISCAL\n"
        "1 ARROZ BRANCO T1 5KG 1 UN 24,50 24,50 T1\n"
        "2 AZEITE EXTRA VIRGEM 500ML 2 UN 29,90 59,80\n"
        "3 FEIJAO CARIOCA 1KG\n"
        "2 UN X 8,20 16,40\n"
        "OLEO SOJA 900ML 6 X 6,90 41,40 F1\n"
        "QUEIJO PARMESAO 1KG 1.234,56\n"
        "DESC. -0,70\n"
        "TOTAL 1.375,96\n"
    )
    result = parse_receipt_text(text, today=HOJE)
    items = _by_key(result)
    assert result.emitente == "ATACADO SUL S/A"
    assert items["3"].descricao == "ARROZ BRANCO T1 5KG" and items["3"].seq == 1
    assert items["4"].quantidade_base == pytest.approx(1000) and items["4"].preco_total == pytest.approx(59.80)
    assert items["5"].quantidade_base == pytest.approx(2000)  # two-line
    assert items["7"].quantidade_base == pytest.approx(5400)  # 6 x 900ML, tax code stripped
    assert items["8"].preco_total == pytest.approx(1234.56)
    assert items["8"].desconto == pytest.approx(0.70)  # "DESC." right after the item
    assert result.total_declarado == pytest.approx(1375.96)
    assert result.conferencia == "ok"


def test_nfce_html_and_browser_copied_nfce_text() -> None:
    html = parse_receipt_text(NFCE_HTML, today=HOJE)
    assert html.modo == "recibo"
    assert html.emitente == "MERCADO NORTE ALIMENTOS LTDA"
    got = {(i.ingrediente_id, i.quantidade_base, i.preco_total) for i in html.itens}
    assert got == {("panceta", 482, 14.89), ("molho_tomate", 480, 8.98), ("pinhao", 500, 9.00)}

    copied = (
        "MERCADO NORTE ALIMENTOS LTDA\n"
        "PANCETA CORTE SUL KG TEMPERADA\n"
        "(Código: 65840 )\n"
        "Qtde.:0,482 UN: KG Vl. Unit.: 30,90\n"
        "Vl. Total\n"
        "14,89\n"
        "MOLHO TOMATE CAMPO BOM TRAD SACHE 240G\n"
        "(Código: 7896102503814 )\n"
        "Qtde.:2 UN: UN Vl. Unit.: 4,49\n"
        "Vl. Total\n"
        "8,98\n"
        "Valor a pagar R$: 23,87\n"
    )
    text = parse_receipt_text(copied, today=HOJE)
    assert [i.ingrediente_id for i in text.itens] == ["panceta", "molho_tomate"]
    assert text.itens[0].quantidade_base == pytest.approx(482)
    assert text.itens[1].gtin == "7896102503814"
    assert text.itens[1].descricao == "MOLHO TOMATE CAMPO BOM TRAD SACHE 240G"
    assert text.conferencia == "ok"


def test_price_mismatch_is_flagged_for_review() -> None:
    item = _one("ARROZ TIPO 1 5KG 2 UN X 22,90 99,99\nTOTAL 99,99")
    assert item.status == "revisar"
    assert any("difere" in note for note in item.avisos)


# ---------------------------------------------------------------------------
# Pantry notes
# ---------------------------------------------------------------------------


def test_pantry_note_structure(despensa) -> None:
    assert despensa.modo == "despensa"
    assert despensa.data_compra == HOJE
    assert despensa.total_declarado is None and despensa.conferencia == "sem_total"
    motivos = {line.linha: line.motivo for line in despensa.ignoradas}
    assert motivos == {1: "titulo", 2: "secao", 11: "secao", 24: "separador"}
    assert {"9.1", "9.2", "9.3"} <= set(_by_key(despensa))  # ';' and ',' split items


@pytest.mark.parametrize(
    ("chave", "ingrediente", "quantidade", "local", "status"),
    [
        ("3", "macarrao_espaguete", 1000, "geladeira", "revisar"),  # generic "macarrão"
        ("4", "leite_uht", 3000, "geladeira", "revisar"),  # generic "leite", 3x1L
        ("5", "ovo", 6, "geladeira", "pronto"),  # meia dúzia
        ("6", "queijo_mucarela", 200, "geladeira", "pronto"),
        ("7", "iogurte_natural", 170, "geladeira", "pronto"),
        ("8", "alface", 300, "geladeira", "pronto"),  # 1 pé
        ("9.1", "tomate", 480, "geladeira", "pronto"),  # 4 un x 120 g
        ("9.2", "cebola", 450, "geladeira", "pronto"),  # 3 x 150 g
        ("9.3", "alho", 100, "geladeira", "pronto"),  # 2 cabeças
        ("13", "frango_inteiro", 1500, "freezer", "revisar"),  # generic "frango", 1,5kg
        ("14", "carne_moida", 500, "freezer", "pronto"),  # "meio kg" mid-line
        ("16", "arroz_branco", 5000, "despensa", "pronto"),  # blank line closed Freezer
        ("17", "feijao_carioca", 1000, "despensa", "pronto"),
        ("18", "pinhao", 500, "geladeira", "pronto"),  # "1/2 kg"
        ("20", "leite_condensado", 790, "despensa", "pronto"),  # 2 latas x 395 g
        ("21", "manteiga", 200, "geladeira", "revisar"),  # no quantity -> 1 tablete
        ("22", "banana_prata", 540, "fruteira", "pronto"),  # 6 x 90 g
    ],
)
def test_pantry_note_items(despensa, chave, ingrediente, quantidade, local, status) -> None:
    item = _by_key(despensa)[chave]
    assert item.ingrediente_id == ingrediente
    assert item.quantidade_base == pytest.approx(quantidade)
    assert item.local == local
    assert item.status == status, item.avisos


def test_pantry_note_expiry_opened_price_and_sections(despensa) -> None:
    items = _by_key(despensa)
    assert items["4"].validade == "2026-11-20" and items["4"].validade_origem == "usuario"
    assert items["4"].validade_trecho == "val 20/11"
    assert items["6"].aberto_em == "2026-11-10"  # "aberto ontem"
    assert items["6"].validade_estimada == "2026-11-15"  # opened + 5 days
    assert items["7"].validade == "2026-11-12"  # "vence amanhã"
    assert items["13"].validade == "2027-01-15"
    assert items["13"].local_origem == "secao"
    assert items["14"].preco_total == pytest.approx(22.90)
    assert items["14"].validade == "2027-02-09"  # freezer estimate: +90 days for meat
    assert items["14"].validade_origem == "estimada"
    assert items["17"].local_origem == "texto"  # "- despensa"
    assert items["21"].validade == "2026-11-13"  # "manteiga, vence sexta" merged
    assert items["21"].texto == "manteiga, vence sexta"
    assert items["3"].descricao == "macarrão 500g"
    assert items["5"].descricao == "ovos"


def test_pantry_unmatched_and_uncertain_lines(despensa) -> None:
    items = _by_key(despensa)
    unknown = items["19"]
    assert unknown.status == "nao_reconhecido" and unknown.ingrediente_id is None
    vague = items["23"]  # bare "carne": many cuts -> suggestions, not imported
    assert vague.status == "incerto"
    assert vague.confianca == "baixa"
    assert vague.quantidade_base == pytest.approx(1000)
    assert {alt.id for alt in vague.alternativas} & {"carne_moida", "carne_de_sol", "carne_seca"}
    assert not is_importable(vague)
    assert is_importable(vague, incluir_incertos=True)
    assert despensa.resumo()["importaveis"] == 17


@pytest.mark.parametrize(
    ("text", "ingrediente", "quantidade", "embalagens"),
    [
        ("leite 3x1L", "leite_uht", 3000, 3),
        ("2x leite 1L", "leite_uht", 2000, 2),
        ("leite 1L x3", "leite_uht", 3000, 3),
        ("2 pacotes de macarrão espaguete 500g", "macarrao_espaguete", 1000, 2),
        ("iogurte natural 6x170g", "iogurte_natural", 1020, 6),
        ("arroz 5kg (2)", "arroz_branco", 10000, 2),
        ("ovos c/ 30", "ovo", 30, 1),
        ("1 dz ovos", "ovo", 12, None),
        ("uma dúzia de ovos", "ovo", 12, None),
        ("6 ovos", "ovo", 6, None),
        ("ovos 12", "ovo", 12, None),
        ("óleo de soja 900ml", "oleo_soja", 900, 1),
        ("frango 1,5kg", "frango_inteiro", 1500, 1),
        ("2 kg batata", "batata", 2000, None),
        ("batata 1.5 kg", "batata", 1500, 1),
        ("1/2 kg de pinhão", "pinhao", 500, None),
        ("pinhão 1/2 kg", "pinhao", 500, None),
        ("dois quilos de cebola", "cebola", 2000, None),
        ("3 dentes de alho", "alho", 15, None),
        ("2 latas de leite condensado", "leite_condensado", 790, 2),
        ("tomates 4 un", "tomate", 480, None),
        ("3 cebolas", "cebola", 450, None),
    ],
)
def test_quantities_multipacks_and_brazilian_decimals(text, ingrediente, quantidade, embalagens) -> None:
    item = _one(text, modo="despensa")
    assert item.ingrediente_id == ingrediente
    assert item.quantidade_base == pytest.approx(quantidade)
    assert item.embalagens == embalagens


def test_unknown_pack_size_uses_typical_store_pack_and_flags_review() -> None:
    item = _one("arroz 2", modo="despensa")
    assert item.quantidade_base == pytest.approx(10000)  # 2 x most common 5 kg offer
    assert item.quantidade_origem == "embalagem_tipica"
    assert item.status == "revisar"
    assert any("padrão" in note for note in item.avisos)


def test_unresolvable_quantity_is_not_importable() -> None:
    # Ingredient counted in grams, no natural unit, no store offers, no size given
    item = _one("2 pacotes de lentilha", modo="despensa")
    assert item.ingrediente_id == "lentilha"
    assert item.quantidade_base is None
    assert item.status == "sem_quantidade"
    assert not is_importable(item, incluir_incertos=True)


@pytest.mark.parametrize(
    ("text", "local", "validade", "aberto"),
    [
        ("iogurte natural 170g val 20/11", "geladeira", "2026-11-20", None),
        ("iogurte natural (20/11)", "geladeira", "2026-11-20", None),
        ("iogurte natural vence em 3 dias", "geladeira", "2026-11-14", None),
        ("iogurte natural até sexta", "geladeira", "2026-11-13", None),
        ("iogurte natural validade 12/2026", "geladeira", "2026-12-31", None),
        ("iogurte natural val: 20 de novembro", "geladeira", "2026-11-20", None),
        ("iogurte natural venc 05/12/26", "geladeira", "2026-12-05", None),
        ("requeijão aberto", "geladeira", None, HOJE),
        ("requeijão aberto em 08/11", "geladeira", None, "2026-11-08"),
        ("carne moída 500g no freezer", "freezer", "2027-02-09", None),
        ("pão de queijo congelado 1kg", "freezer", None, None),  # catalog freezer item: no estimate
        ("peito de frango 1kg congelado", "freezer", "2027-02-09", None),
    ],
)
def test_expiry_opened_and_location_hints(text, local, validade, aberto) -> None:
    item = _one(text, modo="despensa")
    assert item.ingrediente_id is not None
    assert item.local == local
    assert item.validade == validade
    assert item.aberto_em == aberto
    assert item.termo and not any(ch.isdigit() for ch in item.termo)


def test_expired_item_is_flagged() -> None:
    item = _one("iogurte natural 170g val 01/11", modo="despensa")
    assert item.validade == "2026-11-01"
    assert item.status == "revisar"
    assert "validade já passou" in item.avisos


@pytest.mark.parametrize(
    ("expr", "ref", "expected"),
    [
        ("hoje", HOJE, HOJE),
        ("amanhã", HOJE, "2026-11-12"),
        ("depois de amanhã", HOJE, "2026-11-13"),
        ("em 3 dias", HOJE, "2026-11-14"),
        ("duas semanas", HOJE, "2026-11-25"),
        ("sexta", HOJE, "2026-11-13"),
        ("na quarta-feira", HOJE, HOJE),
        ("dia 20", HOJE, "2026-11-20"),
        ("dia 5", HOJE, "2026-12-05"),
        ("20/11", HOJE, "2026-11-20"),
        ("05/01", "2026-12-30", "2027-01-05"),  # year rollover
        ("28/12", "2027-01-05", "2026-12-28"),  # just expired, previous year
        ("nov/26", HOJE, "2026-11-30"),  # month-only -> end of month
        ("12/2026", HOJE, "2026-12-31"),
        ("20 nov 2026", HOJE, "2026-11-20"),
        ("15/01/27", HOJE, "2027-01-15"),
        ("2026-12-01", HOJE, "2026-12-01"),
        ("31/02", HOJE, None),
        ("qualquer coisa", HOJE, None),
    ],
)
def test_resolve_date_expression(expr, ref, expected) -> None:
    got = resolve_date_expression(expr, dt.date.fromisoformat(ref))
    assert (got.isoformat() if got else None) == expected


def test_past_bias_for_opened_dates() -> None:
    ref = dt.date(2026, 11, 11)
    assert resolve_date_expression("ontem", ref, past_bias=True) == dt.date(2026, 11, 10)
    assert resolve_date_expression("há 3 dias", ref, past_bias=True) == dt.date(2026, 11, 8)
    assert resolve_date_expression("segunda", ref, past_bias=True) == dt.date(2026, 11, 9)


@pytest.mark.parametrize(
    ("text", "mode"),
    [
        (CUPOM, "recibo"),
        (NFCE_HTML, "recibo"),
        (DESPENSA, "despensa"),
        ("arroz 5kg\nfeijão 1kg\nleite 3x1L", "despensa"),
        ("ARROZ 5KG 1 UN X 22,90 22,90\nFEIJAO 1KG 1 UN X 8,60 8,60", "recibo"),
        ("CNPJ 00.000.000/0001-00\nARROZ 5KG 22,90", "recibo"),
    ],
)
def test_detect_mode(text, mode) -> None:
    assert detect_mode(text) == mode


def test_learned_synonyms_from_store_are_used_for_matching() -> None:
    store = MemoryStore()
    assert _one("kombucha caseira", modo="despensa").status == "nao_reconhecido"
    store.learn_synonym("kombucha caseira", "cafe_po")
    item = parse_receipt_text("kombucha caseira", modo="despensa", store=store, today=HOJE).itens[0]
    assert item.ingrediente_id == "cafe_po" and item.via == "sinonimo"


def test_overlong_lines_are_skipped_quickly() -> None:
    import time

    started = time.perf_counter()
    result = parse_receipt_text("1" * 5000 + "\narroz 5kg", modo="despensa", today=HOJE)
    assert time.perf_counter() - started < 2.0
    assert [line.motivo for line in result.ignoradas] == ["linha_longa"]
    assert [item.ingrediente_id for item in result.itens] == ["arroz_branco"]


def test_invalid_input_raises() -> None:
    with pytest.raises(ValueError):
        parse_receipt_text("   \n  ", today=HOJE)
    with pytest.raises(ValueError):
        parse_receipt_text("arroz", modo="planilha", today=HOJE)


def test_purchase_date_override_and_out_of_range_receipt_date() -> None:
    assert parse_receipt_text(CUPOM, today=HOJE, data_compra="09/11/2026").data_compra == "2026-11-09"
    far = CUPOM.replace("EMISSAO: 10/11/2026", "EMISSAO: 10/11/2019")
    assert parse_receipt_text(far, today=HOJE).data_compra == HOJE


# ---------------------------------------------------------------------------
# Adjustments
# ---------------------------------------------------------------------------


def test_moving_out_of_freezer_recomputes_estimated_expiry(despensa) -> None:
    carne = _by_key(despensa)["14"]
    assert carne.local == "freezer" and carne.validade == "2027-02-09"
    moved = _by_key(apply_adjustments(despensa, {"14": {"local": "geladeira"}}))["14"]
    assert moved.validade is None and moved.validade_origem == "estimada"
    assert moved.validade_estimada == "2026-11-12"  # catalog: carne moída keeps 1 day
    # A user-given date survives the move
    frango = _by_key(apply_adjustments(despensa, {"13": {"local": "geladeira"}}))["13"]
    assert frango.validade == "2027-01-15" and frango.validade_origem == "usuario"


def test_adjustments_reassign_requantify_and_ignore(cupom) -> None:
    adjusted = apply_adjustments(
        cupom,
        {
            "15": {"ingrediente_id": "leite_uht"},  # unmatched -> resolves 6 x 350ML from pack
            "9": {"quantidade": "1,1", "unidade": "kg", "validade": "18/11/2026", "local": "geladeira"},
            "7": {"ignorar": True},
            "20": {"aberto_em": "2026-11-11", "preco_total": "5,00"},
        },
    )
    items = _by_key(adjusted)
    assert items["15"].status == "pronto" and items["15"].via == "ajuste"
    assert items["15"].quantidade_base == pytest.approx(2100)
    assert items["9"].quantidade_base == pytest.approx(1100) and items["9"].quantidade_origem == "ajuste"
    assert items["9"].validade == "2026-11-18" and items["9"].validade_origem == "usuario"
    assert items["9"].local == "geladeira" and items["9"].local_origem == "ajuste"
    assert items["7"].status == "ignorado" and not is_importable(items["7"])
    assert items["20"].aberto_em == HOJE and items["20"].preco_liquido == pytest.approx(5.0)
    assert _by_key(cupom)["15"].status == "nao_reconhecido"  # original untouched


def test_adjustments_confirm_uncertain_and_validation(despensa) -> None:
    confirmed = apply_adjustments(despensa, {"23": {"confirmar": True}})
    assert _by_key(confirmed)["23"].status == "pronto"
    assert _by_key(confirmed)["23"].via == "ajuste"  # learnable with aprender=True
    learn = [op for op in build_lot_operations(confirmed, aprender=True, agora=T) if op["op"] == "sinonimo.aprender"]
    assert [op["args"]["termo"] for op in learn] == ["carne"]
    chosen = apply_adjustments(despensa, {"23": {"ingrediente_id": "patinho"}})
    assert _by_key(chosen)["23"].ingrediente_id == "patinho"
    assert _by_key(chosen)["23"].quantidade_base == pytest.approx(1000)
    with pytest.raises(ValueError, match="inexistente"):
        apply_adjustments(despensa, {"999": {"ignorar": True}})
    with pytest.raises(ValueError, match="ingrediente desconhecido"):
        apply_adjustments(despensa, {"3": {"ingrediente_id": "nao_existe"}})
    with pytest.raises(ValueError, match="local"):
        apply_adjustments(despensa, {"3": {"local": "varanda"}})
    with pytest.raises(ValueError, match="quantidade"):
        apply_adjustments(despensa, {"3": {"quantidade": "-2"}})
    with pytest.raises(ValueError, match="ingrediente_id"):
        apply_adjustments(despensa, {"19": {"quantidade": 100}})


# ---------------------------------------------------------------------------
# Operations & import
# ---------------------------------------------------------------------------


def test_build_lot_operations_shape(cupom) -> None:
    ops = build_lot_operations(cupom, agora=T)
    assert len(ops) == 10
    assert {op["op"] for op in ops} == {"lote.salvar"}
    first = ops[0]
    assert first["id"] == f"rcb:{cupom.digest}:7"
    assert first["t"] == T
    assert first["args"]["lote"] == {
        "id": f"rcb_{cupom.digest}_7",
        "ingrediente_id": "arroz_branco",
        "descricao": "ARROZ TIPO 1 5KG",
        "quantidade": 5000.0,
        "local": "despensa",
        "validade": None,
        "validade_origem": "estimada",
        "aberto_em": None,
        "preco_total": 22.9,
        "data_compra": "2026-11-10",
        "gtin": "7891000000014",
        "origem": "nfce",
    }
    frango = next(op for op in ops if op["args"]["lote"]["ingrediente_id"] == "peito_frango")
    assert frango["args"]["lote"]["preco_total"] == pytest.approx(14.57)  # net of discount
    assert len({op["id"] for op in ops}) == len(ops)
    # Deterministic: same text + date -> same ids
    again = build_lot_operations(parse_receipt_text(CUPOM, today=HOJE), agora=T)
    assert [op["id"] for op in again] == [op["id"] for op in ops]


def test_pantry_ops_use_manual_origin_and_uncertain_opt_in(despensa) -> None:
    ops = build_lot_operations(despensa, agora=T)
    assert len(ops) == 17
    assert {op["args"]["lote"]["origem"] for op in ops} == {"manual"}
    with_uncertain = build_lot_operations(despensa, incluir_incertos=True, agora=T)
    assert len(with_uncertain) == 18
    keys = [op["id"].split(":")[2] for op in ops]
    assert "9.1" in keys and "23" not in keys


def test_split_packages_into_individual_lots(cupom) -> None:
    ops = build_lot_operations(cupom, dividir_embalagens=True, agora=T)
    leite = [op["args"]["lote"] for op in ops if op["args"]["lote"]["ingrediente_id"] == "leite_uht"]
    assert len(leite) == 12
    assert {lot["quantidade"] for lot in leite} == {1000.0}
    assert sum(lot["preco_total"] for lot in leite) == pytest.approx(57.48)
    assert leite[0]["id"].endswith("_11_01") and leite[-1]["id"].endswith("_11_12")
    ovos = [op["args"]["lote"] for op in ops if op["args"]["lote"]["ingrediente_id"] == "ovo"]
    assert [lot["quantidade"] for lot in ovos] == [12.0, 12.0]
    assert len(ops) == 25


def test_import_into_sqlite_is_idempotent_and_respects_schema() -> None:
    store = SQLiteStore(":memory:")
    try:
        first = import_receipt_text(store, CUPOM, today=HOJE, agora=T)
        assert first["aplicadas"] == 10 and first["duplicadas"] == 0
        assert {row["status"] for row in first["puladas"]} == {"nao_reconhecido", "nao_alimento", "cancelado"}
        lots = {lot["id"]: lot for lot in store.state()["lotes"]}
        assert set(first["lotes"]) == set(lots)
        leite = lots[f"rcb_{first['analise']['digest']}_11"]
        assert leite["quantidade"] == pytest.approx(12000)
        assert leite["quantidade_inicial"] == pytest.approx(12000)
        assert leite["origem"] == "nfce" and leite["data_compra"] == "2026-11-10"
        entradas = [m for m in store.state()["movimentos"] if m["tipo"] == "entrada"]
        assert len(entradas) == 10

        second = import_receipt_text(store, CUPOM, today=HOJE, agora=T)
        assert second["aplicadas"] == 0 and second["duplicadas"] == 10
        assert len(store.state()["lotes"]) == 10

        pantry = import_receipt_text(store, DESPENSA, today=HOJE, agora=T)
        assert pantry["aplicadas"] == 17
        assert len(store.state()["lotes"]) == 27
    finally:
        store.close()


def test_simulated_import_writes_nothing() -> None:
    store = MemoryStore()
    result = import_receipt_text(store, CUPOM, today=HOJE, simular=True)
    assert result["simulado"] is True and result["aplicadas"] == 0
    assert len(result["operacoes"]) == 10
    assert store.state()["lotes"] == []


def test_import_with_adjustments_learns_synonym_and_gtin() -> None:
    store = SQLiteStore(":memory:")
    try:
        result = import_receipt_text(
            store,
            CUPOM,
            today=HOJE,
            agora=T,
            ajustes={"15": {"ingrediente_id": "leite_uht", "quantidade": 2.1, "unidade": "l"}},
            aprender=True,
        )
        names = [op["op"] for op in result["operacoes"]]
        assert names.count("lote.salvar") == 11
        assert names.count("sinonimo.aprender") == 1
        # Valid retail GTINs are learned; the prefix-2 scale code (banana) is not
        learned_gtins = {op["args"]["gtin"] for op in result["operacoes"] if op["op"] == "produto.salvar"}
        assert "7891000000014" in learned_gtins and "2000123000008" not in learned_gtins
        assert store.lookup_product("7891000000038")["ingrediente_id"] == "leite_uht"
        assert store.lookup_product("7891000000014")["qtd_embalagem"] == pytest.approx(5000)

        again = parse_receipt_text("CERVEJA PILSEN LATA 350ML 1 UN X 3,49 3,49", modo="recibo", store=store, today=HOJE)
        assert again.itens[0].ingrediente_id == "leite_uht"
        assert again.itens[0].via == "sinonimo"
    finally:
        store.close()


def test_request_kwargs_validation() -> None:
    kwargs = receipt_request_kwargs(
        {"texto": "arroz", "hoje": HOJE, "aprender": "sim", "ajustes": {1: {"ignorar": True}}},
        importing=True,
    )
    assert kwargs["aprender"] is True and kwargs["simular"] is False
    assert kwargs["ajustes"] == {"1": {"ignorar": True}}
    for bad in ({}, {"texto": "  "}, {"texto": "x", "modo": "x"}, {"texto": "x", "ajustes": [1]}):
        with pytest.raises(ValueError):
            receipt_request_kwargs(bad)


def test_preview_and_dispatch_messages() -> None:
    store = MemoryStore()
    preview = preview_receipt(store, DESPENSA, today=HOJE)
    assert preview["analise"]["resumo"]["importaveis"] == 17
    assert len(preview["operacoes"]) == 17
    json.dumps(preview)  # fully JSON-serializable

    resp = dispatch_message(store, {"op": "recibo.analisar", "args": {"texto": "6 ovos", "hoje": HOJE}})
    assert resp["ok"] is True
    assert resp["resultado"]["analise"]["itens"][0]["quantidade_base"] == 6
    assert store.state()["lotes"] == []

    resp = dispatch_message(store, {"op": "recibo.importar", "args": {"texto": "6 ovos", "hoje": HOJE}})
    assert resp["resultado"]["aplicadas"] == 1 and resp["mudou_planilha"] is True
    assert len(store.state()["lotes"]) == 1
    caps = dispatch_message(store, {"op": "estado.carregar"})["resultado"]["capacidades"]
    assert caps["recibos"] is True


# ---------------------------------------------------------------------------
# CLI & HTTP API
# ---------------------------------------------------------------------------


def test_cli_parse_receipt_preview_import_and_errors(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    db = tmp_path / "recibo.db"
    cupom_file = tmp_path / "cupom.txt"
    cupom_file.write_text(CUPOM, encoding="utf-8")

    assert cli_main(["--db", str(db), "parse-receipt", str(cupom_file), "--hoje", HOJE]) == 0
    out = capsys.readouterr().out
    assert "Peito de frango" in out and "10/13 itens prontos" in out and "conferência" not in out
    assert "(ok)" in out
    assert not db.exists()  # preview never creates a database

    assert cli_main(["--db", str(db), "parse-receipt", str(cupom_file), "--hoje", HOJE, "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["analise"]["modo"] == "recibo" and len(data["operacoes"]) == 10

    assert cli_main(["--db", str(db), "parse-receipt", str(cupom_file), "--hoje", HOJE, "--importar"]) == 0
    assert "10 operações aplicadas" in capsys.readouterr().out
    assert cli_main(["--db", str(db), "parse-receipt", str(cupom_file), "--hoje", HOJE, "--importar"]) == 0
    assert "10 já importadas" in capsys.readouterr().out

    monkeypatch.setattr("sys.stdin", __import__("io").StringIO("carne 1kg\n"))
    assert cli_main([
        "--db", str(db), "parse-receipt", "-", "--hoje", HOJE, "--json",
        "--ajustes", '{"1": {"ingrediente_id": "patinho"}}', "--importar", "--aprender",
    ]) == 0
    imported = json.loads(capsys.readouterr().out)
    assert imported["aplicadas"] == 2  # lot + learned synonym
    assert cli_main(["--db", str(db), "stock", "--json"]) == 0
    assert len(json.loads(capsys.readouterr().out)) == 11

    assert cli_main(["parse-receipt", "--texto", "   "]) == 1
    assert "texto vazio" in capsys.readouterr().err
    assert cli_main(["parse-receipt", "--texto", "carne", "--ajustes", '{"9": {"ignorar": true}}']) == 1
    assert "inexistente" in capsys.readouterr().err
    assert cli_main(["parse-receipt", str(tmp_path / "nao_existe.txt")]) == 1


def test_http_receipt_endpoints(tmp_path: pathlib.Path) -> None:
    srv = create_server(db_path=tmp_path / "http.db", host="127.0.0.1", port=0)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"

    def _post(path: str, payload: dict) -> tuple[int, dict]:
        req = urllib.request.Request(
            f"{base}{path}",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    try:
        status, parsed = _post("/api/receipts/parse", {"texto": CUPOM, "hoje": HOJE})
        assert status == 200 and parsed["ok"] is True
        assert parsed["analise"]["conferencia"] == "ok"
        assert len(parsed["operacoes"]) == 10

        status, simulated = _post("/api/receipts/import", {"texto": CUPOM, "hoje": HOJE, "simular": True})
        assert status == 200 and simulated["aplicadas"] == 0 and simulated["estado"]["lotes"] == []

        status, imported = _post(
            "/api/receipts/import",
            {"texto": CUPOM, "hoje": HOJE, "ajustes": {"7": {"ignorar": True}}, "dividir_embalagens": True},
        )
        assert status == 200 and imported["aplicadas"] == 24
        assert len(imported["estado"]["lotes"]) == 24
        assert {"chave": "7", "descricao": "ARROZ TIPO 1 5KG", "status": "ignorado"} in imported["puladas"]

        status, again = _post("/api/receipts/import", {"texto": CUPOM, "hoje": HOJE, "dividir_embalagens": True})
        assert again["aplicadas"] == 1 and again["duplicadas"] == 24  # only the previously ignored rice

        status, err = _post("/api/receipts/parse", {"texto": ""})
        assert status == 400 and err["ok"] is False and "texto" in err["erro"]
        status, err = _post("/api/receipts/parse", {"texto": "carne", "ajustes": {"99": {}}})
        assert status == 400 and err["erro"] == "ajuste para item inexistente: 99"

        with urllib.request.urlopen(f"{base}/api/bootstrap", timeout=10) as resp:
            assert json.loads(resp.read())["capacidades"]["recibos"] is True
    finally:
        srv.shutdown()
        srv.server_close()
        srv.store.close()


def test_catalog_is_not_mutated_by_parsing() -> None:
    cat = load_catalog()
    before = json.dumps(cat, sort_keys=True, default=str)
    parse_receipt_text(CUPOM + "\n" + DESPENSA, modo="recibo", catalog=cat, today=HOJE)
    parse_receipt_text(DESPENSA, catalog=cat, today=HOJE)
    assert json.dumps(cat, sort_keys=True, default=str) == before
