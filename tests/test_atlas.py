"""Comprehensive tests for the 300,000 BCE - 2026 CE World Cuisine Atlas (Feature 2)."""

from __future__ import annotations

import json
import pathlib
import re
import subprocess
import sys

import pytest

from comerbem import atlas, atlas_ingest
from comerbem.meals import load_catalog
from comerbem.storage import MemoryStore, apply_op_once

REPO = pathlib.Path(__file__).resolve().parent.parent
WEB_JS = REPO / "web" / "js"


def test_corpus_validation_counts_and_size() -> None:
    bundle = atlas.load_atlas()
    cat = load_catalog()
    summary = atlas.validate_atlas_corpus(bundle, cat)
    assert summary["ok"] is True
    assert summary["epochs"] == 9
    assert summary["pins"] >= 28
    assert summary["dishes"] >= 55
    assert summary["ingredients"] >= 180
    assert summary["substitutions"] >= 120
    assert summary["coastline_rings"] >= 50
    assert summary["min_year"] == -300000
    assert summary["max_year"] == 2026

    safety = atlas_ingest.audit_corpus_safety()
    assert safety["ok"] is True, safety["issues"]
    assert safety["total_bytes"] < 600 * 1024


def test_deep_time_span_and_brazil_latam_emphasis() -> None:
    bundle = atlas.load_atlas()
    epochs = atlas.list_epochs(bundle)
    assert [e["id"] for e in epochs] == [
        "paleo-early-sapiens",
        "upper-paleo-americas",
        "neolithic-sambaqui",
        "bronze-age",
        "classical-antiquity",
        "precolumbian-medieval",
        "columbian-colonial",
        "classic-cookbooks",
        "contemporary-pantry",
    ]
    for ep in epochs:
        ep_pins = atlas.list_pins(epoch_id=ep["id"], bundle=bundle)
        assert len(ep_pins) >= 1, f"Epoch {ep['id']} has no pins"

    brazil_pins = atlas.list_pins(region_group="brazil", bundle=bundle)
    latam_pins = atlas.list_pins(focus_latam=True, bundle=bundle)
    assert len(brazil_pins) >= 9
    assert len(latam_pins) >= 20

    pin_ids = {p["id"] for p in bundle["pins"]}
    for expected in (
        "jebel-irhoud",
        "pedra-pintada-amazonia",
        "lagoa-santa-minas",
        "monte-verde-chile",
        "sambaqui-laguna-sc",
        "amazonia-terra-preta",
        "marajoara-amazonia",
        "tupi-guarani-costa",
        "colonial-bahia-reconcavo",
        "colonial-minas-gerais",
        "cozinheiro-imperial-rio",
        "brasil-sul-serra-litoral",
        "contemporary-brazil",
    ):
        assert expected in pin_ids

    # Preserved Culina Atlas dishes
    dish_ids = {d["id"] for d in bundle["dishes"]}
    for preserved in (
        "roman-puls-punica",
        "abbasid-sikbaj",
        "song-dongpo-braise",
        "edo-kake-soba",
        "mesoamerica-sikil-pak",
        "andean-locro-chuno",
        "cozinheiro-imperial-feijoada",
        "cozinheiro-nacional-virado-paulista",
        "boston-1896-fish-chowder",
        "beeton-1861-bubble-squeak",
    ):
        assert preserved in dish_ids


def test_columbian_exchange_lineage_and_comerbem_mapping() -> None:
    bundle = atlas.load_atlas()
    cat = load_catalog()
    cat_ids = {i["id"] for i in cat["ingredientes"]}
    lineages = {i["origin_world"] for i in bundle["ingredients"]}
    assert lineages == {"new_world", "old_world", "cosmopolitan", "paleo_wild"}

    mapped = [i for i in bundle["ingredients"] if i.get("comerbem_id")]
    assert len(mapped) >= 150
    for ing in mapped:
        assert ing["comerbem_id"] in cat_ids


def test_haversine_radio_garden_tuning() -> None:
    near_laguna = atlas.nearest_pins(-28.48, -48.78, limit=3)
    assert near_laguna[0]["id"] == "sambaqui-laguna-sc"
    assert near_laguna[0]["distance_km"] < 5.0

    near_morocco = atlas.nearest_pins(31.8, -8.9, epoch_id="paleo-early-sapiens", limit=2)
    assert near_morocco[0]["id"] == "jebel-irhoud"

    near_bahia = atlas.nearest_pins(-13.0, -38.5, focus_latam=True, limit=3)
    assert near_bahia[0]["id"] == "colonial-bahia-reconcavo"


