"""Port of test-datas.R, test-codigos.R, test-nfce.R + unit/pack normalization tests."""

from __future__ import annotations

import json
import pathlib

import pytest

from comerbem.meals import load_catalog, match_ingredient
from comerbem.normalize import (
    add_days,
    consult_nfce_offline,
    convert_to_base,
    effective_expiry,
    expiry_band,
    extract_dates,
    extract_gtins_from_text,
    is_valid_ean,
    levenshtein_distance,
    normalize_term,
    parse_date_br,
    parse_nfce_html,
    parse_nfce_key,
    parse_num_br,
    parse_pack_size,
    parse_scale_barcode,
    parse_scale_text,
    strip_particles,
    urgency_score,
    vote_dates,
)
from comerbem.storage import MemoryStore

FIXTURES = pathlib.Path(__file__).resolve().parent / "fixtures"
GOLDEN_DATAS = json.loads((FIXTURES / "golden_datas.json").read_text(encoding="utf-8"))
GOLDEN_CODIGOS = json.loads((FIXTURES / "golden_codigos.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("caso", GOLDEN_DATAS["casos"], ids=lambda c: c["id"])
def test_extract_dates_golden(caso: dict) -> None:
    res = extract_dates(caso["texto"], today=GOLDEN_DATAS["hoje"])
    assert res["validade"] == caso["validade"]
    assert res["fabricacao"] == caso["fabricacao"]
    assert res["pesagem"] == caso["pesagem"]
    if caso.get("conf_min") is not None:
        assert res["confianca"] >= caso["conf_min"]
        assert res["confianca"] <= caso["conf_max"]


@pytest.mark.parametrize("caso", GOLDEN_DATAS["votacao"], ids=lambda c: c["id"])
def test_vote_dates_golden(caso: dict) -> None:
    res = vote_dates(caso["leituras"])
    assert res["validade"] == caso["validade"]
    assert res["confianca"] >= caso["conf_min"]
    assert res["confianca"] <= caso["conf_max"]
    assert bool(res["conflito"]) is bool(caso["conflito"])


@pytest.mark.parametrize("caso", GOLDEN_CODIGOS["ean"], ids=lambda c: c["codigo"])
def test_ean_valid_golden(caso: dict) -> None:
    assert is_valid_ean(caso["codigo"]) is caso["valido"]


@pytest.mark.parametrize("caso", GOLDEN_CODIGOS["balanca"], ids=lambda c: c["codigo"])
def test_scale_barcode_golden(caso: dict) -> None:
    res = parse_scale_barcode(caso["codigo"])
    assert (None if res is None else res["plu"]) == caso["plu"]
    if caso["precoTotal"] is None:
        assert res is None
    else:
        assert res is not None
        assert res["preco_total"] == pytest.approx(caso["precoTotal"])


@pytest.mark.parametrize("caso", GOLDEN_CODIGOS["nfce"], ids=lambda c: c["chave"][-12:])
def test_nfce_key_golden(caso: dict) -> None:
    res = parse_nfce_key(caso["chave"])
    assert res is not None
    assert res["valida"] is caso["valida"]
    if caso.get("uf") is not None:
        assert res["uf"] == caso["uf"]
    if caso.get("numero") is not None:
        assert res["numero"] == caso["numero"]


@pytest.mark.parametrize("caso", GOLDEN_CODIGOS["balanca_texto"])
def test_scale_ocr_text_golden(caso: dict) -> None:
    res = parse_scale_text(caso["texto"])
    assert res["peso_kg"] == pytest.approx(caso["peso_kg"])
    assert res["preco_kg"] == pytest.approx(caso["preco_kg"])
    assert res["total"] == pytest.approx(caso["total"])
    assert res["consistente"] is caso["consistente"]
    assert extract_gtins_from_text(caso["texto"]) == caso["gtins"]


def test_nfce_html_common_layout_and_validation() -> None:
    html = (FIXTURES / "nfce/sintetica_layout_comum.html").read_text(encoding="utf-8")
    url = "https://sat.sef.sc.gov.br/nfce/consulta?p=42261104820467000190650010000123451000123456|2|1|1|abc"
    res = consult_nfce_offline(url, html=html)
    assert res["uf"] == "SC"
    assert res["numero"] == "12345"
    assert res["n"] == 3
    assert res["emitente"] == "MERCADO NORTE ALIMENTOS LTDA"
    assert res["itens"][0]["descricao"] == "PANCETA CORTE SUL KG TEMPERADA"
    assert res["itens"][0]["quantidade"] == pytest.approx(0.482)
    assert res["itens"][0]["unidade"] == "KG"
    assert res["itens"][0]["valor"] == pytest.approx(14.89)
    assert match_ingredient(MemoryStore(), res["itens"][1]["descricao"]) == "molho_tomate"

    with pytest.raises(ValueError, match="verificador"):
        consult_nfce_offline("42261104820467000190650010000123451000123450", html=html)
    with pytest.raises(ValueError, match="SEFAZ-SC"):
        consult_nfce_offline("https://exemplo.com/?p=42261104820467000190650010000123451000123456")


def test_nfce_html_fallback_layout() -> None:
    fallback_html = (
        "<html><body>ARROZ TIPO 1 (Código: 1001) Qtde.: 2,000 UN: KG Vl. Unit.: 6,50 Total 13,00<br>"
        "FEIJAO PRETO (Código: 1002) Qtde.: 1 UN: KG Vl. Unit.: 8,90 Total 8,90</body></html>"
    )
    items = parse_nfce_html(fallback_html)
    assert len(items) == 2
    assert items[0]["descricao"] == "ARROZ TIPO 1"
    assert items[0]["quantidade"] == pytest.approx(2.0)
    assert items[1]["valor"] == pytest.approx(8.90)


@pytest.mark.parametrize(
    ("raw", "mult", "base_qty", "base_unit"),
    [
        ("500g", 1, 500.0, "g"),
        ("500ge", 1, 500.0, "g"),
        ("1,5 kg", 1, 1500.0, "g"),
        ("2x500g", 2, 1000.0, "g"),
        ("3 x 240 g", 3, 720.0, "g"),
        ("6 x 350 ml", 6, 2100.0, "ml"),
        ("1L", 1, 1000.0, "ml"),
        ("2x1,5L", 2, 3000.0, "ml"),
        ("12 un", 1, 12.0, "un"),
        ("1 dúzia", 1, 12.0, "un"),
        ("Pack 4x200ml Leite", 4, 800.0, "ml"),
    ],
)
def test_parse_pack_size(raw: str, mult: int, base_qty: float, base_unit: str) -> None:
    pack = parse_pack_size(raw)
    assert pack is not None
    assert pack.multiplier == mult
    assert pack.base_quantity == pytest.approx(base_qty)
    assert pack.base_unit == base_unit


def test_parse_pack_size_invalid() -> None:
    assert parse_pack_size("") is None
    assert parse_pack_size("sem unidade numerica") is None


def test_br_parsers_and_expiry_helpers() -> None:
    assert parse_num_br("1,5") == pytest.approx(1.5)
    assert parse_num_br("1.234,56") == pytest.approx(1234.56)
    assert parse_num_br("1.5") == pytest.approx(1.5)
    assert parse_num_br("") is None

    assert parse_date_br("19/01/2027") == "2027-01-19"
    assert parse_date_br("2027-01-19") == "2027-01-19"
    assert parse_date_br("46406") == "2027-01-19"
    assert parse_date_br("") is None

    assert add_days("2026-11-10", 3) == "2026-11-13"
    assert effective_expiry(
        {"validade": "2027-03-31", "aberto_em": "2026-11-10"},
        {"validade_padrao_dias": 90, "aberto_dias": 3},
    ) == "2026-11-13"
    assert effective_expiry(
        {"validade": None, "data_compra": "2026-11-05"},
        {"validade_padrao_dias": 5, "aberto_dias": None},
    ) == "2026-11-10"

    assert expiry_band(None) == "sem"
    assert expiry_band(-1) == "vencido"
    assert expiry_band(0) == "urgente"
    assert expiry_band(3) == "urgente"
    assert expiry_band(7) == "atencao"
    assert expiry_band(8) == "ok"
    assert urgency_score(-2) == 0.0
    assert urgency_score(0) == 1.0
    assert urgency_score(3) == pytest.approx(0.25)

    assert strip_particles(normalize_term("Molho de Tomate da Casa")) == "molho tomate casa"
    assert levenshtein_distance("fanceta", "panceta", 1) == 1
    assert levenshtein_distance("tomate", "abacaxi", 2) == 3

    cat = load_catalog()
    assert convert_to_base(1.5, "kg", "arroz_branco", cat) == pytest.approx(1500.0)
    assert convert_to_base(2, "dente", "alho", cat) == pytest.approx(10.0)
    assert convert_to_base(1, "a_gosto", "sal", cat) == pytest.approx(0.0)
    with pytest.raises(ValueError, match="unidade desconhecida"):
        convert_to_base(1, "barril", "arroz_branco", cat)
    with pytest.raises(ValueError, match="sem conversão"):
        convert_to_base(1, "l", "ovo", cat)
