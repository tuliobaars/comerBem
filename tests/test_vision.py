"""Tests for Feature 1: 100% classical offline vision (EXIF privacy, dot-matrix filter,
1D EAN-13/EAN-8/UPC-A scanlines, projection/template date OCR, ROI crop, and JS modules).
"""

from __future__ import annotations

import json
import pathlib
import re
import shutil
import subprocess

import pytest

from comerbem.fixtures import build_synthetic_jpeg_with_gps
from comerbem.meals import load_catalog
from comerbem.normalize import is_valid_ean, parse_scale_barcode
from comerbem.storage import MemoryStore, apply_op_once
from comerbem.vision import (
    ImageBuffer,
    binarize_otsu,
    binarize_sauvola,
    decode_ean_scanlines,
    decode_image,
    decode_jpeg_baseline,
    decode_png,
    decode_pnm,
    dot_matrix_filter,
    encode_png,
    encode_pnm,
    inspect_jpeg_metadata,
    otsu_threshold,
    read_label_image,
    strip_metadata_safely,
)
from comerbem.vision_fixtures import (
    encode_ean_modules,
    encode_jpeg_with_exif,
    get_synthetic_sample,
    list_synthetic_samples,
    make_ean8,
    make_ean13,
)

REPO = pathlib.Path(__file__).resolve().parent.parent
FOTO_JS = REPO / "web" / "js" / "foto.js"
ESCANEAR_JS = REPO / "web" / "js" / "escanear.js"


def test_exif_detection_and_lossless_stripping() -> None:
    jpeg_gps = build_synthetic_jpeg_with_gps(orientation=6)
    meta = inspect_jpeg_metadata(jpeg_gps)
    assert meta["exif"] is True
    assert meta["gps"] is True
    assert meta["aparelho"] is True
    assert meta["data"] is True
    assert meta["orientacao"] == 6

    cleaned, removed = strip_metadata_safely(jpeg_gps)
    assert removed["gps"] is True
    after = inspect_jpeg_metadata(cleaned)
    assert after["gps"] is False
    assert after["aparelho"] is False
    assert after["data"] is False
    assert after["orientacao"] == 6

    sample_jpeg = get_synthetic_sample("sardinha_ean8_jpeg")["bytes"]
    smeta = inspect_jpeg_metadata(sample_jpeg)
    assert smeta["exif"] is True and smeta["gps"] is True
    sclean, _ = strip_metadata_safely(sample_jpeg)
    safter = inspect_jpeg_metadata(sclean)
    assert safter["gps"] is False and safter["aparelho"] is False


def test_pure_python_codecs_and_filters() -> None:
    buf = ImageBuffer(
        16,
        16,
        3,
        bytearray(
            [(220, 140, 120)[c] if (x + y) % 3 else (20, 20, 20)[c] for y in range(16) for x in range(16) for c in range(3)]
        ),
    )
    png_bytes = encode_png(buf)
    dec_png = decode_png(png_bytes)
    assert (dec_png.width, dec_png.height, dec_png.channels) == (16, 16, 3)
    assert dec_png.data == buf.data

    pnm_bytes = encode_pnm(buf.to_gray())
    dec_pnm = decode_pnm(pnm_bytes)
    assert (dec_pnm.width, dec_pnm.height, dec_pnm.channels) == (16, 16, 1)

    jpeg_bytes = encode_jpeg_with_exif(buf, quality=96, include_exif=True)
    dec_jpg = decode_jpeg_baseline(jpeg_bytes)
    assert (dec_jpg.width, dec_jpg.height) == (16, 16)

    # Dot-matrix filter (ImageBuffer and 2D list) + Otsu / Sauvola binarization
    dm = dot_matrix_filter(buf, k=3)
    assert isinstance(dm, ImageBuffer) and dm.channels == 1
    dm_list = dot_matrix_filter(
        [
            [240, 240, 240, 240, 240],
            [240, 240, 240, 240, 240],
            [240, 240, 20, 240, 240],
            [240, 240, 240, 240, 240],
            [240, 240, 240, 240, 240],
        ],
        k=3,
    )
    assert isinstance(dm_list, list) and dm_list[2][2] == 0 and dm_list[0][0] == 255

    thr = otsu_threshold(dm)
    assert 0 <= thr <= 255
    b_otsu = binarize_otsu(dm)
    b_sauv = binarize_sauvola(dm)
    assert set(b_otsu.data).issubset({0, 255})
    assert set(b_sauv.data).issubset({0, 255})


