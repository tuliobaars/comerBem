"""Port of test-operacoes.R, test-repo_sqlite.R, test-sync.R, test-protocolo.R,
test-visao.R, test-metadados.R, and tests/sql/test_sqlite.py."""

from __future__ import annotations

import json
import pathlib
import sqlite3
import struct

import pytest

from comerbem.meals import match_ingredient
from comerbem.storage import (
    MemoryStore,
    SQLiteStore,
    apply_op,
    apply_op_once,
    canonical_row,
    create_sample_photo,
    dispatch_message,
    export_state_json,
    fnv1a,
    import_state_json,
    inspect_jpeg_metadata,
    merge_three_way,
    strip_image_metadata_bytes,
    strip_image_metadata_file,
    sync_with_sheet_client,
    validate_vision_json,
)

FIXTURES = pathlib.Path(__file__).resolve().parent / "fixtures"
GOLDEN_OPS = json.loads((FIXTURES / "golden_operacoes.json").read_text(encoding="utf-8"))
GOLDEN_SYNC = json.loads((FIXTURES / "golden_sync.json").read_text(encoding="utf-8"))


def _compare_rows(got: list[dict], expected: list[dict], fields: list[str]) -> None:
    assert len(got) == len(expected)
    for row_got, row_exp in zip(got, expected):
        for col in fields:
            a = row_got.get(col)
            b = row_exp.get(col)
            if isinstance(b, (int, float)) and not isinstance(b, bool):
                assert a == pytest.approx(b)
            else:
                assert a == b