def test_substitution_dijkstra_and_bfs_parity() -> None:
    # Multi-hop historical -> vegan pantry bridge with HOP_FIDELITY_DECAY=0.96
    paths = atlas.find_substitutions(
        "garum",
        target_key="tamari_kelp_broth",
        required_dietary=("vegan",),
        max_hops=4,
    )
    assert paths
    best = paths[0]
    assert best["hops"] == 3
    # 0.96 * 0.91 * 0.82 * (0.96 ** 2) ~= 0.6602
    assert 0.64 < best["fidelity_score"] < 0.68

    bfs_paths = atlas.find_substitutions(
        "garum",
        required_dietary=("vegan",),
        max_hops=4,
        mode="bfs",
    )
    assert any(p["target_id"] == "tamari_kelp_broth" and p["hops"] == 3 for p in bfs_paths)

    # New Brazil / Paleo bridges
    sub_dende = atlas.find_substitutions("azeite_de_dende", limit=3)
    assert any(p["target_id"] == "red_palm_flax_sub" for p in sub_dende)

    plan = atlas.generate_recipe_plan("roman-puls-punica", prefer_modern=True, required_dietary=("vegan",))
    assert plan["substituted_count"] >= 2
    assert 0.5 < plan["overall_fidelity"] <= 1.0


def test_metric_imperial_density_scaler_and_pin_comparison() -> None:
    base = atlas.scale_dish("cozinheiro-imperial-feijoada", target_servings=6)
    doubled = atlas.scale_dish("cozinheiro-imperial-feijoada", target_servings=12)
    assert doubled["multiplier"] == pytest.approx(2.0, rel=1e-3)
    assert doubled["total_estimated_grams"] == pytest.approx(base["total_estimated_grams"] * 2.0, rel=1e-2)
    assert any("g" in item["metric_display"] or "kg" in item["metric_display"] for item in doubled["ingredients"])
    assert any("lb" in item["imperial_display"] or "oz" in item["imperial_display"] for item in doubled["ingredients"])

    with pytest.raises(ValueError):
        atlas.scale_dish("cozinheiro-imperial-feijoada", target_servings=0)

    cmp_res = atlas.compare_pins("sambaqui-laguna-sc", "colonial-bahia-reconcavo")
    assert cmp_res["distance_km"] > 1500
    assert cmp_res["year_gap_years"] > 4000
    assert cmp_res["lineage_b"]["old_world"] >= 1
    assert cmp_res["lineage_b"]["new_world"] >= 1


def test_pantry_to_atlas_fefo_rescue_direct_and_bridged() -> None:
    cat = load_catalog()
    store = MemoryStore(cat)
    apply_op_once(
        store,
        {
            "id": "op-1",
            "op": "lote.salvar",
            "t": "2026-12-17T10:00:00Z",
            "args": {
                "lote": {
                    "id": "lot-tainha",
                    "ingrediente_id": "tainha",
                    "quantidade": 600,
                    "validade": "2026-12-18",
                }
            },
        },
    )
    apply_op_once(
        store,
        {
            "id": "op-2",
            "op": "lote.salvar",
            "t": "2026-12-17T10:01:00Z",
            "args": {
                "lote": {
                    "id": "lot-inhame",
                    "ingrediente_id": "inhame",
                    "quantidade": 400,
                    "validade": "2026-12-19",
                }
            },
        },
    )

    matches = atlas.match_pantry_to_atlas(store, cat, today="2026-12-17", limit=10)
    assert matches
    top_ids = [m["dish_id"] for m in matches]
    # Direct match on Brazilian tainha dishes AND 1-hop bridged match (wild_rhizome <-> inhame)
    assert any(did in top_ids for did in ("sambaqui-tainha-berbigao", "brasil-sul-tainha-pinhao", "tupi-guarani-moqueca-folha"))
    assert any(m["bridged_matches"] for m in matches)

    # Urgency ordering check: tomorrow lot outranks 20-day lot
    lots_urgent = [{"id": "u1", "ingrediente_id": "tainha", "quantidade": 500, "validade_efetiva": "2026-12-18", "status": "ativo"}]
    lots_later = [{"id": "u2", "ingrediente_id": "tainha", "quantidade": 500, "validade_efetiva": "2027-01-10", "status": "ativo"}]
    res_urg = atlas.match_pantry_to_atlas(lots_urgent, cat, today="2026-12-17")
    res_lat = atlas.match_pantry_to_atlas(lots_later, cat, today="2026-12-17")
    assert res_urg[0]["score"] > res_lat[0]["score"]


