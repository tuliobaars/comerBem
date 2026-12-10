"""100% synthetic offline fixtures: stores, price offers, pantry lots, and sample JPEG."""

from __future__ import annotations

import csv
import datetime as dt
import pathlib
import struct
from functools import lru_cache
from typing import Any

from comerbem.models import BasketItem, StoreOffer
from comerbem.normalize import add_days

SYNTHETIC_STORES: tuple[str, ...] = (
    "Mercado Norte",
    "Super Centro",
    "Atacado Sul",
    "Feira Exemplo",
)

# Synthetic base product catalog for offline store comparison.
# Format: (ingredient_id, product_label, pack_label, qty, unit, base_price_brl, store_multipliers)
# Multipliers vary per store so each store wins different items & baskets realistically.
_SYNTHETIC_PRICE_TABLE: list[tuple[str, str, str, float, str, float, dict[str, float]]] = [
    (
        "arroz_branco",
        "Arroz Branco Tipo 1",
        "5 kg",
        5.0,
        "kg",
        28.90,
        {"Mercado Norte": 1.02, "Super Centro": 1.08, "Atacado Sul": 0.91, "Feira Exemplo": 1.05},
    ),
    (
        "arroz_branco",
        "Arroz Branco Tipo 1 Pacote",
        "1 kg",
        1.0,
        "kg",
        6.40,
        {"Mercado Norte": 1.00, "Super Centro": 1.04, "Atacado Sul": 0.95},
    ),
    (
        "feijao_carioca",
        "Feijão Carioca Selecionado",
        "1 kg",
        1.0,
        "kg",
        8.20,
        {"Mercado Norte": 0.98, "Super Centro": 1.06, "Atacado Sul": 0.89, "Feira Exemplo": 0.96},
    ),
    (
        "feijao_preto",
        "Feijão Preto Tradicional",
        "1 kg",
        1.0,
        "kg",
        8.60,
        {"Mercado Norte": 0.97, "Super Centro": 1.05, "Atacado Sul": 0.90, "Feira Exemplo": 0.99},
    ),
    (
        "nhoque",
        "Nhoque de Batata Massa Exemplo",
        "500 g",
        500.0,
        "g",
        12.50,
        {"Mercado Norte": 1.00, "Super Centro": 0.96, "Atacado Sul": 0.92, "Feira Exemplo": 1.08},
    ),
    (
        "macarrao_espaguete",
        "Macarrão Espaguete Massa Exemplo",
        "500 g",
        500.0,
        "g",
        4.80,
        {"Mercado Norte": 1.02, "Super Centro": 1.05, "Atacado Sul": 0.88, "Feira Exemplo": 1.00},
    ),
    (
        "molho_tomate",
        "Molho de Tomate Campo Bom Sachê",
        "240 g",
        240.0,
        "g",
        3.90,
        {"Mercado Norte": 1.03, "Super Centro": 1.08, "Atacado Sul": 0.90, "Feira Exemplo": 1.02},
    ),
    (
        "molho_tomate",
        "Molho de Tomate Campo Bom Pack",
        "3x240g",
        720.0,
        "g",
        10.50,
        {"Atacado Sul": 0.92, "Mercado Norte": 0.98},
    ),
    (
        "leite_uht",
        "Leite UHT Integral Vale Verde",
        "1 L",
        1.0,
        "l",
        5.40,
        {"Mercado Norte": 0.99, "Super Centro": 1.05, "Atacado Sul": 0.91, "Feira Exemplo": 1.03},
    ),
    (
        "leite_uht",
        "Leite UHT Integral Pack",
        "6x1L",
        6.0,
        "l",
        29.80,
        {"Atacado Sul": 0.93, "Super Centro": 1.01},
    ),
    (
        "ovo",
        "Ovos Brancos Grandes",
        "12 un",
        12.0,
        "un",
        11.80,
        {"Mercado Norte": 1.02, "Super Centro": 1.07, "Atacado Sul": 0.94, "Feira Exemplo": 0.88},
    ),
    (
        "peito_frango",
        "Filé de Peito de Frango Resfriado",
        "1 kg",
        1.0,
        "kg",
        22.90,
        {"Mercado Norte": 0.98, "Super Centro": 1.06, "Atacado Sul": 0.93, "Feira Exemplo": 1.04},
    ),
    (
        "panceta",
        "Panceta Suína Corte Sul",
        "500 g",
        500.0,
        "g",
        15.40,
        {"Mercado Norte": 0.97, "Super Centro": 1.04, "Atacado Sul": 0.94, "Feira Exemplo": 1.02},
    ),
    (
        "patinho",
        "Bife Bovino Patinho",
        "1 kg",
        1.0,
        "kg",
        42.00,
        {"Mercado Norte": 0.96, "Super Centro": 1.05, "Atacado Sul": 0.95, "Feira Exemplo": 1.01},
    ),
    (
        "carne_moida",
        "Carne Moída Acém",
        "500 g",
        500.0,
        "g",
        18.50,
        {"Mercado Norte": 0.99, "Super Centro": 1.04, "Atacado Sul": 0.92, "Feira Exemplo": 1.03},
    ),
    (
        "tainha",
        "Tainha Fresca Limpa",
        "1 kg",
        1.0,
        "kg",
        28.90,
        {"Mercado Norte": 1.03, "Super Centro": 1.08, "Atacado Sul": 0.99, "Feira Exemplo": 0.89},
    ),
    (
        "pinhao",
        "Pinhão Selecionado da Safra",
        "500 g",
        500.0,
        "g",
        9.20,
        {"Mercado Norte": 1.02, "Super Centro": 1.09, "Atacado Sul": 0.97, "Feira Exemplo": 0.86},
    ),
    (
        "queijo_mucarela",
        "Queijo Muçarela Fatiado",
        "200 g",
        200.0,
        "g",
        9.40,
        {"Mercado Norte": 0.99, "Super Centro": 1.05, "Atacado Sul": 0.91, "Feira Exemplo": 1.02},
    ),
    (
        "queijo_parmesao",
        "Queijo Parmesão Ralado",
        "100 g",
        100.0,
        "g",
        8.90,
        {"Mercado Norte": 1.00, "Super Centro": 1.06, "Atacado Sul": 0.93, "Feira Exemplo": 1.04},
    ),
    (
        "manteiga",
        "Manteiga Extra com Sal Laticínio Norte",
        "200 g",
        200.0,
        "g",
        11.90,
        {"Mercado Norte": 0.96, "Super Centro": 1.04, "Atacado Sul": 0.94, "Feira Exemplo": 1.05},
    ),
    (
        "iogurte_natural",
        "Iogurte Natural Integral",
        "170 g",
        170.0,
        "g",
        3.60,
        {"Mercado Norte": 1.00, "Super Centro": 1.06, "Atacado Sul": 0.92, "Feira Exemplo": 1.03},
    ),
    (
        "batata",
        "Batata Inglesa Lavada",
        "1 kg",
        1.0,
        "kg",
        6.80,
        {"Mercado Norte": 1.03, "Super Centro": 1.08, "Atacado Sul": 0.95, "Feira Exemplo": 0.84},
    ),
    (
        "mandioca",
        "Aipim / Mandioca Descascada",
        "1 kg",
        1.0,
        "kg",
        7.50,
        {"Mercado Norte": 1.01, "Super Centro": 1.07, "Atacado Sul": 0.96, "Feira Exemplo": 0.85},
    ),
    (
        "tomate",
        "Tomate Italiano Fresco",
        "1 kg",
        1.0,
        "kg",
        8.40,
        {"Mercado Norte": 1.04, "Super Centro": 1.10, "Atacado Sul": 0.97, "Feira Exemplo": 0.82},
    ),
    (
        "cebola",
        "Cebola Nacional",
        "1 kg",
        1.0,
        "kg",
        5.90,
        {"Mercado Norte": 1.02, "Super Centro": 1.07, "Atacado Sul": 0.95, "Feira Exemplo": 0.83},
    ),
    (
        "alho",
        "Alho Roxo a Granel",
        "200 g",
        200.0,
        "g",
        6.40,
        {"Mercado Norte": 1.01, "Super Centro": 1.08, "Atacado Sul": 0.94, "Feira Exemplo": 0.86},
    ),
    (
        "alface",
        "Alface Crespa Hidropônica",
        "300 g",
        300.0,
        "g",
        3.80,
        {"Mercado Norte": 1.03, "Super Centro": 1.09, "Atacado Sul": 0.98, "Feira Exemplo": 0.80},
    ),
    (
        "cenoura",
        "Cenoura Fresca",
        "500 g",
        500.0,
        "g",
        3.40,
        {"Mercado Norte": 1.02, "Super Centro": 1.08, "Atacado Sul": 0.95, "Feira Exemplo": 0.84},
    ),
    (
        "banana_prata",
        "Banana-Prata",
        "1 kg",
        1.0,
        "kg",
        7.20,
        {"Mercado Norte": 1.03, "Super Centro": 1.07, "Atacado Sul": 0.96, "Feira Exemplo": 0.81},
    ),
    (
        "limao",
        "Limão-Taiti",
        "500 g",
        500.0,
        "g",
        3.90,
        {"Mercado Norte": 1.01, "Super Centro": 1.08, "Atacado Sul": 0.96, "Feira Exemplo": 0.83},
    ),
    (
        "pao_frances",
        "Pão Francês Padaria",
        "500 g",
        500.0,
        "g",
        8.50,
        {"Mercado Norte": 0.98, "Super Centro": 0.95, "Atacado Sul": 1.02, "Feira Exemplo": 1.00},
    ),
    (
        "oleo_soja",
        "Óleo de Soja Refinado",
        "900 ml",
        900.0,
        "ml",
        6.90,
        {"Mercado Norte": 1.01, "Super Centro": 1.06, "Atacado Sul": 0.90, "Feira Exemplo": 1.04},
    ),
    (
        "azeite",
        "Azeite de Oliva Extravirgem",
        "500 ml",
        500.0,
        "ml",
        34.90,
        {"Mercado Norte": 0.98, "Super Centro": 1.05, "Atacado Sul": 0.91, "Feira Exemplo": 1.06},
    ),
    (
        "sal",
        "Sal Refinado Iodado",
        "1 kg",
        1.0,
        "kg",
        2.50,
        {"Mercado Norte": 1.00, "Super Centro": 1.04, "Atacado Sul": 0.88, "Feira Exemplo": 1.02},
    ),
]