def test_synthetic_barcode_1d_decode_100_percent() -> None:
    barcode_samples = [s for s in list_synthetic_samples() if s["expected_gtin"] is not None]
    assert len(barcode_samples) >= 5

    for s in barcode_samples:
        sample = get_synthetic_sample(s["id"])
        decoded = decode_ean_scanlines(sample["bytes"])
        assert decoded, f"Falhou ao decodificar código de barras em {s['id']}"
        assert decoded[0]["gtin"] == sample["expected_gtin"]
        assert is_valid_ean(decoded[0]["gtin"])
        if sample["expected_gtin"].startswith("2"):
            bal = decoded[0]["balanca"]
            assert bal is not None
            assert bal == parse_scale_barcode(sample["expected_gtin"])
            assert bal["preco_total"] == pytest.approx(sample["expected_preco_total"])

    # Also test explicit 12-digit UPC-A (0-prefixed EAN-13) encoding/decoding
    upc_ean13 = make_ean13("012345678905")
    mods = encode_ean_modules(upc_ean13)
    w, h = 420, 120
    img = ImageBuffer(w, h, 1, bytearray([250] * (w * h)))
    for y in range(20, 100):
        for i, bit in enumerate(mods):
            if bit:
                for dx in range(3):
                    img.data[y * w + 40 + i * 3 + dx] = 15
    res = decode_ean_scanlines(img)
    assert res and res[0]["codigo"] == upc_ean13 and res[0]["upc_a"] == upc_ean13[1:]


def test_synthetic_label_suite_accuracy_at_least_95_percent() -> None:
    samples = list_synthetic_samples()
    assert len(samples) >= 12

    hits = 0
    for s in samples:
        item = get_synthetic_sample(s["id"])
        res = read_label_image(item["bytes"], today="2026-11-11")
        assert isinstance(res["passos"], list) and len(res["passos"]) >= 2
        if res["validade"] == item["expected_validade"]:
            hits += 1
        if item["expected_fabricacao"] is not None:
            assert res["fabricacao"] == item["expected_fabricacao"]

    accuracy = hits / len(samples)
    assert accuracy >= 0.95, f"Acurácia de validade abaixo de 95%: {hits}/{len(samples)} ({accuracy:.1%})"


def test_roi_crop_and_scan_to_stock_to_recipes() -> None:
    roi_sample = get_synthetic_sample("tomate_roi_cluttered")
    res_roi = read_label_image(roi_sample["bytes"], today="2026-11-11", roi=roi_sample["roi"])
    assert res_roi["validade"] == "2027-02-05"
    assert any(p["etapa"].startswith("C:roi") for p in res_roi["passos"])

    # Scan -> save lot -> recipe suggestions
    cat = load_catalog()
    store = MemoryStore(cat)
    # Seed rice & black beans so panceta / molho_tomate match multiple meals
    for idx, (ing_id, qty) in enumerate([("nhoque", 500.0), ("queijo_parmesao", 100.0), ("batata", 1000.0)]):
        apply_op_once(
            store,
            {
                "id": f"seed-{idx}",
                "op": "lote.salvar",
                "t": "2026-11-11T10:00:00Z",
                "args": {
                    "lote": {
                        "id": f"lot-{idx}",
                        "ingrediente_id": ing_id,
                        "descricao": ing_id,
                        "quantidade": qty,
                        "local": "despensa",
                        "validade": "2027-03-01",
                        "data_compra": "2026-11-10",
                    }
                },
            },
        )

    molho = get_synthetic_sample("molho_dotmatrix_foil")
    scan = read_label_image(molho["bytes"], today="2026-11-11", store=store, catalog=cat)
    assert scan["validade"] == "2027-03-19"
    assert scan["produto_sugerido"] is not None
    assert scan["produto_sugerido"]["ingrediente_id"] == "molho_tomate"
    assert len(scan["receitas_sugeridas"]) >= 1
    assert any(r["receita_id"] == "nhoque_ao_sugo" for r in scan["receitas_sugeridas"])

    apply_op_once(
        store,
        {
            "id": "scan-save-molho",
            "op": "lote.salvar",
            "t": "2026-11-11T12:00:00Z",
            "args": {
                "lote": {
                    "id": "lot-molho-scan",
                    "ingrediente_id": scan["produto_sugerido"]["ingrediente_id"],
                    "descricao": scan["produto_sugerido"]["nome"],
                    "quantidade": 240.0,
                    "local": "geladeira",
                    "validade": scan["validade"],
                    "validade_origem": "rotulo",
                    "data_compra": "2026-11-11",
                    "origem": "scan_rotulo",
                }
            },
        },
    )
    assert store.lot("lot-molho-scan")["validade"] == "2027-03-19"