def test_offline_atlas_ingest_and_cli(tmp_path: pathlib.Path) -> None:
    report = atlas_ingest.validate_atlas_directory()
    assert report["ok"] is True
    assert report["pins_by_region_group"]["brazil"] >= 9

    sample_txt = tmp_path / "beeton_sample.txt"
    sample_txt.write_text(
        "Stewed Lentils\n"
        "Ingredients:\n"
        "- 200 g brown lentils\n"
        "- 30 ml olive oil\n"
        "Steps:\n"
        "1. Simmer lentils gently until tender.\n"
        "2. Finish with olive oil.\n",
        encoding="utf-8",
    )
    imported = atlas_ingest.import_local_recipe_file(
        sample_txt,
        source_title="Book of Household Management",
        year=1861,
    )
    assert len(imported) == 1
    assert imported[0]["id"] == "pd-stewed-lentils"
    assert len(imported[0]["ingredients"]) == 2
    assert len(imported[0]["preparation_steps"]) == 2


def test_js_syntax_csp_and_offline_harness() -> None:
    for name in ("globo.js", "atlas.js"):
        path = WEB_JS / name
        res = subprocess.run(["node", "--check", str(path)], capture_output=True, text=True)
        assert res.returncode == 0, res.stderr
        src = path.read_text(encoding="utf-8")
        assert not re.search(r"https?://", src), f"External URL found in {name}"

    payload_json = json.dumps(atlas.client_atlas_payload(), ensure_ascii=True)
    node_script = """
    const fs = require("fs");
    const vm = require("vm");
    const sandbox = {
      console,
      Math,
      Date,
      Set,
      Map,
      JSON,
      Number,
      String,
      Array,
      Object,
      requestAnimationFrame: () => 0,
      cancelAnimationFrame: () => {},
      document: { documentElement: { dataset: {} }, getElementById: () => null },
      window: { addEventListener: () => {}, removeEventListener: () => {}, devicePixelRatio: 1 },
    };
    sandbox.globalThis = sandbox;
    sandbox.CH = {
      modo: "html",
      icone: (n) => `<svg data-i="${n}"></svg>`,
      esc: (s) => String(s == null ? "" : s),
      $: () => null,
      fmt: { num: (x) => String(x) },
      ui: { registrar: () => {}, seg: () => "<div></div>", aviso: () => {}, render: () => {}, tela: "atlas" },
      telas: {},
      bus: { on: () => {}, emit: () => {} },
      loja: { lotesAtivos: () => [{ id: "l1", ingrediente_id: "tainha", quantidade: 500, dias: 1, ing: { nome: "Tainha", basico: false } }] },
      dados: { D: {}, ing: (id) => ({ id, nome: id, unidade_base: "g" }) },
      tr: { op: () => {} },
      uuid: () => "id-1",
    };
    vm.createContext(sandbox);
    vm.runInContext(fs.readFileSync(process.argv[1], "utf-8"), sandbox);
    vm.runInContext(fs.readFileSync(process.argv[2], "utf-8"), sandbox);
    const payload = JSON.parse(fs.readFileSync(process.argv[3], "utf-8"));
    const loaded = sandbox.CH.atlas.carregar(payload);
    if (!loaded) throw new Error("Failed to load payload");
    const sub = sandbox.CH.atlas.findSubstitutions("garum", { requiredDietary: ["vegan"] });
    if (!sub.length) throw new Error("Expected vegan substitution for garum");
    const scaled = sandbox.CH.atlas.scaleDish(payload.dishes[0], 8);
    if (!scaled.ingredients.length) throw new Error("Expected scaled ingredients");
    const rescues = sandbox.CH.atlas.matchPantryToAtlas(sandbox.CH.loja.lotesAtivos());
    if (!rescues.length) throw new Error("Expected rescue dishes for tainha");
    const html = sandbox.CH.telas.atlas.render();
    if (!html.includes("Atlas Culinário Mundial") || !html.includes("ch-globo-canvas")) {
      throw new Error("Missing expected UI markup");
    }
    console.log("NODE_HARNESS_OK", sub[0].target_id, rescues.length);
    """
    tmp_payload = REPO / "tests" / "_tmp_atlas_payload_check.json"
    try:
        tmp_payload.write_text(payload_json, encoding="utf-8")
        res = subprocess.run(
            ["node", "-e", node_script, str(WEB_JS / "globo.js"), str(WEB_JS / "atlas.js"), str(tmp_payload)],
            capture_output=True,
            text=True,
        )
        assert res.returncode == 0, res.stdout + res.stderr
        assert "NODE_HARNESS_OK" in res.stdout
    finally:
        if tmp_payload.exists():
            tmp_payload.unlink()