def test_operations_parity_with_js_reference(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("COMERBEM_TZ", GOLDEN_OPS["fuso"])
    store = MemoryStore()
    for op in GOLDEN_OPS["ops"]:
        apply_op(store, op)
    state = store.state()
    exp = GOLDEN_OPS["esperado"]

    _compare_rows(
        state["lotes"],
        exp["lotes"],
        [
            "id",
            "ingrediente_id",
            "descricao",
            "quantidade",
            "quantidade_inicial",
            "status",
            "local",
            "validade",
            "validade_origem",
            "aberto_em",
            "preco_total",
            "excluido",
            "criado_em",
            "atualizado_em",
        ],
    )
    _compare_rows(
        state["movimentos"],
        exp["movimentos"],
        ["id", "lote_id", "tipo", "quantidade", "motivo", "valor_estimado", "refeicao_id", "a_tempo", "criado_em"],
    )
    _compare_rows(
        state["compras"],
        exp["compras"],
        ["id", "descricao", "quantidade", "comprado", "excluido", "atualizado_em"],
    )
    _compare_rows(state["sobras"], exp["sobras"], ["id", "porcoes", "status", "validade"])

    assert [r["status"] for r in state["plano"]["refeicoes"]] == [
        r["status"] for r in exp["plano"]["refeicoes"]
    ]
    assert state["config"]["pessoas"] == exp["config"]["pessoas"]
    assert state["produtos"]["7896102503814"]["ingrediente_id"] == exp["produtos"]["7896102503814"]["ingrediente_id"]
    assert state["aprendidos"]["cortesul"] == exp["aprendidos"]["cortesul"]


def test_operations_errors_idempotency_and_rollback() -> None:
    with pytest.raises(ValueError, match=GOLDEN_OPS["erros"]["lote_inexistente"]):
        apply_op(
            MemoryStore(),
            {
                "id": "x",
                "op": "lote.baixar",
                "t": "2026-11-10T01:15:00.000Z",
                "args": {"id": "nao-existe", "quantidade": 1, "tipo": "consumo"},
            },
        )
    s2 = MemoryStore()
    apply_op(s2, GOLDEN_OPS["ops"][0])
    with pytest.raises(ValueError, match=GOLDEN_OPS["erros"]["descarte_sem_motivo"]):
        apply_op(
            s2,
            {
                "id": "y",
                "op": "lote.baixar",
                "t": "2026-11-10T02:15:00.000Z",
                "args": {"id": "L1", "quantidade": 1, "tipo": "descarte"},
            },
        )

    s3 = MemoryStore()
    assert apply_op_once(s3, GOLDEN_OPS["ops"][0]) is True
    assert apply_op_once(s3, GOLDEN_OPS["ops"][0]) is False
    assert len(s3.state()["movimentos"]) == 1

    s4 = MemoryStore()
    apply_op_once(s4, GOLDEN_OPS["ops"][0])
    with pytest.raises(ValueError):
        apply_op_once(
            s4,
            {
                "id": "z",
                "op": "lote.baixar",
                "t": "2026-11-10T02:15:00.000Z",
                "args": {"id": "L1", "quantidade": 1, "tipo": "descarte"},
            },
        )
    assert s4.lot("L1")["quantidade"] == pytest.approx(482)
    assert s4.op_applied("z") is False


def test_sqlite_store_parity_persistence_views_and_upsert(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("COMERBEM_TZ", GOLDEN_OPS["fuso"])
    db_file = tmp_path / "household.db"
    sq = SQLiteStore(db_file)
    mem = MemoryStore()
    for op in GOLDEN_OPS["ops"]:
        assert apply_op_once(sq, op) is True
        apply_op_once(mem, op)

    for lot in mem.state()["lotes"]:
        sq_lot = sq.lot(lot["id"])
        assert sq_lot is not None
        for col in ("quantidade", "quantidade_inicial", "status", "local", "validade", "aberto_em", "excluido", "validade_origem"):
            if isinstance(lot.get(col), (int, float)):
                assert sq_lot.get(col) == pytest.approx(lot.get(col))
            else:
                assert sq_lot.get(col) == lot.get(col)

    mov_count = sq.conn.execute("SELECT COUNT(*) FROM movimentos").fetchone()[0]
    assert mov_count == len(mem.state()["movimentos"])
    assert sq.state()["aprendidos"]["cortesul"] == "panceta"

    # Views and SQLite CHECK/FK constraints
    assert sq.conn.execute("PRAGMA foreign_key_check").fetchall() == []
    with pytest.raises(sqlite3.IntegrityError):
        sq.conn.execute(
            "INSERT INTO movimentos (id, lote_id, tipo, quantidade, criado_em) VALUES ('x', 'L1', 'descarte', -1, '2026-11-11')"
        )
    ve = dict(sq.conn.execute("SELECT id, validade_efetiva FROM v_estoque").fetchall())
    assert ve == {"L1": "2027-02-08"}
    waste = sq.conn.execute("SELECT mes, descartes, valor_rs FROM v_desperdicio_mensal").fetchall()
    assert [(r[0], r[1], round(r[2], 2)) for r in waste] == [("2026-11", 1, 3.5)]
    sq.close()

    # Reopen (simulates dropped session / restart)
    sq2 = SQLiteStore(db_file)
    assert apply_op_once(sq2, GOLDEN_OPS["ops"][0]) is False
    assert sq2.lot("L1")["quantidade"] == pytest.approx(mem.lot("L1")["quantidade"])

    # Force catalog re-seed and verify learned synonyms survive via UPSERT (not INSERT OR REPLACE)
    sq2.learn_synonym("cortesul", "panceta")
    sq2.conn.execute("UPDATE meta SET valor = 'versao antiga' WHERE chave = 'catalogo'")
    sq2.close()

    sq3 = SQLiteStore(db_file)
    assert sq3.conn.execute("SELECT valor FROM meta WHERE chave = 'catalogo'").fetchone()[0] != "versao antiga"
    assert match_ingredient(sq3, "cortesul") == "panceta"
    assert match_ingredient(sq3, "aipim") == "mandioca"

    # JSON snapshot roundtrip
    snap_path = tmp_path / "snapshot.json"
    export_state_json(sq3, snap_path)
    sq3.close()

    sq_import = SQLiteStore(tmp_path / "restored.db")
    imported = import_state_json(sq_import, snap_path)
    assert imported["lotes"] >= 1
    assert sq_import.lot("L1") is not None
    sq_import.close()


@pytest.mark.parametrize("vec", GOLDEN_SYNC["vetores"], ids=lambda v: v["texto"][:16] or "empty")
def test_fnv1a_vectors_golden(vec: dict) -> None:
    assert fnv1a(vec["texto"]) == vec["fnv1a"]


@pytest.mark.parametrize("caso", GOLDEN_SYNC["casos"], ids=lambda c: c["nome"])
def test_three_way_merge_golden(caso: dict) -> None:
    res = merge_three_way(caso["local"], caso["remoto"], caso["base"], GOLDEN_SYNC["campos"])
    for key, expected_ids in caso["esperado"].items():
        assert res[key] == expected_ids


def test_three_way_merge_idempotency_and_offline_sheet_sync() -> None:
    campos = GOLDEN_SYNC["campos"]
    rows = [
        {
            "id": "a",
            "item": "Molho",
            "quantidade": 240,
            "unidade": "g",
            "local": "geladeira",
            "validade": "2027-03-31",
            "aberto_em": "",
            "preco_total": 4.49,
            "excluido": 0,
        }
    ]
    base = [{"id": "a", "hash": fnv1a(canonical_row(rows[0], campos))}]
    assert merge_three_way(rows, rows, base, campos)["nada"] == ["a"]

    # Offline sync with injected fake sheet client (zero network)
    store = MemoryStore()
    written: list[list[dict]] = []
    client = {
        "ler": lambda: {
            "revisao": 1,
            "linhas": [{"id": "p1", "item": "Pinhão", "quantidade": "500", "validade": "30/06/2027"}],
        },
        "gravar": lambda linhas, rev: (written.append(linhas), rev + 1)[1],
    }
    res = sync_with_sheet_client(store, client, now_iso="2026-11-11T12:00:00Z")
    assert res["ok"] is True
    assert res["recebidos"] == 1
    assert store.lot("p1")["ingrediente_id"] == "pinhao"
    assert len(written) == 1


def test_protocol_dispatcher_and_vision_validation() -> None:
    store = MemoryStore()
    op_msg = {
        "id": "u1",
        "tipo": "op",
        "op": "lote.salvar",
        "t": "2026-11-11T12:00:00.000Z",
        "args": {
            "lote": {
                "id": "L9",
                "ingrediente_id": "nhoque",
                "quantidade": 500,
                "validade": "2027-06-29",
                "validade_origem": "rotulo",
            }
        },
    }
    assert dispatch_message(store, op_msg)["resultado"]["aplicada"] is True
    assert dispatch_message(store, op_msg)["resultado"]["aplicada"] is False

    dispatch_message(
        store,
        {
            "id": "u2",
            "tipo": "op",
            "op": "compras.salvar",
            "t": "2026-11-11T12:00:00.000Z",
            "args": {"item": {"id": "C9", "descricao": "Pinhão"}},
        },
    )
    loaded = dispatch_message(store, {"id": "q1", "tipo": "consulta", "op": "estado.carregar", "args": {}})
    assert loaded["resultado"]["estado"]["compras"][0]["descricao"] == "Pinhão"
    assert loaded["resultado"]["capacidades"]["offline"] is True

    with pytest.raises(ValueError, match="desconhecida"):
        dispatch_message(store, {"id": "q2", "tipo": "consulta", "op": "xyz"})

    # Vision JSON validation (test-visao.R parity)
    v1 = validate_vision_json(
        '{"validade":"2027-06-29","trecho":"Val.: 29 06 2027","produto":"nhoque","quantidade":500,"unidade":"g","confianca":0.95}',
        today="2026-11-11",
    )
    assert v1["validade"] == "2027-06-29"
    assert v1["confianca"] == pytest.approx(0.9)

    v2 = validate_vision_json(
        'Claro! {"validade":"2027-06-20","trecho":"Val.: 29 06 2027","confianca":0.9}',
        today="2026-11-11",
    )
    assert v2["confianca"] <= 0.6

    assert validate_vision_json('{"validade":"2019-10-01","confianca":0.9}', today="2026-11-11")["validade"] is None
    with pytest.raises(ValueError, match="JSON"):
        validate_vision_json("não sei", today="2026-11-11")
    fridge = validate_vision_json(
        '{"itens":[{"nome":"leite UHT","tipo":"alimento"},{"nome":"panela de pressão","tipo":"recipiente_com_comida_provavel"}]}',
        mode="geladeira",
    )
    assert len(fridge["itens"]) == 2


def _jpeg_scan_bytes(data: bytes) -> bytes:
    i = 2
    while i < len(data) - 1:
        marker = data[i + 1]
        if marker == 0xDA:
            return data[i:]
        seg_len = struct.unpack(">H", data[i + 2 : i + 4])[0]
        i += 2 + seg_len
    raise AssertionError("SOS not found")


def test_lossless_metadata_stripping_jpeg_and_png(tmp_path: pathlib.Path) -> None:
    photo = create_sample_photo(tmp_path / "synthetic_gps.jpg", orientation=6)
    before_info = inspect_jpeg_metadata(photo)
    assert before_info.get("gps") is True
    assert before_info.get("orientacao") == 6
    raw_before = photo.read_bytes()
    assert b"CameraDeTeste" in raw_before

    out_dir = tmp_path / "clean"
    report = strip_image_metadata_file(photo, dest_dir=out_dir)
    assert report[0]["gps"] is True
    cleaned_path = out_dir / photo.name
    after_info = inspect_jpeg_metadata(cleaned_path)
    assert "gps" not in after_info
    assert "fabricante" not in after_info
    assert "data_hora" not in after_info
    assert after_info.get("orientacao") == 6

    raw_after = cleaned_path.read_bytes()
    assert b"CameraDeTeste" not in raw_after
    assert _jpeg_scan_bytes(raw_after) == _jpeg_scan_bytes(raw_before)

    # Idempotent second run removes nothing
    second = strip_image_metadata_file(cleaned_path)
    assert second[0]["removidos"] == ""

    # Minimal PNG with tEXt chunk -> tEXt stripped, IHDR/IDAT/IEND kept
    def _png_chunk(tag: bytes, payload: bytes) -> bytes:
        return struct.pack(">I", len(payload)) + tag + payload + b"\x00\x00\x00\x00"

    png = (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", b"\x00" * 13)
        + _png_chunk(b"tEXt", b"Author\x00TestUser")
        + _png_chunk(b"IDAT", b"\x01\x02")
        + _png_chunk(b"IEND", b"")
    )
    png_clean = strip_image_metadata_bytes(png)
    assert b"tEXt" not in png_clean
    assert b"Author" not in png_clean
    assert b"IDAT" in png_clean