def test_js_syntax_csp_and_node_smoke() -> None:
    node = shutil.which("node")
    assert node is not None, "node precisa estar instalado"

    for js_path in (FOTO_JS, ESCANEAR_JS):
        proc = subprocess.run([node, "--check", str(js_path)], capture_output=True, text=True, check=False)
        assert proc.returncode == 0, proc.stderr
        text = js_path.read_text(encoding="utf-8")
        assert not re.search(r"https?://", text), f"URL externa encontrada em {js_path.name}"
        assert "<script" not in text.lower()

    # Pure-JS smoke test in Node VM: load core + base + dados + loja + ui + foto + escanear
    script = """
    const fs = require("fs"), path = require("path"), vm = require("vm");
    const web = path.join(%r, "web", "js");
    const stub = () => ({ children: [], dataset: {}, style: { setProperty(){} }, innerHTML: "", textContent: "",
      classList: { add(){}, remove(){}, toggle(){}, contains: () => false }, appendChild(){}, remove(){},
      setAttribute(){}, removeAttribute(){}, addEventListener(){}, querySelector: () => null, querySelectorAll: () => [],
      getContext: () => ({ drawImage(){}, getImageData: () => ({ data: new Uint8ClampedArray(16) }), putImageData(){}, fillRect(){}, fillText(){} }),
      width: 4, height: 4, focus(){}, click(){} });
    const ctx = {
      console, setTimeout, clearTimeout, URL, TextEncoder, Uint8Array, Uint8ClampedArray, Int32Array, Float32Array, Float64Array,
      crypto: require("crypto").webcrypto,
      document: { readyState: "complete", title: "", documentElement: stub(), addEventListener(){}, querySelector: () => null, querySelectorAll: () => [], createElement: stub },
      localStorage: { getItem: () => null, setItem(){}, removeItem(){} },
      location: { hash: "#/escanear" }, requestAnimationFrame: (f) => f(), scrollY: 0, scrollTo(){},
      matchMedia: () => ({ matches: false, addEventListener(){} }), addEventListener(){},
    };
    ctx.window = ctx; ctx.globalThis = ctx;
    vm.createContext(ctx);
    for (const f of ["core.js", "icons.js", "base.js", "dados.js", "loja.js", "transporte.js", "ui.js", "extras.js", "foto.js", "escanear.js"]) {
      vm.runInContext(fs.readFileSync(path.join(web, f), "utf8"), ctx, { filename: f });
    }
    ctx.CH.tr = ctx.CH.transporte.local();
    ctx.CH.dados.carregar({ categorias: [], unidades: [], conversoes: [], ingredientes: [], receitas: [] }, []);
    const meta = ctx.CH.foto.metadadosJpeg(new Uint8Array([0xff, 0xd8, 0xff, 0xd9]));
    ctx.CH.ap.framework = "lumen";
    const htmlLumen = ctx.CH.telas.escanear.render();
    ctx.CH.ap.framework = "neue";
    const htmlNeue = ctx.CH.telas.escanear.render();
    process.stdout.write(JSON.stringify({
      titulo: ctx.CH.telas.escanear.titulo,
      hasFotoFns: ["abrir", "metadadosJpeg", "copiaLimpa", "filtroMatricial", "decodificarBarras", "lerRotuloLocal", "escanear"].every((k) => typeof ctx.CH.foto[k] === "function"),
      meta,
      hasPrivacyLumen: htmlLumen.includes("EXIF") || htmlLumen.includes("metadados"),
      hasModesNeue: htmlNeue.includes("Rótulo") && htmlNeue.includes("Balança") && htmlNeue.includes("Exemplo sintético")
    }));
    """ % str(REPO)
    run = subprocess.run([node, "-e", script], capture_output=True, text=True, check=True)
    out = json.loads(run.stdout)
    assert out["titulo"] == "Escanear"
    assert out["hasFotoFns"] is True
    assert out["meta"]["exif"] is False
    assert out["hasPrivacyLumen"] is True
    assert out["hasModesNeue"] is True


def test_zero_forbidden_terms_in_vision_files() -> None:
    # Construct forbidden patterns dynamically so this file stays clean as well
    banned = [
        "".join(["paddle", "ocr"]),
        "".join(["tess", "eract"]),
        "".join(["on", "nx"]),
        "".join(["neu", "ral"]),
        "".join(["cli", "nical"]),
        "".join(["bac", "teria"]),
        "".join(["path", "ogen"]),
        "".join(["tox", "in"]),
    ]
    word_banned = [
        "".join(["M", "L"]),
        "".join(["N", "N"]),
        "".join(["A", "I"]),
        "".join(["I", "A"]),
    ]
    files = [
        REPO / "comerbem" / "vision.py",
        REPO / "comerbem" / "vision_fixtures.py",
        FOTO_JS,
        ESCANEAR_JS,
        pathlib.Path(__file__),
    ]
    for path in files:
        raw_content = path.read_text(encoding="utf-8")
        content = raw_content.lower()
        for term in banned:
            assert term not in content, f"Termo proibido encontrado em {path.name}: {term}"
        for wb in word_banned:
            assert not re.search(rf"\b{wb}\b", raw_content), f"Sigla proibida encontrada em {path.name}: {wb}"