def synthetic_store_offers(updated_at: str = "2026-11-11T12:00:00Z") -> list[StoreOffer]:
    """Deterministic 100% synthetic store offers across 4 offline stores.

    Core offers (below) plus the expanded catalog's offers from data/ofertas_ampliadas.csv
    (generated by scripts/gerar_catalogo_ampliado.py).
    """
    return list(_core_offers(updated_at)) + list(_expanded_offers(updated_at))


@lru_cache(maxsize=4)
def _expanded_offers(updated_at: str) -> tuple[StoreOffer, ...]:
    path = pathlib.Path(__file__).resolve().parent / "data" / "ofertas_ampliadas.csv"
    if not path.is_file():
        return ()
    with path.open(encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    return tuple(
        StoreOffer(
            id=f"ofa_{idx:05d}",
            loja=row["loja"],
            ingrediente_id=row["ingrediente_id"],
            produto=f"{row['produto']} ({row['loja']})",
            embalagem=row["embalagem"],
            quantidade=float(row["quantidade"]),
            unidade=row["unidade"],
            preco=float(row["preco"]),
            atualizado_em=updated_at,
        )
        for idx, row in enumerate(rows, start=1)
    )


@lru_cache(maxsize=4)
def _core_offers(updated_at: str) -> tuple[StoreOffer, ...]:
    offers: list[StoreOffer] = []
    idx = 1
    for ing_id, label, pack, qty, unit, base_price, multipliers in _SYNTHETIC_PRICE_TABLE:
        for store_name, mult in multipliers.items():
            offers.append(
                StoreOffer(
                    id=f"of_{idx:03d}",
                    loja=store_name,
                    ingrediente_id=ing_id,
                    produto=f"{label} ({store_name})",
                    embalagem=pack,
                    quantidade=qty,
                    unidade=unit,
                    preco=round(base_price * mult, 2),
                    atualizado_em=updated_at,
                )
            )
            idx += 1
    return tuple(offers)


def synthetic_default_basket() -> list[BasketItem]:
    """Generate a typical household basket for demo comparison across synthetic stores."""
    return [
        BasketItem(ingrediente_id="arroz_branco", quantidade=2.0, unidade="kg"),
        BasketItem(ingrediente_id="feijao_carioca", quantidade=1.0, unidade="kg"),
        BasketItem(ingrediente_id="peito_frango", quantidade=1.0, unidade="kg"),
        BasketItem(ingrediente_id="leite_uht", quantidade=2.0, unidade="l"),
        BasketItem(ingrediente_id="ovo", quantidade=12.0, unidade="un"),
        BasketItem(ingrediente_id="molho_tomate", quantidade=480.0, unidade="g"),
        BasketItem(ingrediente_id="tomate", quantidade=1.0, unidade="kg"),
        BasketItem(ingrediente_id="batata", quantidade=1.0, unidade="kg"),
    ]


def synthetic_household_operations(today_iso: str | None = None) -> list[dict[str, Any]]:
    """Generate deterministic 100% synthetic household operations (no real brands or PII)."""
    ref = today_iso or dt.date(2026, 11, 11).isoformat()
    ts = f"{ref}T12:00:00.000Z"

    lots_spec = [
        ("lot_01", "panceta", 482, "geladeira", add_days(ref, 69), None, 14.89, "Panceta Corte Sul temperada", "rotulo", "2065840014899", add_days(ref, -2)),
        ("lot_02", "nhoque", 500, "despensa", add_days(ref, 180), None, 12.50, "Nhoque Massa Exemplo", "rotulo", None, add_days(ref, -3)),
        ("lot_03", "molho_tomate", 240, "geladeira", add_days(ref, 120), add_days(ref, -1), 3.90, "Molho de tomate Campo Bom", "rotulo", "7896102503814", add_days(ref, -3)),
        ("lot_04", "leite_uht", 1000, "geladeira", add_days(ref, 95), add_days(ref, -2), 5.40, "Leite UHT Vale Verde", "rotulo", None, add_days(ref, -4)),
        ("lot_05", "ovo", 6, "geladeira", add_days(ref, 9), None, 5.90, "Ovos brancos Feira Exemplo", "usuario", None, add_days(ref, -2)),
        ("lot_06", "peito_frango", 600, "geladeira", add_days(ref, 1), None, 13.74, "Filé de peito de frango", "rotulo", None, add_days(ref, -2)),
        ("lot_07", "alface", 300, "geladeira", None, None, 3.04, "Alface crespa", "estimada", None, add_days(ref, -3)),
        ("lot_08", "batata", 1000, "despensa", None, None, 5.71, "Batata inglesa", "estimada", None, add_days(ref, -5)),
        ("lot_09", "queijo_mucarela", 150, "geladeira", add_days(ref, 20), add_days(ref, -2), 7.05, "Muçarela fatiada", "rotulo", None, add_days(ref, -3)),
        ("lot_10", "manteiga", 200, "geladeira", add_days(ref, 60), add_days(ref, -10), 11.42, "Manteiga Laticínio Norte", "rotulo", None, add_days(ref, -12)),
        ("lot_11", "arroz_branco", 2000, "despensa", add_days(ref, 200), add_days(ref, -15), 11.56, "Arroz branco tipo 1", "rotulo", None, add_days(ref, -20)),
        ("lot_12", "feijao_preto", 1000, "despensa", add_days(ref, 220), None, 7.74, "Feijão preto Atacado Sul", "rotulo", None, add_days(ref, -14)),
        ("lot_13", "tainha", 900, "geladeira", add_days(ref, 1), None, 23.15, "Tainha fresca Feira Exemplo", "usuario", None, add_days(ref, -1)),
        ("lot_14", "pinhao", 500, "geladeira", None, None, 7.91, "Pinhão selecionado", "estimada", None, add_days(ref, -2)),
    ]

    ops: list[dict[str, Any]] = []
    seq = 1
    for lot_id, ing, qty, loc, val, opened, price, desc, vorig, gtin, bought in lots_spec:
        ops.append(
            {
                "id": f"demo_op_{seq:03d}",
                "op": "lote.salvar",
                "t": ts,
                "args": {
                    "lote": {
                        "id": lot_id,
                        "ingrediente_id": ing,
                        "descricao": desc,
                        "quantidade": qty,
                        "local": loc,
                        "validade": val,
                        "validade_origem": vorig,
                        "aberto_em": opened,
                        "preco_total": price,
                        "data_compra": bought,
                        "gtin": gtin,
                        "origem": "exemplo",
                    }
                },
            }
        )
        seq += 1

    # Add synthetic monthly consumption & waste ledger items
    history = [
        ("hist_01", "cenoura", 500, 3.10, "consumo", None),
        ("hist_02", "tomate", 600, 4.90, "consumo", None),
        ("hist_03", "iogurte_natural", 170, 3.60, "consumo", None),
        ("hist_04", "rucula", 150, 4.20, "descarte", "estragou"),
    ]
    for lot_id, ing, qty, price, kind, motivo in history:
        ops.append(
            {
                "id": f"demo_op_{seq:03d}",
                "op": "lote.salvar",
                "t": ts,
                "args": {
                    "lote": {
                        "id": lot_id,
                        "ingrediente_id": ing,
                        "descricao": ing.replace("_", " ").title(),
                        "quantidade": qty,
                        "local": "geladeira",
                        "validade": add_days(ref, 2),
                        "validade_origem": "usuario",
                        "preco_total": price,
                        "data_compra": add_days(ref, -6),
                        "origem": "exemplo",
                    }
                },
            }
        )
        seq += 1
        ops.append(
            {
                "id": f"demo_op_{seq:03d}",
                "op": "lote.baixar",
                "t": ts,
                "args": {
                    "id": lot_id,
                    "quantidade": qty,
                    "tipo": kind,
                    "motivo": motivo,
                    "validade_efetiva": add_days(ref, 2),
                },
            }
        )
        seq += 1

    shopping = [
        ("shop_01", "queijo_parmesao", "Queijo parmesão", 100, "g", "plano"),
        ("shop_02", "cebola", "Cebola", 500, "g", "manual"),
        ("shop_03", "pao_frances", "Pão francês", 300, "g", "manual"),
    ]
    for item_id, ing_id, desc, qty, unit, orig in shopping:
        ops.append(
            {
                "id": f"demo_op_{seq:03d}",
                "op": "compras.salvar",
                "t": ts,
                "args": {
                    "item": {
                        "id": item_id,
                        "ingrediente_id": ing_id,
                        "descricao": desc,
                        "quantidade": qty,
                        "unidade": unit,
                        "origem": orig,
                    }
                },
            }
        )
        seq += 1

    return ops


def build_synthetic_jpeg_with_gps(orientation: int = 6) -> bytes:
    """Build a tiny, valid 1x1 synthetic JPEG containing fake GPS (0,0), camera, date, COM, APP13.

    Used for offline testing of lossless EXIF/GPS metadata removal without real photos.
    """
    # Build minimal big-endian TIFF with 5 IFD0 entries:
    # 0x010f Make, 0x0110 Model, 0x0112 Orientation, 0x0132 DateTime, 0x8825 GPSInfoIFDPointer
    make_str = b"CameraDeTeste\x00"
    model_str = b"ModeloSintetico\x00"
    date_str = b"2026:11:11 12:00:00\x00"

    # Header (8) + count (2) + 5*12 (60) + next_ifd (4) = 74 bytes
    offset_make = 74
    offset_model = offset_make + len(make_str)
    offset_date = offset_model + len(model_str)
    offset_gps = offset_date + len(date_str)

    entries = b"".join(
        [
            struct.pack(">HHII", 0x010F, 2, len(make_str), offset_make),
            struct.pack(">HHII", 0x0110, 2, len(model_str), offset_model),
            struct.pack(">HHIHH", 0x0112, 3, 1, orientation, 0),
            struct.pack(">HHII", 0x0132, 2, len(date_str), offset_date),
            struct.pack(">HHII", 0x8825, 4, 1, offset_gps),
        ]
    )
    gps_ifd = struct.pack(">H", 0) + struct.pack(">I", 0)  # empty GPS IFD
    tiff = (
        b"MM\x00\x2a"
        + struct.pack(">I", 8)
        + struct.pack(">H", 5)
        + entries
        + struct.pack(">I", 0)
        + make_str
        + model_str
        + date_str
        + gps_ifd
    )
    exif_payload = b"Exif\x00\x00" + tiff
    app1 = b"\xff\xe1" + struct.pack(">H", len(exif_payload) + 2) + exif_payload

    com_payload = b"Comentario sintetico de teste"
    com = b"\xff\xfe" + struct.pack(">H", len(com_payload) + 2) + com_payload

    app13_payload = b"Photoshop 3.0\x00SyntheticIPTC"
    app13 = b"\xff\xed" + struct.pack(">H", len(app13_payload) + 2) + app13_payload

    # Minimal valid 1x1 baseline JPEG (SOI + APP0 + DQT + SOF0 + DHT + SOS + scan + EOI)
    app0 = (
        b"\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    )
    dqt = b"\xff\xdb\x00\x43\x00" + bytes([16] * 64)
    sof0 = b"\xff\xc0\x00\x0b\x08\x00\x01\x00\x01\x01\x01\x11\x00"
    dht_dc = b"\xff\xc4\x00\x15\x00\x01\x01" + bytes(14) + b"\x00\x01"
    dht_ac = b"\xff\xc4\x00\x14\x10\x01" + bytes(15) + b"\x00"
    sos_and_scan = b"\xff\xda\x00\x08\x01\x01\x00\x00\x3f\x00\x7f\x00\xff\xd9"

    return b"\xff\xd8" + app0 + app1 + com + app13 + dqt + sof0 + dht_dc + dht_ac + sos_and_scan
