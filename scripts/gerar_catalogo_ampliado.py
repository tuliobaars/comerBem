#!/usr/bin/env python3
"""Deterministic generator for the expanded catalog (rows with ``origem=ampliado``).

Provenance for the large catalog shipped in comerbem/data/*.csv. It only (re)writes rows
whose ``origem`` is ``ampliado``; core rows (``nucleo``) and items added by people with
``python3 -m comerbem catalogo adicionar`` (``manual``) are never touched.

Content:
* base foods curated by hand, grouped in families that share an approximate nutrition
  profile (per 100 g/ml), storage, shelf life and a synthetic price;
* variants produced by explicit rules only where the product really exists in Brazilian
  supermarkets (e.g. "Polpa de acerola congelada", "Filé de tilápia congelado"); variants
  that are the same food point to their base item via ``equivale_a`` so stock of a variant
  still counts for recipes;
* recipes written as compact specs and validated (every ingredient id must exist and every
  line must convert to the base unit);
* synthetic store offers (ofertas_ampliadas.csv) with store profiles: Atacado Sul is cheap
  for packaged staples, Feira Exemplo for produce/fish and carries no packaged groceries.

Nutrition and prices are approximations for comparison, not authoritative values.

Usage:  python3 scripts/gerar_catalogo_ampliado.py [--verificar]
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import pathlib
import re
import sys
import unicodedata
from dataclasses import dataclass, field

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = ROOT / "comerbem" / "data"
sys.path.insert(0, str(ROOT))

NUTRIENTS = ("kcal", "proteina", "carbo", "gordura", "fibra", "acucar", "gordura_sat", "sodio", "colesterol")
ORIGEM = "ampliado"
MIN_INGREDIENTES = 212 * 20
MIN_RECEITAS = 23 * 10


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def slug(text: str) -> str:
    s = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[^a-z0-9]+", "_", s).strip("_")
    return s if s and s[0].isalpha() else f"x_{s}"


def norm(text: str) -> str:
    s = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return re.sub(r" +", " ", re.sub(r"[^a-z0-9]+", " ", s)).strip()


def adj(base: str, gender: str) -> str:
    """Inflect a Portuguese adjective ending in -o for gender ('m'/'f')."""
    return base[:-1] + "a" if gender == "f" and base.endswith("o") else base


@dataclass
class Profile:
    """Family defaults: nutrition per 100 g/ml, storage, shelf life, synthetic price."""

    cat: str
    nut: tuple[float, ...]
    arm: str = "despensa"
    dias: int = 180
    aberto: int | None = None
    unidade: str = "g"
    preco_kg: float = 10.0  # synthetic BRL per kg / L / dozen-unit
    pacote: tuple[float, str] = (500, "g")  # typical pack for synthetic offers
    feira: bool = False  # sold at the open-air market (Feira Exemplo)
    basico: int = 0


def N(kcal, prot, carb, fat, fib, sugar, sat, na, chol) -> tuple[float, ...]:
    return (kcal, prot, carb, fat, fib, sugar, sat, na, chol)


# Approximate family nutrition profiles (per 100 g or 100 ml).
P: dict[str, Profile] = {
    "fruta": Profile("frutas", N(60, 0.8, 15, 0.3, 2.2, 11, 0.05, 1, 0), "fruteira", 6, 2, preco_kg=9, pacote=(1, "kg"), feira=True),
    "fruta_gel": Profile("frutas", N(50, 0.8, 12, 0.3, 2.0, 9, 0.05, 1, 0), "geladeira", 5, 2, preco_kg=22, pacote=(250, "g"), feira=True),
    "fruta_gorda": Profile("frutas", N(160, 2.0, 9, 14, 6.5, 0.7, 2.1, 5, 0), "fruteira", 5, 1, preco_kg=14, pacote=(1, "kg"), feira=True),
    "fruta_seca": Profile("frutas", N(290, 2.8, 70, 0.5, 7.0, 55, 0.1, 10, 0), "despensa", 240, 60, preco_kg=60, pacote=(200, "g")),
    "polpa": Profile("congelados", N(40, 0.6, 9, 0.2, 1.5, 7, 0.05, 2, 0), "freezer", 365, 2, preco_kg=20, pacote=(400, "g")),
    "suco": Profile("bebidas", N(46, 0.4, 11, 0.1, 0.2, 10, 0.02, 4, 0), "despensa", 365, 5, "ml", 12, (1, "l")),
    "nectar": Profile("bebidas", N(55, 0.2, 13.5, 0.0, 0.1, 12.5, 0.0, 8, 0), "despensa", 365, 5, "ml", 7, (1, "l")),
    "geleia": Profile("doces", N(250, 0.4, 62, 0.1, 1.0, 55, 0.0, 15, 0), "despensa", 365, 30, preco_kg=45, pacote=(320, "g")),
    "doce_calda": Profile("doces", N(180, 0.5, 45, 0.1, 1.5, 40, 0.0, 8, 0), "despensa", 365, 10, preco_kg=30, pacote=(400, "g")),
    "doce_pasta": Profile("doces", N(280, 0.5, 70, 0.1, 2.5, 62, 0.0, 10, 0), "despensa", 365, 30, preco_kg=32, pacote=(400, "g")),
    "fruta_calda": Profile("enlatados", N(80, 0.4, 20, 0.1, 1.0, 18, 0.0, 6, 0), "despensa", 730, 5, preco_kg=28, pacote=(450, "g")),
    "folha": Profile("verduras_legumes", N(20, 1.6, 3.2, 0.3, 2.0, 1.0, 0.05, 20, 0), "geladeira", 4, None, preco_kg=18, pacote=(200, "g"), feira=True),
    "legume": Profile("verduras_legumes", N(30, 1.4, 6, 0.2, 2.4, 3.0, 0.05, 12, 0), "geladeira", 7, 3, preco_kg=8, pacote=(1, "kg"), feira=True),
    "raiz": Profile("verduras_legumes", N(90, 1.5, 21, 0.2, 2.2, 2.5, 0.05, 10, 0), "despensa", 14, None, preco_kg=6, pacote=(1, "kg"), feira=True),
    "erva": Profile("verduras_legumes", N(35, 3.0, 5, 0.6, 3.5, 0.5, 0.1, 20, 0), "geladeira", 5, None, preco_kg=40, pacote=(50, "g"), feira=True),
    "cogumelo": Profile("verduras_legumes", N(30, 3.1, 4.5, 0.3, 2.0, 1.8, 0.05, 6, 0), "geladeira", 6, 3, preco_kg=45, pacote=(200, "g"), feira=True),
    "legume_cong": Profile("congelados", N(45, 2.5, 7.5, 0.4, 3.2, 2.5, 0.05, 30, 0), "freezer", 365, 2, preco_kg=22, pacote=(300, "g")),
    "legume_higien": Profile("verduras_legumes", N(28, 1.5, 5, 0.2, 2.2, 2.5, 0.05, 15, 0), "geladeira", 4, 2, preco_kg=30, pacote=(200, "g")),
    "conserva_veg": Profile("enlatados", N(30, 1.2, 4.5, 0.5, 2.0, 1.5, 0.1, 650, 0), "despensa", 730, 15, preco_kg=40, pacote=(300, "g")),
    "boi": Profile("carnes", N(200, 27, 0, 10, 0, 0, 4.2, 60, 72), "geladeira", 3, None, preco_kg=45, pacote=(1, "kg"), feira=True),
    "boi_nobre": Profile("carnes", N(220, 26, 0, 12.5, 0, 0, 5.2, 58, 75), "geladeira", 3, None, preco_kg=80, pacote=(1, "kg"), feira=True),
    "boi_gordo": Profile("carnes", N(290, 19, 0, 23.5, 0, 0, 9.8, 62, 80), "geladeira", 3, None, preco_kg=38, pacote=(1, "kg"), feira=True),
    "miudo": Profile("carnes", N(135, 20, 3.5, 4.0, 0, 0, 1.4, 75, 290), "geladeira", 2, None, preco_kg=20, pacote=(1, "kg"), feira=True),
    "frango": Profile("carnes", N(190, 18.5, 0, 12.5, 0, 0, 3.5, 70, 90), "geladeira", 2, None, preco_kg=16, pacote=(1, "kg"), feira=True),
    "frango_magro": Profile("carnes", N(160, 31, 0, 3.5, 0, 0, 1.0, 65, 85), "geladeira", 2, None, preco_kg=22, pacote=(1, "kg"), feira=True),
    "ave_outra": Profile("carnes", N(200, 21, 0, 12.5, 0, 0, 3.8, 65, 85), "geladeira", 2, None, preco_kg=30, pacote=(1, "kg")),
    "porco": Profile("carnes", N(240, 21, 0, 17, 0, 0, 6.2, 62, 75), "geladeira", 3, None, preco_kg=25, pacote=(1, "kg"), feira=True),
    "porco_magro": Profile("carnes", N(165, 27, 0, 6.0, 0, 0, 2.1, 55, 70), "geladeira", 3, None, preco_kg=30, pacote=(1, "kg"), feira=True),
    "cordeiro": Profile("carnes", N(250, 20, 0, 19, 0, 0, 8.0, 65, 80), "geladeira", 3, None, preco_kg=70, pacote=(1, "kg")),
    "processada": Profile("congelados", N(240, 15, 7, 17, 0.5, 1.0, 6.5, 650, 55), "freezer", 180, 2, preco_kg=32, pacote=(500, "g")),
    "peixe_magro": Profile("peixes", N(95, 19.5, 0, 1.5, 0, 0, 0.4, 75, 50), "geladeira", 2, None, preco_kg=40, pacote=(1, "kg"), feira=True),
    "peixe_gordo": Profile("peixes", N(190, 20, 0, 12, 0, 0, 2.8, 65, 60), "geladeira", 2, None, preco_kg=65, pacote=(1, "kg"), feira=True),
    "fruto_mar": Profile("peixes", N(90, 17, 2.5, 1.2, 0, 0, 0.3, 300, 150), "geladeira", 1, None, preco_kg=75, pacote=(500, "g"), feira=True),
    "peixe_cong": Profile("congelados", N(100, 19, 0, 2.0, 0, 0, 0.5, 100, 50), "freezer", 270, 2, preco_kg=38, pacote=(1, "kg")),
    "peixe_salgado": Profile("peixes", N(150, 29, 0, 1.5, 0, 0, 0.3, 6500, 80), "geladeira", 90, 3, preco_kg=90, pacote=(1, "kg")),
    "peixe_defumado": Profile("peixes", N(180, 22, 0, 10, 0, 0, 2.2, 1200, 60), "geladeira", 20, 4, preco_kg=120, pacote=(200, "g")),
    "frio": Profile("frios", N(150, 18, 2.5, 7.0, 0, 1.5, 2.5, 1100, 50), "geladeira", 10, 3, preco_kg=55, pacote=(200, "g")),
    "embutido": Profile("frios", N(300, 16, 2.0, 26, 0, 1.0, 9.5, 1200, 70), "geladeira", 30, 7, preco_kg=40, pacote=(500, "g")),
    "linguica": Profile("frios", N(290, 16, 1.5, 25, 0, 0.5, 9.0, 950, 70), "geladeira", 7, 2, preco_kg=28, pacote=(1, "kg"), feira=True),
    "queijo_fresco": Profile("laticinios_ovos", N(250, 17, 3.0, 19, 0, 3.0, 11, 400, 60), "geladeira", 15, 5, preco_kg=50, pacote=(500, "g")),
    "queijo_curado": Profile("laticinios_ovos", N(380, 26, 1.5, 30, 0, 0.5, 18, 750, 95), "geladeira", 60, 15, preco_kg=90, pacote=(300, "g")),
    "queijo_cremoso": Profile("laticinios_ovos", N(270, 8, 3.5, 25, 0, 3.0, 15, 500, 75), "geladeira", 45, 7, preco_kg=48, pacote=(200, "g")),
    "leite": Profile("laticinios_ovos", N(61, 3.2, 4.7, 3.2, 0, 4.7, 1.9, 50, 10), "despensa", 120, 3, "ml", 5.5, (1, "l")),
    "iogurte": Profile("laticinios_ovos", N(90, 3.5, 13, 2.6, 0, 12, 1.6, 55, 8), "geladeira", 30, 3, preco_kg=18, pacote=(170, "g")),
    "lacteo_doce": Profile("laticinios_ovos", N(75, 2.6, 12, 1.8, 0, 11, 1.1, 50, 7), "geladeira", 30, 3, "ml", 10, (900, "ml")),
    "gordura_lactea": Profile("laticinios_ovos", N(700, 0.8, 0.5, 77, 0, 0.5, 48, 450, 210), "geladeira", 90, 30, preco_kg=60, pacote=(200, "g")),
    "creme": Profile("laticinios_ovos", N(240, 2.0, 3.8, 24, 0, 3.5, 15, 40, 75), "geladeira", 60, 3, preco_kg=25, pacote=(200, "g")),
    "pao": Profile("padaria", N(270, 8.5, 50, 3.5, 3.0, 4.5, 0.9, 520, 0), "despensa", 5, 3, preco_kg=18, pacote=(500, "g"), feira=True),
    "pao_doce": Profile("padaria", N(320, 7.5, 55, 8.0, 1.8, 15, 3.2, 380, 25), "despensa", 5, 3, preco_kg=24, pacote=(400, "g"), feira=True),
    "bolo": Profile("padaria", N(360, 5.0, 55, 13, 1.2, 32, 4.0, 280, 50), "despensa", 7, 4, preco_kg=30, pacote=(400, "g"), feira=True),
    "biscoito": Profile("padaria", N(450, 6.5, 68, 17, 2.0, 25, 7.0, 300, 5), "despensa", 180, 30, preco_kg=28, pacote=(200, "g")),
    "biscoito_salgado": Profile("padaria", N(430, 9.5, 68, 13, 3.0, 4.0, 5.0, 850, 0), "despensa", 180, 30, preco_kg=26, pacote=(200, "g")),
    "grao": Profile("graos_farinhas", N(345, 9.0, 72, 2.0, 4.5, 0.8, 0.4, 5, 0), "despensa", 365, 180, preco_kg=9, pacote=(1, "kg")),
    "leguminosa": Profile("graos_farinhas", N(330, 21, 58, 1.5, 17, 2.5, 0.3, 5, 0), "despensa", 365, 180, preco_kg=11, pacote=(1, "kg")),
    "farinha": Profile("graos_farinhas", N(355, 9.0, 75, 1.5, 4.0, 1.0, 0.3, 3, 0), "despensa", 180, 90, preco_kg=8, pacote=(1, "kg")),
    "amido": Profile("graos_farinhas", N(350, 0.3, 87, 0.1, 0.5, 0.0, 0.0, 2, 0), "despensa", 365, 180, preco_kg=10, pacote=(500, "g")),
    "semente": Profile("graos_farinhas", N(520, 20, 20, 42, 18, 1.5, 4.5, 20, 0), "despensa", 365, 90, preco_kg=55, pacote=(200, "g")),
    "castanha": Profile("graos_farinhas", N(600, 18, 20, 50, 7.5, 4.5, 6.5, 5, 0), "despensa", 240, 60, preco_kg=90, pacote=(200, "g")),
    "cereal": Profile("graos_farinhas", N(390, 8.0, 78, 4.5, 5.0, 18, 1.0, 250, 0), "despensa", 240, 45, preco_kg=35, pacote=(300, "g")),
    "massa": Profile("massas", N(355, 12, 72, 1.5, 3.0, 2.5, 0.3, 6, 0), "despensa", 365, 90, preco_kg=12, pacote=(500, "g")),
    "massa_fresca": Profile("massas", N(280, 11, 50, 3.5, 2.2, 1.5, 1.0, 300, 60), "geladeira", 20, 3, preco_kg=35, pacote=(500, "g")),
    "massa_pronta": Profile("massas", N(330, 7.5, 48, 12, 2.0, 2.5, 5.0, 550, 10), "geladeira", 30, 3, preco_kg=25, pacote=(400, "g")),
    "enlatado": Profile("enlatados", N(90, 4.0, 14, 1.5, 3.5, 3.0, 0.3, 380, 0), "despensa", 730, 3, preco_kg=22, pacote=(300, "g")),
    "peixe_lata": Profile("enlatados", N(190, 24, 0, 10, 0, 0, 2.0, 420, 55), "despensa", 730, 2, preco_kg=45, pacote=(170, "g")),
    "especiaria": Profile("temperos_molhos", N(300, 11, 50, 8, 25, 5, 1.5, 60, 0), "despensa", 730, 365, preco_kg=150, pacote=(50, "g"), basico=0),
    "erva_seca": Profile("temperos_molhos", N(270, 10, 50, 5, 35, 4, 1.5, 50, 0), "despensa", 730, 365, preco_kg=180, pacote=(20, "g")),
    "tempero_pronto": Profile("temperos_molhos", N(120, 5, 18, 3.5, 2.0, 5, 0.8, 15000, 0), "despensa", 365, 180, preco_kg=60, pacote=(100, "g")),
    "molho": Profile("temperos_molhos", N(110, 1.5, 18, 3.5, 1.0, 12, 0.6, 900, 0), "despensa", 365, 30, "g", 25, (300, "g")),
    "molho_liquido": Profile("temperos_molhos", N(60, 4.0, 9, 0.5, 0.5, 4.0, 0.1, 3500, 0), "despensa", 730, 180, "ml", 30, (150, "ml")),
    "caldo": Profile("temperos_molhos", N(250, 8, 25, 14, 0.5, 4, 6, 20000, 5), "despensa", 365, 90, preco_kg=80, pacote=(57, "g")),
    "vinagre": Profile("temperos_molhos", N(20, 0, 0.5, 0, 0, 0.4, 0, 5, 0), "despensa", 1095, 365, "ml", 8, (750, "ml")),
    "oleo": Profile("basicos", N(884, 0, 0, 100, 0, 0, 14, 0, 0), "despensa", 540, 90, "ml", 15, (900, "ml")),
    "gordura": Profile("basicos", N(900, 0, 0, 99.5, 0, 0, 40, 0, 95), "despensa", 365, 90, preco_kg=25, pacote=(500, "g")),
    "acucar": Profile("basicos", N(387, 0.1, 99.5, 0, 0, 99, 0, 5, 0), "despensa", 730, 365, preco_kg=5, pacote=(1, "kg")),
    "adocante": Profile("basicos", N(0, 0, 0, 0, 0, 0, 0, 10, 0), "despensa", 730, 365, "ml", 60, (100, "ml")),
    "doce": Profile("doces", N(420, 4.5, 70, 14, 2.0, 55, 7.0, 80, 10), "despensa", 270, 60, preco_kg=40, pacote=(200, "g")),
    "chocolate": Profile("doces", N(540, 7.0, 57, 31, 3.5, 50, 18, 80, 15), "despensa", 270, 60, preco_kg=70, pacote=(90, "g")),
    "confeitaria": Profile("doces", N(360, 3.0, 80, 2.0, 1.0, 40, 1.0, 350, 0), "despensa", 365, 90, preco_kg=30, pacote=(100, "g")),
    "bebida": Profile("bebidas", N(40, 0, 10, 0, 0, 10, 0, 10, 0), "despensa", 270, 3, "ml", 5, (2, "l")),
    "bebida_zero": Profile("bebidas", N(1, 0, 0.1, 0, 0, 0, 0, 15, 0), "despensa", 270, 3, "ml", 5, (2, "l")),
    "agua": Profile("bebidas", N(0, 0, 0, 0, 0, 0, 0, 2, 0), "despensa", 365, 3, "ml", 2, (1.5, "l")),
    "cha": Profile("bebidas", N(250, 10, 45, 2.0, 30, 2.0, 0.5, 20, 0), "despensa", 365, 120, preco_kg=150, pacote=(20, "g")),
    "cafe": Profile("bebidas", N(420, 14, 65, 12, 30, 3, 5, 5, 0), "despensa", 180, 30, preco_kg=45, pacote=(500, "g")),
    "vegetal_bebida": Profile("bebidas", N(40, 0.8, 5.5, 1.5, 0.5, 3.0, 0.2, 50, 0), "despensa", 180, 5, "ml", 18, (1, "l")),
    "alcool_culinario": Profile("bebidas", N(85, 0.1, 2.6, 0, 0, 0.8, 0, 5, 0), "despensa", 730, 10, "ml", 40, (750, "ml")),
    "pronto_cong": Profile("congelados", N(150, 7.5, 16, 6.0, 1.5, 2.5, 2.8, 480, 25), "freezer", 180, 2, preco_kg=35, pacote=(600, "g")),
    "salgado_cong": Profile("congelados", N(280, 8.0, 33, 13, 1.5, 2.0, 5.0, 550, 25), "freezer", 180, 2, preco_kg=35, pacote=(500, "g")),
    "sorvete": Profile("congelados", N(200, 3.5, 25, 10, 0.5, 21, 6.5, 80, 30), "freezer", 365, 30, "ml", 20, (1.5, "l")),
    "leite_po": Profile("laticinios_ovos", N(500, 25, 38, 27, 0, 38, 17, 370, 95), "despensa", 365, 30, preco_kg=45, pacote=(400, "g")),
    "ovo_liquido": Profile("laticinios_ovos", N(143, 12.6, 0.7, 9.5, 0, 0.4, 3.1, 142, 372), "geladeira", 30, 3, "ml", 20, (1, "l")),
    "tofu": Profile("laticinios_ovos", N(80, 8.5, 2.0, 4.8, 0.5, 0.6, 0.7, 10, 0), "geladeira", 20, 4, preco_kg=35, pacote=(300, "g")),
    "mel": Profile("basicos", N(309, 0.4, 84, 0, 0.2, 82, 0, 6, 0), "despensa", 730, 365, preco_kg=45, pacote=(500, "g")),
    "poliol": Profile("basicos", N(240, 0, 100, 0, 0, 0, 0, 0, 0), "despensa", 730, 365, preco_kg=80, pacote=(200, "g")),
    "achocolatado": Profile("doces", N(380, 4.0, 90, 2.5, 3.0, 80, 1.5, 100, 0), "despensa", 365, 60, preco_kg=22, pacote=(400, "g")),
    "refresco_po": Profile("bebidas", N(330, 0.2, 82, 0, 0, 78, 0, 900, 0), "despensa", 365, 30, preco_kg=60, pacote=(25, "g")),
    "suco_conc": Profile("bebidas", N(120, 0.8, 29, 0.2, 0.5, 26, 0.0, 15, 0), "despensa", 365, 10, "ml", 14, (500, "ml")),
    "pronto_fresco": Profile("congelados", N(180, 9, 15, 9, 1.5, 2, 3, 450, 30), "geladeira", 3, None, preco_kg=40, pacote=(500, "g")),
    "salgado_fresco": Profile("padaria", N(290, 8, 30, 15, 1.5, 2, 5, 500, 25), "geladeira", 2, None, preco_kg=45, pacote=(100, "g")),
    "salada_pronta": Profile("verduras_legumes", N(150, 3, 10, 11, 2, 3, 2, 350, 20), "geladeira", 3, None, preco_kg=35, pacote=(300, "g")),
    "carne_assada": Profile("carnes", N(220, 25, 1, 13, 0, 0, 4, 550, 85), "geladeira", 3, None, preco_kg=35, pacote=(1, "kg")),
    "doce_fresco": Profile("doces", N(300, 5, 40, 14, 1, 32, 8, 120, 60), "geladeira", 4, None, preco_kg=50, pacote=(250, "g")),
    "ovo": Profile("laticinios_ovos", N(74, 6.3, 0.6, 5.0, 0, 0.2, 1.6, 70, 186), "geladeira", 21, None, "un", 1.0, (12, "un"), feira=True),
}


@dataclass
class Item:
    nome: str
    perfil: str
    sinonimos: list[str] = field(default_factory=list)
    genero: str = "m"
    nut: tuple[float, ...] | None = None
    arm: str | None = None
    dias: int | None = None
    aberto: int | None = -1  # -1 = profile default
    unidade: str | None = None
    equivale_a: str | None = None
    id: str | None = None
    preco_kg: float | None = None
    peso_un_g: float | None = None
    oferta: bool = True


def parse_items(block: str, perfil: str, default_gender: str = "m") -> list[Item]:
    """One item per line: ``Nome [| sin1; sin2] [| f|m] [| id=...]``."""
    out: list[Item] = []
    for raw in block.strip().splitlines():
        raw = raw.strip()
        if not raw or raw.startswith("#"):
            continue
        parts = [p.strip() for p in raw.split("|")]
        item = Item(nome=parts[0], perfil=perfil, genero=default_gender)
        for extra in parts[1:]:
            if extra in ("f", "m"):
                item.genero = extra
            elif extra.startswith("id="):
                item.id = extra[3:]
            elif extra.startswith("eq="):
                item.equivale_a = extra[3:]
            elif extra.startswith("p="):
                item.perfil = extra[2:]
            elif extra:
                item.sinonimos = [s.strip() for s in extra.split(";") if s.strip()]
        out.append(item)
    return out


# ---------------------------------------------------------------------------
# base foods (hand-curated) — "Nome | sinônimos | gênero"
# ---------------------------------------------------------------------------

FRUTAS = parse_items("""
Abiu
Ameixa | | f
Araçá
Atemoia | | f
Bacuri
Banana-maçã | banana maçã | f
Banana-da-terra | banana da terra; banana comprida | f
Banana-ouro | banana ouro | f
Biribá
Cacau (fruto) | fruto do cacau
Cajá
Caju
Cajá-manga | cajá manga; cajarana
Cambuci
Caqui
Carambola | | f
Coco verde
Cupuaçu
Figo
Fruta-do-conde | fruta do conde; pinha; ata | f
Graviola | | f
Grumixama | | f
Jabuticaba | | f
Jaca | | f
Jambo
Jenipapo
Laranja-bahia | laranja bahia; laranja de umbigo | f
Lima-da-pérsia | lima da pérsia | f
Manga espada | | f
Mangaba | | f
Mangostão
Maracujá-doce | maracujá doce
Marmelo
Murici
Nectarina | | f
Nêspera | ameixa amarela | f
Pera | | f
Pera williams | | f
Pêssego
Pitanga | | f
Pitaya | fruta do dragão | f
Romã | | f
Sapoti
Seriguela | ciriguela | f
Tamarindo
Taperebá
Umbu | imbu
Uvaia | | f
Maçã verde | maçã granny smith | f
Kiwi
Lichia | | f
Tâmara fresca | | f
Melão cantaloupe
Melão gália
Cereja | | f
Goiaba branca | | f
Limão-cravo | limão cravo; limão rosa
Limão-galego | limão galego
Uva rubi | | f
Uva crimson | | f
Uva itália | | f
Kinkan
Rambutã
Cabeludinha | | f
Jamelão | jambolão
Cagaita | | f
Araticum
Ameixa preta fresca | | f
Laranja-pera-rio | laranja pera rio | f
Tangor murcote | murcote
Melancia baby | | f
Banana-prata anã | banana anã | f
""", "fruta")
FRUTAS_GEL = parse_items("""
Framboesa | | f
Mirtilo | blueberry
Amora | | f
Groselha | | f
Physalis | fisális | f
Morango orgânico | | eq=morango
""", "fruta_gel")
FRUTAS_GORDAS = parse_items("""
Coco seco
Pequi
Tucumã
Buriti
Macaúba | | f
Bacaba | | f
Pupunha | | f
""", "fruta_gorda")

# fruits that also exist as organic produce, frozen pulp, juice, nectar, jam
ORGANICAS = ["Abacate", "Abacaxi", "Banana-prata", "Banana-nanica", "Goiaba", "Laranja", "Limão", "Maçã", "Mamão",
             "Manga", "Maracujá", "Melancia", "Melão", "Tangerina", "Uva", "Pera", "Pêssego", "Caqui", "Kiwi",
             "Ameixa", "Figo", "Carambola", "Lima-da-pérsia", "Limão-siciliano", "Acerola", "Coco verde", "Caju",
             "Laranja-bahia", "Banana-maçã", "Banana-da-terra", "Jabuticaba", "Pitanga", "Mirtilo", "Framboesa",
             "Amora", "Cereja", "Nectarina", "Romã", "Graviola", "Pitaya", "Maçã verde", "Goiaba branca"]
POLPAS = ["Cajá", "Caju", "Cupuaçu", "Goiaba", "Graviola", "Manga", "Morango", "Abacaxi", "Bacuri", "Buriti",
          "Cacau (fruto)", "Jabuticaba", "Mangaba", "Pitanga", "Seriguela", "Tamarindo", "Umbu", "Uva", "Taperebá",
          "Murici", "Jaca", "Cajá-manga", "Açaí", "Amora", "Framboesa", "Mirtilo", "Pêssego", "Limão", "Tangerina",
          "Melancia", "Kiwi", "Pitaya", "Coco verde", "Cambuci", "Uvaia", "Maracujá-doce", "Jenipapo", "Abacate",
          "Mamão", "Carambola"]
SUCOS = ["Uva", "Laranja", "Maçã", "Maracujá", "Caju", "Goiaba", "Manga", "Pêssego", "Abacaxi", "Tangerina",
         "Acerola", "Pitanga", "Morango", "Limão", "Caju", "Cajá", "Graviola", "Jabuticaba", "Romã", "Melancia",
         "Amora", "Mirtilo", "Pera", "Cranberry", "Umbu"]
NECTARES = ["Uva", "Laranja", "Maçã", "Maracujá", "Caju", "Goiaba", "Manga", "Pêssego", "Abacaxi", "Tangerina",
            "Acerola", "Morango", "Pera", "Cajá", "Graviola", "Frutas vermelhas", "Damasco", "Limão", "Melancia", "Mamão"]
GELEIAS = ["Morango", "Uva", "Amora", "Framboesa", "Mirtilo", "Goiaba", "Laranja", "Damasco", "Pêssego", "Figo",
           "Abacaxi", "Maracujá", "Pimenta", "Jabuticaba", "Cereja", "Ameixa", "Frutas vermelhas", "Manga", "Cupuaçu",
           "Limão", "Tangerina", "Maçã", "Pitanga", "Cajá", "Groselha", "Mocotó"]
DOCES_CALDA = ["Figo", "Mamão verde", "Abóbora", "Cidra", "Goiaba", "Laranja", "Caju", "Cajá", "Jaca", "Carambola",
               "Banana", "Coco"]
DOCES_PASTA = ["Abóbora", "Banana", "Batata-doce", "Leite com coco", "Mamão", "Figo", "Cupuaçu", "Caju", "Manga", "Pêssego"]
FRUTAS_CALDA = parse_items("""
Pêssego em calda
Figo em calda
Abacaxi em calda
Goiaba em calda | | f
Cereja em calda | | f
Pera em calda | | f
Ameixa em calda | | f
Salada de frutas em calda | | f
Laranja em calda | | f
Damasco em calda
""", "fruta_calda")
FRUTAS_SECAS = parse_items("""
Uva-passa preta | uva passa; passas | f
Uva-passa branca | uva passa branca | f
Ameixa seca | ameixa preta seca | f
Damasco seco | damasco
Tâmara seca | tâmara | f
Figo seco
Banana-passa | banana passa | f
Maçã desidratada | | f
Manga desidratada | | f
Abacaxi desidratado
Cranberry desidratado | cranberry
Goji berry desidratado | goji berry
Mamão desidratado
Pera desidratada | | f
Pêssego desidratado
Kiwi desidratado
Morango desidratado
Banana chips | chips de banana | f
Maçã chips | chips de maçã | f
Coco desidratado em lascas | coco em lascas
Mix de frutas secas | frutas secas
""", "fruta_seca")
FRUTAS_CONGELADAS = parse_items("""
Morango congelado | | eq=morango
Manga em cubos congelada | | f | eq=manga
Frutas vermelhas congeladas | mix de frutas vermelhas | f
Abacaxi em cubos congelado | | eq=abacaxi
Mirtilo congelado | | eq=mirtilo
Framboesa congelada | | f | eq=framboesa
Amora congelada | | f | eq=amora
Banana congelada em rodelas | | f | eq=banana_prata
Cereja congelada | | f | eq=cereja
Maracujá congelado (polpa com sementes) | | eq=maracuja
""", "polpa")

VERDURAS_FOLHA = parse_items("""
Acelga | | f
Almeirão
Alface roxa | | f
Alface romana | | f
Chicória | | f
Escarola | | f
Endívia | | f
Mostarda (folha) | folha de mostarda | f
Taioba | | f
Ora-pro-nóbis
Serralha | | f
Beldroega | | f
Acelga chinesa | couve chinesa; pak choi | f
Couve kale | kale | f
Bertalha | | f
Vinagreira | azedinha; hibisco verde | f
Jambu
Mix de folhas | salada de folhas
Capuchinha | | f
Repolho crespo | repolho savoy
Rúcula selvagem | | f
Espinafre baby
Broto de alfafa
Broto de feijão | moyashi
Broto de brócolis
Microverdes | microgreens
Dente-de-leão | | m
Almeirão roxo
Agrião d'água | | m
Couve toscana | cavolo nero | f
""", "folha", "f")
ERVAS = parse_items("""
Alecrim fresco
Tomilho fresco
Sálvia fresca | | f
Orégano fresco
Manjerona fresca | | f
Estragão fresco
Endro fresco | dill
Cerefólio
Capim-santo | capim cidreira; capim limão
Erva-cidreira | melissa | f
Poejo
Hortelã-pimenta | | f
Manjericão roxo
Culantro | coentro de pasto | m
Alfavaca | | f
Ciboulette | cebolinha francesa | f
Louro fresco
Cúrcuma fresca | açafrão da terra fresco | f
Boldo (folha)
Citronela | | f
Salsa lisa | salsinha lisa | f
""", "erva")
LEGUMES = parse_items("""
Abóbora-menina | abóbora menina | f
Abóbora paulista | | f
Abóbora-de-pescoço | abóbora pescoço; abóbora butternut | f
Abobrinha brasileira | | f
Abobrinha amarela | | f
Berinjela japonesa | | f
Couve-de-bruxelas | couve de bruxelas | f
Couve-rábano | couve rábano | f
Ervilha-torta | ervilha torta | f
Ervilha fresca | | f
Fava fresca | | f
Minimilho | milho baby
Pepino caipira
Pimenta biquinho | | f
Pimenta-de-cheiro | pimenta de cheiro | f
Pimenta malagueta | | f
Pimenta jalapeño | jalapeño | f
Pimenta cambuci | | f
Pimenta murupi | | f
Pimenta-de-bode | pimenta de bode | f
Pimenta habanero | | f
Pimentão amarelo | | m
Rabanete
Nabo
Cenoura baby | | f
Tomate grape
Tomate holandês
Tomate caqui
Tomate verde
Tomate cereja orgânico | | eq=tomate
Alho-poró | alho poró
Salsão | aipo
Funcho | erva doce bulbo
Aspargo fresco
Alcachofra | | f
Chalota | echalota; cebola echalote | f
Cebola pérola | cebolinha pérola | f
Alho negro
Vagem macarrão | | f
Pimentão vermelho orgânico | | eq=pimentao
Milho verde (espiga) orgânico | | eq=milho_espiga
Quiabo orgânico | | eq=quiabo
Palmito pupunha fresco
""", "legume")
RAIZES = parse_items("""
Cará
Batata asterix | batata rosa | f
Batata bolinha | | f
Batata-yacon | yacon | f
Batata-doce roxa | batata doce roxa | f
Batata-doce laranja | batata doce laranja | f
Mandioca amarela | aipim amarelo | f
Mangarito
Araruta (raiz) | | f
Beterraba orgânica | | f | eq=beterraba
Cenoura orgânica | | f | eq=cenoura
Batata orgânica | | f | eq=batata
Mandioca orgânica | | f | eq=mandioca
Batata-doce orgânica | | f | eq=batata_doce
Inhame orgânico | | eq=inhame
""", "raiz")
COGUMELOS = parse_items("""
Champignon fresco | cogumelo paris
Shimeji branco
Shimeji preto
Shiitake fresco
Cogumelo portobello | portobello
Cogumelo eryngui | eryngui
Cogumelo salmão | shimeji salmão
Funghi secchi | funghi seco; porcini seco
Shiitake desidratado
""", "cogumelo")
# vegetables that also exist as organic produce
VERDURAS_ORGANICAS = ["Alface", "Tomate", "Cebola", "Brócolis", "Couve-manteiga", "Rúcula", "Abobrinha", "Pepino",
                      "Pimentão", "Berinjela", "Espinafre", "Agrião", "Abóbora", "Couve-flor", "Repolho", "Chuchu",
                      "Vagem", "Gengibre", "Alho", "Salsinha", "Cebolinha", "Coentro", "Manjericão", "Hortelã", "Almeirão",
                      "Acelga", "Alface roxa", "Rabanete", "Cheiro-verde", "Cenoura baby", "Mandioquinha", "Jiló",
                      "Maxixe", "Cebola-roxa", "Couve kale", "Alho-poró", "Salsão", "Cará", "Batata asterix",
                      "Abobrinha brasileira", "Escarola", "Chicória", "Mix de folhas", "Inhame"]
VERDURAS_CONGELADAS = [("Brócolis", "brocolis"), ("Couve-flor", "couve_flor"), ("Vagem", "vagem"),
                       ("Milho verde", "milho_espiga"), ("Espinafre", "espinafre"), ("Abóbora em cubos", "abobora"),
                       ("Mandioca", "mandioca"), ("Couve-de-bruxelas", None), ("Ervilha-torta", None),
                       ("Cenoura em cubos", "cenoura"), ("Quiabo", "quiabo"), ("Mandioquinha", "mandioquinha"),
                       ("Pimentão em tiras", "pimentao"), ("Cebola picada", "cebola"), ("Seleta de legumes", None),
                       ("Mix de legumes", None), ("Brócolis e couve-flor", None), ("Edamame", None),
                       ("Batata-doce em cubos", "batata_doce"), ("Abobrinha em cubos", "abobrinha"),
                       ("Couve picada", "couve"), ("Cheiro-verde picado", "cheiro_verde"), ("Alho picado", "alho"),
                       ("Legumes para sopa", None), ("Legumes para yakissoba", None)]
VERDURAS_PROCESSADAS = [("Alface higienizada", "alface", "f"), ("Rúcula higienizada", "rucula", "f"),
                        ("Agrião higienizado", "agriao", "m"), ("Couve fatiada", "couve", "f"),
                        ("Repolho fatiado", "repolho", "m"), ("Repolho roxo fatiado", "repolho", "m"),
                        ("Cenoura ralada", "cenoura", "f"), ("Beterraba ralada", "beterraba", "f"),
                        ("Abóbora descascada em cubos", "abobora", "f"), ("Mandioca descascada", "mandioca", "f"),
                        ("Batata descascada", "batata", "f"), ("Mix de folhas higienizado", "mix_de_folhas", "m"),
                        ("Salada mista pronta", None, "f"), ("Brócolis em floretes", "brocolis", "m"),
                        ("Couve-flor em floretes", "couve_flor", "f"), ("Cebola picada fresca", "cebola", "f"),
                        ("Alho descascado", "alho", "m"), ("Cheiro-verde picado fresco", "cheiro_verde", "m"),
                        ("Vagem picada", "vagem", "f"), ("Milho debulhado", "milho_espiga", "m"),
                        ("Kit legumes para sopa", None, "m"), ("Kit yakissoba", None, "m"),
                        ("Chuchu em cubos", "chuchu", "m"), ("Abobrinha fatiada", "abobrinha", "f"),
                        ("Inhame descascado", "inhame", "m"), ("Mandioquinha descascada", "mandioquinha", "f"),
                        ("Espinafre higienizado", "espinafre", "m"), ("Acelga fatiada", "acelga", "f"),
                        ("Salada de repolho com cenoura", None, "f"), ("Palmito pupunha em tiras fresco", None, "m")]
CONSERVAS_VEG = parse_items("""
Pepino em conserva | pepino em conserva agridoce
Picles misto | picles
Cebolinha em conserva | cebola em conserva | f
Pimenta biquinho em conserva | | f
Pimenta malagueta em conserva | | f
Champignon em conserva | cogumelo em conserva
Champignon fatiado em conserva
Alcachofra em conserva | coração de alcachofra | f
Aspargo em conserva
Palmito em rodelas
Palmito picado
Minimilho em conserva
Beterraba em conserva | | f
Jardineira de legumes | | f
Azeitona recheada com pimentão | | f
Azeitona preta fatiada | | f
Azeitona verde sem caroço | | f
Alcaparra | alcaparras | f
Tomate seco | tomate seco em óleo
Berinjela em conserva | antepasto de berinjela | f
Pimentão assado em conserva
Kimchi | kimchi acelga
Gengibre em conserva | gari
Nabo em conserva | takuan
Tremoço em conserva | tremoço
Cebola caramelizada | | f
Cogumelo shimeji em conserva
Pimenta jalapeño em conserva | | f
Couve-flor em conserva | | f
Cenoura em conserva | | f
""", "conserva_veg")

# ---- meat: new cuts (base) + which forms each cut is sold in -----------------
BOI = parse_items("""
Paleta bovina | paleta | f
Peito bovino | peito de boi
Ponta de agulha | | f
Capa de filé | | f
Aba de filé | | f
Ossobuco
Rabada | rabo de boi | f
Costela minga | | f
Costela ripa | costela em ripas | f
Short rib
Fraldão
Carne bovina para ensopado | carne para ensopado | f
Músculo traseiro
Acém com osso
Chuleta | | f
Bisteca bovina | | f
""", "boi")
BOI_NOBRE = parse_items("""
Filé mignon | filé mignon bovino
Miolo de alcatra
Baby beef
T-bone
Ancho | bife ancho
Prime rib
Denver steak
Flat iron
Assado de tiras | asado de tira
Bombom de alcatra
""", "boi_nobre")
BOI_GORDO = parse_items("""
Cupim bovino temperado
Costela bovina desossada | | f
Costelão | costela de chão
Peito bovino com gordura
""", "boi_gordo")
BIFE = ["Alcatra", "Contrafilé", "Patinho", "Coxão mole", "Filé mignon", "Miolo de alcatra", "Maminha", "Coxão duro",
        "Lagarto", "Fraldinha", "Acém", "Paleta bovina", "Capa de filé", "Ancho", "Picanha"]
CUBOS = ["Acém", "Músculo", "Patinho", "Coxão duro", "Paleta bovina", "Peito bovino", "Alcatra", "Maminha", "Coxão mole",
         "Lagarto", "Cupim", "Ponta de agulha", "Filé mignon", "Costela bovina"]
TIRAS = ["Alcatra", "Contrafilé", "Filé mignon", "Patinho", "Coxão mole", "Maminha", "Fraldinha", "Miolo de alcatra"]
MOIDO = ["Acém", "Patinho", "Coxão mole", "Músculo", "Paleta bovina", "Alcatra", "Coxão duro", "Fraldinha", "Peito bovino"]
TEMPERADO = ["Picanha", "Fraldinha", "Maminha", "Costela bovina", "Alcatra", "Contrafilé", "Cupim", "Costela minga",
             "Lombo suíno", "Pernil suíno", "Costelinha suína", "Bisteca suína", "Picanha suína", "Copa-lombo",
             "Coxa de frango", "Sobrecoxa de frango", "Asa de frango", "Peito de frango", "Frango inteiro",
             "Coxa e sobrecoxa de frango", "Coração de frango", "Linguiça toscana", "Tilápia (filé)", "Filé de merluza",
             "Panceta suína", "Carré suíno", "Alcatra em cubos", "Paleta de cordeiro", "Pernil de cordeiro"]
MATURADO = ["Picanha", "Contrafilé", "Ancho", "Filé mignon", "Alcatra", "Fraldinha", "Maminha", "T-bone", "Prime rib", "Chuleta"]
CONGELADO_CARNE = ["Carne moída", "Patinho", "Acém", "Alcatra", "Contrafilé", "Costela bovina", "Músculo", "Fígado bovino",
                   "Peito de frango", "Coxa de frango", "Sobrecoxa de frango", "Asa de frango", "Frango inteiro",
                   "Coxa e sobrecoxa de frango", "Filé de sobrecoxa de frango", "Coração de frango", "Moela de frango",
                   "Pernil suíno", "Lombo suíno", "Costelinha suína", "Bisteca suína", "Linguiça toscana",
                   "Peito de peru", "Sassami de frango", "Cupim", "Picanha"]

PORCO = parse_items("""
Copa-lombo | sobrepaleta; copa lombo | f
Paleta suína | | f
Picanha suína | | f
Carré suíno | carré de porco
Secreto suíno | secreto
Pé de porco
Orelha de porco | | f
Rabo de porco
Joelho de porco | eisbein
Toucinho fresco | toucinho
Leitão
Suã | espinhaço de porco | f
Costela suína | costela de porco inteira | f
Carne suína moída | carne de porco moída | f
Língua suína | | f
""", "porco")
PORCO_MAGRO = parse_items("""
Filé mignon suíno
Lombo suíno em bifes | bife de lombo | eq=lombo_suino
Pernil suíno em cubos | | eq=pernil
Lombo suíno em cubos | | eq=lombo_suino
Paleta suína em cubos | | f | eq=paleta_suina
""", "porco_magro")
FRANGO = parse_items("""
Coxa e sobrecoxa de frango | coxa e sobrecoxa | f
Filé de sobrecoxa de frango | sobrecoxa desossada
Peito de frango com osso | | eq=peito_frango
Pé de frango | pés de frango
Fígado de frango | fígado de galinha
Pescoço de frango
Carcaça de frango | dorso de frango | f
Frango caipira | galinha caipira
Frango a passarinho | frango em pedaços
Frango orgânico | | eq=frango_inteiro
Frango moído | carne de frango moída
""", "frango")
FRANGO_MAGRO = parse_items("""
Sassami de frango | filezinho de frango; sassami
Peito de frango em cubos | | eq=peito_frango
Peito de frango em tiras | iscas de frango | eq=peito_frango
Peito de frango desfiado | frango desfiado | eq=peito_frango
Peito de frango orgânico | | eq=peito_frango
""", "frango_magro")
AVES = parse_items("""
Peru inteiro | peru
Chester
Pato
Peito de pato
Codorna | | f
Galinha-d'angola | galinha d angola | f
Coxa de peru | | f
""", "ave_outra")
CORDEIRO = parse_items("""
Pernil de cordeiro
Paleta de cordeiro | | f
Carré de cordeiro
Costela de cordeiro | | f
Lombo de cordeiro
Cordeiro em cubos
Carne de cabrito | cabrito | f
Carne de bode | bode | f
Pernil de cabrito
Coelho
Coxa de rã | rã | f
""", "cordeiro")
MIUDOS = parse_items("""
Língua bovina | língua de boi | f
Coração bovino
Rim bovino
Bucho bovino | dobradinha
Mocotó
Osso com tutano | tutano
Fígado suíno
Coração suíno
Moela de peru | | f
Miúdos de frango | miúdos
""", "miudo")
PROCESSADAS = parse_items("""
Hambúrguer bovino | hambúrguer de carne
Hambúrguer de frango
Hambúrguer de picanha
Hambúrguer de costela
Hambúrguer de peixe
Almôndega bovina | almôndegas | f
Almôndega de frango | | f
Kafta | | f
Nuggets de frango | nuggets
Filé de frango empanado | steak de frango
Frango empanado crocante
Espetinho de carne | espeto de carne
Espetinho de frango
Espetinho de coração de frango
Espetinho misto
Quibe cru congelado
Linguiça de frango congelada | | f
Hambúrguer vegetal | hambúrguer plant based
Almôndega vegetal | | f
Carne vegetal moída | | f
""", "processada")

# ---- fish & seafood --------------------------------------------------------
PEIXES_MAGROS = parse_items("""
Corvina | | f
Robalo
Linguado
Badejo
Garoupa | | f
Namorado
Dourado-do-mar | dourado do mar; mahi mahi
Pintado | surubim
Pirarucu
Tucunaré
Cação
Pargo
Cioba | | f
Pescadinha | | f
Manjuba | | f
Bagre
Curimbatá
Traíra | | f
Piramutaba | | f
Filhote
Abadejo | polaca
Hadoque
Peixe-espada | peixe espada
Xaréu
Olho-de-boi | olho de boi
Carapeba | | f
Parati
Tilápia inteira | | f | eq=tilapia
Pescada-branca inteira | | f | eq=pescada
Merluza em posta | | f | eq=merluza
""", "peixe_magro", "m")
PEIXES_GORDOS = parse_items("""
Tambaqui
Pacu
Truta | | f
Anchova | enchova | f
Atum fresco
Cavalinha | | f
Matrinxã
Bonito
Sororoca | | f
Jaraqui
Salmão inteiro | | eq=salmao
Costela de tambaqui | | f
""", "peixe_gordo")
FRUTOS_MAR = parse_items("""
Lagosta | | f
Lagostim
Lula | | f
Polvo
Carne de siri | siri | f
Caranguejo
Vieira | | f
Sururu
Camarão sete-barbas | camarão sete barbas
Camarão VG | camarão grande
Camarão pistola
Camarão de água doce | pitu
Camarão limpo | | eq=camarao
Lula em anéis | anéis de lula | f | eq=lula
Ova de peixe | | f
""", "fruto_mar")
FILE = ["Corvina", "Robalo", "Linguado", "Badejo", "Garoupa", "Namorado", "Dourado-do-mar", "Pintado", "Pirarucu",
        "Tucunaré", "Pescada", "Merluza", "Salmão", "Truta", "Anchova", "Atum fresco", "Pargo", "Abadejo", "Hadoque",
        "Tambaqui", "Pacu", "Cação", "Peixe-espada", "Tainha", "Cavalinha", "Pescadinha", "Sardinha fresca", "Filhote",
        "Bagre", "Traíra", "Piramutaba", "Dourado-do-mar", "Olho-de-boi", "Matrinxã"]
POSTA = ["Cação", "Pintado", "Dourado-do-mar", "Badejo", "Garoupa", "Robalo", "Salmão", "Pescada", "Namorado",
         "Tambaqui", "Pirarucu", "Atum fresco", "Filhote", "Corvina", "Cavalinha", "Anchova"]
CONGELADO_PEIXE = ["Filé de merluza", "Tilápia (filé)", "Filé de pescada", "Filé de salmão", "Camarão", "Lula",
                   "Polvo", "Filé de abadejo", "Filé de hadoque", "Posta de cação", "Filé de pintado", "Camarão sete-barbas",
                   "Camarão VG", "Mexilhão", "Filé de corvina", "Filé de linguado", "Filé de robalo", "Filé de tambaqui",
                   "Carne de siri", "Posta de pintado", "Filé de pirarucu", "Lagosta", "Filé de truta", "Sardinha fresca"]
DEFUMADO = ["Salmão", "Truta", "Atum fresco", "Tainha", "Sardinha fresca", "Cavalinha", "Bacalhau", "Peixe-espada"]
BACALHAU = parse_items("""
Bacalhau do Porto | gadus morhua | eq=bacalhau
Bacalhau saithe | saithe | eq=bacalhau
Bacalhau ling | ling | eq=bacalhau
Bacalhau zarbo | zarbo | eq=bacalhau
Bacalhau desfiado | | eq=bacalhau
Lombo de bacalhau dessalgado | bacalhau dessalgado | eq=bacalhau
Camarão seco | camarão salgado
""", "peixe_salgado")
EMPANADOS_MAR = parse_items("""
Iscas de peixe empanadas | | f
Filé de peixe empanado
Camarão empanado
Anéis de lula empanados
Kani-kama | kani; surimi
Bolinho de bacalhau congelado
""", "salgado_cong")

# ---- cold cuts ---------------------------------------------------------------
FRIOS = parse_items("""
Presunto parma | presunto cru italiano
Presunto cru
Presunto tender | tender
Apresuntado
Blanquet de peru
Lombo canadense
Copa | | f
Pastrami
Rosbife
Peito de peru light
Queijo de porco | presunto de cabeça
Peito de frango defumado
Lombo defumado
Bacon de peru
""", "frio")
EMBUTIDOS = parse_items("""
Salame hamburguês
Salame milano
Mortadela bologna | | f
Mortadela de frango | | f
Mortadela defumada | | f
Salsichão
Salsicha de frango | | f
Salsicha alemã | bockwurst | f
Chouriço
Morcela | | f
Torresmo | pururuca
Guanciale
Bacon manta
Pancetta enrolada | | f
Salame tipo copa
Linguiça tipo paio | | f
""", "embutido")
LINGUICAS = parse_items("""
Linguiça portuguesa
Linguiça de frango
Linguiça de pernil
Linguiça cuiabana
Linguiça mineira
Linguiça apimentada
Linguiça de cordeiro
Linguiça fininha
Linguiça de costela
Linguiça caseira
Linguiça de javali
Linguiça de lombo
""", "linguica", "f")
FATIADO = ["Mortadela", "Salame", "Peito de peru", "Apresuntado", "Blanquet de peru", "Lombo canadense", "Copa",
           "Pastrami", "Rosbife", "Presunto parma", "Salame milano", "Mortadela bologna", "Salame hamburguês",
           "Presunto tender", "Peito de peru light", "Lombo defumado", "Peito de frango defumado"]

# ---- dairy & eggs ------------------------------------------------------------
QUEIJOS_FRESCOS = parse_items("""
Queijo minas frescal | minas frescal
Queijo minas padrão | minas padrão
Queijo de manteiga | queijo manteiga
Queijo cottage | cottage
Queijo quark | quark
Muçarela de búfala | mussarela de búfala | f
Queijo burrata | burrata
Queijo feta | feta
Queijo de cabra fresco
Queijo branco
Ricota fresca | | f
Queijo minas light
Queijo petit suisse | petit suisse
""", "queijo_fresco")
QUEIJOS_CURADOS = parse_items("""
Queijo meia cura | meia cura
Queijo canastra | canastra
Queijo provolone | provolone
Queijo gorgonzola | gorgonzola
Queijo cheddar | cheddar
Queijo gouda | gouda
Queijo emmental | emmental
Queijo gruyère | gruyère
Queijo estepe | estepe
Queijo do reino | queijo reino
Queijo pecorino | pecorino
Queijo grana padano | grana padano
Queijo tipo suíço
Queijo maasdam | maasdam
Queijo de cabra curado
Queijo prato light
Queijo parmesão ralado
Queijo ralado | queijo ralado tradicional
""", "queijo_curado")
QUEIJOS_CREMOSOS = parse_items("""
Queijo brie | brie
Queijo camembert | camembert
Cream cheese
Cream cheese light
Requeijão light
Requeijão zero lactose
Requeijão com cheddar
Queijo cremoso para pizza
Mascarpone
Creme azedo | sour cream
""", "queijo_cremoso")
QUEIJO_FORMAS = {  # cheese -> forms sold (fatiado / ralado / em cubos / light / zero lactose)
    "Queijo muçarela": ["fatiado", "ralado", "em cubos", "light", "zero lactose"],
    "Queijo prato": ["fatiado", "zero lactose"],
    "Queijo parmesão": ["em lascas", "em peça"],
    "Queijo provolone": ["fatiado", "ralado"],
    "Queijo minas frescal": ["light", "zero lactose"],
    "Queijo coalho": ["em espetos", "em barra"],
    "Queijo gouda": ["fatiado"],
    "Queijo cheddar": ["fatiado", "ralado"],
    "Queijo emmental": ["fatiado"],
    "Queijo gruyère": ["ralado"],
    "Queijo colonial": ["fatiado"],
    "Queijo meia cura": ["fatiado"],
    "Queijo do reino": ["ralado"],
    "Queijo gorgonzola": ["em cubos"],
    "Queijo estepe": ["fatiado"],
    "Queijo tipo suíço": ["fatiado"],
    "Ricota fresca": ["light"],
}
LEITES = parse_items("""
Leite zero lactose
Leite desnatado zero lactose
Leite de cabra
Leite tipo A
Leite orgânico
Leite fermentado
Kefir
Coalhada | | f
Coalhada seca | | f | p=queijo_cremoso
Leite com chocolate pronto | achocolatado pronto | p=lacteo_doce
""", "leite")
LEITES_PO = parse_items("""
Leite em pó integral
Leite em pó desnatado | | p=leite_po
Leite em pó zero lactose
Composto lácteo
""", "leite_po")
SABORES_IOGURTE = ["morango", "coco", "ameixa", "pêssego", "frutas vermelhas", "baunilha", "maracujá", "abacaxi",
                   "mel", "manga", "banana", "limão", "chocolate", "graviola"]
SABORES_BEBIDA_LACTEA = ["morango", "chocolate", "coco", "salada de frutas", "pêssego", "ameixa", "baunilha", "banana"]
IOGURTES = parse_items("""
Iogurte grego natural
Iogurte grego tradicional
Iogurte grego de morango
Iogurte grego de mel
Iogurte grego de frutas vermelhas
Iogurte grego de coco
Iogurte desnatado
Iogurte natural desnatado
Iogurte zero lactose
Iogurte proteico
Iogurte natural integral orgânico | | eq=iogurte_natural
""", "iogurte")
CREMES = parse_items("""
Chantilly
Creme de leite light
Creme de leite zero lactose
Creme vegetal
Manteiga de garrafa | | f
Manteiga ghee | ghee | f
Manteiga light | | f
Manteiga zero lactose | | f
Margarina light | | f
Margarina sem sal | | f
Creme de ricota
Leite condensado semidesnatado
Leite condensado zero lactose
Doce de leite cremoso
""", "creme")
OVOS = parse_items("""
Ovo caipira | ovos caipiras | eq=ovo
Ovo orgânico | ovos orgânicos | eq=ovo
Ovo de codorna | ovos de codorna
Ovo de pata | ovos de pata
Ovo jumbo | | eq=ovo
""", "ovo")
OVOS_LIQUIDOS = parse_items("""
Ovo líquido pasteurizado
Clara de ovo pasteurizada | claras pasteurizadas | f
Gema pasteurizada | | f
Ovo em pó | | p=leite_po
""", "ovo_liquido")

# ---- bakery ------------------------------------------------------------------
PAES = parse_items("""
Pão de forma multigrãos
Pão de forma sem casca
Pão de leite
Pão brioche | brioche
Bisnaguinha | | f
Pão sírio | pão árabe
Pão folha
Pão ciabatta | ciabatta
Baguete | | f
Pão italiano
Pão australiano
Pão de centeio
Pão de milho
Pão de hambúrguer
Pão de cachorro-quente | pão de hot dog
Pão de batata
Pão sovado
Broa de milho | | f
Pão integral de padaria
Pão de fermentação natural | pão de longa fermentação
Pão sem glúten
Pão pita
Wrap de trigo | tortilha de trigo; rap10
Tortilha de milho | | f
Pão de alho
Pão de forma zero açúcar
Pão preto
Pão francês integral | | eq=pao_frances
Bisnaga
Pão de coco
""", "pao")
PAES_DOCES = parse_items("""
Pão doce
Rosca doce | | f
Croissant
Sonho
Pão de mel
Pão de ló
Panetone | panettone
Chocotone
Colomba pascal | | f
Cuca de farofa | | f
Cuca de goiabada | | f
Cuca de maçã | | f
Cuca de morango | | f
Cuca de chocolate | | f
Rosca de coco | | f
Chipa | | f
Pão de queijo de padaria
Bolo de rolo
Pudim de padaria
Broa de fubá | | f
""", "pao_doce")
BOLOS = ["chocolate", "cenoura", "laranja", "coco", "fubá", "formigueiro", "milho", "banana", "limão", "mármore",
          "aipim", "maçã com canela", "red velvet"]
BISCOITOS = parse_items("""
Biscoito maisena
Biscoito maria
Biscoito de leite
Biscoito de coco
Biscoito amanteigado
Biscoito integral
Biscoito champanhe
Biscoito goiabinha
Sequilho
Biscoito de nata
Biscoito de gengibre
Rosquinha de coco | | f
Rosquinha de chocolate | | f
Rosquinha de leite | | f
Biscoito de polvilho doce
Biscoito de aveia e mel
""", "biscoito")
SABORES_RECHEADO = ["chocolate", "morango", "baunilha", "limão", "coco", "doce de leite", "chocolate branco", "maracujá"]
SABORES_WAFER = ["chocolate", "morango", "baunilha", "limão", "coco", "avelã"]
SABORES_COOKIE = ["gotas de chocolate", "aveia e passas", "castanha", "integral", "chocolate duplo", "baunilha"]
BISCOITOS_SALGADOS = parse_items("""
Biscoito de polvilho salgado
Biscoito de queijo
Biscoito salgado integral
Torrada integral | | f
Torrada multigrãos | | f
Grissini
Palitos salgados
Biscoito de arroz
Biscoito de arroz integral
Tostinhas | | f
Bolacha de água e sal integral | | f
Biscoito cracker de gergelim
""", "biscoito_salgado")

# ---- grains, legumes, flours, seeds, nuts ---------------------------------------
ARROZES = parse_items("""
Arroz parboilizado
Arroz parboilizado integral
Arroz arbóreo | arroz para risoto
Arroz carnaroli
Arroz basmati
Arroz jasmim
Arroz negro
Arroz vermelho
Arroz selvagem
Arroz cateto integral
Arroz sete grãos | mix de arroz integral
Arroz japonês | arroz para sushi
Arroz branco orgânico | | eq=arroz_branco
Arroz integral orgânico | | eq=arroz_integral
Arroz parboilizado orgânico | | eq=arroz_parboilizado
""", "grao")
FEIJOES = parse_items("""
Feijão jalo
Feijão bolinha
Feijão vermelho
Feijão rosinha
Feijão azuki | azuki
Feijão mungo | feijão moyashi
Feijão manteiguinha | feijão manteiguinha de santarém
Feijão roxinho
Feijão canário
Feijão andu | guandu
Feijão carioca orgânico | | eq=feijao_carioca
Feijão preto orgânico | | eq=feijao_preto
Lentilha vermelha | | f
Lentilha verde | | f
Lentilha beluga | lentilha preta | f
Lentilha orgânica | | f | eq=lentilha
Grão-de-bico orgânico | | eq=grao_de_bico
Ervilha partida | ervilha seca partida | f
Ervilha seca inteira | | f
Fava seca | | f
Soja em grão | | f
Feijão-fradinho orgânico | | eq=feijao_fradinho
Feijão branco orgânico | | eq=feijao_branco
""", "leguminosa")
PTS = parse_items("""
Proteína texturizada de soja clara miúda | pts clara; proteína de soja | f
Proteína texturizada de soja escura miúda | pts escura | f
Proteína texturizada de soja clara graúda | | f
Proteína texturizada de soja escura graúda | | f
Farinha de soja | | f
Tofu | | p=tofu
Tofu defumado | | p=tofu
Tempeh | | p=tofu
Seitan | | p=tofu
""", "leguminosa")
GRAOS = parse_items("""
Quinoa em grãos | quinoa | f
Quinoa vermelha | | f
Quinoa preta | | f
Quinoa em flocos | | f
Amaranto em flocos
Amaranto em grãos
Cevada em grãos | cevadinha | f
Trigo em grão
Triguilho | trigo para quibe
Cuscuz marroquino
Sêmola de trigo | semolina | f
Aveia em flocos finos | | f
Aveia em flocos grossos | | f
Farelo de aveia
Trigo-sarraceno | trigo sarraceno
Painço
Canjica amarela | | f
Canjiquinha | quirera | f
Xerém
Milho para mungunzá salgado
Arroz em flocos
Flocos de milho sem açúcar
Farelo de trigo
Gérmen de trigo
""", "grao")
CEREAIS = parse_items("""
Granola tradicional | granola | f
Granola sem açúcar | | f
Granola com mel | | f
Granola de frutas vermelhas | | f
Cereal de flocos de milho açucarado | sucrilhos
Cereal matinal de chocolate
Muesli
Cereal de arroz
Pipoca de micro-ondas natural | | f
Pipoca de micro-ondas sabor manteiga | | f
Pipoca doce pronta | | f
Barra de cereal de frutas vermelhas | | f
Barra de cereal de banana | | f
Barra de cereal de chocolate | | f
Barra de proteína | | f
""", "cereal")
FARINHAS = parse_items("""
Farinha de trigo integral | | f
Farinha de trigo com fermento | | f
Farinha de trigo tipo 2 | | f
Farinha de centeio | | f
Farinha de arroz | | f
Farinha de milho amarela | | f
Farinha de mandioca crua | | f
Farinha de mandioca amarela | | f
Farinha uarini | uarini | f
Farinha de tapioca | tapioca granulada | f
Farinha de amêndoa | | f
Farinha de coco | | f
Farinha de grão-de-bico | | f
Farinha de banana verde | | f
Farinha de linhaça | | f
Farinha de quinoa | | f
Farinha de aveia | | f
Farinha láctea | | f
Farinha de castanha-de-caju | | f
Panko
Fubá de canjica
Polenta pronta | | f
Farinha para pastel | | f
Farinha para empanar | | f
Mistura para pão de queijo | | f
Mistura para tapioca pronta | | f
""", "farinha", "f")
AMIDOS = parse_items("""
Fécula de batata | | f
Fécula de mandioca | | f
Araruta em pó | polvilho de araruta | f
Sagu
Goma xantana | | f
""", "amido")
SEMENTES = parse_items("""
Chia | | f
Linhaça dourada | | f
Linhaça marrom | | f
Gergelim branco
Gergelim preto
Semente de girassol | | f
Semente de abóbora | | f
Psyllium
Mix de sementes
""", "semente")
CASTANHAS = parse_items("""
Amêndoa | amêndoas | f
Noz | nozes | f
Noz-pecã | noz pecã | f
Avelã | | f
Pistache
Macadâmia | | f
Baru
Amendoim cru
Amendoim sem pele
Amendoim japonês
Mix de castanhas
Castanha-de-caju torrada e salgada | | f | eq=castanha_caju
Castanha-do-pará orgânica | | f | eq=castanha_para
Amêndoa laminada | | f | eq=amendoa
Amêndoa torrada | | f | eq=amendoa
Pistache torrado e salgado | | eq=pistache
Pasta de amendoim integral | pasta de amendoim | f
Pasta de amendoim com cacau | | f
Pasta de castanha-de-caju | | f
Tahine | pasta de gergelim
Manteiga de amêndoa | | f
""", "castanha")

# ---- pasta -------------------------------------------------------------------
MASSAS = parse_items("""
Macarrão talharim | talharim
Macarrão fettuccine | fettuccine
Macarrão linguine | linguine
Macarrão bucatini | bucatini
Macarrão cabelo de anjo | cabelo de anjo
Macarrão pappardelle | pappardelle
Macarrão farfalle | gravatinha; farfalle
Macarrão rigatoni | rigatoni
Macarrão conchinha | conchinha
Conchiglione
Macarrão ave-maria | ave maria
Macarrão argolinha | argolinha
Macarrão letrinha | letrinha
Macarrão padre-nosso | padre nosso
Macarrão cotovelo | chifrinho
Massa para canelone | canelone | f
Macarrão orzo | risoni; orzo
Macarrão de arroz | bifum; vermicelli de arroz
Macarrão udon | udon
Macarrão soba | soba
Macarrão para yakissoba | macarrão yakissoba
Macarrão de grão-de-bico
Macarrão de feijão
Espaguete integral | | eq=macarrao_espaguete
Penne integral | | eq=macarrao_penne
Parafuso integral | | eq=macarrao_parafuso
Espaguete com ovos | | eq=macarrao_espaguete
Parafuso com ovos | | eq=macarrao_parafuso
Penne com ovos | | eq=macarrao_penne
Talharim com ovos | | eq=macarrao_talharim
Espaguete sem glúten | | eq=macarrao_espaguete
Penne sem glúten | | eq=macarrao_penne
Parafuso sem glúten | | eq=macarrao_parafuso
Lasanha sem glúten | | f | eq=lasanha
Massa para lasanha integral | | f | eq=lasanha
Espaguete grano duro | | eq=macarrao_espaguete
Penne grano duro | | eq=macarrao_penne
""", "massa")
MASSAS_FRESCAS = parse_items("""
Massa fresca para lasanha | | f | eq=lasanha
Talharim fresco | | eq=macarrao_talharim
Fettuccine fresco | | eq=macarrao_fettuccine
Espaguete fresco | | eq=macarrao_espaguete
Capeletti de carne
Capeletti de frango
Capeletti de queijo
Ravioli de ricota e espinafre
Ravioli de queijo
Ravioli de carne
Ravioli de funghi
Tortellini de queijo
Agnolotti de carne
Nhoque recheado com queijo
Nhoque de mandioquinha
Nhoque de abóbora
Massa de pastel | | f
Massa de pastel de rolo | | f
Massa de pizza | | f
Massa folhada | | f
Massa podre para torta | | f
Massa de rolinho primavera | | f
Massa de guioza | | f
Massa de empanada | | f
Massa para tapioca | | f | eq=goma_tapioca
""", "massa_fresca")

# ---- canned & jarred -----------------------------------------------------------
ENLATADOS = parse_items("""
Seleta de legumes em lata | seleta de legumes | f
Grão-de-bico cozido em lata
Feijão preto cozido pronto
Feijão carioca cozido pronto
Tomate pelado
Tomate pelado em cubos
Passata de tomate | | f
Purê de tomate
Polpa de tomate | | f
Molho de tomate com manjericão
Molho de tomate com azeitona
Molho de tomate sabor pizza | molho de pizza
Molho bolonhesa pronto
Molho de tomate orgânico | | eq=molho_tomate
Molho de tomate refogado
Milho verde orgânico em conserva | | eq=milho_lata
Ervilha e milho em conserva | | f
Cogumelo paris inteiro em lata
Feijoada em lata | | f
Dobradinha em lata | | f
Creme de coco
Leite de coco light | | eq=leite_coco
Salsicha em lata | | f
Carne bovina em conserva | corned beef | f
Milho cremoso em lata
""", "enlatado")
PEIXES_LATA = parse_items("""
Atum em pedaços
Atum light em água
Atum com azeite
Sardinha com molho de tomate | | f
Sardinha em óleo | | f
Sardinha com limão | | f
Cavalinha em lata | | f
Salmão em lata
Patê de atum
Patê de frango
Patê de presunto
Patê de fígado
Mexilhão em conserva
Lula em conserva | | f
Polvo em conserva
""", "peixe_lata")

# ---- spices, herbs, seasonings ---------------------------------------------------
ESPECIARIAS = parse_items("""
Açafrão-da-terra em pó | cúrcuma em pó; açafrão da terra
Noz-moscada | noz moscada | f
Pimenta calabresa | | f
Pimenta caiena | | f
Pimenta-da-jamaica | pimenta da jamaica | f
Pimenta rosa | | f
Pimenta síria | | f
Pimenta branca | | f
Pimenta-do-reino em grãos | | f | eq=pimenta_do_reino
Cardamomo
Anis-estrelado | anis estrelado
Erva-doce (semente) | sementes de erva doce | f
Coentro em grão
Mostarda em grão | | f
Zimbro
Curry em pó | curry
Garam masala
Cinco especiarias chinesas | | f
Gengibre em pó
Alho em pó
Cebola em pó | | f
Alho desidratado em flocos
Cebola desidratada | | f
Chili em pó
Açafrão em pistilos | açafrão espanhol
Lemon pepper
Chimichurri seco
Zaatar
Baharat
Sumac
Ras el hanout
Tempero baiano
Ervas finas | | f
Ervas de Provence | | f
Canela em pau | | f | eq=canela
Cravo em pó | | eq=cravo
Páprica doce em pó | | f | eq=paprica
Colorau orgânico | | eq=colorau
Urucum em sementes
Pimenta-do-reino moída na hora | | f | eq=pimenta_do_reino
Cominho em grão | | eq=cominho
""", "especiaria")
SAIS = parse_items("""
Sal rosa do Himalaia | sal rosa
Sal marinho
Flor de sal | | f
Sal light
Sal de ervas
Sal grosso para churrasco temperado
Sal defumado
""", "tempero_pronto")
ERVAS_SECAS = ["Manjericão", "Tomilho", "Alecrim", "Sálvia", "Manjerona", "Salsa", "Cebolinha", "Cheiro-verde",
               "Hortelã", "Endro", "Estragão", "Coentro", "Louro em pó", "Orégano em folhas"]
TEMPEROS_PRONTOS = parse_items("""
Tempero completo
Alho e sal | pasta de alho e sal
Tempero para carne
Tempero para frango
Tempero para peixe
Tempero para legumes
Tempero para arroz
Tempero para feijão
Tempero para churrasco
Tempero sírio
Glutamato monossódico | realçador de sabor
Sazón para carnes
Amaciante de carne
""", "tempero_pronto")
MOLHOS = parse_items("""
Molho barbecue
Molho rosé
Molho tártaro
Pesto de manjericão
Molho branco pronto
Molho madeira
Molho quatro queijos
Molho agridoce
Molho de alho
Molho para salada caesar
Molho para salada italiano
Molho para salada de mostarda e mel
Molho de iogurte
Mostarda dijon | | f
Mostarda escura | | f
Mostarda amarela | | f
Mostarda com mel | | f
Maionese light | | f
Maionese vegana | | f
Maionese temperada | | f
Ketchup picante
Molho chipotle
Missô | pasta de soja
Wasabi em pasta
Raiz-forte em pasta | | f
Creme balsâmico
Chutney de manga
Homus | hummus
Guacamole
Molho de queijo cheddar
Vinagrete pronto
""", "molho")
MOLHOS_LIQUIDOS = parse_items("""
Shoyu light
Molho tarê
Molho teriyaki
Molho de ostra
Molho hoisin
Molho sriracha
Molho de peixe
Tucupi
Molho de pimenta jalapeño
Molho de pimenta habanero
Molho de pimenta verde
Tempero líquido para churrasco
Fumaça líquida | | f
Suco de limão concentrado
Molho shoyu sem glúten
Leite de coco caseiro
""", "molho_liquido")
VINAGRES = parse_items("""
Vinagre de vinho tinto
Vinagre de vinho branco
Vinagre balsâmico
Vinagre de arroz
Vinagre de maçã orgânico | | eq=vinagre
Vinagre de coco
Vinagre de jabuticaba
Mirin
""", "vinagre")
CALDOS = parse_items("""
Caldo de carne em tablete
Caldo de legumes em tablete
Caldo de bacon em tablete
Caldo de costela em tablete
Caldo de picanha em tablete
Caldo de galinha em pó | | eq=caldo_galinha
Caldo de carne em pó
Caldo de legumes em pó
Caldo de peixe em tablete
Caldo de camarão em tablete
Caldo de galinha caseiro congelado
Caldo de legumes sem sal
Hondashi | caldo de peixe japonês
""", "caldo")

# ---- oils & fats -------------------------------------------------------------------
OLEOS = parse_items("""
Óleo de canola
Óleo de girassol
Óleo de milho
Óleo de algodão
Óleo de coco extravirgem
Óleo de coco sem sabor
Óleo de gergelim torrado
Óleo de abacate
Óleo composto | óleo composto soja e oliva
Azeite de oliva tipo único
Azeite aromatizado com alho
Azeite trufado
Óleo de linhaça
Azeite de oliva orgânico | | eq=azeite
Óleo de girassol alto oleico
""", "oleo")
GORDURAS = parse_items("""
Banha de porco | banha | f
Gordura vegetal | gordura vegetal hidrogenada | f
Gordura de palma | | f
Manteiga de cacau | | f
Toucinho defumado em cubos
""", "gordura")

# ---- sugar, sweets, baking ---------------------------------------------------------
ACUCARES = parse_items("""
Açúcar demerara
Açúcar de coco
Açúcar de confeiteiro | açúcar impalpável
Açúcar orgânico
Açúcar light
Açúcar invertido
Xarope de glicose
Rapadura | | f
Mel de abelha | mel | p=mel
Mel de eucalipto | | p=mel
Mel de laranjeira | | p=mel
Mel silvestre | | p=mel
Melaço de cana
Xarope de bordo | maple syrup
Xarope de agave
""", "acucar")
ADOCANTES = parse_items("""
Adoçante de stévia
Adoçante de sucralose
Adoçante de aspartame
Xilitol | | p=poliol
Eritritol | | p=poliol
Adoçante de monk fruit
""", "adocante")
CHOCOLATES = parse_items("""
Chocolate ao leite | chocolate ao leite em barra
Chocolate meio amargo
Chocolate amargo 70%
Chocolate branco
Chocolate para cobertura ao leite
Chocolate para cobertura meio amargo
Chocolate para cobertura branco
Chocolate granulado
Gotas de chocolate | | f
Achocolatado em pó | | p=achocolatado
Creme de avelã com cacau
Cacau em nibs
Chocolate 85% cacau
Chocolate zero açúcar
Ovo de Páscoa ao leite
Bombom sortido
""", "chocolate")
DOCES = parse_items("""
Brigadeiro de colher
Goiabada cremosa | | f
Marmelada | | f
Bananada | | f
Pessegada | | f
Paçoca de amendoim | paçoca | f
Pé de moleque
Cocada branca | | f
Cocada queimada | | f
Mariola | doce de banana em tablete | f
Suspiro
Maria-mole | maria mole | f
Marshmallow
Jujuba | | f
Bala de coco | | f
Bala de gengibre | | f
Doce de leite em tablete
Doce de leite pastoso
Cajuzinho
Quindim pronto
Beijinho de colher
Brigadeiro branco de colher
Torrone
Doce de amendoim
Pé de moça
Queijadinha | | f
Alfajor
Sorvete de massa napolitano
Calda de chocolate | | f
Calda de caramelo | | f
Cobertura de morango | | f
Leite em pó para confeitaria
""", "doce")
SABORES_GELATINA = ["morango", "framboesa", "uva", "limão", "abacaxi", "cereja", "pêssego", "maracujá", "tutti frutti"]
SABORES_PUDIM = ["baunilha", "chocolate", "coco", "leite condensado", "morango", "caramelo"]
SABORES_MISTURA_BOLO = ["chocolate", "baunilha", "laranja", "cenoura", "coco", "fubá", "milho", "limão", "formigueiro", "abacaxi"]
CONFEITARIA = parse_items("""
Gelatina incolor sem sabor | | f
Bicarbonato de sódio
Cremor tártaro
Essência de baunilha | | f
Extrato de baunilha
Essência de amêndoa | | f
Corante alimentício líquido
Corante alimentício em gel
Confeitos coloridos
Leite de coco em pó
Coco ralado adoçado
Coco ralado fino sem açúcar
Creme de confeiteiro em pó
Chantilly em pó
Granulado colorido
Fondant
Pasta americana | | f
Açúcar cristal colorido
Ágar-ágar
Cobertura de chocolate fracionada | | f
""", "confeitaria")

# ---- beverages ---------------------------------------------------------------------
BEBIDAS = parse_items("""
Refrigerante de cola
Refrigerante de guaraná
Refrigerante de limão
Refrigerante de laranja
Refrigerante de uva
Refrigerante de tubaína
Água tônica | | f
Soda limonada | | f
Chá mate pronto
Chá gelado de limão
Chá gelado de pêssego
Isotônico de limão
Isotônico de laranja
Isotônico de tangerina
Energético
Cajuína | | f
Caldo de cana
Refresco de caju pronto
Suco de laranja fresco
Limonada pronta | | f
Água de coco | | f
Água saborizada de limão | | f
""", "bebida")
BEBIDAS_ZERO = parse_items("""
Refrigerante de cola zero
Refrigerante de guaraná zero
Refrigerante de limão zero
Refrigerante de laranja zero
Água tônica zero | | f
Chá mate zero
Energético zero
""", "bebida_zero")
AGUAS = parse_items("""
Água mineral sem gás | água mineral | f
Água mineral com gás | água com gás | f
Água alcalina | | f
""", "agua")
CHAS = ["camomila", "erva-doce", "hortelã", "hibisco", "verde", "preto", "cidreira", "boldo", "capim-cidreira",
        "gengibre com limão", "frutas vermelhas", "maçã com canela", "branco", "carqueja", "mate tostado", "chá de alecrim",
        "canela", "erva-mate com limão", "rooibos", "melissa", "jasmim", "earl grey", "anis", "cavalinha"]
CAFES = parse_items("""
Café em pó extraforte
Café em pó descafeinado
Café em pó orgânico
Café em grãos
Café solúvel
Café gourmet em pó
Café expresso moído
Café em cápsula
Cevada solúvel | | f
Erva-mate para tererê | | f
Erva-mate orgânica | | f | eq=erva_mate
Chimarrão moído grosso
""", "cafe")
BEBIDAS_VEGETAIS = ["amêndoas", "aveia", "soja", "coco", "arroz", "castanha-de-caju", "ervilha", "amendoim"]
REFRESCOS_PO = ["laranja", "uva", "maracujá", "limão", "abacaxi", "morango", "manga", "tangerina", "caju", "goiaba"]
SUCOS_CONCENTRADOS = ["caju", "maracujá", "uva", "laranja", "goiaba", "abacaxi", "acerola", "manga", "pitanga", "tangerina"]
ALCOOL_CULINARIO = parse_items("""
Vinho tinto seco culinário
Vinho branco seco culinário
Vinho do Porto culinário
Saquê culinário
Conhaque culinário
Cerveja preta culinária | | f
""", "alcool_culinario")

# ---- frozen -----------------------------------------------------------------------
PRONTOS_CONGELADOS = parse_items("""
Lasanha congelada à bolonhesa | | f
Lasanha congelada quatro queijos | | f
Lasanha congelada de frango | | f
Escondidinho de carne congelado
Escondidinho de frango congelado
Strogonoff de frango congelado
Arroz com brócolis congelado
Feijoada congelada | | f
Frango xadrez congelado
Yakissoba congelado
Risoto de funghi congelado
Purê de batata congelado
Polenta frita congelada | | f
Mandioca frita congelada | | f
Batata noisette congelada | | f
Batata rústica congelada | | f
Batata palito extra crocante | | f
Anéis de cebola congelados
Legumes grelhados congelados
Pizza congelada de muçarela | | f
Pizza congelada de calabresa | | f
Pizza congelada margherita | | f
Pizza congelada de frango com requeijão | | f
Pizza congelada portuguesa | | f
Pizza congelada quatro queijos | | f
Açaí com banana congelado
Açaí com guaraná congelado
Açaí zero açúcar congelado
""", "pronto_cong")
SALGADOS_CONGELADOS = parse_items("""
Coxinha congelada | | f
Quibe congelado
Esfiha congelada | | f
Enroladinho de salsicha congelado
Bolinha de queijo congelada | | f
Pastel de carne congelado
Pastel de queijo congelado
Croquete de carne congelado
Pão de queijo coquetel congelado
Pão de queijo recheado congelado
Empada de frango congelada | | f
Mini pizza congelada | | f
Dadinho de tapioca congelado
Churros congelado
Waffle congelado
""", "salgado_cong")
SABORES_SORVETE = ["creme", "chocolate", "morango", "flocos", "napolitano", "coco", "pistache", "doce de leite",
                   "baunilha", "limão", "maracujá", "milho verde", "tapioca", "açaí", "cupuaçu", "tapioca com coco",
                   "brigadeiro", "leite ninho", "menta", "cookies"]

# ---- regional & international pantry -----------------------------------------------------
REGIONAIS = parse_items("""
Maniva moída | maniçoba; folha de mandioca moída | f | p=folha
Goma de tapioca fresca | | f | eq=goma_tapioca | p=amido
Beiju | p=farinha
Farinha d'água grossa | | f | p=farinha
Castanha-do-pará ralada | | f | p=castanha
Cupuaçu em pedaços congelado | | eq=cupuacu | p=polpa
Camarão seco defumado | p=peixe_salgado
Queijo do Marajó | p=queijo_fresco
Carne de sol dessalgada | | f | eq=carne_de_sol | p=boi
Carne-seca dessalgada | | f | eq=carne_seca | p=boi
Manteiga de garrafa artesanal | | f | p=gordura_lactea
Queijo coalho artesanal | | eq=queijo_coalho | p=queijo_fresco
Rapadura em pó | | f | p=acucar
Umbu em conserva (umbuzada) | umbuzada | p=doce_calda
Doce de buriti | p=doce_pasta
Paçoca de carne-seca | | f | p=processada
Pinhão cozido descascado | | eq=pinhao | p=raiz
Farinha de pinhão | | f | p=farinha
Chimia de uva | | f | p=geleia
Chimia de figo | | f | p=geleia
Chimia de abóbora | | f | p=geleia
Schmier de ameixa | p=geleia
Linguiça campeira | | f | p=linguica
Erva-mate com açúcar mascavo | | f | p=cafe
Pamonha congelada | | f | p=pronto_cong
Curau pronto | p=doce_calda
Milho para pamonha | p=legume
Tapioca recheada congelada | | f | p=salgado_cong
Tacacá (kit) | kit tacacá | p=pronto_cong
Jambu desidratado | p=erva_seca""", "regional")
INTERNACIONAIS = parse_items("""
Alga nori | nori | f | p=erva_seca
Alga kombu | kombu | f | p=erva_seca
Alga wakame | wakame | f | p=erva_seca
Tofu sedoso | p=tofu
Kimchi pronto | p=conserva_veg
Pasta de curry vermelho | | f | p=molho
Pasta de curry verde | | f | p=molho
Leite de coco tailandês | p=creme
Molho de soja escuro | p=molho_liquido
Óleo de pimenta | p=oleo
Tortilha chips | nachos | p=biscoito_salgado
Feijão refrito | | m | p=enlatado
Tortillas de trigo para burrito | | f | p=pao
Salsa mexicana | | f | p=molho
Pimenta chipotle em conserva | | f | p=conserva_veg
Pão naan | p=pao
Coalhada seca árabe | labneh | f | p=queijo_cremoso
Trigo para tabule | | m | p=grao
Zaatar com gergelim | p=especiaria
Grão-de-bico assado crocante | p=leguminosa
Quinoa cozida pronta | | f | p=enlatado
Cuscuz paulista pronto | p=pronto_cong
Semolina para nhoque | | f | p=farinha
Polenta italiana instantânea | | f | p=farinha
Macarrão lámen fresco | p=massa_fresca
Gengibre ralado em conserva | p=conserva_veg
Pasta de gengibre | | f | p=molho
Pasta de alho | | f | p=molho
Pasta de pimenta (gochujang) | gochujang | f | p=molho
Missoshiru instantâneo | p=caldo""", "internacional")


# ---------------------------------------------------------------------------
# builder
# ---------------------------------------------------------------------------

_PARTICLES = re.compile(r" (de|da|do|das|dos|d|com|em|e|a|o|para) ")
FEM_OVERRIDES = {"alface", "couve", "vagem", "hortela", "romã"}
MASC_OVERRIDES = {"cara", "maracuja", "acai", "abacaxi"}


def stripped(text: str) -> str:
    s = f" {norm(text)} "
    for _ in range(2):
        s = _PARTICLES.sub(" ", s)
    return re.sub(r" +", " ", s).strip()


def gender_of(name: str) -> str:
    head = norm(re.split(r"[ \-]", name.strip())[0])
    if head in FEM_OVERRIDES:
        return "f"
    if head in MASC_OVERRIDES:
        return "m"
    return "f" if head.endswith("a") else "m"


def clean_name(name: str) -> str:
    """'Cacau (fruto)' -> 'Cacau'; 'Sardinha fresca' -> 'Sardinha' (for derived names)."""
    name = re.sub(r"\s*\(.*?\)", "", name).strip()
    return re.sub(r" (fresca|fresco)$", "", name)


def lower_first(name: str) -> str:
    return name[0].lower() + name[1:] if name and not name[:2].isupper() else name


class Builder:
    def __init__(self) -> None:
        self.core_rows = self._read("ingredientes.csv")
        self.rows: list[dict[str, str]] = []
        self.terms: dict[str, str] = {}  # normalized term -> id
        self.stripped_terms: dict[str, str] = {}
        self.ids: set[str] = set()
        self.by_name: dict[str, str] = {}  # normalized name/synonym -> id (for base lookups)
        self.gender: dict[str, str] = {}
        self.skipped: list[str] = []
        self.units: dict[str, str] = {}
        for row in self.core_rows:
            if row.get("origem") == ORIGEM:
                continue
            self.ids.add(row["id"])
            self.units[row["id"]] = row["unidade_base"]
            self.gender[row["id"]] = gender_of(row["nome"])
            for term in [row["nome"]] + [t for t in row["sinonimos"].split(";") if t.strip()]:
                self._register(term, row["id"])

    @staticmethod
    def _read(name: str) -> list[dict[str, str]]:
        with (DATA / name).open(encoding="utf-8") as fh:
            return list(csv.DictReader(fh))

    def _register(self, term: str, ing_id: str) -> None:
        n = norm(term)
        if n:
            self.terms.setdefault(n, ing_id)
            self.stripped_terms.setdefault(stripped(term), ing_id)
            self.by_name.setdefault(n, ing_id)

    def lookup(self, name: str) -> str | None:
        return self.by_name.get(norm(name))

    def add(self, item: Item) -> str | None:
        n, st = norm(item.nome), stripped(item.nome)
        if n in self.terms or st in self.stripped_terms:
            self.skipped.append(f"{item.nome} (já existe: {self.terms.get(n) or self.stripped_terms.get(st)})")
            return None
        prof = P[item.perfil]
        ing_id = item.id or slug(item.nome)
        base_id, k = ing_id, 2
        while ing_id in self.ids:
            ing_id, k = f"{base_id}_{k}", k + 1
        if item.equivale_a and item.equivale_a not in self.ids:
            raise SystemExit(f"equivale_a desconhecido para {item.nome}: {item.equivale_a}")
        syns = []
        for syn in item.sinonimos:
            if norm(syn) not in self.terms and stripped(syn) not in self.stripped_terms and norm(syn) != n:
                syns.append(syn)
        nut = item.nut or prof.nut
        unidade = item.unidade or prof.unidade
        if item.equivale_a and self.units.get(item.equivale_a) and self.units[item.equivale_a] != unidade:
            unidade = self.units[item.equivale_a]  # a variant is the same food: same base unit as its base
        aberto = prof.aberto if item.aberto == -1 else item.aberto
        row = {
            "id": ing_id, "nome": item.nome, "categoria_id": prof.cat, "unidade_base": unidade,
            "armazenamento": item.arm or prof.arm, "validade_padrao_dias": str(item.dias or prof.dias),
            "aberto_dias": "" if aberto is None else str(aberto), "basico": str(prof.basico),
            "sinonimos": "; ".join(syns),
            **{f"{nname}_100": f"{v:g}" for nname, v in zip(NUTRIENTS, nut)},
            "fonte_nutricional": "perfil_familia_aproximado", "equivale_a": item.equivale_a or "",
            "peso_un_g": "" if unidade != "un" else f"{item.peso_un_g or 50:g}", "origem": ORIGEM,
        }
        self.rows.append(row)
        self.units[ing_id] = unidade
        self.ids.add(ing_id)
        self.gender[ing_id] = item.genero or gender_of(item.nome)
        self._register(item.nome, ing_id)
        for syn in syns:
            self._register(syn, ing_id)
        self.meta[ing_id] = item
        return ing_id

    meta: dict[str, Item] = {}

    def add_all(self, items: list[Item]) -> None:
        for item in items:
            self.add(item)

    def variant(self, base_name: str, name: str, perfil: str, *, gender: str | None = None, eq: bool = True,
                sinonimos: list[str] | None = None, nut: tuple[float, ...] | None = None) -> str | None:
        base_id = self.lookup(base_name)
        if base_id is None:
            self.skipped.append(f"{name} (base desconhecida: {base_name})")
            return None
        return self.add(Item(nome=name, perfil=perfil, genero=gender or gender_of(name),
                             equivale_a=base_id if eq else None, sinonimos=sinonimos or [], nut=nut))

    def g(self, base_name: str) -> str:
        base_id = self.lookup(base_name)
        return self.gender.get(base_id, gender_of(base_name)) if base_id else gender_of(base_name)


def build_ingredients(b: Builder) -> None:
    # base produce
    for block in (FRUTAS, FRUTAS_GEL, FRUTAS_GORDAS, VERDURAS_FOLHA, ERVAS, LEGUMES, RAIZES, COGUMELOS):
        b.add_all(block)
    for fruta in ORGANICAS:
        b.variant(fruta, f"{clean_name(fruta)} {adj('orgânico', b.g(fruta))}", b.meta[b.lookup(fruta)].perfil
                  if b.lookup(fruta) in b.meta else ("fruta_gel" if fruta in ("Acerola", "Morango") else "fruta"))
    for fruta in POLPAS:
        eq = fruta == "Açaí"
        base = b.lookup(fruta)
        item = Item(nome=f"Polpa de {lower_first(clean_name(fruta))} congelada", perfil="polpa", genero="f",
                    equivale_a=base if eq else None)
        b.add(item)
    for fruta in dict.fromkeys(SUCOS):
        b.add(Item(nome=f"Suco integral de {lower_first(fruta)}", perfil="suco"))
    for fruta in NECTARES:
        b.add(Item(nome=f"Néctar de {lower_first(fruta)}", perfil="nectar"))
    for fruta in GELEIAS:
        b.add(Item(nome=f"Geleia de {lower_first(fruta)}", perfil="geleia", genero="f"))
    for fruta in DOCES_CALDA:
        b.add(Item(nome=f"Doce de {lower_first(fruta)} em calda", perfil="doce_calda"))
    for fruta in DOCES_PASTA:
        b.add(Item(nome=f"Doce de {lower_first(fruta)} em pasta", perfil="doce_pasta"))
    b.add_all(FRUTAS_CALDA)
    b.add_all(FRUTAS_SECAS)
    b.add_all(FRUTAS_CONGELADAS)
    for veg in VERDURAS_ORGANICAS:
        base_id = b.lookup(veg)
        perfil = b.meta[base_id].perfil if base_id in b.meta else ("raiz" if veg in ("Mandioquinha", "Inhame", "Cará") else "legume")
        b.variant(veg, f"{clean_name(veg)} {adj('orgânico', b.g(veg))}", perfil)
    for name, base in VERDURAS_CONGELADAS:
        plural = " e " in name
        gender = "m" if plural else gender_of(name)
        suffix = "congelados" if plural else adj("congelado", gender)
        b.add(Item(nome=f"{name} {suffix}", perfil="legume_cong", genero=gender, equivale_a=base if base in b.ids else None))
    for name, base, gender in VERDURAS_PROCESSADAS:
        b.add(Item(nome=name, perfil="legume_higien", genero=gender, equivale_a=base if base in b.ids else None))
    b.add_all(CONSERVAS_VEG)

    # meat
    for block in (BOI, BOI_NOBRE, BOI_GORDO, PORCO, PORCO_MAGRO, FRANGO, FRANGO_MAGRO, AVES, CORDEIRO, MIUDOS, PROCESSADAS):
        b.add_all(block)
    def perfil_of(name: str, fallback: str = "boi") -> str:
        base_id = b.lookup(name)
        if base_id in b.meta:
            return b.meta[base_id].perfil
        return fallback
    for corte in BIFE:
        b.variant(corte, f"Bife de {lower_first(corte)}", perfil_of(corte, "boi"), gender="m")
    for corte in CUBOS:
        b.variant(corte, f"{corte} em cubos", perfil_of(corte, "boi"))
    for corte in TIRAS:
        b.variant(corte, f"{corte} em tiras", perfil_of(corte, "boi"))
    for corte in MOIDO:
        item = Item(nome=f"{corte} {adj('moído', b.g(corte))}", perfil=perfil_of(corte, "boi"), equivale_a="carne_moida")
        b.add(item)
    for corte in TEMPERADO:
        b.variant(corte, f"{clean_name(corte)} {adj('temperado', b.g(corte))}", perfil_of(corte, "boi"))
    for corte in MATURADO:
        b.variant(corte, f"{corte} {adj('maturado', b.g(corte))}", "boi_nobre")
    for corte in CONGELADO_CARNE:
        b.variant(corte, f"{clean_name(corte)} {adj('congelado', b.g(corte))}", perfil_of(corte, "boi"))

    # fish
    for block in (PEIXES_MAGROS, PEIXES_GORDOS, FRUTOS_MAR, BACALHAU, EMPANADOS_MAR):
        b.add_all(block)
    for peixe in dict.fromkeys(FILE):
        b.variant(peixe, f"Filé de {lower_first(clean_name(peixe))}", perfil_of(peixe, "peixe_magro"), gender="m")
    for peixe in POSTA:
        b.variant(peixe, f"Posta de {lower_first(clean_name(peixe))}", perfil_of(peixe, "peixe_magro"), gender="f")
    for peixe in CONGELADO_PEIXE:
        b.variant(peixe, f"{clean_name(peixe)} {adj('congelado', b.g(peixe))}", "peixe_cong")
    for peixe in DEFUMADO:
        b.variant(peixe, f"{clean_name(peixe)} {adj('defumado', b.g(peixe))}", "peixe_defumado", eq=False)

    # cold cuts
    for block in (FRIOS, EMBUTIDOS, LINGUICAS):
        b.add_all(block)
    for frio in FATIADO:
        b.variant(frio, f"{frio} {adj('fatiado', b.g(frio))}", perfil_of(frio, "frio"))

    # dairy & eggs
    for block in (QUEIJOS_FRESCOS, QUEIJOS_CURADOS, QUEIJOS_CREMOSOS, LEITES, LEITES_PO, IOGURTES, CREMES):
        b.add_all(block)
    for queijo, formas in QUEIJO_FORMAS.items():
        gender = b.g(queijo)
        for forma in formas:
            label = forma if " " in forma or forma in ("light",) else adj(forma[:-1] + "o" if forma.endswith("o") else forma, gender)
            b.variant(queijo, f"{clean_name(queijo)} {label}", perfil_of(queijo, "queijo_fresco"))
    for sabor in SABORES_IOGURTE:
        b.add(Item(nome=f"Iogurte de {sabor}", perfil="iogurte"))
    for sabor in SABORES_IOGURTE[:8]:
        b.add(Item(nome=f"Iogurte desnatado de {sabor}", perfil="iogurte", nut=N(55, 4.0, 8.5, 0.3, 0, 8.0, 0.2, 55, 2)))
    for sabor in SABORES_BEBIDA_LACTEA:
        b.add(Item(nome=f"Bebida láctea de {sabor}", perfil="lacteo_doce", genero="f"))
    for item in OVOS:
        item.peso_un_g = {"Ovo de codorna": 10, "Ovo de pata": 70, "Ovo jumbo": 65}.get(item.nome, 50)
        item.nut = {"Ovo de codorna": N(15.8, 1.3, 0.04, 1.1, 0, 0, 0.35, 14, 76),
                    "Ovo de pata": N(130, 9.0, 1.0, 9.6, 0, 0.7, 2.6, 102, 619),
                    "Ovo jumbo": N(96, 8.2, 0.8, 6.5, 0, 0.3, 2.1, 91, 242)}.get(item.nome)
        b.add(item)
    for item in OVOS_LIQUIDOS:
        if item.nome == "Clara de ovo pasteurizada":
            item.nut = N(52, 11, 0.7, 0.2, 0, 0.7, 0, 166, 0)
        elif item.nome == "Gema pasteurizada":
            item.nut = N(322, 16, 3.6, 27, 0, 0.6, 9.6, 48, 1085)
        if item.perfil == "leite_po":
            item.nut = N(590, 48, 2.5, 42, 0, 2.5, 13, 520, 1630)
        b.add(item)

    # bakery
    for block in (PAES, PAES_DOCES, BISCOITOS, BISCOITOS_SALGADOS):
        b.add_all(block)
    for sabor in BOLOS:
        b.add(Item(nome=f"Bolo de {sabor} pronto", perfil="bolo"))
    for sabor in SABORES_RECHEADO:
        b.add(Item(nome=f"Biscoito recheado de {sabor}", perfil="biscoito", nut=N(480, 5.5, 70, 20, 2.0, 35, 9.0, 250, 2)))
    for sabor in SABORES_WAFER:
        b.add(Item(nome=f"Wafer de {sabor}", perfil="biscoito", nut=N(520, 5.0, 65, 26, 1.5, 38, 13, 120, 2)))
    for sabor in SABORES_COOKIE:
        b.add(Item(nome=f"Cookie de {sabor}", perfil="biscoito"))

    # grains & co.
    for block in (ARROZES, FEIJOES, PTS, GRAOS, CEREAIS, FARINHAS, AMIDOS, SEMENTES, CASTANHAS):
        b.add_all(block)

    # pasta
    b.add_all(MASSAS)
    b.add_all(MASSAS_FRESCAS)

    # canned
    b.add_all(ENLATADOS)
    b.add_all(PEIXES_LATA)

    # spices & seasonings
    for block in (ESPECIARIAS, SAIS, TEMPEROS_PRONTOS, MOLHOS, MOLHOS_LIQUIDOS, VINAGRES, CALDOS):
        b.add_all(block)
    for erva in ERVAS_SECAS:
        name = erva if " em " in erva else f"{erva} {adj('desidratado', gender_of(erva))}"
        b.add(Item(nome=name, perfil="erva_seca", genero=gender_of(erva)))

    # oils, sugar, sweets, baking
    for block in (OLEOS, GORDURAS, ACUCARES, ADOCANTES, CHOCOLATES, DOCES, CONFEITARIA):
        b.add_all(block)
    for item in ADOCANTES:
        pass
    for sabor in SABORES_GELATINA:
        b.add(Item(nome=f"Gelatina de {sabor}", perfil="confeitaria", genero="f", nut=N(380, 8.5, 90, 0, 0, 88, 0, 300, 0)))
    for sabor in SABORES_PUDIM:
        b.add(Item(nome=f"Pó para pudim de {sabor}", perfil="confeitaria"))
    for sabor in SABORES_MISTURA_BOLO:
        b.add(Item(nome=f"Mistura para bolo de {sabor}", perfil="confeitaria", genero="f", nut=N(400, 4.5, 80, 6.5, 1.5, 45, 2.5, 450, 0)))

    # beverages
    for block in (BEBIDAS, BEBIDAS_ZERO, AGUAS, CAFES, ALCOOL_CULINARIO):
        b.add_all(block)
    for cha in CHAS:
        name = f"Chá {cha}" if cha in ("verde", "preto", "branco", "mate tostado", "earl grey", "rooibos") else (
            cha[0].upper() + cha[1:] if cha.startswith("chá ") else f"Chá de {cha}")
        b.add(Item(nome=name, perfil="cha"))
    for cha in CHAS[:12]:
        if cha in ("verde", "preto", "branco", "mate tostado"):
            continue
        b.add(Item(nome=f"{cha[0].upper() + cha[1:]} a granel (chá)", perfil="cha"))
    for bebida in BEBIDAS_VEGETAIS:
        b.add(Item(nome=f"Bebida vegetal de {bebida}", perfil="vegetal_bebida", genero="f"))
    for sabor in REFRESCOS_PO:
        b.add(Item(nome=f"Refresco em pó de {sabor}", perfil="refresco_po"))
    for sabor in SUCOS_CONCENTRADOS:
        b.add(Item(nome=f"Suco concentrado de {sabor}", perfil="suco_conc"))

    # frozen
    b.add_all(PRONTOS_CONGELADOS)
    b.add_all(SALGADOS_CONGELADOS)
    for sabor in SABORES_SORVETE:
        b.add(Item(nome=f"Sorvete de {sabor}", perfil="sorvete"))

    # regional & international
    b.add_all(REGIONAIS)
    b.add_all(INTERNACIONAIS)


# ---------------------------------------------------------------------------
# second expansion: cultivars, regional species, product lines that vary by flavor
# ---------------------------------------------------------------------------

FRUTAS_VARIEDADES = parse_items("""
Maçã red delicious | | f
Maçã pink lady | | f
Maçã eva | | f
Banana-figo | banana figo | f
Banana São Tomé | banana roxa | f
Laranja seleta | | f
Laranja valência | | f
Laranja-sanguínea | laranja sanguínea | f
Laranja-da-terra | laranja da terra | f
Tangerina cravo | | f
Tangerina rio | | f
Manga rosa | | f
Manga haden | | f
Manga ubá | | f
Manga coquinho | | f
Manga keitt | | f
Uva vitória | | f
Uva benitaka | | f
Uva isabel | | f
Uva red globe | | f
Melão orange
Melão pele de sapo
Melão japonês
Abacaxi pérola
Abacaxi havaí
Abacate breda
Abacate fortuna
Pera portuguesa | | f
Pera d'água | pera dagua | f
Pera asiática | nashi | f
Ameixa vermelha | | f
Figo-da-índia | figo da índia
Cereja-do-rio-grande | | f
Camu-camu
Ingá
Abricó
Sorva | | f
Piquiá
Pajurá
Bacupari
Guaraná (fruto)
Jatobá
Cajuí
Puçá
Mamão formosa orgânico | | eq=mamao
Limão-taiti orgânico | | eq=limao
""", "fruta")
VERDURAS_VARIEDADES = parse_items("""
Alface frisée | | f
Alface mimosa | | f
Alface baby leaf | | f
Tomate saladete
Tomate salada
Batata ágata | | f
Batata lavada | | f
Mini abóbora | | f
Mini pepino
Mini berinjela | | f
Pimenta cumari | | f
Couve crespa | | f
Caruru
Peixinho-da-horta | peixinho da horta; lambari da horta
Almeirão-de-árvore | almeirão de árvore
Cará-moela | cará moela
Cará-roxo | cará roxo
Raiz de lótus | renkon | f
Bardana | gobô | f
Rabanete japonês | daikon; nabo japonês
Couve-flor roxa | | f
Brócolis romanesco
Cenoura roxa | | f
Beterraba amarela | beterraba golden | f
Abobrinha redonda | | f
Feijão-de-vagem | vagem de feijão
Pimenta-do-reino verde fresca | | f
Rúcula baby | | f
Espinafre-da-nova-zelândia | espinafre da nova zelândia
Urtiga | | f
Azedinha | azeda | f
Chicória-de-folha-larga | chicória de folha larga | f
Couve-portuguesa | couve tronchuda | f
Pimentão laranja
Tomatillo
Mandioca-mansa | | f
""", "legume")
PEIXES_MAIS = parse_items("""
Aruanã
Dourada de água doce | dourada | f
Piraíba | | f
Jaú
Mandi
Savelha | | f
Caranha | | f
Peixe vermelho | vermelho
Miraguaia | | f
Betara | papa terra | f
Xixarro
Palombeta | | f
Jundiá
Piapara | | f
Piau
Lambari
Tambacu
Pirapitinga | | f
Pacamã
Pescada-cambucu | | f
Ariocó
Guaiúba | | f
Serra | peixe serra | f
Cavala | | f
Arraia | raia | f
Peixe-galo | peixe galo
Congro-rosa | congro
Abrótea | | f
Sardinha-verdadeira | sardinha verdadeira | f
Tilápia-vermelha | tilápia vermelha | f
""", "peixe_magro")
FILE_MAIS = ["Aruanã", "Dourada de água doce", "Piraíba", "Jaú", "Caranha", "Peixe vermelho", "Miraguaia", "Betara",
             "Cavala", "Arraia", "Congro-rosa", "Abrótea", "Guaiúba", "Serra", "Pacamã", "Pescada-cambucu", "Tambacu",
             "Pirapitinga", "Tilápia-vermelha", "Peixe-galo"]
POSTA_MAIS = ["Piraíba", "Jaú", "Cavala", "Serra", "Arraia", "Dourada de água doce", "Aruanã", "Congro-rosa", "Caranha"]
INTEIRO_LIMPO = ["Corvina", "Robalo", "Tambaqui", "Pacu", "Tainha", "Sardinha fresca", "Pescadinha", "Parati",
                 "Cavalinha", "Xaréu", "Anchova", "Pargo", "Cioba", "Lambari", "Piau", "Jundiá", "Traíra", "Tucunaré",
                 "Tilápia-vermelha", "Savelha", "Palombeta", "Carapeba", "Bagre", "Truta", "Matrinxã"]
PEIXE_TEMPERADO = ["Tilápia inteira", "Filé de tilápia", "Posta de cação", "Filé de pescada", "Camarão sete-barbas",
                   "Lula em anéis", "Filé de salmão", "Posta de pintado", "Costela de tambaqui", "Filé de merluza"]
PEIXE_CUBOS = ["Cação", "Pirarucu", "Pintado", "Robalo", "Badejo", "Namorado", "Garoupa", "Pescada", "Salmão", "Filhote"]
CARNES_MAIS = parse_items("""
Bananinha bovina | bananinha | f
Peixinho bovino | peixinho
Coração de alcatra
Filé de costela
Costela do dianteiro | | f
Pescoço bovino
Músculo dianteiro
Garrão
Carne de panela bovina | | f
Contrafilé com osso
Fraldinha do vazio | | f
""", "boi")
PORCO_MAIS = parse_items("""
Costelinha suína defumada | | f
Bisteca suína defumada | | f
Joelho de porco defumado
Pernil suíno com osso | | eq=pernil
Pernil suíno desossado | | eq=pernil
Papada suína | | f
Rim suíno
Bucho suíno
Lombo suíno recheado
Costelinha suína em ripas | | f | eq=costelinha_suina
Copa-lombo em bifes | | f | eq=copa_lombo
Picanha suína em bifes | | f | eq=picanha_suina
Pernil suíno fatiado | | eq=pernil
Carne suína em tiras | | f
Lombo suíno orgânico | | eq=lombo_suino
""", "porco")
FRANGO_MAIS = parse_items("""
Peito de frango caipira | | eq=peito_frango
Coxa de frango caipira | | f | eq=coxa_frango
Sobrecoxa de frango caipira | | f | eq=sobrecoxa_frango
Asa de frango caipira | | f | eq=asa_frango
Peito de frango com pele | | eq=peito_frango
Coxa de frango sem pele | | f | eq=coxa_frango
Sobrecoxa de frango sem pele | | f | eq=sobrecoxa_frango
Filé de peito de frango em bifes | | eq=peito_frango
Frango desossado inteiro | | eq=frango_inteiro
Frango recheado congelado
Coxa de frango orgânica | | f | eq=coxa_frango
Sobrecoxa de frango orgânica | | f | eq=sobrecoxa_frango
Peito de peru em cubos | | eq=peito_peru
Peito de pato em cubos | | eq=peito_de_pato
Frango inteiro congelado orgânico | | eq=frango_inteiro
Meio da asa de frango | meio da asa | eq=asa_frango
Drumete de frango | drumete | eq=asa_frango
Coxinha da asa temperada | | f | eq=asa_frango
""", "frango")

ORGANICOS_MERCEARIA = ["Arroz basmati", "Arroz negro", "Arroz vermelho", "Feijão jalo", "Feijão vermelho",
                       "Feijão azuki", "Lentilha vermelha", "Quinoa em grãos", "Aveia em flocos", "Aveia em flocos finos",
                       "Farinha de trigo", "Farinha de trigo integral", "Farinha de mandioca", "Fubá", "Flocão de milho",
                       "Açúcar mascavo", "Açúcar demerara", "Café em pó", "Café em grãos", "Chá verde", "Chá de camomila",
                       "Mel de abelha", "Leite em pó integral", "Amendoim", "Castanha-de-caju", "Chia", "Linhaça dourada",
                       "Gergelim branco", "Semente de girassol", "Uva-passa preta", "Tâmara seca", "Damasco seco",
                       "Grão-de-bico", "Polvilho doce", "Polvilho azedo", "Goma de tapioca", "Macarrão espaguete",
                       "Macarrão penne", "Extrato de tomate", "Azeite", "Óleo de coco extravirgem", "Melado",
                       "Suco integral de uva", "Suco integral de laranja", "Suco integral de maçã", "Canela",
                       "Cúrcuma fresca", "Açafrão-da-terra em pó", "Pimenta-do-reino", "Orégano", "Colorau",
                       "Cominho", "Páprica", "Noz", "Amêndoa", "Cacau em nibs", "Chocolate amargo 70%",
                       "Achocolatado em pó", "Granola tradicional", "Biscoito integral", "Pão de forma multigrãos",
                       "Iogurte natural", "Queijo minas frescal", "Manteiga", "Tofu", "Vinagre de maçã orgânico",
                       "Molho de tomate", "Farinha de arroz", "Farinha de milho amarela", "Feijão bolinha",
                       "Feijão rosinha", "Canjica", "Pipoca", "Cevada em grãos", "Painço", "Amaranto em flocos"]
SABORES_PICOLE = ["limão", "morango", "coco", "uva", "chocolate", "abacaxi", "maracujá", "milho verde", "goiaba",
                  "tamarindo", "açaí", "cupuaçu", "manga", "leite condensado", "groselha"]
SABORES_SORVETE_MAIS = ["ameixa", "abacaxi", "coco queimado", "creme holandês", "cereja", "passas ao rum", "tiramisu",
                        "frutas vermelhas", "graviola", "manga"]
CHOCOLATES_MAIS = ["ao leite com amendoim", "ao leite com castanha-de-caju", "ao leite com avelã", "ao leite com flocos de arroz",
                   "ao leite com morango", "ao leite com caramelo", "meio amargo com laranja", "branco com cookies",
                   "ao leite com biscoito", "meio amargo com menta", "amargo com flor de sal", "ao leite zero lactose",
                   "ao leite com passas", "branco com morango", "ao leite com coco", "ao leite com pedaços de wafer"]
BOMBONS = ["Trufa de chocolate", "Trufa de maracujá", "Trufa de morango", "Trufa de café", "Bombom de cereja",
           "Bombom de coco", "Bombom de morango", "Bombom de castanha", "Bombom de licor"]
BALAS = ["Bala de goma", "Bala de menta", "Bala de morango", "Bala de leite", "Bala de tamarindo", "Bala de café",
         "Bala de iogurte", "Bala de hortelã", "Pirulito de frutas", "Pirulito de chocolate", "Goma de mascar", "Drops de frutas"]
SALGADINHOS = ["Batata chips original", "Batata chips sabor churrasco", "Batata chips cebola e salsa", "Batata chips sabor queijo",
               "Batata chips pimenta mexicana", "Batata chips sal e vinagre", "Batata ondulada", "Salgadinho de milho sabor queijo",
               "Salgadinho de milho sabor requeijão", "Salgadinho de milho sabor pizza", "Salgadinho de milho sabor churrasco",
               "Salgadinho de trigo sabor bacon", "Salgadinho de trigo sabor queijo", "Salgadinho de trigo sabor costela",
               "Chips de mandioca", "Chips de batata-doce", "Chips de beterraba", "Chips de couve", "Amendoim salgado",
               "Amendoim sabor churrasco", "Amendoim crocante de pimenta", "Mix de nuts salgado", "Torresmo de pacote",
               "Pipoca pronta salgada", "Pipoca de caramelo", "Palha italiana", "Batata palha tradicional",
               "Batata palha extrafina", "Snack de grão-de-bico", "Biscoito de polvilho sabor queijo", "Chips de pão de alho",
               "Cebola frita crocante", "Alho frito crocante", "Snack de ervilha", "Chips de banana-da-terra"]
INSTANTANEOS = ["Macarrão instantâneo sabor galinha", "Macarrão instantâneo sabor carne", "Macarrão instantâneo sabor legumes",
                "Macarrão instantâneo sabor costela", "Macarrão instantâneo sabor bacon", "Macarrão instantâneo sabor camarão",
                "Macarrão instantâneo sabor tomate", "Macarrão instantâneo sabor picanha", "Macarrão instantâneo de arroz",
                "Sopa instantânea de legumes", "Sopa instantânea de galinha com macarrão", "Sopa instantânea de cebola",
                "Sopa instantânea de ervilha", "Sopa instantânea de mandioquinha", "Sopa instantânea de carne com legumes",
                "Sopa instantânea de feijão", "Sopa instantânea de creme de milho", "Sopa instantânea de abóbora",
                "Sopa instantânea de tomate", "Purê de batata em flocos", "Farofa pronta tradicional",
                "Farofa pronta de bacon", "Farofa pronta temperada", "Farofa pronta de milho", "Farofa pronta picante",
                "Farofa pronta de alho", "Arroz pronto branco", "Arroz pronto integral", "Arroz pronto com brócolis",
                "Arroz pronto à grega", "Feijão pronto tropeiro", "Creme de cebola em pó", "Creme de milho em pó",
                "Creme de ervilha em pó", "Creme de aspargos em pó", "Cuscuz de milho pronto para preparo"]
IOGURTES_MAIS = ([f"Iogurte grego de {s}" for s in ("morango", "maracujá", "baunilha", "pêssego", "ameixa", "chocolate", "limão", "manga")]
                 + [f"Iogurte zero lactose de {s}" for s in ("morango", "coco", "pêssego", "frutas vermelhas", "baunilha", "ameixa")]
                 + [f"Iogurte desnatado de {s}" for s in ("maracujá", "abacaxi", "mel", "manga", "banana", "limão")]
                 + [f"Iogurte líquido de {s}" for s in ("morango", "coco", "pêssego", "salada de frutas", "ameixa", "frutas vermelhas")])
QUEIJOS_MAIS = parse_items("""
Queijo serro
Queijo cabacinha
Queijo minas curado
Queijo tulha
Queijo azul
Queijo roquefort
Queijo manchego
Queijo fundido em porções
Queijo fundido para lanche
Queijo parmesão faixa azul
Queijo colonial defumado
Queijo coalho defumado
Queijo provolone defumado
Queijo mussarela defumada | | f
Queijo nozinho
Queijo palito
Queijo de búfala curado
Queijo trança | | f
Queijo manteiga de garrafa
Requeijão do norte
Queijo de ovelha
Queijo ricota defumada | | f
Queijo prato esférico
Queijo cream cheese de ervas
Queijo cream cheese de salmão
Queijo cream cheese com cebola
Requeijão com bacon
Requeijão tradicional em copo
""", "queijo_curado")
PAES_MAIS = parse_items("""
Pão de forma tradicional
Pão de forma de aveia
Pão de forma de centeio
Pão de forma integral zero açúcar
Pão de forma sem glúten
Pão bola
Pão de hambúrguer brioche
Pão de hambúrguer australiano
Pão de hambúrguer integral
Pão de cachorro-quente integral
Pão de queijo tradicional congelado
Pão de queijo com cheddar congelado
Pão de queijo de frigideira
Bisnaguinha integral | | f
Pão de leite com chocolate
Pão caseiro de fubá
Pão de abóbora
Pão de cenoura
Pão de mandioquinha
Pão de cebola
Pão de azeitona
Pão de linhaça
Pão de forma de fermentação natural
Pão de hot dog brioche
Pão petrópolis
Pão de sal | | m
Pão massa fina
Pão de manteiga
Pão de aveia e mel
Pão de nozes
""", "pao")
BOLOS_MAIS = ["nozes", "mandioca com coco", "prestígio", "abacaxi", "gengibre", "iogurte", "leite ninho", "amendoim",
              "paçoca", "churros", "pamonha", "tapioca", "beterraba", "maracujá", "ameixa"]
BISCOITOS_MAIS = ([f"Biscoito amanteigado de {s}" for s in ("chocolate", "coco", "leite", "limão", "goiaba", "nata")]
                  + [f"Rosquinha de {s}" for s in ("leite condensado", "nata", "baunilha", "limão")]
                  + [f"Biscoito recheado de {s}" for s in ("leite", "morango com chocolate", "brigadeiro", "paçoca")]
                  + [f"Wafer de {s}" for s in ("doce de leite", "maracujá", "castanha", "chocolate branco")]
                  + [f"Cookie de {s}" for s in ("amendoim", "coco", "cranberry", "pasta de amendoim", "café", "red velvet")]
                  + [f"Biscoito cream cracker {s}" for s in ("integral", "com gergelim", "de ervas", "de queijo", "de cebola", "amanteigado")]
                  + [f"Torrada {s}" for s in ("temperada", "de alho", "de queijo", "de centeio")]
                  + [f"Panetone {s}" for s in ("de frutas", "de gotas de chocolate", "trufado", "de doce de leite", "de frutas cristalizadas")])
SUCOS_MAIS = ([f"Suco integral orgânico de {s}" for s in ("maçã", "caju", "maracujá", "manga", "goiaba", "abacaxi", "pêssego", "tangerina", "acerola", "limão")]
              + [f"Néctar light de {s}" for s in ("uva", "pêssego", "laranja", "maracujá", "manga", "goiaba")]
              + [f"Néctar de {s}" for s in ("tamarindo", "graviola com maracujá", "caju com acerola", "abacaxi com hortelã", "uva e maçã")]
              + ["Suco verde detox pronto", "Suco de laranja com cenoura pronto", "Suco de beterraba com laranja pronto",
                 "Suco de melancia com gengibre pronto"]
              + [f"Refrigerante de {s}" for s in ("abacaxi", "maçã", "framboesa", "citrus", "tuti-fruti", "gengibre")]
              + [f"Energético sabor {s}" for s in ("melancia", "tropical", "açaí")]
              + [f"Isotônico de {s}" for s in ("uva", "maracujá", "frutas cítricas")]
              + [f"Bebida vegetal de {s}" for s in ("amêndoas com cacau", "aveia barista", "soja sabor baunilha", "coco sem açúcar")]
              + ["Cappuccino em pó tradicional", "Cappuccino em pó de chocolate", "Cappuccino em pó de canela",
                 "Café em grãos torra média", "Café em grãos torra escura", "Café de coador especial", "Café solúvel descafeinado",
                 "Leite de coco para beber"])
CHAS_MAIS = ["erva-cidreira com maracujá", "hibisco com frutas", "verde com limão", "verde com gengibre", "mate com pêssego",
             "camomila com mel", "frutas tropicais", "morango", "laranja com canela", "chai", "matcha em pó", "hortelã com limão",
             "pitanga", "espinheira-santa", "cavalinha com limão", "guaco"]
PAPINHAS = ["legumes com carne", "frango com legumes", "maçã", "banana", "pera", "frutas sortidas", "mandioquinha com carne",
            "abóbora com frango", "batata-doce com carne", "feijão com arroz e carne", "mamão", "ameixa"]
SUPLEMENTOS = ["Whey protein sabor chocolate", "Whey protein sabor baunilha", "Whey protein sabor morango",
               "Whey protein natural", "Proteína vegetal em pó", "Albumina em pó", "Colágeno em pó", "Maltodextrina"]
TEMPEROS_MAIS = ["Tempero cajun", "Tempero tex-mex", "Tempero chinês", "Tempero para pizza", "Tempero para salada",
                 "Tempero para batata frita", "Sal com alho", "Sal com limão", "Tempero para costela", "Tempero para pernil",
                 "Tempero para picanha", "Tempero verde em pasta", "Tempero baiano picante", "Mostarda em pó", "Feno-grego",
                 "Nigela", "Alcarávia", "Semente de papoula", "Pimenta ancho em pó", "Gergelim torrado", "Chips de alho",
                 "Pimenta-do-reino verde em conserva", "Cebola roxa desidratada", "Sal de aipo", "Tempero para arroz carreteiro",
                 "Tempero para moqueca", "Tempero para quibe", "Tempero para feijoada", "Páprica defumada picante em pó",
                 "Pimenta calabresa em flocos grossos"]
MOLHOS_MAIS = ["Molho de pimenta vermelha", "Molho de pimenta com alho", "Molho de pimenta biquinho", "Molho de pimenta de cheiro",
               "Molho de pimenta doce (sweet chili)", "Molho de pimenta malagueta", "Molho pesto rosso", "Molho alfredo",
               "Molho carbonara pronto", "Molho putanesca", "Molho arrabbiata", "Molho de funghi", "Maionese de ervas",
               "Maionese com alho", "Maionese picante", "Mostarda em grão (à l'ancienne)", "Mostarda com ervas",
               "Barbecue defumado", "Barbecue com mel", "Shoyu premium", "Shoyu com limão (ponzu)", "Molho tonkatsu",
               "Molho de gergelim", "Molho para yakissoba", "Molho de hortelã", "Molho de iogurte com pepino (tzatziki)",
               "Molho de amendoim", "Molho de mostarda e mel", "Molho de tomate sem açúcar", "Molho de tomate com cebola e alho",
               "Molho de tomate com ervas finas", "Extrato de tomate orgânico", "Ketchup zero açúcar", "Mostarda zero"]
CONSERVAS_MAIS = ["Feijão branco cozido em lata", "Feijão-fradinho cozido em lata", "Lentilha cozida em lata",
                  "Aspargos brancos em conserva", "Azeitona verde recheada com alcaparra", "Azeitona azapa",
                  "Azeitona chilena", "Sardinha com molho de tomate picante", "Sardinha com azeite",
                  "Sardinha defumada em lata", "Atum com ervas", "Atum ao natural", "Atum com limão",
                  "Patê de peito de peru", "Patê de salame", "Patê de azeitona", "Purê de abóbora em lata",
                  "Milho verde em conserva sem sal", "Palmito pupunha inteiro em conserva", "Cogumelo shiitake em conserva",
                  "Pepino agridoce fatiado", "Picles de cebola roxa", "Berinjela ao forno em conserva",
                  "Abobrinha em conserva", "Pimentão vermelho em tiras em conserva", "Tomate seco sem óleo",
                  "Alcachofra grelhada em conserva", "Cebola em conserva balsâmica", "Mini cebola agridoce",
                  "Vagem em conserva"]
DOCES_REGIONAIS = ["Doce de leite de búfala", "Doce de cidra ralada", "Doce de laranja-da-terra", "Doce de jenipapo",
                   "Doce de caju ameixa", "Cocada de forno", "Cocada mole", "Pé de moleque de rapadura", "Bombocado",
                   "Olho de sogra", "Casadinho", "Doce de abóbora com coco", "Ambrosia", "Arroz doce pronto",
                   "Sagu de vinho pronto", "Cuscuz doce", "Canjica doce pronta", "Doce de banana com canela",
                   "Goiabada com queijo (romeu e julieta)", "Doce de mamão ralado"]
PRONTOS_MAIS = ["Lasanha congelada de berinjela", "Lasanha congelada de presunto e queijo", "Escondidinho de carne-seca congelado",
                "Picadinho congelado", "Bobó de camarão congelado", "Moqueca de peixe congelada", "Fricassê de frango congelado",
                "Arroz à grega congelado", "Arroz carreteiro congelado", "Baião de dois congelado", "Galinhada congelada",
                "Nhoque à bolonhesa congelado", "Macarrão à carbonara congelado", "Pizza congelada de atum",
                "Pizza congelada de milho", "Pizza congelada de brócolis", "Pizza congelada de pepperoni",
                "Pizza congelada de lombo", "Torta de frango congelada", "Quiche de alho-poró congelada",
                "Panqueca de carne congelada", "Panqueca de frango congelada", "Canelone de ricota congelado",
                "Sopa de legumes congelada", "Caldo verde congelado", "Feijão carioca cozido congelado",
                "Arroz branco cozido congelado", "Carne de panela congelada", "Bife à parmegiana congelado",
                "Filé de frango à parmegiana congelado"]


def build_expansion_2(b: Builder) -> None:
    b.add_all(FRUTAS_VARIEDADES)
    b.add_all(VERDURAS_VARIEDADES)
    b.add_all(PEIXES_MAIS)
    b.add_all(CARNES_MAIS)
    b.add_all(PORCO_MAIS)
    b.add_all(FRANGO_MAIS)

    def perfil_of(name: str, fallback: str) -> str:
        base_id = b.lookup(name)
        return b.meta[base_id].perfil if base_id in b.meta else fallback

    # organic version of every fresh produce base (core included)
    produce = [r for r in b.core_rows if r.get("origem") in ("nucleo", "") and r["categoria_id"] in ("frutas", "verduras_legumes")]
    produce_names = [r["nome"] for r in produce] + [
        it.nome for it in b.meta.values()
        if P[it.perfil].cat in ("frutas", "verduras_legumes") and not it.equivale_a
        and it.perfil in ("fruta", "fruta_gel", "fruta_gorda", "folha", "legume", "raiz", "erva", "cogumelo")
    ]
    for name in produce_names:
        if "orgânic" in name.lower():
            continue
        base_id = b.lookup(name)
        fam = b.meta[base_id].perfil if base_id in b.meta else (
            "fruta" if any(r["id"] == base_id and r["categoria_id"] == "frutas" for r in produce) else "legume")
        b.variant(name, f"{clean_name(name)} {adj('orgânico', b.g(name))}", fam)
    for name in ORGANICOS_MERCEARIA:
        base_id = b.lookup(name)
        if base_id is None:
            b.skipped.append(f"{name} orgânico (base desconhecida)")
            continue
        fam = b.meta[base_id].perfil if base_id in b.meta else _core_profile(b, base_id)
        b.variant(name, f"{clean_name(name)} {adj('orgânico', b.g(name))}", fam)

    for peixe in FILE_MAIS:
        b.variant(peixe, f"Filé de {lower_first(peixe)}", perfil_of(peixe, "peixe_magro"), gender="m")
    for peixe in POSTA_MAIS:
        b.variant(peixe, f"Posta de {lower_first(peixe)}", perfil_of(peixe, "peixe_magro"), gender="f")
    for peixe in INTEIRO_LIMPO:
        b.variant(peixe, f"{clean_name(peixe)} {adj('inteiro', b.g(peixe))} e {adj('limpo', b.g(peixe))}",
                  perfil_of(peixe, "peixe_magro"))
    for peixe in PEIXE_TEMPERADO:
        b.variant(peixe, f"{clean_name(peixe)} {adj('temperado', b.g(peixe))}", perfil_of(peixe, "peixe_magro"))
    for peixe in PEIXE_CUBOS:
        b.variant(peixe, f"{clean_name(peixe)} em cubos para moqueca", perfil_of(peixe, "peixe_magro"), gender="m")

    b.add_all(QUEIJOS_MAIS)
    b.add_all(PAES_MAIS)
    for name in IOGURTES_MAIS:
        b.add(Item(nome=name, perfil="iogurte"))
    for sabor in SABORES_PICOLE:
        b.add(Item(nome=f"Picolé de {sabor}", perfil="sorvete", unidade="un", peso_un_g=60,
                   nut=N(80, 1.0, 17, 1.2, 0.3, 15, 0.8, 20, 2)))
    for sabor in SABORES_SORVETE_MAIS:
        b.add(Item(nome=f"Sorvete de {sabor}", perfil="sorvete"))
    for sabor in CHOCOLATES_MAIS:
        b.add(Item(nome=f"Chocolate {sabor}", perfil="chocolate"))
    for name in BOMBONS:
        b.add(Item(nome=name, perfil="chocolate", genero=gender_of(name)))
    for name in BALAS:
        b.add(Item(nome=name, perfil="doce", genero=gender_of(name), nut=N(390, 0.5, 96, 0.5, 0, 70, 0.2, 30, 0)))
    for name in SALGADINHOS:
        b.add(Item(nome=name, perfil="biscoito_salgado", genero=gender_of(name), nut=N(520, 6.5, 55, 31, 4.0, 2.5, 10, 650, 0)))
    for name in INSTANTANEOS:
        b.add(Item(nome=name, perfil="massa_pronta" if "Macarrão" in name else "enlatado", genero=gender_of(name)))
    for sabor in BOLOS_MAIS:
        b.add(Item(nome=f"Bolo de {sabor} pronto", perfil="bolo"))
    for name in BISCOITOS_MAIS:
        b.add(Item(nome=name, perfil="pao_doce" if name.startswith("Panetone") else
                   ("biscoito_salgado" if "cream cracker" in name or name.startswith("Torrada") else "biscoito"),
                   genero=gender_of(name)))
    for name in SUCOS_MAIS:
        fam = ("vegetal_bebida" if "vegetal" in name else "cafe" if ("Café" in name or "Cappuccino" in name) else
               "bebida" if name.startswith(("Refrigerante", "Energético", "Isotônico", "Leite de coco")) else
               "nectar" if name.startswith("Néctar") else "suco")
        b.add(Item(nome=name, perfil=fam, genero=gender_of(name)))
    for cha in CHAS_MAIS:
        b.add(Item(nome=f"Chá de {cha}" if not cha.startswith(("verde", "mate", "matcha", "chai")) else f"Chá {cha}", perfil="cha"))
    for papinha in PAPINHAS:
        b.add(Item(nome=f"Papinha de {papinha}", perfil="enlatado", genero="f", nut=N(70, 2.5, 11, 1.8, 1.5, 4, 0.5, 40, 5)))
    for name in SUPLEMENTOS:
        b.add(Item(nome=name, perfil="leite_po", genero=gender_of(name), nut=N(390, 75, 9, 6, 1.0, 5, 3, 300, 40)))
    for name in TEMPEROS_MAIS:
        b.add(Item(nome=name, perfil="tempero_pronto" if name.startswith(("Tempero", "Sal ")) else "especiaria",
                   genero=gender_of(name)))
    for name in MOLHOS_MAIS:
        b.add(Item(nome=name, perfil="molho", genero=gender_of(name)))
    for name in CONSERVAS_MAIS:
        fam = "peixe_lata" if name.startswith(("Sardinha", "Atum", "Patê")) else ("enlatado" if "cozido" in name or "Purê" in name else "conserva_veg")
        b.add(Item(nome=name, perfil=fam, genero=gender_of(name)))
    for name in DOCES_REGIONAIS:
        b.add(Item(nome=name, perfil="doce_pasta", genero=gender_of(name)))
    for name in PRONTOS_MAIS:
        b.add(Item(nome=name, perfil="pronto_cong", genero=gender_of(name)))


_CORE_FAMILY = {"graos_farinhas": "grao", "massas": "massa", "basicos": "acucar", "bebidas": "cafe", "doces": "doce",
                "temperos_molhos": "especiaria", "laticinios_ovos": "queijo_fresco", "enlatados": "enlatado",
                "frutas": "fruta", "verduras_legumes": "legume", "congelados": "pronto_cong", "padaria": "pao",
                "carnes": "boi", "peixes": "peixe_magro", "frios": "frio"}


def _core_profile(b: Builder, ing_id: str) -> str:
    row = next(r for r in b.core_rows if r["id"] == ing_id)
    return _CORE_FAMILY.get(row["categoria_id"], "grao")


# ---------------------------------------------------------------------------
# third expansion: frozen/seasoned cuts, diet & gluten-free lines, deli, regional
# ---------------------------------------------------------------------------

FRUTAS_REGIONAIS_MAIS = parse_items("""
Pitomba | | f
Juá
Maracujá-do-mato | maracujá do mato
Guabiroba | gabiroba | f
Cambucá
Fruta-pão | fruta pão | f
Patauá
Inajá
Uxi
Araçá-boi
Cupuí
Bacuripari
Mamey
Atemoia gefner | | f
Carambola doce | | f
Jabuticaba-sabará | jabuticaba sabará | f
""", "fruta")
POLPAS_MAIS = ["Caqui", "Goiaba branca", "Ameixa", "Cereja", "Romã", "Laranja", "Lima-da-pérsia", "Melão", "Pera",
               "Figo", "Camu-camu", "Ingá", "Patauá", "Cupuí", "Araçá", "Cagaita", "Mangaba", "Pequi", "Fruta-do-conde",
               "Jaca", "Lichia", "Abiu", "Bacupari", "Guabiroba", "Maçã"]
POLPAS_ORGANICAS = ["Açaí", "Acerola", "Cupuaçu", "Cajá", "Caju", "Goiaba", "Graviola", "Manga", "Maracujá", "Morango",
                    "Abacaxi", "Taperebá", "Bacuri", "Jabuticaba", "Pitanga"]
CRISTALIZADAS = ["Abacaxi cristalizado", "Cidra cristalizada", "Casca de laranja cristalizada", "Mamão cristalizado",
                 "Figo cristalizado", "Cereja cristalizada", "Gengibre cristalizado", "Frutas cristalizadas sortidas",
                 "Morango liofilizado", "Banana liofilizada", "Manga liofilizada", "Maçã liofilizada", "Framboesa liofilizada"]
FILE_CONGELADO = ["Filé de corvina", "Filé de robalo", "Filé de linguado", "Filé de badejo", "Filé de garoupa",
                  "Filé de namorado", "Filé de dourado-do-mar", "Filé de pintado", "Filé de pirarucu", "Filé de tucunaré",
                  "Filé de truta", "Filé de anchova", "Filé de atum fresco", "Filé de pargo", "Filé de abadejo",
                  "Filé de hadoque", "Filé de tambaqui", "Filé de pacu", "Filé de cação", "Filé de peixe-espada",
                  "Filé de tainha", "Filé de cavalinha", "Filé de pescadinha", "Filé de filhote", "Filé de bagre",
                  "Filé de traíra", "Filé de piramutaba", "Filé de olho-de-boi", "Filé de matrinxã", "Filé de aruanã",
                  "Filé de dourada de água doce", "Filé de piraíba", "Filé de jaú", "Filé de caranha", "Filé de cavala",
                  "Filé de arraia", "Filé de congro-rosa", "Filé de abrótea", "Filé de serra", "Filé de tambacu",
                  "Posta de dourado-do-mar", "Posta de badejo", "Posta de garoupa", "Posta de robalo", "Posta de salmão",
                  "Posta de namorado", "Posta de tambaqui", "Posta de pirarucu", "Posta de atum fresco", "Posta de filhote",
                  "Posta de corvina", "Posta de cavalinha", "Posta de anchova", "Posta de piraíba", "Posta de jaú",
                  "Posta de cavala", "Posta de serra", "Posta de arraia", "Posta de aruanã", "Posta de congro-rosa",
                  "Camarão pistola", "Camarão de água doce", "Carne de siri", "Vieira", "Polvo", "Sururu", "Caranguejo"]
CARNE_CONGELADA_MAIS = ["Coxão mole", "Coxão duro", "Lagarto", "Maminha", "Fraldinha", "Paleta bovina", "Peito bovino",
                        "Filé mignon", "Miolo de alcatra", "Ossobuco", "Rabada", "Costela minga", "Chuleta", "Bisteca bovina",
                        "Pernil de cordeiro", "Carré de cordeiro", "Paleta suína", "Copa-lombo", "Picanha suína",
                        "Carne suína moída", "Frango moído", "Sassami de frango", "Pé de frango", "Fígado de frango",
                        "Peru inteiro", "Chester", "Pato", "Codorna", "Coelho", "Hambúrguer bovino caseiro",
                        "Acém em cubos", "Músculo em cubos", "Patinho em cubos", "Alcatra em cubos", "Bife de alcatra",
                        "Bife de contrafilé", "Bife de patinho", "Bife de coxão mole", "Patinho moído", "Acém moído"]
TEMPERADO_MAIS = ["Maminha", "Cupim bovino temperado", "Ancho", "Denver steak", "Assado de tiras", "Short rib",
                  "Carré de cordeiro", "Costela de cordeiro", "Secreto suíno", "Copa-lombo em bifes", "Sassami de frango",
                  "Filé de sobrecoxa de frango", "Frango a passarinho", "Drumete de frango", "Peito de peru",
                  "Costela suína", "Paleta suína", "Lombo suíno em bifes", "Filé de corvina", "Filé de pescada",
                  "Posta de cação", "Filé de salmão", "Lula", "Polvo", "Camarão VG", "Linguiça de frango",
                  "Coxa de peru", "Pernil de cabrito", "Carne de sol", "Bife de patinho"]
DEFUMADO_MAIS = ["Picanha", "Costela bovina", "Peito de peru", "Frango inteiro", "Salsicha de frango", "Cupim"]
NUTS_FORMAS = [("Castanha-de-caju", "crua"), ("Castanha-de-caju", "sem sal"), ("Castanha-do-pará", "em pedaços"),
               ("Amêndoa", "crua"), ("Amêndoa", "defumada"), ("Noz", "em pedaços"), ("Noz-pecã", "torrada"),
               ("Avelã", "torrada"), ("Macadâmia", "torrada e salgada"), ("Amendoim", "torrado sem sal"),
               ("Amendoim", "descascado cru"), ("Pistache", "sem casca"), ("Baru", "torrado"), ("Castanha-de-caju", "caramelizada"),
               ("Amêndoa", "coberta com chocolate"), ("Amendoim", "coberto com chocolate"), ("Castanha-do-pará", "coberta com chocolate"),
               ("Mix de castanhas", "sem sal"), ("Mix de castanhas", "com frutas secas"), ("Semente de abóbora", "torrada e salgada")]
LINHAS_ZERO = ["Geleia zero açúcar de morango", "Geleia zero açúcar de uva", "Geleia zero açúcar de damasco",
               "Geleia zero açúcar de frutas vermelhas", "Geleia zero açúcar de laranja", "Geleia zero açúcar de amora",
               "Geleia zero açúcar de pêssego", "Geleia zero açúcar de goiaba", "Gelatina zero açúcar de morango",
               "Gelatina zero açúcar de uva", "Gelatina zero açúcar de limão", "Gelatina zero açúcar de abacaxi",
               "Gelatina zero açúcar de framboesa", "Sorvete zero açúcar de chocolate", "Sorvete zero açúcar de creme",
               "Sorvete zero açúcar de morango", "Sorvete zero lactose de chocolate", "Sorvete zero lactose de creme",
               "Doce de leite zero açúcar", "Doce de leite zero lactose", "Achocolatado zero açúcar",
               "Biscoito integral zero açúcar", "Cookie zero açúcar", "Refrigerante de uva zero", "Refrigerante de tubaína zero",
               "Néctar zero açúcar de uva", "Néctar zero açúcar de pêssego", "Leite condensado zero açúcar",
               "Chocolate ao leite zero açúcar", "Chocolate meio amargo zero açúcar", "Granola zero açúcar",
               "Barra de cereal zero açúcar", "Bala zero açúcar de menta", "Pudim zero açúcar", "Goiabada zero açúcar",
               "Mel zero (xarope dietético)", "Calda de chocolate zero açúcar", "Iogurte zero açúcar de morango",
               "Iogurte zero açúcar natural", "Bebida láctea zero açúcar"]
LINHAS_SEM_GLUTEN = ["Biscoito sem glúten de chocolate", "Biscoito sem glúten de coco", "Biscoito sem glúten salgado",
                     "Bolo pronto sem glúten de chocolate", "Bolo pronto sem glúten de cenoura", "Bolo pronto sem glúten de laranja",
                     "Mistura para bolo sem glúten", "Mistura para pão sem glúten", "Mix de farinhas sem glúten",
                     "Farinha de arroz integral", "Macarrão talharim sem glúten", "Macarrão fusilli de lentilha",
                     "Macarrão penne de grão-de-bico", "Massa de pizza sem glúten", "Pão de hambúrguer sem glúten",
                     "Torrada sem glúten", "Granola sem glúten", "Cookie sem glúten", "Panqueca sem glúten pronta",
                     "Wrap sem glúten"]
ROTISSERIA = ["Frango assado de rotisseria", "Frango assado com farofa", "Maionese de batata pronta", "Salpicão de frango pronto",
              "Salada de maionese pronta", "Quiche de queijo", "Quiche lorraine", "Torta de palmito", "Torta de frango",
              "Empadão de frango", "Coxinha de frango", "Quibe frito", "Esfiha de carne", "Esfiha de queijo",
              "Pastel de feira de carne", "Pastel de feira de queijo", "Empada de palmito", "Risole de camarão",
              "Bolinho de bacalhau", "Bolinho de aipim com carne", "Enroladinho de salsicha", "Croquete de carne",
              "Pão de batata recheado", "Sanduíche natural de frango", "Salada de frutas pronta", "Tabule pronto",
              "Homus pronto de padaria", "Farofa de padaria", "Costela assada de rotisseria", "Pernil assado fatiado",
              "Lasanha de padaria", "Arroz de forno pronto", "Estrogonofe de carne pronto", "Feijoada pronta de restaurante",
              "Vinagrete fresco", "Mandioca cozida pronta", "Polenta frita pronta", "Batata assada recheada",
              "Torta holandesa", "Pudim de leite pronto", "Mousse de maracujá pronto", "Brigadeiro enrolado",
              "Beijinho enrolado", "Bolo de pote de chocolate", "Pão de mel recheado", "Palha italiana pronta",
              "Sonho de creme", "Carolina de creme", "Torta de limão", "Cheesecake de frutas vermelhas"]
QUEIJOS_REGIONAIS = ["Queijo de coalho de cabra", "Queijo coalho de búfala", "Queijo colonial de leite cru",
                     "Queijo serrano de Santa Catarina", "Queijo Canastra meia-cura", "Queijo Canastra curado",
                     "Queijo do Serro curado", "Queijo de Alagoa", "Queijo do Campo das Vertentes", "Queijo Araxá",
                     "Queijo do Salitre", "Queijo da Serra da Mantiqueira", "Queijo Cerrado", "Queijo de leite de cabra do sertão",
                     "Queijo manteiga do sertão"]
BISCOITOS_REGIONAIS = ["Biscoito de goma", "Peta", "Sequilho de nata", "Rosca de polvilho", "Bolacha de melado",
                       "Biscoito de araruta", "Biscoito de nata caseiro", "Bolacha pintada", "Biscoito de polvilho assado",
                       "Brevidade", "Bolacha de coco queimado", "Biscoito de maisena caseiro", "Bolinho de chuva pronto",
                       "Rosquinha de pinga", "Biscoito de fubá"]
FARINHAS_MAIS = ["Farinha de berinjela", "Farinha de maracujá", "Farinha de uva", "Farinha de beterraba", "Farinha de chia",
                 "Farinha de milho branca", "Farinha de mandioca fina", "Farinha de mandioca grossa", "Farinha de peixe (piracuí)",
                 "Farinha de feijão", "Farinha de ervilha", "Farinha de amendoim", "Farinha de sorgo", "Farinha de tapioca fina"]
LEGUMES_PRONTOS = ["Grão-de-bico cozido congelado", "Lentilha cozida pronta", "Feijão branco cozido pronto",
                   "Feijão-fradinho cozido pronto", "Ervilha cozida pronta", "Feijão vermelho cozido em lata",
                   "Feijão azuki cozido pronto", "Soja cozida pronta", "Milho cozido em espiga embalado",
                   "Beterraba cozida embalada", "Batata cozida embalada", "Mandioca cozida congelada"]
CEREAIS_MAIS = ["Cereal de flocos de milho integral", "Cereal de aveia com mel", "Cereal de chocolate com leite",
                "Cereal de arroz com chocolate", "Cereal matinal de frutas", "Granola de castanhas", "Granola de coco",
                "Granola de cacau", "Flocos de quinoa com frutas", "Muesli com frutas secas", "Aveia com frutas em copo",
                "Mingau de aveia instantâneo", "Mingau de milho instantâneo", "Barra de castanhas", "Barra de frutas",
                "Barra de proteína de chocolate", "Barra de cereal de coco", "Barra de cereal de morango com chocolate"]
PANCS_ERVAS = parse_items("""
Bertalha-coração | | f
Azedinha-de-folha-larga | | f
Mostarda-lisa | mostarda lisa | f
Capim-limão desidratado
Flor de capuchinha | | f
Flor de abóbora | | f
Folha de taioba picada | | f
Cará-do-ar
Major-gomes
Fisális-do-mato | | m
Hortelã-da-folha-grúda | hortelã grosso | f
Alfavaca-cravo | | f
Coentro-bravo
Salsinha crespa orgânica | | f
Manjericão limão
""", "erva")
EMBUTIDOS_REGIONAIS = ["Linguiça de Maracaju", "Linguiça colonial defumada", "Salame colonial defumado", "Chouriço de porco",
                       "Morcilha", "Linguiça de bode", "Copa colonial", "Morcela branca", "Linguiça de peixe",
                       "Linguiça de carne-seca"]
PIMENTAS_CONSERVA = ["Pimenta murupi em conserva", "Pimenta-de-cheiro em conserva", "Pimenta cumari em conserva",
                     "Pimenta dedo-de-moça em conserva", "Pimenta-de-bode em conserva", "Pimenta habanero em conserva",
                     "Pimenta biquinho agridoce", "Molho de tucupi com pimenta"]
SECOS_REGIONAIS = ["Pirarucu seco salgado", "Piracuí", "Camarão seco moído", "Charque de ponta de agulha",
                   "Carne-seca desfiada", "Peixe seco salgado (tainha escalada)", "Manjuba seca", "Bacalhau de pirarucu"]
BEBIDAS_MAIS = ["Suco integral de uva com maçã", "Suco integral de maçã com gengibre", "Suco integral de laranja com acerola",
                "Suco integral de uva e romã", "Suco integral de caju com manga", "Suco integral de abacaxi com hortelã",
                "Suco integral de pêssego com maracujá", "Suco integral de goiaba com morango", "Mate gelado com limão",
                "Chá gelado de hibisco", "Água de coco com abacaxi", "Água com gás sabor limão", "Água com gás sabor laranja",
                "Bebida de soja sabor maçã", "Bebida de soja sabor uva", "Bebida de soja sabor pêssego"]
PADARIA_MAIS = ["Pão de forma de banana", "Pão de milho com erva-doce", "Pão de queijo mineiro artesanal", "Pão de canela",
                "Pão de especiarias", "Pão de passas", "Pão de chocolate", "Pão de ervas", "Pão de tomate seco",
                "Pão de calabresa", "Pão de bacon", "Pão de milho verde", "Pão húngaro", "Pão de centeio com cominho",
                "Baguete integral", "Ciabatta integral", "Focaccia", "Pão de mel de chocolate branco",
                "Bolo de fubá com goiabada pronto", "Bolo formigueiro integral pronto"]
CONGELADOS_MAIS = ["Polpa de açaí orgânica congelada", "Mix de frutas para smoothie congelado", "Morango orgânico congelado",
                   "Abacate congelado em cubos", "Coco ralado congelado", "Mandioquinha cozida congelada",
                   "Milho verde em grãos congelado", "Ervilha e cenoura congeladas", "Couve-flor gratinada congelada",
                   "Espinafre com creme congelado", "Abóbora cabotiá em cubos congelada", "Batata-doce chips congelada",
                   "Pão de queijo de mandioquinha congelado", "Pão de queijo integral congelado", "Salgado de festa sortido congelado",
                   "Mini coxinha congelada", "Mini quibe congelado", "Kibe de abóbora congelado", "Hambúrguer de grão-de-bico",
                   "Hambúrguer de lentilha", "Nuggets vegetais", "Empanado vegetal de frango", "Quibe vegetal", "Sorvete de açaí com banana",
                   "Picolé de fruta zero açúcar"]



def zero_sugar(nut: tuple[float, ...]) -> tuple[float, ...]:
    """'Zero açúcar' version: 90% of the sugar removed (sweeteners/polyols ~ 1/3 of the energy)."""
    kcal, prot, carb, fat, fib, sugar, sat, na, chol = nut
    removed = 0.9 * sugar
    return (round(kcal - removed * 4 * 0.67, 1), prot, round(carb - removed * 0.67, 1), fat, fib, round(sugar - removed, 1), sat, na, chol)


def _kw_profile(name: str, rules: list[tuple[tuple[str, ...], str]], default: str) -> str:
    low = norm(name)
    for keys, perfil in rules:
        if any(norm(k) in low for k in keys):
            return perfil
    return default


def build_expansion_3(b: Builder) -> None:
    b.add_all(FRUTAS_REGIONAIS_MAIS)
    b.add_all(PANCS_ERVAS)
    for fruta in POLPAS_MAIS:
        b.add(Item(nome=f"Polpa de {lower_first(clean_name(fruta))} congelada", perfil="polpa", genero="f"))
    for fruta in POLPAS_ORGANICAS:
        b.add(Item(nome=f"Polpa de {lower_first(clean_name(fruta))} orgânica congelada", perfil="polpa", genero="f"))
    for name in CRISTALIZADAS:
        b.add(Item(nome=name, perfil="fruta_seca", genero=gender_of(name),
                   nut=N(320, 0.5, 80, 0.2, 2.0, 70, 0.0, 40, 0) if "cristaliz" in name.lower() else N(360, 4, 82, 1.0, 9, 55, 0.1, 10, 0)))
    for name in FILE_CONGELADO:
        b.variant(name, f"{name} {adj('congelado', gender_of(name))}", "peixe_cong")
    for name in CARNE_CONGELADA_MAIS:
        base_id = b.lookup(name)
        fam = b.meta[base_id].perfil if base_id in b.meta else "boi"
        b.variant(name, f"{clean_name(name)} {adj('congelado', b.g(name))}", fam)
    for name in TEMPERADO_MAIS:
        if "temperad" in name.lower():
            continue
        base_id = b.lookup(name)
        fam = b.meta[base_id].perfil if base_id in b.meta else "boi"
        b.variant(name, f"{clean_name(name)} {adj('temperado', b.g(name))}", fam)
    for name in DEFUMADO_MAIS:
        b.variant(name, f"{clean_name(name)} {adj('defumado', b.g(name))}", "embutido", eq=False)
    for nome, forma in NUTS_FORMAS:
        eq = not any(k in forma for k in ("chocolate", "caramel", "frutas"))
        b.variant(nome, f"{nome} {forma}", "castanha", eq=eq)
    zero_rules = [(("Geleia", "Goiabada"), "geleia"), (("Gelatina", "Pudim"), "confeitaria"), (("Sorvete",), "sorvete"),
                  (("Doce de leite", "Leite condensado"), "doce_pasta"), (("Achocolatado",), "achocolatado"),
                  (("Biscoito", "Cookie"), "biscoito"), (("Refrigerante",), "bebida_zero"), (("Néctar",), "nectar"),
                  (("Chocolate",), "chocolate"), (("Granola", "Barra"), "cereal"), (("Bala",), "doce"),
                  (("Mel zero",), "adocante"), (("Calda",), "doce"), (("Iogurte",), "iogurte"), (("Bebida láctea",), "lacteo_doce")]
    for name in LINHAS_ZERO:
        fam = _kw_profile(name, zero_rules, "doce")
        nut = P[fam].nut if "lactose" in name else zero_sugar(P[fam].nut)
        b.add(Item(nome=name, perfil=fam, genero=gender_of(name), nut=nut))
    gf_rules = [(("Biscoito sem glúten salgado", "Torrada"), "biscoito_salgado"), (("Biscoito", "Cookie"), "biscoito"),
                (("Bolo",), "bolo"), (("Mistura", "Mix de farinhas", "Farinha"), "farinha"), (("Macarrão",), "massa"),
                (("Massa de pizza", "Panqueca"), "massa_fresca"), (("Pão", "Wrap"), "pao"), (("Granola",), "cereal")]
    for name in LINHAS_SEM_GLUTEN:
        b.add(Item(nome=name, perfil=_kw_profile(name, gf_rules, "farinha"), genero=gender_of(name)))
    deli_rules = [(("Frango assado", "Costela assada", "Pernil assado"), "carne_assada"),
                  (("Maionese", "Salpicão", "Salada de maionese", "Tabule", "Homus", "Vinagrete"), "salada_pronta"),
                  (("Salada de frutas",), "fruta_gel"),
                  (("Pudim", "Mousse", "Brigadeiro", "Beijinho", "Bolo de pote", "Pão de mel", "Palha", "Sonho", "Carolina",
                    "Torta holandesa", "Torta de limão", "Cheesecake"), "doce_fresco"),
                  (("Coxinha", "Quibe", "Esfiha", "Pastel", "Risole", "Bolinho", "Enroladinho", "Croquete", "Pão de batata",
                    "Empada", "Sanduíche"), "salgado_fresco")]
    for name in ROTISSERIA:
        b.add(Item(nome=name, perfil=_kw_profile(name, deli_rules, "pronto_fresco"), genero=gender_of(name)))
    for name in QUEIJOS_REGIONAIS:
        b.add(Item(nome=name, perfil="queijo_fresco" if "coalho" in name.lower() else "queijo_curado"))
    for name in BISCOITOS_REGIONAIS:
        b.add(Item(nome=name, perfil="pao_doce" if name.startswith(("Brevidade", "Bolinho")) else "biscoito", genero=gender_of(name)))
    for name in FARINHAS_MAIS:
        nut = N(340, 65, 0, 8, 0, 0, 2, 900, 150) if "piracu" in name.lower() else None
        b.add(Item(nome=name, perfil="farinha", genero="f", nut=nut))
    for name in LEGUMES_PRONTOS:
        b.add(Item(nome=name, perfil="enlatado", genero=gender_of(name)))
    for name in CEREAIS_MAIS:
        b.add(Item(nome=name, perfil="cereal", genero=gender_of(name)))
    for name in EMBUTIDOS_REGIONAIS:
        b.add(Item(nome=name, perfil="linguica" if "Linguiça" in name else "embutido", genero=gender_of(name)))
    for name in PIMENTAS_CONSERVA:
        b.add(Item(nome=name, perfil="molho_liquido" if name.startswith("Molho") else "conserva_veg", genero=gender_of(name)))
    for name in SECOS_REGIONAIS:
        eq = {"Charque de ponta de agulha": "charque", "Carne-seca desfiada": "carne_seca"}.get(name)
        b.add(Item(nome=name, perfil="peixe_salgado", genero=gender_of(name), equivale_a=eq))
    for name in BEBIDAS_MAIS:
        fam = _kw_profile(name, [(("Suco integral",), "suco"), (("Água",), "agua"), (("Bebida de soja",), "vegetal_bebida")], "bebida")
        b.add(Item(nome=name, perfil=fam, genero=gender_of(name)))
    for name in PADARIA_MAIS:
        fam = _kw_profile(name, [(("Bolo",), "bolo"), (("Pão de mel", "Pão de canela", "Pão de chocolate", "Pão de passas",
                                                      "Pão húngaro", "Pão de forma de banana"), "pao_doce")], "pao")
        b.add(Item(nome=name, perfil=fam, genero=gender_of(name)))
    for name in CONGELADOS_MAIS:
        fam = _kw_profile(name, [(("Polpa", "smoothie", "Morango", "Abacate", "Coco", "Picolé", "Sorvete"), "polpa"),
                                 (("Pão de queijo", "Salgado", "coxinha", "quibe", "Kibe"), "salgado_cong"),
                                 (("Hambúrguer", "Nuggets", "Empanado"), "processada")], "legume_cong")
        b.add(Item(nome=name, perfil=fam, genero=gender_of(name)))


# ---------------------------------------------------------------------------
# fourth expansion: organic staples, international items, butcher preparations
# ---------------------------------------------------------------------------

ORGANICOS_MAIS = ["Açafrão em pistilos", "Gengibre em pó", "Alho em pó", "Cebola em pó", "Noz-moscada", "Cravo-da-índia",
                  "Louro", "Tomilho desidratado", "Alecrim desidratado", "Manjericão desidratado", "Salsa desidratada",
                  "Chá preto", "Chá de hibisco", "Chá de erva-doce", "Chá de hortelã", "Chá de cidreira", "Chá mate tostado",
                  "Erva-mate para tererê", "Farinha de centeio", "Farinha de coco", "Farinha de amêndoa", "Farinha de aveia",
                  "Farinha de grão-de-bico", "Fécula de mandioca", "Macarrão parafuso", "Macarrão talharim", "Lasanha",
                  "Cuscuz marroquino", "Óleo de girassol", "Óleo de gergelim torrado", "Azeite de oliva tipo único",
                  "Vinagre de arroz", "Castanha-do-pará", "Macadâmia", "Avelã", "Noz-pecã", "Pistache", "Uva-passa branca",
                  "Ameixa seca", "Figo seco", "Banana-passa", "Damasco seco", "Cranberry desidratado", "Leite integral",
                  "Creme de leite", "Queijo muçarela", "Queijo parmesão", "Ricota", "Manteiga ghee", "Iogurte grego natural",
                  "Kefir", "Carne moída", "Patinho", "Alcatra", "Contrafilé", "Acém", "Pão de forma integral", "Pão integral de padaria",
                  "Granola com mel", "Cereal de flocos de milho integral", "Geleia de morango", "Geleia de uva", "Doce de leite",
                  "Goiabada", "Açúcar de coco", "Rapadura", "Melaço de cana", "Xarope de agave", "Shoyu", "Missô", "Tahine",
                  "Pasta de amendoim integral", "Leite de coco", "Coco ralado", "Molho de tomate com manjericão",
                  "Tomate pelado", "Passata de tomate", "Feijão azuki", "Lentilha verde", "Ervilha partida",
                  "Trigo-sarraceno", "Arroz cateto integral", "Arroz sete grãos", "Quinoa vermelha", "Amaranto em grãos"]
CARNES_INTERNACIONAIS = parse_items("""
Tomahawk
Bife de chorizo
Entraña | | f
Matambre
Flank steak
Brisket bovino
Ribeye
New York strip
Cupim à moda texana
Costela bovina para assado de tira | | f
""", "boi_nobre")
PREPARADOS_ACOUGUE = parse_items("""
Carne moída de primeira | | f | eq=carne_moida
Carne moída de segunda | | f | eq=carne_moida
Carne moída com 5% de gordura | | f | eq=carne_moida
Carne moída com 15% de gordura | | f | eq=carne_moida
Blend para hambúrguer | blend de carnes | eq=carne_moida
Blend de costela para hambúrguer | | eq=carne_moida
Carne para picadinho | | f
Carne para strogonoff | | f
Carne para bife à milanesa | | f
Kit feijoada | carnes para feijoada
Kit churrasco
Carne para escondidinho desfiada | | f
Músculo para caldo
Osso bovino para caldo | osso para sopa
Carne para carne de panela | | f
Frango para canja | | m
Pernil suíno para assar | | eq=pernil
Costelinha para churrasco | | f | eq=costelinha_suina
Linguiça para churrasco | | f | eq=linguica_toscana
Cabeça de peixe para pirão | | f
Peixe para caldo
""", "boi")
FRUTOS_MAR_MAIS = parse_items("""
Mexilhão na concha
Vôngole | vongole
Lagostim vermelho
Camarão tigre
Caranguejo-rei (patas) | | m
Ouriço-do-mar
Salmão em cubos para sashimi | | eq=salmao
Atum para sashimi | | eq=atum_fresco
Hambúrguer de salmão
Hambúrguer de atum
Polvo cozido
Lula recheada congelada | | f
Isca de peixe temperada | | f
Peixe defumado em lascas
""", "fruto_mar")
QUEIJOS_INTERNACIONAIS = parse_items("""
Queijo parmigiano reggiano
Queijo asiago
Queijo fontina
Queijo taleggio
Queijo raclette
Queijo halloumi
Queijo paneer
Queijo comté
Queijo port salut
Queijo saint paulin
Queijo tilsit
Queijo edam
Queijo manchego curado
Queijo mimolette
Queijo stilton
Queijo ricota de búfala
""", "queijo_curado")
PAES_INTERNACIONAIS = parse_items("""
Pão de forma japonês | shokupan
Bagel
Pretzel
Pão de centeio alemão | pumpernickel
English muffin
Croissant integral
Chapati
Broa portuguesa | | f
Pão de forma de brioche
Pão francês de fermentação lenta
Tortilha de milho azul | | f
Taco shell
Pão sírio integral
Esfiha aberta congelada | | f
Pão de leite japonês
""", "pao")
INTERNACIONAIS_MAIS = [
    ("Furikake", "especiaria"), ("Dashi em pó", "caldo"), ("Molho de feijão preto chinês", "molho"),
    ("Massa de wonton", "massa_fresca"), ("Cogumelo orelha-de-judas", "cogumelo"), ("Broto de bambu em conserva", "conserva_veg"),
    ("Castanha-d'água em conserva", "conserva_veg"), ("Massa de arroz (tteok)", "massa_fresca"), ("Pasta de soja (doenjang)", "molho"),
    ("Pasta de tamarindo", "molho"), ("Folha de limão kaffir", "erva"), ("Capim-limão em conserva", "conserva_veg"),
    ("Chutney de tamarindo", "molho"), ("Pasta de curry amarelo", "molho"), ("Papadum", "biscoito_salgado"),
    ("Dal (lentilha para dal)", "leguminosa"), ("Arroz basmati integral", "grao"), ("Tomate San Marzano pelado", "enlatado"),
    ("Alcaparras em sal", "conserva_veg"), ("Aliche (anchova em conserva)", "peixe_lata"), ("Pasta de anchova", "molho"),
    ("Charutinho de uva", "pronto_fresco"), ("Folha de uva em conserva", "conserva_veg"), ("Muhammara (pasta de pimentão)", "molho"),
    ("Mistura para falafel", "farinha"), ("Chili com carne em lata", "enlatado"), ("Feijão preto mexicano", "enlatado"),
    ("Pimenta chipotle em pó", "especiaria"), ("Ají amarillo em pasta", "molho"), ("Milho roxo (morado)", "grao"),
    ("Chouriço português", "embutido"), ("Azeitonas portuguesas", "conserva_veg"), ("Cebolinha chinesa (nirá)", "erva"),
    ("Pimenta-de-sichuan", "especiaria"), ("Molho ponzu", "molho_liquido"), ("Sakê mirin (tempero)", "vinagre"),
    ("Pasta de wasabi em pó", "especiaria"), ("Gengibre rosa em conserva", "conserva_veg"), ("Macarrão bifum integral", "massa"),
    ("Tapioca pérola (boba)", "amido"), ("Leite condensado de coco", "creme"), ("Óleo de amendoim", "oleo"),
    ("Manteiga de cacau culinária", "gordura"), ("Queijo coalho em cubos", "queijo_fresco"), ("Semente de melancia torrada", "semente")]
LACTEOS_MAIS = [("Manteiga com ervas", "gordura_lactea"), ("Manteiga de alho", "gordura_lactea"), ("Creme de queijo", "queijo_cremoso"),
                ("Fondue de queijo pronto", "queijo_cremoso"), ("Queijo cottage light", "queijo_fresco"),
                ("Leite fermentado de morango", "lacteo_doce"), ("Leite fermentado de frutas vermelhas", "lacteo_doce"),
                ("Leite fermentado de limão", "lacteo_doce"), ("Kefir de morango", "iogurte"), ("Kefir de coco", "iogurte"),
                ("Coalhada com mel", "iogurte"), ("Iogurte orgânico de morango", "iogurte"), ("Iogurte orgânico de ameixa", "iogurte"),
                ("Iogurte de morango com pedaços", "iogurte"), ("Iogurte de pêssego com pedaços", "iogurte"),
                ("Iogurte de coco com pedaços", "iogurte"), ("Iogurte de frutas vermelhas com granola", "iogurte"),
                ("Achocolatado pronto zero lactose", "lacteo_doce"), ("Bebida láctea de maracujá", "lacteo_doce"),
                ("Leite de búfala", "leite"), ("Creme de leite fresco orgânico", "creme"), ("Manteiga artesanal", "gordura_lactea"),
                ("Doce de leite artesanal", "doce_pasta"), ("Requeijão artesanal", "queijo_cremoso")]
SUCOS_FRUTAS_MAIS = ["Abacaxi com hortelã", "Graviola", "Cupuaçu", "Taperebá", "Seriguela", "Cajá-manga", "Mangaba",
                     "Bacuri", "Tamarindo", "Lima-da-pérsia", "Laranja-lima", "Laranja com acerola", "Maracujá com laranja",
                     "Uva branca", "Uva rosé", "Caju com maçã", "Carambola", "Kiwi", "Açaí com guaraná", "Cenoura com laranja",
                     "Beterraba", "Tomate", "Pera com maçã", "Mix de frutas tropicais", "Melão"]
NECTARES_MAIS = ["Cupuaçu", "Taperebá", "Seriguela", "Mangaba", "Bacuri", "Lima-da-pérsia", "Carambola", "Cajá-manga",
                 "Abacaxi com hortelã", "Uva branca", "Morango com banana", "Laranja com cenoura", "Pitanga", "Jabuticaba",
                 "Umbu"]
GELEIAS_MAIS = ["Araçá", "Pimenta com abacaxi", "Pimenta com maracujá", "Cebola", "Tomate", "Cachaça com limão",
                "Uva niágara", "Mexerica", "Physalis", "Abacaxi com gengibre", "Rosela (hibisco)", "Hortelã", "Vinho tinto",
                "Figo com nozes", "Laranja amarga"]
CHAS_MAIS_2 = ["anis-estrelado", "gengibre", "lavanda", "rooibos com frutas", "chá verde com jasmim", "maçã com hibisco",
               "pêssego", "limão", "maracujá", "frutas amarelas", "gengibre com canela", "cúrcuma com gengibre",
               "chá preto com laranja", "amora", "alecrim com limão"]
SORVETES_MAIS_2 = ["café", "amendoim", "caramelo salgado", "chocolate belga", "chocolate branco", "doce de leite com nozes",
                   "queijo com goiabada", "banana com canela", "iogurte com frutas vermelhas", "abacate", "maracujá com chocolate",
                   "paçoca", "ninho com nutella", "romeu e julieta", "coco com abacaxi"]
PICOLES_MAIS = ["chocolate com cobertura", "creme com cobertura", "iogurte com morango", "kiwi", "melancia", "graviola",
                "caju", "cajá", "bacuri", "tapioca", "coco queimado", "amendoim"]
BISCOITOS_MAIS_2 = (["Biscoito de polvilho sabor pizza", "Biscoito de polvilho sabor cebola", "Biscoito de aveia com cacau",
                     "Biscoito de castanha-do-pará", "Biscoito integral de cacau", "Biscoito integral de coco",
                     "Biscoito de arroz sabor queijo", "Biscoito de arroz sabor tomate", "Biscoito de gergelim",
                     "Biscoito de amendoim", "Biscoito de laranja", "Biscoito de limão", "Biscoito de canela",
                     "Biscoito de mel", "Biscoito de erva-doce"]
                    + [f"Wafer integral de {s}" for s in ("chocolate", "morango", "baunilha")]
                    + [f"Cookie integral de {s}" for s in ("cacau", "banana com canela", "castanha-do-pará")])
BABY_MAIS = ["Papinha de carne com mandioquinha e cenoura", "Papinha de frango com abóbora", "Papinha de peixe com legumes",
             "Papinha de maçã com banana", "Papinha de pera com ameixa", "Papinha de manga", "Papinha de legumes com lentilha",
             "Papinha de frutas vermelhas", "Cereal infantil de arroz", "Cereal infantil de milho", "Cereal infantil multicereais",
             "Cereal infantil de aveia"]
ARTESANAIS = [("Linguiça caipira", "linguica"), ("Rapadura artesanal", "acucar"), ("Pão caseiro integral", "pao"),
              ("Geleia artesanal de morango", "geleia"), ("Geleia artesanal de jabuticaba", "geleia"),
              ("Geleia artesanal de figo", "geleia"), ("Biscoito caseiro de polvilho", "biscoito_salgado"),
              ("Queijo colonial artesanal", "queijo_curado"), ("Salame artesanal", "embutido"), ("Torresmo artesanal", "embutido"),
              ("Mel de jataí", "mel"), ("Mel de uruçu", "mel"), ("Mel de mandaçaia", "mel"), ("Cachaçada de ameixa", "doce_calda"),
              ("Melado batido", "acucar"), ("Farinha de mandioca artesanal", "farinha"), ("Polvilho artesanal", "amido"),
              ("Fubá de moinho d'água", "farinha"), ("Açúcar mascavo artesanal", "acucar"), ("Conserva de pimenta artesanal", "conserva_veg")]
PRODUCE_MAIS = parse_items("""
Broto de rabanete
Broto de girassol
Broto de ervilha
Broto de beterraba
Flores comestíveis (mix) | flores comestíveis | f
Amor-perfeito comestível
Microverdes de rúcula | | m
Microverdes de beterraba | | m
Microverdes de mostarda | | m
Cogumelo-do-sol
Cogumelo pleurotus rosa
Cogumelo enoki
Champignon orgânico
Shiitake orgânico
Shimeji orgânico
Cenoura em palitos | | f
Beterraba em palitos | | f
Abóbora cabotiá em fatias | | f
Mini cenoura orgânica | | f
Mini tomate orgânico
Mini alface | | f
Mini couve-flor | | f
Pimentão mini colorido
Tomate cereja amarelo
Alho roxo orgânico
""", "legume")
PEIXE_CONGELADO_MAIS = ["Filé de serra", "Filé de cavala", "Filé de caranha", "Filé de congro-rosa", "Filé de abrótea",
                        "Filé de aruanã", "Filé de jaú", "Filé de piraíba", "Filé de betara", "Filé de miraguaia",
                        "Filé de guaiúba", "Filé de pacamã", "Filé de pirapitinga", "Filé de peixe vermelho"]
DOCES_MAIS_2 = ["Brigadeiro de pistache", "Brigadeiro de café", "Brigadeiro de churros", "Beijinho de abacaxi",
                "Doce de leite com coco", "Doce de leite com café", "Chocolate em pó 50% cacau", "Chocolate em pó 70% cacau",
                "Cacau alcalino em pó", "Gotas de chocolate branco", "Granulado de chocolate belga", "Pasta de pistache",
                "Creme de pistache", "Creme de amendoim com chocolate", "Nougat"]
BEBIDAS_PRONTAS = ["Café gelado pronto", "Café com leite pronto", "Cappuccino gelado pronto", "Mocaccino pronto",
                   "Achocolatado pronto de morango", "Achocolatado pronto de baunilha", "Chá mate com limão pronto",
                   "Chá verde pronto", "Chá branco pronto", "Bebida de arroz com cacau", "Bebida de aveia com cacau",
                   "Bebida de amendoim"]
AZEITES_MAIS = ["Azeite com limão-siciliano", "Azeite com pimenta", "Azeite com ervas", "Azeite com alecrim",
                "Vinagre de framboesa", "Vinagre balsâmico branco", "Molho de soja com gengibre", "Óleo de noz",
                "Óleo de macadâmia", "Óleo de semente de uva"]


def build_expansion_4(b: Builder) -> None:
    def fam_of(name: str, default: str) -> str:
        base_id = b.lookup(name)
        if base_id in b.meta:
            return b.meta[base_id].perfil
        if base_id is not None:
            return _core_profile(b, base_id)
        return default

    for name in ORGANICOS_MAIS:
        if b.lookup(name) is None:
            b.skipped.append(f"{name} orgânico (base desconhecida)")
            continue
        b.variant(name, f"{clean_name(name)} {adj('orgânico', b.g(name))}", fam_of(name, "grao"))
    b.add_all(CARNES_INTERNACIONAIS)
    b.add_all(PREPARADOS_ACOUGUE)
    b.add_all(FRUTOS_MAR_MAIS)
    b.add_all(QUEIJOS_INTERNACIONAIS)
    b.add_all(PAES_INTERNACIONAIS)
    b.add_all(PRODUCE_MAIS)
    for name, fam in INTERNACIONAIS_MAIS + LACTEOS_MAIS + ARTESANAIS:
        b.add(Item(nome=name, perfil=fam, genero=gender_of(name)))
    for fruta in SUCOS_FRUTAS_MAIS:
        b.add(Item(nome=f"Suco integral de {lower_first(fruta)}", perfil="suco"))
    for fruta in NECTARES_MAIS:
        b.add(Item(nome=f"Néctar de {lower_first(fruta)}", perfil="nectar"))
    for sabor in GELEIAS_MAIS:
        b.add(Item(nome=f"Geleia de {lower_first(sabor)}", perfil="geleia", genero="f"))
    for cha in CHAS_MAIS_2:
        b.add(Item(nome=cha[0].upper() + cha[1:] if cha.startswith("chá ") else f"Chá de {cha}", perfil="cha"))
    for sabor in SORVETES_MAIS_2:
        b.add(Item(nome=f"Sorvete de {sabor}", perfil="sorvete"))
    for sabor in PICOLES_MAIS:
        b.add(Item(nome=f"Picolé de {sabor}", perfil="sorvete", unidade="un", peso_un_g=60,
                   nut=N(95, 1.2, 16, 3.5, 0.3, 14, 2.2, 25, 3)))
    for name in BISCOITOS_MAIS_2:
        b.add(Item(nome=name, perfil="biscoito_salgado" if any(k in name for k in ("polvilho", "arroz sabor")) else "biscoito"))
    for name in BABY_MAIS:
        b.add(Item(nome=name, perfil="enlatado" if name.startswith("Papinha") else "cereal", genero=gender_of(name),
                   nut=N(70, 2.5, 11, 1.8, 1.5, 4, 0.5, 40, 5) if name.startswith("Papinha") else N(390, 8, 82, 2.5, 3, 8, 0.5, 60, 0)))
    for name in PEIXE_CONGELADO_MAIS:
        b.variant(name, f"{name} {adj('congelado', gender_of(name))}", "peixe_cong")
    for name in DOCES_MAIS_2:
        b.add(Item(nome=name, perfil="chocolate" if "ocolate" in name or "Cacau" in name else "doce", genero=gender_of(name)))
    for name in BEBIDAS_PRONTAS:
        b.add(Item(nome=name, perfil="lacteo_doce" if any(k in name for k in ("Café", "Cappuccino", "Mocaccino", "Achocolatado"))
                   else ("vegetal_bebida" if name.startswith("Bebida") else "bebida"), genero=gender_of(name)))
    for name in AZEITES_MAIS:
        b.add(Item(nome=name, perfil="vinagre" if name.startswith("Vinagre") else ("molho_liquido" if "soja" in name else "oleo"),
                   genero=gender_of(name)))


# ---------------------------------------------------------------------------
# fifth expansion (completes the 20x target with the same product families)
# ---------------------------------------------------------------------------

MASSAS_LINHAS = [("Macarrão talharim", "integral"), ("Macarrão fettuccine", "integral"), ("Macarrão rigatoni", "integral"),
                 ("Macarrão farfalle", "integral"), ("Macarrão linguine", "integral"), ("Macarrão ave-maria", "com ovos"),
                 ("Macarrão argolinha", "com ovos"), ("Macarrão letrinha", "com ovos"), ("Macarrão conchinha", "com ovos"),
                 ("Macarrão cotovelo", "com ovos"), ("Macarrão cabelo de anjo", "com ovos"), ("Macarrão padre-nosso", "com ovos"),
                 ("Macarrão fettuccine", "com ovos"), ("Macarrão farfalle", "sem glúten"), ("Macarrão talharim", "de espinafre"),
                 ("Macarrão fettuccine", "de espinafre"), ("Macarrão parafuso", "tricolor"), ("Macarrão penne", "rigate")]
QUEIJO_FORMAS_MAIS = [("Queijo provolone", "em cubos"), ("Queijo gouda", "ralado"), ("Queijo emmental", "ralado"),
                      ("Queijo coalho", "light"), ("Queijo prato", "em cubos"), ("Queijo canastra", "ralado"),
                      ("Queijo do reino", "fatiado"), ("Queijo gorgonzola", "fatiado"), ("Queijo parmesão", "ralado fino"),
                      ("Queijo parmesão", "ralado grosso"), ("Queijo muçarela de búfala", "em bolinhas"),
                      ("Queijo brie", "em fatias"), ("Queijo cheddar", "em cubos"), ("Queijo provolone", "defumado fatiado"),
                      ("Queijo estepe", "ralado"), ("Queijo minas padrão", "fatiado"), ("Queijo meia cura", "ralado")]
CORTES_INTL_FORMAS = ["Tomahawk", "Bife de chorizo", "Ribeye", "New York strip", "Flat iron", "Denver steak", "Baby beef",
                      "T-bone", "Brisket bovino", "Matambre", "Entraña", "Short rib"]
PRONTOS_MAIS_2 = ["Bolinho de arroz congelado", "Croquete de mandioca congelado", "Nhoque de batata congelado",
                  "Escondidinho de mandioquinha congelado", "Torta de legumes congelada", "Moqueca de camarão congelada",
                  "Caldo de feijão congelado", "Sopa de ervilha congelada", "Canja de galinha congelada",
                  "Creme de abóbora congelado", "Arroz com pequi congelado", "Vatapá congelado", "Caruru congelado",
                  "Tutu de feijão congelado", "Feijão tropeiro congelado", "Frango com quiabo congelado",
                  "Carne de sol com mandioca congelada", "Cuscuz nordestino congelado", "Pamonha doce congelada",
                  "Pamonha salgada congelada"]
XAROPES = ["Xarope de groselha", "Xarope de morango", "Xarope de limão", "Xarope de menta", "Xarope de caramelo",
           "Xarope de baunilha", "Xarope de avelã", "Groselha concentrada", "Água tônica com limão", "Água tônica com gengibre"]
DOCES_MAIS_3 = ["Paçoca rolha", "Doce de amendoim em tablete", "Cocada de abacaxi", "Cocada de maracujá",
                "Cocada de leite condensado", "Geleia de mocotó zero açúcar", "Doce de goiaba em barra", "Doce de figo em pasta",
                "Bananinha sem açúcar", "Quebra-queixo"]
ESPECIARIAS_MAIS_2 = ["Pimenta-do-reino branca em grãos", "Cominho em pó orgânico", "Mostarda em grão amarela",
                      "Mostarda em grão escura", "Sementes de coentro orgânicas", "Páprica doce orgânica",
                      "Cúrcuma em pó orgânica", "Canela em pó orgânica", "Cravo-da-índia orgânico", "Gengibre em pó orgânico"]
SEMENTES_MAIS = ["Linhaça marrom orgânica", "Gergelim preto orgânico", "Semente de abóbora orgânica", "Psyllium orgânico",
                 "Semente de girassol sem casca", "Semente de linhaça triturada", "Chia em pó", "Semente de cânhamo"]
SUCOS_ORGANICOS_MAIS = ["uva branca", "graviola", "cupuaçu", "romã", "mirtilo", "amora", "jabuticaba", "umbu", "cajá",
                        "morango"]
PANS_ORGANICOS = ["Pão francês orgânico", "Pão de centeio orgânico", "Pão de fermentação natural orgânico",
                  "Bolo de cenoura orgânico pronto", "Biscoito de polvilho orgânico", "Torrada integral orgânica"]


def build_expansion_5(b: Builder) -> None:
    for base, forma in MASSAS_LINHAS:
        b.variant(base, f"{base} {forma}", "massa")
    for base, forma in QUEIJO_FORMAS_MAIS:
        base_id = b.lookup(base)
        fam = b.meta[base_id].perfil if base_id in b.meta else "queijo_curado"
        b.variant(base, f"{base} {forma}", fam)
    for corte in CORTES_INTL_FORMAS:
        b.variant(corte, f"{corte} {adj('congelado', b.g(corte))}", "boi_nobre")
        b.variant(corte, f"{corte} {adj('temperado', b.g(corte))}", "boi_nobre")
    for name in PRONTOS_MAIS_2:
        b.add(Item(nome=name, perfil="pronto_cong", genero=gender_of(name)))
    for name in XAROPES:
        b.add(Item(nome=name, perfil="bebida" if name.startswith("Água") else "suco_conc", genero=gender_of(name)))
    for name in DOCES_MAIS_3:
        b.add(Item(nome=name, perfil="doce_pasta", genero=gender_of(name)))
    for name in ESPECIARIAS_MAIS_2:
        b.add(Item(nome=name, perfil="especiaria", genero=gender_of(name)))
    for name in SEMENTES_MAIS:
        b.add(Item(nome=name, perfil="semente", genero=gender_of(name)))
    for fruta in SUCOS_ORGANICOS_MAIS:
        b.add(Item(nome=f"Suco integral orgânico de {fruta}", perfil="suco"))
    for name in PANS_ORGANICOS:
        b.add(Item(nome=name, perfil="bolo" if "Bolo" in name else ("biscoito_salgado" if "Biscoito" in name or "Torrada" in name else "pao"),
                   genero=gender_of(name)))


# ---------------------------------------------------------------------------
# recipes: "Nome | tipo | porções | id qtd+unidade; ?id (opcional) ..."
# ---------------------------------------------------------------------------

RECEITAS_PRATOS = """
Feijoada completa | prato_unico | 8 | feijao_preto 500g; carne_seca 300g; costelinha_suina 400g; linguica_calabresa 200g; paio 200g; bacon 100g; cebola 2un; alho 4dente; louro 3folha; laranja 2un; oleo_soja 2c_sopa
Moqueca de peixe | prato_unico | 4 | corvina 800g; tomate 3un; cebola 2un; pimentao 1un; leite_coco 200ml; azeite_dende 3c_sopa; coentro 1maco; limao 1un; alho 2dente; sal 1c_cha
Moqueca de camarão | prato_unico | 4 | camarao 700g; tomate 3un; cebola 2un; pimentao 1un; leite_coco 200ml; azeite_dende 3c_sopa; coentro 1maco; limao 1un; alho 2dente; sal 1c_cha
Bobó de camarão | prato_unico | 6 | camarao 800g; mandioca 800g; leite_coco 400ml; azeite_dende 3c_sopa; cebola 1un; tomate 2un; pimentao 1un; coentro 1maco; alho 3dente; sal 1c_cha
Baião de dois | prato_unico | 6 | arroz_branco 2xic; feijao_fradinho 1xic; carne_de_sol 300g; queijo_coalho 200g; bacon 100g; cebola 1un; alho 3dente; coentro 1maco; manteiga_de_garrafa 2c_sopa; sal 1c_cha
Arroz carreteiro | prato_unico | 6 | arroz_branco 2xic; carne_seca 400g; linguica_calabresa 150g; cebola 1un; tomate 2un; alho 3dente; cheiro_verde 1maco; oleo_soja 2c_sopa
Galinhada | prato_unico | 6 | coxa_e_sobrecoxa_de_frango 1000g; arroz_branco 2xic; acafrao_da_terra_em_po 1c_cha; cebola 1un; tomate 2un; pimentao 1un; alho 4dente; cheiro_verde 1maco; oleo_soja 2c_sopa; sal 2c_cha
Galinhada com pequi | prato_unico | 6 | coxa_e_sobrecoxa_de_frango 1000g; arroz_branco 2xic; pequi 200g; cebola 1un; alho 4dente; cheiro_verde 1maco; oleo_soja 2c_sopa; sal 2c_cha
Arroz com pequi | prato_unico | 4 | arroz_branco 2xic; pequi 200g; cebola 1un; alho 2dente; oleo_soja 2c_sopa; sal 1c_cha
Escondidinho de carne-seca | prato_unico | 6 | carne_seca 500g; mandioca 1000g; manteiga 2c_sopa; leite_uht 200ml; queijo_coalho 150g; cebola 1un; alho 2dente; sal 1c_cha
Escondidinho de frango | prato_unico | 6 | peito_frango 600g; batata 1000g; manteiga 2c_sopa; leite_uht 200ml; queijo_mucarela 150g; cebola 1un; tomate 2un; alho 2dente; sal 1c_cha
Escondidinho de camarão | prato_unico | 6 | camarao 500g; mandioquinha 1000g; manteiga 2c_sopa; leite_uht 200ml; requeijao 150g; cebola 1un; alho 2dente; sal 1c_cha
Virado à paulista | prato_unico | 4 | feijao_carioca 1xic; farinha_mandioca 1xic; bisteca_suina 4un; linguica_toscana 300g; ovo 4un; couve 1maco; banana_prata 2un; bacon 100g; alho 3dente; sal 1c_cha
Picadinho de carne | prato_unico | 4 | patinho_em_cubos 700g; batata 2un; cenoura 1un; cebola 1un; tomate 2un; alho 3dente; oleo_soja 2c_sopa; sal 1c_cha
Carne de panela com batatas | prato_unico | 6 | acem 1200g; batata 4un; cenoura 2un; cebola 2un; tomate 2un; alho 4dente; oleo_soja 2c_sopa; louro 2folha; sal 2c_cha
Frango com quiabo | prato_unico | 4 | coxa_e_sobrecoxa_de_frango 1000g; quiabo 400g; cebola 1un; tomate 2un; alho 3dente; colorau 1c_cha; oleo_soja 2c_sopa; sal 2c_cha
Frango ensopado com batatas | prato_unico | 4 | coxa_e_sobrecoxa_de_frango 1000g; batata 3un; cenoura 1un; cebola 1un; tomate 2un; alho 3dente; colorau 1c_cha; oleo_soja 2c_sopa; sal 2c_cha
Estrogonofe de carne | prato_unico | 4 | alcatra_em_tiras 600g; champignon_em_conserva 150g; creme_de_leite 1caixinha; ketchup 2c_sopa; mostarda 1c_sopa; cebola 1un; manteiga 1c_sopa; sal 1c_cha
Lasanha à bolonhesa | prato_unico | 6 | lasanha 500g; carne_moida 500g; molho_tomate 680g; queijo_mucarela 300g; presunto 200g; cebola 1un; alho 2dente; oleo_soja 1c_sopa; sal 1c_cha
Lasanha de frango | prato_unico | 6 | lasanha 500g; peito_frango 600g; molho_branco_pronto 400g; queijo_mucarela 300g; milho_lata 200g; cebola 1un; alho 2dente; sal 1c_cha
Lasanha de berinjela | prato_unico | 4 | berinjela 3un; carne_moida 400g; molho_tomate 500g; queijo_mucarela 200g; queijo_parmesao 50g; cebola 1un; alho 2dente; azeite 2c_sopa; sal 1c_cha
Macarronada com carne moída | prato_unico | 4 | macarrao_espaguete 500g; carne_moida 400g; molho_tomate 500g; queijo_parmesao 50g; cebola 1un; alho 2dente; oleo_soja 1c_sopa; sal 1c_cha
Macarrão à carbonara | prato_unico | 4 | macarrao_espaguete 400g; bacon 200g; ovo 3un; queijo_parmesao 80g; pimenta_do_reino 1pitada; sal 1c_cha
Espaguete ao pesto | prato_unico | 4 | macarrao_espaguete 400g; pesto_de_manjericao 190g; queijo_parmesao 40g; sal 1c_cha
Penne ao molho de tomate com manjericão | prato_unico | 4 | macarrao_penne 400g; molho_tomate 500g; manjericao 30g; queijo_parmesao 40g; azeite 2c_sopa; alho 2dente; sal 1c_cha
Talharim ao molho branco com frango | prato_unico | 4 | macarrao_talharim 400g; peito_frango 400g; molho_branco_pronto 400g; queijo_parmesao 40g; cebola 1un; sal 1c_cha
Nhoque à bolonhesa | prato_unico | 4 | nhoque 1000g; carne_moida 400g; molho_tomate 500g; queijo_parmesao 50g; cebola 1un; alho 2dente; sal 1c_cha
Risoto de funghi | prato_unico | 4 | arroz_arboreo 300g; funghi_secchi 30g; caldo_de_legumes_em_tablete 1tablete; vinho_branco_seco_culinario 100ml; queijo_parmesao 60g; manteiga 2c_sopa; cebola 1un
Risoto de camarão | prato_unico | 4 | arroz_arboreo 300g; camarao 400g; caldo_de_camarao_em_tablete 1tablete; vinho_branco_seco_culinario 100ml; queijo_parmesao 40g; manteiga 2c_sopa; cebola 1un; alho 2dente
Risoto de abóbora com carne-seca | prato_unico | 4 | arroz_arboreo 300g; abobora 400g; carne_seca 200g; queijo_parmesao 40g; manteiga 2c_sopa; cebola 1un
Arroz de forno | prato_unico | 6 | arroz_branco 2xic; presunto 200g; queijo_mucarela 200g; ervilha_lata 200g; milho_lata 200g; molho_tomate 300g; ovo 2un; cebola 1un; sal 1c_cha
Arroz à grega com frango | prato_unico | 4 | arroz_branco 2xic; peito_frango 500g; cenoura 1un; ervilha_lata 150g; milho_lata 150g; uva_passa_preta 50g; cebola 1un; oleo_soja 2c_sopa; sal 1c_cha
Vaca atolada | prato_unico | 6 | costela_bovina 1200g; mandioca 1000g; cebola 2un; tomate 3un; alho 4dente; cheiro_verde 1maco; oleo_soja 2c_sopa; sal 2c_cha
Buchada de bode | prato_unico | 6 | bucho_bovino 800g; carne_de_bode 600g; cebola 2un; tomate 2un; alho 4dente; coentro 1maco; cominho 1c_cha; sal 2c_cha
Dobradinha com feijão branco | prato_unico | 6 | bucho_bovino 1000g; feijao_branco 300g; linguica_calabresa 200g; bacon 100g; cebola 1un; tomate 2un; alho 3dente; sal 2c_cha
Mocotó | prato_unico | 6 | mocoto 1500g; cebola 2un; tomate 2un; alho 4dente; coentro 1maco; pimenta_malagueta 10g; sal 2c_cha
Rabada com agrião | prato_unico | 6 | rabada 1500g; agriao 200g; cebola 2un; tomate 2un; alho 4dente; louro 2folha; oleo_soja 2c_sopa; sal 2c_cha
Ossobuco com polenta | prato_unico | 4 | ossobuco 1200g; fuba 250g; cenoura 1un; cebola 1un; tomate 2un; vinho_tinto_seco_culinario 150ml; alho 3dente; sal 2c_cha
Costela no bafo com mandioca | prato_unico | 8 | costela_bovina 2000g; mandioca 1500g; cebola 2un; alho 6dente; sal_grosso 40g
Pato no tucupi | prato_unico | 6 | pato 2000g; tucupi 1000ml; jambu 300g; alho 4dente; chicoria 1maco; sal 2c_cha
Maniçoba | prato_unico | 10 | maniva_moida 1000g; carne_seca 400g; costelinha_suina 400g; paio 200g; linguica_calabresa 200g; bacon 200g; cebola 2un; alho 6dente; louro 3folha
Tacacá | prato_unico | 4 | tucupi 1000ml; goma_tapioca 200g; jambu 200g; camarao_seco 200g; alho 3dente; sal 1c_cha
Caldeirada de peixe | prato_unico | 6 | pescada 1000g; batata 3un; tomate 3un; cebola 2un; pimentao 1un; ovo 3un; coentro 1maco; azeite 3c_sopa; sal 2c_cha
Peixe à delícia | prato_unico | 4 | tilapia 800g; banana_prata 3un; queijo_mucarela 200g; molho_branco_pronto 300g; limao 1un; sal 1c_cha
Bacalhoada | prato_unico | 6 | bacalhau_do_porto 1000g; batata 6un; cebola 3un; pimentao 2un; azeitona 100g; ovo 4un; azeite 150ml; alho 4dente
Bacalhau à Gomes de Sá | prato_unico | 4 | bacalhau_do_porto 600g; batata 4un; cebola 2un; ovo 3un; azeitona 80g; azeite 120ml; salsinha 20g; alho 3dente
Tainha recheada com farofa | prato_unico | 6 | tainha 1500g; farinha_mandioca 200g; bacon 100g; cebola 1un; tomate 1un; limao 2un; cheiro_verde 1maco; manteiga 2c_sopa; sal 2c_cha
Marreco recheado | prato_unico | 6 | marreco 2000g; repolho 500g; chucrute 300g; maca 2un; cebola 1un; manteiga 2c_sopa; sal 2c_cha
Sopa de feijão com macarrão | prato_unico | 6 | feijao_carioca 2xic; macarrao_argolinha 200g; bacon 100g; cebola 1un; alho 3dente; cenoura 1un; sal 2c_cha
Canja de galinha | prato_unico | 6 | peito_frango 600g; arroz_branco 1xic; cenoura 2un; batata 2un; cebola 1un; alho 2dente; cheiro_verde 1maco; sal 2c_cha
Sopa de legumes com carne | prato_unico | 6 | musculo 600g; batata 3un; cenoura 2un; chuchu 1un; abobora 300g; macarrao_conchinha 150g; cebola 1un; alho 3dente; sal 2c_cha
Sopa de lentilha com linguiça | prato_unico | 6 | lentilha 400g; linguica_calabresa 200g; cenoura 1un; cebola 1un; alho 3dente; louro 2folha; sal 2c_cha
Sopa de ervilha com bacon | prato_unico | 6 | ervilha_partida 500g; bacon 150g; cenoura 1un; cebola 1un; alho 3dente; louro 2folha; sal 2c_cha
Creme de abóbora com gengibre | prato_unico | 4 | abobora 1000g; gengibre 20g; cebola 1un; alho 2dente; creme_de_leite 1caixinha; azeite 2c_sopa; sal 1c_cha
Caldo de mandioca com carne | prato_unico | 6 | mandioca 1000g; carne_moida 500g; cebola 1un; alho 3dente; cheiro_verde 1maco; oleo_soja 2c_sopa; sal 2c_cha
Caldo de feijão | prato_unico | 6 | feijao_carioca 2xic; bacon 150g; linguica_calabresa 150g; cebola 1un; alho 4dente; cheiro_verde 1maco; sal 2c_cha
Pirão de peixe com postas | prato_unico | 4 | posta_de_cacao 800g; farinha_mandioca 150g; tomate 2un; cebola 1un; coentro 1maco; alho 2dente; azeite 2c_sopa; sal 1c_cha
Arroz de carreteiro de charque | prato_unico | 6 | arroz_branco 2xic; charque 400g; cebola 1un; alho 3dente; tomate 2un; cheiro_verde 1maco; oleo_soja 2c_sopa
Arroz com frango desfiado e milho | prato_unico | 4 | arroz_branco 2xic; peito_frango 500g; milho_lata 200g; cenoura 1un; cebola 1un; alho 2dente; oleo_soja 2c_sopa; sal 1c_cha
Yakissoba de carne e legumes | prato_unico | 4 | macarrao_para_yakissoba 400g; alcatra_em_tiras 400g; brocolis 200g; cenoura 1un; repolho 200g; acelga 200g; shoyu 100ml; oleo_soja 2c_sopa; amido_milho 1c_sopa
Frango xadrez com arroz | prato_unico | 4 | peito_de_frango_em_cubos 600g; pimentao 2un; cebola 1un; amendoim 80g; shoyu 60ml; arroz_branco 2xic; oleo_soja 2c_sopa; amido_milho 1c_sopa
Feijão tropeiro com torresmo | prato_unico | 6 | feijao_carioca 2xic; farinha_mandioca 1xic; bacon 150g; linguica_calabresa 200g; torresmo 100g; ovo 3un; couve 1maco; cebola 1un; alho 3dente; sal 1c_cha
Cuscuz paulista | prato_unico | 8 | farinha_de_milho_amarela 400g; sardinha_lata 250g; palmito 200g; ervilha_lata 150g; tomate 3un; ovo 3un; cebola 1un; azeite 100ml; sal 2c_cha
Polenta com ragu de linguiça | prato_unico | 4 | fuba 300g; linguica_toscana 500g; molho_tomate 400g; cebola 1un; alho 2dente; queijo_parmesao 40g; sal 1c_cha
Torta de frango | prato_unico | 8 | farinha_trigo 3xic; ovo 3un; leite_uht 500ml; oleo_soja 150ml; peito_frango 500g; milho_lata 200g; ervilha_lata 150g; queijo_parmesao 50g; fermento_quimico 15g; cebola 1un; sal 2c_cha
Empadão de palmito | prato_unico | 8 | farinha_trigo 3xic; manteiga 200g; ovo 2un; palmito 400g; requeijao 200g; tomate 2un; cebola 1un; azeitona 60g; sal 1c_cha
Quiche de alho-poró | prato_unico | 6 | massa_podre_para_torta 400g; alho_poro 300g; ovo 3un; creme_de_leite 1caixinha; queijo_gruyere 100g; sal 1c_cha
Pizza caseira de muçarela | prato_unico | 4 | massa_de_pizza 500g; molho_tomate 200g; queijo_mucarela 300g; tomate 2un; oregano 3g; azeite 2c_sopa
Panqueca de carne moída | prato_unico | 4 | farinha_trigo 1xic; leite_uht 300ml; ovo 2un; carne_moida 400g; molho_tomate 400g; queijo_mucarela 150g; cebola 1un; sal 1c_cha
Omelete de legumes | prato_unico | 1 | ovo 3un; tomate 0.5un; cebola 0.25un; pimentao 0.25un; espinafre 30g; oleo_soja 1c_cha; sal 1pitada
Tortilla espanhola | prato_unico | 4 | ovo 6un; batata 4un; cebola 1un; azeite 100ml; sal 1c_cha
Shakshuka | prato_unico | 2 | ovo 4un; tomate_pelado 400g; pimentao 1un; cebola 1un; alho 2dente; cominho 1c_cha; paprica 1c_cha; azeite 2c_sopa; sal 1c_cha
Strogonoff de palmito | prato_unico | 4 | palmito 500g; creme_de_leite 1caixinha; champignon_em_conserva 150g; ketchup 2c_sopa; mostarda 1c_sopa; cebola 1un; manteiga 1c_sopa; sal 1c_cha
Feijoada vegetariana | prato_unico | 6 | feijao_preto 500g; abobora 300g; batata_doce 300g; cenoura 1un; pimentao 1un; couve 1maco; cebola 2un; alho 4dente; louro 3folha; paprica_defumada_picante_em_po 1c_cha; azeite 3c_sopa; sal 2c_cha
Curry de grão-de-bico | prato_unico | 4 | grao_de_bico 400g; leite_coco 400ml; tomate 2un; espinafre 100g; cebola 1un; alho 3dente; gengibre 15g; curry_em_po 2c_cha; azeite 2c_sopa; sal 1c_cha
Chili com carne | prato_unico | 6 | carne_moida 600g; feijao_vermelho 300g; tomate_pelado 400g; pimentao 1un; cebola 1un; alho 3dente; cominho 1c_cha; chili_em_po 2c_cha; oleo_soja 2c_sopa; sal 2c_cha
Arroz de pato | prato_unico | 6 | pato 1500g; arroz_branco 2xic; chourico 150g; cebola 1un; alho 3dente; vinho_branco_seco_culinario 100ml; sal 2c_cha
Paella brasileira | prato_unico | 6 | arroz_branco 2xic; camarao 300g; lula 300g; mexilhao_na_concha 300g; peito_frango 300g; ervilha_lata 150g; pimentao 1un; tomate 2un; acafrao_em_pistilos 0.5g; azeite 4c_sopa; sal 2c_cha
Feijão com carne-seca e abóbora | prato_unico | 6 | feijao_carioca 2xic; carne_seca 300g; abobora 400g; cebola 1un; alho 4dente; louro 2folha; sal 1c_cha
Carne de sol com macaxeira | prato_unico | 4 | carne_de_sol 800g; mandioca 1000g; manteiga_de_garrafa 4c_sopa; cebola 2un; sal 1pitada
Sarapatel | prato_unico | 8 | figado_suino 500g; coracao_suino 400g; rim_suino 300g; cebola 2un; tomate 2un; alho 5dente; coentro 1maco; cominho 1c_cha; vinagre 50ml; sal 2c_cha
Vatapá | prato_unico | 8 | pao_frances 6un; camarao_seco 200g; amendoim 100g; castanha_caju 100g; leite_coco 400ml; azeite_dende 4c_sopa; cebola 2un; gengibre 20g; coentro 1maco; sal 1c_cha
Caruru baiano | prato_unico | 6 | quiabo 800g; camarao_seco 200g; amendoim 80g; castanha_caju 80g; cebola 2un; azeite_dende 4c_sopa; sal 1c_cha
Arroz de hauçá | prato_unico | 6 | arroz_branco 2xic; carne_seca 400g; camarao_seco 150g; leite_coco 200ml; cebola 2un; alho 3dente; azeite_dende 2c_sopa; sal 1c_cha
Frango com creme de milho | prato_unico | 4 | peito_frango 700g; milho_cremoso_em_lata 400g; creme_de_leite 1caixinha; queijo_mucarela 150g; cebola 1un; alho 2dente; sal 1c_cha
Salpicão de frango | prato_unico | 6 | peito_frango 700g; maionese 200g; cenoura 2un; milho_lata 200g; uva_passa_preta 60g; maca 1un; batata_palha_tradicional 100g; sal 1c_cha
Bife à parmegiana com arroz | prato_unico | 4 | bife_de_alcatra 600g; farinha_rosca 100g; ovo 2un; molho_tomate 300g; queijo_mucarela 200g; arroz_branco 1.5xic; oleo_soja 300ml; sal 1c_cha
"""

RECEITAS_MISTURAS = """
Bife de alcatra acebolado | mistura | 2 | bife_de_alcatra 300g; cebola 1un; oleo_soja 1c_sopa; sal 1c_cha
Bife de fígado acebolado | mistura | 4 | figado_bovino 500g; cebola 2un; alho 2dente; oleo_soja 2c_sopa; sal 1c_cha
Bife à milanesa | mistura | 4 | bife_de_patinho 500g; farinha_rosca 100g; farinha_trigo 50g; ovo 2un; oleo_soja 300ml; sal 1c_cha
Bife rolê | mistura | 6 | bife_de_coxao_mole 800g; bacon 100g; cenoura 1un; cebola 1un; molho_tomate 300g; sal 1c_cha
Carne moída refogada com batata | mistura | 4 | carne_moida 500g; batata 2un; cebola 1un; tomate 2un; alho 2dente; oleo_soja 1c_sopa; sal 1c_cha
Almôndegas ao sugo | mistura | 4 | carne_moida 500g; ovo 1un; farinha_rosca 50g; molho_tomate 500g; cebola 1un; alho 2dente; sal 1c_cha
Kafta assada | mistura | 4 | carne_moida 600g; cebola 1un; hortela 20g; salsinha 20g; tempero_sirio 5g; sal 1c_cha
Picanha na chapa | mistura | 4 | picanha 800g; sal_grosso 20g
Fraldinha assada | mistura | 6 | fraldinha 1200g; alho 4dente; sal_grosso 25g
Maminha ao forno com cebola | mistura | 6 | maminha 1200g; cebola 2un; alho 4dente; azeite 2c_sopa; sal 2c_cha
Cupim assado | mistura | 8 | cupim 1500g; cebola 2un; alho 5dente; sal_grosso 30g
Costela bovina assada | mistura | 8 | costela_bovina 2000g; alho 6dente; sal_grosso 40g
Lagarto recheado | mistura | 8 | lagarto 1500g; linguica_calabresa 200g; bacon 100g; cenoura 1un; cebola 1un; vinho_tinto_seco_culinario 150ml; sal 2c_cha
Carne louca desfiada | mistura | 8 | patinho 1200g; cebola 2un; pimentao 1un; tomate 2un; vinagre 50ml; alho 4dente; sal 2c_cha
Picadinho de filé mignon | mistura | 4 | file_mignon_em_cubos 600g; cebola 1un; vinho_tinto_seco_culinario 100ml; manteiga 1c_sopa; sal 1c_cha
Isca de fígado com jiló | mistura | 4 | figado_bovino 500g; jilo 300g; cebola 1un; alho 2dente; oleo_soja 2c_sopa; sal 1c_cha
Língua ao molho madeira | mistura | 6 | lingua_bovina 1200g; molho_madeira 300g; cebola 1un; cenoura 1un; sal 2c_cha
Filé de frango empanado | mistura | 4 | peito_frango 600g; farinha_rosca 100g; ovo 2un; farinha_trigo 50g; oleo_soja 300ml; sal 1c_cha
Frango assado com ervas | mistura | 6 | frango_inteiro 2000g; alecrim_fresco 10g; tomilho_fresco 10g; limao 1un; alho 5dente; azeite 3c_sopa; sal 2c_cha
Coxa e sobrecoxa assadas | mistura | 4 | coxa_e_sobrecoxa_de_frango 1200g; limao 1un; alho 4dente; paprica 1c_cha; azeite 2c_sopa; sal 2c_cha
Frango a passarinho | mistura | 4 | frango_a_passarinho 1000g; alho 6dente; limao 1un; farinha_trigo 60g; oleo_soja 400ml; sal 2c_cha
Frango ao molho de mostarda | mistura | 4 | peito_frango 700g; mostarda_dijon 60g; creme_de_leite 1caixinha; cebola 1un; sal 1c_cha
Frango ao curry | mistura | 4 | peito_de_frango_em_cubos 700g; leite_coco 200ml; curry_em_po 2c_cha; cebola 1un; alho 2dente; oleo_soja 1c_sopa; sal 1c_cha
Sobrecoxa ao molho de laranja | mistura | 4 | file_de_sobrecoxa_de_frango 800g; laranja 3un; shoyu 30ml; mel_de_abelha 30g; alho 2dente; sal 1c_cha
Asinhas assadas com barbecue | mistura | 4 | asa_frango 1000g; molho_barbecue 150g; alho 3dente; sal 1c_cha
Coração de frango na panela | mistura | 4 | coracao_frango 600g; cebola 1un; alho 3dente; oleo_soja 1c_sopa; sal 1c_cha
Moela ensopada | mistura | 4 | moela 700g; cebola 1un; tomate 2un; alho 3dente; oleo_soja 1c_sopa; sal 1c_cha
Peru assado de festa | mistura | 12 | peru_inteiro 4000g; laranja 3un; manteiga 100g; alho 8dente; vinho_branco_seco_culinario 300ml; sal 3c_cha
Lombo suíno assado | mistura | 6 | lombo_suino 1200g; laranja 2un; alho 4dente; mostarda 2c_sopa; sal 2c_cha
Pernil assado | mistura | 10 | pernil 2500g; laranja 3un; alho 8dente; cebola 2un; vinho_branco_seco_culinario 200ml; sal 3c_cha
Costelinha suína com barbecue | mistura | 6 | costelinha_suina 1500g; molho_barbecue 200g; alho 4dente; sal 2c_cha
Bisteca suína acebolada | mistura | 4 | bisteca_suina 4un; cebola 2un; alho 3dente; limao 1un; oleo_soja 2c_sopa; sal 1c_cha
Joelho de porco com chucrute | mistura | 4 | joelho_de_porco 1500g; chucrute 400g; cebola 1un; sal 2c_cha
Linguiça acebolada | mistura | 4 | linguica_toscana 600g; cebola 2un; oleo_soja 1c_sopa
Linguiça Blumenau com chucrute | mistura | 4 | linguica_blumenau 600g; chucrute 400g; mostarda 2c_sopa
Pernil de cordeiro assado | mistura | 6 | pernil_de_cordeiro 2000g; alecrim_fresco 15g; alho 6dente; vinho_tinto_seco_culinario 200ml; azeite 4c_sopa; sal 2c_cha
Filé de tilápia grelhado | mistura | 2 | tilapia 400g; limao 1un; azeite 1c_sopa; sal 1c_cha
Peixe frito | mistura | 4 | pescada 800g; farinha_trigo 100g; limao 1un; oleo_soja 400ml; sal 1c_cha
Salmão grelhado com ervas | mistura | 2 | salmao 400g; limao 1un; endro_fresco 5g; azeite 1c_sopa; sal 1c_cha
Sardinha assada | mistura | 4 | sardinha 800g; limao 2un; azeite 2c_sopa; sal_grosso 15g
Peixe ensopado | mistura | 4 | posta_de_pintado 800g; tomate 2un; cebola 1un; pimentao 1un; coentro 1maco; azeite 2c_sopa; sal 1c_cha
Tambaqui assado | mistura | 6 | costela_de_tambaqui 1500g; limao 2un; alho 4dente; sal 2c_cha
Pirarucu de casaca | mistura | 6 | pirarucu 800g; banana_da_terra 3un; farinha_mandioca 200g; ovo 3un; cebola 1un; tomate 2un; azeite 3c_sopa; sal 1c_cha
Camarão alho e óleo | mistura | 4 | camarao 600g; alho 8dente; azeite 80ml; limao 1un; sal 1c_cha
Camarão na moranga | mistura | 6 | camarao 800g; abobora 2000g; requeijao 300g; creme_de_leite 1caixinha; tomate 2un; cebola 1un; sal 2c_cha
Lula à dorê | mistura | 4 | lula_em_aneis 600g; farinha_trigo 100g; ovo 2un; oleo_soja 400ml; limao 1un; sal 1c_cha
Polvo ao vinagrete | mistura | 4 | polvo 1200g; tomate 2un; cebola 1un; pimentao 1un; azeite 80ml; vinagre 40ml; sal 1c_cha
Sequência de camarão | mistura | 6 | camarao 1200g; farinha_trigo 150g; ovo 3un; alho 6dente; limao 2un; oleo_soja 500ml; sal 2c_cha
Berbigão ao vinagrete | mistura | 4 | berbigao 800g; tomate 2un; cebola 1un; pimentao 1un; cheiro_verde 1maco; azeite 3c_sopa; vinagre 30ml
Ostras gratinadas | mistura | 4 | ostra 2dz; queijo_parmesao 80g; manteiga 3c_sopa; alho 3dente; limao 1un
Casquinha de siri | mistura | 6 | carne_de_siri 500g; leite_coco 200ml; farinha_rosca 50g; tomate 2un; cebola 1un; coentro 1maco; azeite_dende 1c_sopa; sal 1c_cha
Ovos mexidos com tomate | mistura | 2 | ovo 4un; tomate 1un; manteiga 1c_sopa; sal 1pitada
Ovos cozidos | mistura | 2 | ovo 4un; sal 1pitada
Tofu grelhado com gergelim | mistura | 2 | tofu 400g; shoyu 30ml; gergelim_branco 15g; oleo_soja 1c_sopa
Hambúrguer caseiro | mistura | 4 | blend_para_hamburguer 600g; cebola 0.5un; sal 1c_cha; pimenta_do_reino 1pitada
Quibe assado | mistura | 6 | triguilho 300g; carne_moida 600g; cebola 1un; hortela 30g; tempero_sirio 5g; azeite 3c_sopa; sal 2c_cha
Almôndega de frango ao molho | mistura | 4 | frango_moido 500g; ovo 1un; farinha_rosca 50g; molho_tomate 400g; cebola 1un; sal 1c_cha
Cação ao coco | mistura | 4 | posta_de_cacao 800g; leite_coco 200ml; tomate 2un; cebola 1un; coentro 1maco; azeite 2c_sopa; sal 1c_cha
"""
RECEITAS_BASES = """
Arroz integral cozido | base | 4 | arroz_integral 1xic; oleo_soja 1c_sopa; alho 1dente; sal 1c_cha
Arroz parboilizado | base | 4 | arroz_parboilizado 1xic; oleo_soja 1c_sopa; sal 1c_cha
Feijão preto simples | base | 8 | feijao_preto 2xic; alho 3dente; cebola 0.5un; louro 2folha; oleo_soja 1c_sopa; sal 2c_cha
Feijão-fradinho cozido | base | 6 | feijao_fradinho 2xic; cebola 0.5un; alho 2dente; sal 1c_cha
Arroz com cenoura | base | 4 | arroz_branco 1xic; cenoura 1un; oleo_soja 1c_sopa; alho 1dente; sal 1c_cha
Arroz com brócolis | base | 4 | arroz_branco 1xic; brocolis 200g; alho 2dente; azeite 1c_sopa; sal 1c_cha
Arroz com lentilha | base | 6 | arroz_branco 1xic; lentilha 150g; cebola 1un; azeite 2c_sopa; cominho 1c_cha; sal 1c_cha
Cuscuz nordestino simples | base | 4 | flocao_milho 250g; manteiga 1c_sopa; sal 1c_cha
Polenta mole | base | 4 | fuba 200g; manteiga 1c_sopa; sal 1c_cha
Quinoa cozida | base | 4 | quinoa_em_graos 200g; azeite 1c_sopa; sal 1c_cha
Purê de mandioquinha | base | 4 | mandioquinha 600g; manteiga 2c_sopa; leite_uht 100ml; sal 1c_cha
Tutu de feijão | base | 6 | feijao_carioca 2xic; farinha_mandioca 1xic; bacon 100g; cebola 1un; alho 3dente; sal 1c_cha
"""
RECEITAS_GUARNICOES = """
Farofa de banana | guarnicao | 6 | farinha_mandioca 250g; banana_prata 3un; manteiga 3c_sopa; cebola 1un; sal 1c_cha
Farofa de ovo | guarnicao | 6 | farinha_mandioca 250g; ovo 3un; manteiga 3c_sopa; cebola 1un; sal 1c_cha
Farofa de bacon | guarnicao | 6 | farinha_mandioca 250g; bacon 150g; cebola 1un; sal 1pitada
Mandioca frita | guarnicao | 4 | mandioca 800g; oleo_soja 400ml; sal 1c_cha
Batata frita caseira | guarnicao | 4 | batata 4un; oleo_soja 400ml; sal 1c_cha
Batata assada com alecrim | guarnicao | 4 | batata 4un; alecrim_fresco 5g; azeite 3c_sopa; sal 1c_cha
Batata-doce assada | guarnicao | 4 | batata_doce 4un; azeite 2c_sopa; sal 1c_cha
Abobrinha refogada | guarnicao | 4 | abobrinha 2un; cebola 0.5un; alho 2dente; azeite 1c_sopa; sal 1c_cha
Chuchu refogado | guarnicao | 4 | chuchu 2un; cebola 0.5un; alho 1dente; oleo_soja 1c_sopa; sal 1c_cha
Quiabo refogado | guarnicao | 4 | quiabo 400g; cebola 0.5un; alho 2dente; oleo_soja 1c_sopa; sal 1c_cha
Jiló refogado | guarnicao | 4 | jilo 400g; cebola 0.5un; alho 2dente; oleo_soja 1c_sopa; sal 1c_cha
Brócolis no alho | guarnicao | 4 | brocolis 400g; alho 3dente; azeite 2c_sopa; sal 1c_cha
Couve-flor gratinada | guarnicao | 6 | couve_flor 800g; molho_branco_pronto 300g; queijo_parmesao 60g; sal 1c_cha
Legumes no vapor | guarnicao | 4 | cenoura 2un; brocolis 200g; vagem 200g; abobrinha 1un; azeite 1c_sopa; sal 1c_cha
Repolho refogado | guarnicao | 4 | repolho 500g; cebola 0.5un; alho 2dente; oleo_soja 1c_sopa; sal 1c_cha
Espinafre refogado | guarnicao | 4 | espinafre 400g; alho 2dente; azeite 1c_sopa; sal 1c_cha
Abóbora refogada (quibebe) | guarnicao | 6 | abobora 800g; cebola 1un; alho 2dente; cheiro_verde 1maco; oleo_soja 1c_sopa; sal 1c_cha
Ratatouille | guarnicao | 6 | berinjela 1un; abobrinha 2un; pimentao 2un; tomate 3un; cebola 1un; alho 3dente; azeite 4c_sopa; sal 1c_cha
Cenoura glaceada | guarnicao | 4 | cenoura 4un; manteiga 2c_sopa; acucar_refinado 1c_sopa; sal 1pitada
Vagem na manteiga | guarnicao | 4 | vagem 400g; manteiga 2c_sopa; alho 1dente; sal 1c_cha
Pirão de farinha | guarnicao | 4 | farinha_mandioca 150g; cebola 0.5un; tomate 1un; oleo_soja 1c_sopa; sal 1c_cha
Creme de milho | guarnicao | 6 | milho_lata 400g; leite_uht 400ml; manteiga 2c_sopa; cebola 0.5un; sal 1c_cha
Mandioca cozida na manteiga | guarnicao | 4 | mandioca 800g; manteiga 2c_sopa; sal 1c_cha
Banana-da-terra frita | guarnicao | 4 | banana_da_terra 3un; oleo_soja 200ml
Palmito grelhado | guarnicao | 4 | palmito_pupunha_fresco 400g; azeite 2c_sopa; sal 1c_cha
"""
RECEITAS_SALADAS = """
Salada de maionese | salada | 8 | batata 4un; cenoura 2un; ervilha_lata 150g; maionese 200g; ovo 3un; sal 1c_cha
Salada de grão-de-bico | salada | 4 | grao_de_bico 250g; tomate 2un; cebola_roxa 1un; salsinha 20g; azeite 3c_sopa; limao 1un; sal 1c_cha
Tabule | salada | 6 | triguilho 200g; tomate 3un; pepino 1un; cebola 1un; hortela 20g; salsinha 30g; limao 2un; azeite 4c_sopa; sal 1c_cha
Salada caprese | salada | 4 | tomate 4un; mucarela_de_bufala 250g; manjericao 15g; azeite 3c_sopa; sal 1c_cha
Salada grega | salada | 4 | tomate 3un; pepino 1un; cebola_roxa 1un; queijo_feta 150g; azeitona 80g; azeite 3c_sopa; oregano 2g; sal 1c_cha
Salada de repolho com cenoura | salada | 6 | repolho 400g; cenoura 2un; maionese 100g; vinagre 20ml; sal 1c_cha
Salada de rúcula com tomate seco | salada | 4 | rucula 200g; tomate_seco 100g; queijo_parmesao 40g; azeite 3c_sopa; vinagre_balsamico 20ml
Salada de feijão-fradinho | salada | 6 | feijao_fradinho 250g; tomate 2un; cebola 1un; pimentao 1un; coentro 20g; azeite 3c_sopa; vinagre 30ml; sal 1c_cha
Salada de lentilha | salada | 6 | lentilha 250g; tomate 2un; cebola_roxa 1un; salsinha 20g; azeite 3c_sopa; limao 1un; sal 1c_cha
Salada de quinoa | salada | 4 | quinoa_em_graos 150g; pepino 1un; tomate 2un; hortela 15g; azeite 3c_sopa; limao 1un; sal 1c_cha
Salada de batata com bacon | salada | 6 | batata 5un; bacon 150g; cebolinha 20g; maionese 150g; mostarda 1c_sopa; sal 1c_cha
Salada de pepino com iogurte | salada | 4 | pepino 2un; iogurte_natural 200g; hortela 10g; alho 1dente; sal 1c_cha
Salada de beterraba | salada | 4 | beterraba 3un; cebola 0.5un; salsinha 15g; azeite 2c_sopa; vinagre 20ml; sal 1c_cha
Salada de palmito | salada | 4 | palmito 300g; tomate 2un; alface 1pe; azeite 2c_sopa; limao 1un; sal 1c_cha
Salada de manga com rúcula | salada | 4 | manga 1un; rucula 150g; cebola_roxa 0.5un; azeite 2c_sopa; limao 1un; sal 1pitada
Salada de agrião com laranja | salada | 4 | agriao 200g; laranja 2un; cebola_roxa 0.5un; azeite 2c_sopa; sal 1pitada
Salada de folhas com cenoura ralada | salada | 4 | mix_de_folhas 200g; cenoura 2un; azeite 2c_sopa; vinagre 15ml; sal 1pitada
Salada de macarrão | salada | 6 | macarrao_parafuso 300g; presunto 150g; queijo_mucarela 150g; milho_lata 150g; maionese 150g; sal 1c_cha
Salpicão vegetariano | salada | 6 | repolho 300g; cenoura 2un; maca 1un; uva_passa_preta 50g; milho_lata 150g; maionese 150g; batata_palha_tradicional 80g
Salada de couve com manga | salada | 4 | couve 1maco; manga 1un; castanha_caju 40g; azeite 2c_sopa; limao 1un; sal 1pitada
"""
RECEITAS_LANCHES = """
Pão de queijo caseiro | cafe_lanche | 10 | polvilho_azedo 500g; leite_uht 250ml; oleo_soja 120ml; ovo 2un; queijo_parmesao 150g; sal 1c_cha
Bolo de cenoura com chocolate | cafe_lanche | 12 | cenoura 3un; ovo 3un; oleo_soja 240ml; acucar_refinado 2xic; farinha_trigo 2.5xic; fermento_quimico 15g; chocolate_po 60g; leite_condensado 1lata; manteiga 1c_sopa
Bolo de fubá | cafe_lanche | 12 | fuba 300g; farinha_trigo 1xic; acucar_refinado 2xic; ovo 3un; leite_uht 240ml; oleo_soja 120ml; fermento_quimico 15g
Bolo de banana | cafe_lanche | 12 | banana_prata 5un; ovo 3un; acucar_refinado 1xic; farinha_trigo 2xic; oleo_soja 120ml; canela 5g; fermento_quimico 15g
Bolo de laranja | cafe_lanche | 12 | laranja 2un; ovo 3un; acucar_refinado 2xic; farinha_trigo 2xic; oleo_soja 120ml; fermento_quimico 15g
Bolo de chocolate | cafe_lanche | 12 | chocolate_po 100g; farinha_trigo 2xic; acucar_refinado 2xic; ovo 3un; leite_uht 240ml; oleo_soja 120ml; fermento_quimico 15g
Bolo de milho | cafe_lanche | 12 | milho_lata 400g; ovo 3un; acucar_refinado 1.5xic; fuba 150g; leite_uht 200ml; oleo_soja 120ml; fermento_quimico 15g
Bolo de aipim | cafe_lanche | 12 | mandioca 800g; coco_ralado 100g; leite_coco 200ml; ovo 3un; acucar_refinado 1.5xic; manteiga 2c_sopa
Cuca de banana caseira | cafe_lanche | 10 | farinha_trigo 3xic; banana_prata 5un; ovo 2un; acucar_refinado 1xic; leite_uht 200ml; manteiga 100g; fermento_quimico 15g; canela 5g
Panqueca doce | cafe_lanche | 4 | farinha_trigo 1xic; leite_uht 300ml; ovo 2un; acucar_refinado 1c_sopa; manteiga 1c_sopa
Bolinho de chuva | cafe_lanche | 8 | farinha_trigo 2xic; ovo 2un; leite_uht 200ml; acucar_refinado 3c_sopa; fermento_quimico 10g; canela 5g; oleo_soja 400ml
Tapioca com coco | cafe_lanche | 1 | goma_tapioca 80g; coco_ralado 20g; leite_condensado 20g
Tapioca de frango com requeijão | cafe_lanche | 1 | goma_tapioca 80g; peito_frango 60g; requeijao 30g; sal 1pitada
Cuscuz com ovo | cafe_lanche | 2 | flocao_milho 150g; ovo 2un; manteiga 1c_sopa; sal 1pitada
Crepioca | cafe_lanche | 1 | ovo 1un; goma_tapioca 30g; queijo_minas 30g; sal 1pitada
Misto quente | cafe_lanche | 1 | pao_forma 2fatia; queijo_mucarela 2fatia; presunto 2fatia; manteiga 5g
Sanduíche natural de frango | cafe_lanche | 2 | pao_forma 4fatia; peito_frango 150g; cenoura 1un; maionese 40g; alface 2folha
Torrada com abacate e ovo | cafe_lanche | 1 | pao_integral_de_padaria 60g; abacate 0.5un; ovo 1un; limao 0.25un; sal 1pitada
Iogurte com granola e frutas | cafe_lanche | 1 | iogurte_natural 170g; granola_tradicional 40g; morango 80g; mel_de_abelha 10g
Mingau de aveia | cafe_lanche | 1 | aveia 4c_sopa; leite_uht 250ml; canela 1g; banana_prata 1un
Vitamina de abacate | cafe_lanche | 2 | abacate 0.5un; leite_uht 400ml; acucar_refinado 2c_sopa
Suco verde | cafe_lanche | 2 | couve 2folha; abacaxi 300g; limao 1un; gengibre 5g; hortela 5g
Açaí na tigela | cafe_lanche | 2 | acai 400g; banana_prata 2un; granola_tradicional 60g; mel_de_abelha 20g
Salada de frutas | cafe_lanche | 6 | mamao 400g; banana_prata 3un; maca 2un; laranja 2un; manga 1un; uva 200g
Pudim de leite condensado | cafe_lanche | 10 | leite_condensado 2lata; leite_uht 480ml; ovo 4un; acucar_refinado 1xic
Brigadeiro | cafe_lanche | 25 | leite_condensado 1lata; chocolate_po 30g; manteiga 1c_sopa; chocolate_granulado 60g
Beijinho | cafe_lanche | 25 | leite_condensado 1lata; coco_ralado 100g; manteiga 1c_sopa
Mousse de maracujá | cafe_lanche | 8 | leite_condensado 1lata; creme_de_leite 1caixinha; maracuja 3un
Mousse de chocolate | cafe_lanche | 8 | chocolate_meio_amargo 200g; creme_de_leite 1caixinha; ovo 3un; acucar_refinado 3c_sopa
Arroz doce | cafe_lanche | 8 | arroz_branco 1xic; leite_uht 1000ml; leite_condensado 1lata; canela 3g; cravo 1g
Canjica doce | cafe_lanche | 10 | canjica 500g; leite_uht 1000ml; leite_condensado 1lata; coco_ralado 100g; amendoim 100g; canela 3g
Curau de milho | cafe_lanche | 8 | milho_lata 600g; leite_uht 500ml; acucar_refinado 1xic; canela 2g
Pamonha doce | cafe_lanche | 10 | milho_espiga 1500g; acucar_refinado 1xic; leite_uht 200ml; manteiga 2c_sopa; sal 1pitada
Quindim | cafe_lanche | 12 | gema_pasteurizada 200ml; acucar_refinado 1.5xic; coco_ralado 100g; manteiga 1c_sopa
Cocada cremosa | cafe_lanche | 10 | coco_ralado 300g; leite_condensado 1lata; acucar_refinado 0.5xic; manteiga 1c_sopa
Romeu e julieta | cafe_lanche | 4 | goiabada 200g; queijo_minas 200g
Banana caramelizada com canela | cafe_lanche | 2 | banana_prata 2un; acucar_refinado 2c_sopa; manteiga 1c_sopa; canela 2g
Torta de limão | cafe_lanche | 10 | biscoito_maisena 200g; manteiga 100g; leite_condensado 1lata; limao 4un; creme_de_leite 1caixinha; clara_de_ovo_pasteurizada 120ml; acucar_refinado 0.5xic
Pavê de chocolate | cafe_lanche | 12 | biscoito_maisena 300g; leite_condensado 1lata; creme_de_leite 1caixinha; chocolate_po 60g; leite_uht 500ml; gema_pasteurizada 60ml; amido_milho 2c_sopa
Pastel de feira de carne | cafe_lanche | 10 | massa_de_pastel 500g; carne_moida 400g; cebola 1un; azeitona 50g; ovo 2un; oleo_soja 500ml; sal 1c_cha
Coxinha de frango | cafe_lanche | 25 | farinha_trigo 3xic; peito_frango 500g; requeijao 150g; cebola 1un; farinha_rosca 150g; ovo 2un; oleo_soja 800ml; sal 2c_cha
Esfiha de carne | cafe_lanche | 20 | farinha_trigo 4xic; fermento_biologico 10g; carne_moida 500g; tomate 2un; cebola 1un; limao 1un; oleo_soja 120ml; sal 2c_cha
Pão de queijo de frigideira | cafe_lanche | 1 | ovo 1un; goma_tapioca 30g; queijo_parmesao 30g; requeijao 20g
Broa de fubá | cafe_lanche | 12 | fuba 2xic; farinha_trigo 1xic; acucar_refinado 1xic; ovo 2un; leite_uht 200ml; manteiga 100g; erva_doce_semente 5g; fermento_quimico 10g
Pinhão com bacon | cafe_lanche | 4 | pinhao 500g; bacon 150g; cebola 1un; sal 1pitada
Pipoca caseira | cafe_lanche | 2 | milho_pipoca 100g; oleo_soja 2c_sopa; sal 1pitada
Chimarrão (erva-mate) | cafe_lanche | 4 | erva_mate 80g
Café coado | cafe_lanche | 4 | cafe_po 40g; acucar_refinado 2c_sopa
Chocolate quente | cafe_lanche | 2 | leite_uht 500ml; chocolate_meio_amargo 80g; acucar_refinado 1c_sopa; amido_milho 1c_sopa
Gelatina colorida com creme | cafe_lanche | 8 | gelatina_de_morango 85g; gelatina_de_uva 85g; leite_condensado 1lata; creme_de_leite 1caixinha
Sagu de vinho | cafe_lanche | 8 | sagu 250g; vinho_tinto_seco_culinario 500ml; acucar_refinado 1xic; cravo 1g; canela 2g
Bolo de rolo caseiro | cafe_lanche | 16 | manteiga 250g; acucar_refinado 250g; ovo 5un; farinha_trigo 250g; goiabada 400g
Bolacha de nata | cafe_lanche | 20 | nata 200g; acucar_refinado 1xic; farinha_trigo 3xic; ovo 1un; fermento_quimico 10g
Rosca de polvilho caseira | cafe_lanche | 10 | polvilho_azedo 500g; leite_uht 250ml; oleo_soja 120ml; ovo 2un; sal 1c_cha
Vitamina de banana com aveia | cafe_lanche | 2 | banana_prata 2un; leite_uht 400ml; aveia 3c_sopa; mel_de_abelha 10g
"""

# ingredient-specific conversions used by the recipes (typical household measures)
CONVERSOES = [
    ("bisteca_suina", "un", 200, "bisteca média"), ("manga", "un", 300, "manga média"), ("maracuja", "un", 100, "polpa de 1 maracujá"),
    ("alface", "folha", 15, "folha média"), ("couve", "folha", 30, "folha média"), ("fuba", "xic", 140, ""),
    ("arroz_parboilizado", "xic", 190, "cru"), ("amido_milho", "c_sopa", 8, ""), ("banana_da_terra", "un", 250, "média"),
    ("caldo_de_legumes_em_tablete", "tablete", 9.5, "tablete padrão"), ("caldo_de_camarao_em_tablete", "tablete", 9.5, "tablete padrão"),
    ("caldo_de_carne_em_tablete", "tablete", 9.5, "tablete padrão"), ("caldo_galinha", "tablete", 9.5, "tablete padrão"),
    ("feijao_fradinho", "xic", 180, "cru"), ("feijao_branco", "xic", 180, "cru"), ("lentilha", "xic", 190, "crua"),
    ("farinha_de_milho_amarela", "xic", 120, ""), ("pao_integral_de_padaria", "fatia", 30, ""), ("queijo_minas", "fatia", 30, ""),
    ("mel_de_abelha", "c_sopa", 21, ""), ("molho_tomate", "xic", 250, ""), ("queijo_parmesao", "c_sopa", 6, "ralado"),
    ("cebola_roxa", "un", 150, "média"), ("batata_doce_roxa", "un", 200, "média"),
    ("colorau", "c_cha", 2.5, "em pó"), ("cominho", "c_cha", 2.5, "em pó"), ("paprica", "c_cha", 2.5, "em pó"),
    ("curry_em_po", "c_cha", 2.5, ""), ("chili_em_po", "c_cha", 2.5, ""), ("acafrao_da_terra_em_po", "c_cha", 3, ""),
    ("paprica_defumada_picante_em_po", "c_cha", 2.5, ""), ("pimenta_do_reino", "pitada", 0.3, ""),
    ("chicoria", "maco", 100, "maço de feira"), ("manteiga_de_garrafa", "c_sopa", 13, ""), ("arroz_integral", "xic", 190, "cru"),
]


def parse_recipes(block: str) -> list[dict[str, object]]:
    recipes = []
    for raw in block.strip().splitlines():
        raw = raw.strip()
        if not raw:
            continue
        nome, tipo, porcoes, linhas = [part.strip() for part in raw.split("|")]
        lines = []
        for token in linhas.split(";"):
            token = token.strip()
            if not token:
                continue
            opcional = token.startswith("?")
            ing_id, qty = token.lstrip("?").split()
            m = re.fullmatch(r"(\d+(?:\.\d+)?)([a-z_]+)", qty)
            if not m:
                raise SystemExit(f"quantidade inválida em '{nome}': {token}")
            lines.append({"ingrediente_id": ing_id, "quantidade": m.group(1), "unidade": m.group(2), "opcional": int(opcional)})
        recipes.append({"id": slug(nome), "nome": nome, "tipo": tipo, "porcoes": int(porcoes), "linhas": lines})
    return recipes


ALL_RECIPES = (RECEITAS_PRATOS, RECEITAS_MISTURAS, RECEITAS_BASES, RECEITAS_GUARNICOES, RECEITAS_SALADAS, RECEITAS_LANCHES)


# ---------------------------------------------------------------------------
# synthetic offers (store profiles)
# ---------------------------------------------------------------------------

STORES = ("Mercado Norte", "Super Centro", "Atacado Sul", "Feira Exemplo")
PRODUCE_SECTIONS = {"frutas", "verduras_legumes", "peixes"}


def _noise(key: str) -> float:
    """Deterministic factor in [0.94, 1.06] per (ingredient, store)."""
    h = int(hashlib.md5(key.encode()).hexdigest()[:8], 16)
    return 0.94 + (h % 1200) / 10000


def build_offers(rows: list[dict[str, str]], existing: set[str]) -> list[dict[str, str]]:
    offers = []
    for row in rows:
        if row["id"] in existing:
            continue
        item = Builder.meta.get(row["id"])
        if item is None or not item.oferta:
            continue
        prof = P[item.perfil]
        qty, unit = prof.pacote
        if row["unidade_base"] == "un" and unit != "un":  # e.g. popsicles sold by the unit
            qty, unit = 6, "un"
        elif row["unidade_base"] == "ml" and unit in ("g", "kg"):  # liquid variant of a solid family
            unit = {"g": "ml", "kg": "l"}[unit]
        elif row["unidade_base"] == "g" and unit in ("ml", "l"):
            unit = {"ml": "g", "l": "kg"}[unit]
        price_per_unit = item.preco_kg or prof.preco_kg
        if unit in ("g", "ml"):
            base_price = price_per_unit * qty / 1000
        elif unit in ("kg", "l"):
            base_price = price_per_unit * qty
        elif prof.unidade == "un":  # egg-like profiles: price per unit
            base_price = price_per_unit * qty
        else:  # unit items from mass/volume families: ~3x the bulk price per portion
            base_price = qty * max(1.0, price_per_unit * float(row["peso_un_g"] or 60) / 1000 * 3)
        if row["equivale_a"] and "orgânic" in row["nome"]:
            base_price *= 1.45
        fresh = row["categoria_id"] in PRODUCE_SECTIONS
        mult = {
            "Mercado Norte": 1.00,
            "Super Centro": 1.07,
            "Atacado Sul": 0.97 if fresh else 0.89,
            "Feira Exemplo": 0.84 if fresh else None,
        }
        if prof.feira and not fresh:
            mult["Feira Exemplo"] = 0.95
        label = f"{qty:g} {'L' if unit == 'l' else unit}"
        for store in STORES:
            m = mult[store]
            if m is None:
                continue
            offers.append({
                "ingrediente_id": row["id"], "produto": row["nome"], "embalagem": label,
                "quantidade": f"{qty:g}", "unidade": unit, "loja": store,
                "preco": f"{round(base_price * m * _noise(row['id'] + store), 2):.2f}",
            })
    return offers


# ---------------------------------------------------------------------------
# main: validate and write CSVs
# ---------------------------------------------------------------------------

def _write(name: str, fieldnames: list[str], rows: list[dict[str, str]]) -> None:
    with (DATA / name).open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--verificar", action="store_true", help="Só valida e mostra contagens; não grava.")
    args = ap.parse_args()

    b = Builder()
    for step in (build_ingredients, build_expansion_2, build_expansion_3, build_expansion_4, build_expansion_5):
        step(b)

    core_ing = [r for r in b.core_rows if r.get("origem") != ORIGEM]
    all_ing = core_ing + b.rows
    units = {r["id"]: r["unidade_base"] for r in all_ing}

    rec_core = [r for r in Builder._read("receitas.csv") if r.get("origem") != ORIGEM]
    ri_core = Builder._read("receita_ingredientes.csv")
    core_ids = {r["id"] for r in rec_core}
    ri_core = [r for r in ri_core if r["receita_id"] in core_ids]
    recipes = [r for block in ALL_RECIPES for r in parse_recipes(block)]
    seen = set(core_ids)
    problems: list[str] = []
    for rec in recipes:
        if rec["id"] in seen:
            problems.append(f"receita duplicada: {rec['id']}")
        seen.add(rec["id"])
        for line in rec["linhas"]:
            if line["ingrediente_id"] not in units:
                problems.append(f"{rec['id']}: ingrediente desconhecido {line['ingrediente_id']}")

    conv_core = [r for r in Builder._read("conversoes.csv") if not r.get("observacao", "").endswith("(ampliado)")]
    conv_keys = {(r["ingrediente_id"], r["unidade"]) for r in conv_core}
    conv_new = []
    for ing_id, unit, qty, obs in CONVERSOES:
        if ing_id not in units:
            problems.append(f"conversão para ingrediente desconhecido: {ing_id}")
        elif (ing_id, unit) not in conv_keys:
            conv_new.append({"ingrediente_id": ing_id, "unidade": unit, "qtd_base": f"{qty:g}",
                             "observacao": f"{obs} (ampliado)".strip()})
            conv_keys.add((ing_id, unit))

    # unit conversion check with the real engine (same code path as the app)
    if not problems:
        from comerbem.normalize import convert_to_base
        cat = {
            "ingredientes": [{"id": r["id"], "unidade_base": r["unidade_base"]} for r in all_ing],
            "unidades": [{**u, "fator_base": None if u["fator_base"] == "" else float(u["fator_base"])} for u in Builder._read("unidades.csv")],
            "conversoes": [{**c, "qtd_base": float(c["qtd_base"])} for c in conv_core + conv_new],
        }
        for rec in recipes:
            for line in rec["linhas"]:
                try:
                    convert_to_base(float(line["quantidade"]), line["unidade"], line["ingrediente_id"], cat)
                except (ValueError, KeyError) as exc:
                    problems.append(f"{rec['id']}: {exc}")

    total_ing, total_rec = len(all_ing), len(rec_core) + len(recipes)
    print(f"ingredientes: {len(core_ing)} núcleo + {len(b.rows)} ampliados = {total_ing} (meta >= {MIN_INGREDIENTES})")
    print(f"receitas: {len(rec_core)} núcleo + {len(recipes)} ampliadas = {total_rec} (meta >= {MIN_RECEITAS})")
    print(f"nomes ignorados por colisão: {len(b.skipped)}")
    if problems:
        print("PROBLEMAS:\n  " + "\n  ".join(problems[:80]))
        return 1
    if total_ing < MIN_INGREDIENTES or total_rec < MIN_RECEITAS:
        print("metas não atingidas")
        return 1
    if args.verificar:
        return 0

    fields = list(b.core_rows[0].keys())
    _write("ingredientes.csv", fields, core_ing + b.rows)
    _write("receitas.csv", ["id", "nome", "tipo", "porcoes", "origem"],
           [{**r, "origem": r.get("origem") or "nucleo"} for r in rec_core]
           + [{"id": r["id"], "nome": r["nome"], "tipo": r["tipo"], "porcoes": str(r["porcoes"]), "origem": ORIGEM} for r in recipes])
    _write("receita_ingredientes.csv", ["receita_id", "ingrediente_id", "quantidade", "unidade", "opcional"],
           ri_core + [{"receita_id": r["id"], **{k: str(v) for k, v in line.items()}} for r in recipes for line in r["linhas"]])
    _write("conversoes.csv", ["ingrediente_id", "unidade", "qtd_base", "observacao"], conv_core + conv_new)
    core_offer_ids = {"arroz_branco"}  # offers for core items live in comerbem/fixtures.py
    from comerbem.fixtures import _SYNTHETIC_PRICE_TABLE
    core_offer_ids |= {row[0] for row in _SYNTHETIC_PRICE_TABLE}
    offers = build_offers(b.rows, core_offer_ids)
    _write("ofertas_ampliadas.csv", ["ingrediente_id", "produto", "embalagem", "quantidade", "unidade", "loja", "preco"], offers)
    print(f"ofertas sintéticas ampliadas: {len(offers)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
