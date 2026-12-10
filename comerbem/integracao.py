"""Integration surface for a host program (e.g. the main "Zeal" application).

Four ways to plug comerBem into another program, from tightest to loosest:

1. **Python facade** — ``ComerBem(db)``: the main flows as plain methods returning JSON-ready dicts::

       from comerbem.integracao import ComerBem
       cb = ComerBem("casa.db")
       cb.importar_texto(cupom)                               # receipt/pantry text -> stock (idempotent)
       cb.planejar_semana(restricoes={"orcamento": 120, "proteina_dia_min": 60})
       cb.dividir_compras(max_lojas=2, custo_viagem=6)         # per-store lists + savings

2. **WSGI mount** — ``criar_wsgi(...)`` returns a WSGI application (web UI + JSON API) that any WSGI
   server/framework can mount under a prefix, e.g. ``/comerbem/`` (all UI URLs are relative).
   The host keeps its own login: pass ``autenticar`` (a function from the request to an
   ``Identity``), or ``identidade_por_cabecalho(segredo)`` when a reverse proxy injects headers.
   ``ao_aplicar(op, identity)`` is called after every new operation (e.g. to mirror XP).

3. **HTTP JSON API** — ``python3 -m comerbem serve`` (or the WSGI app) + ``GET /api/manifest``
   (machine-readable list of endpoints, operations and queries).

4. **CLI with ``--json``** — for hosts in other languages.
"""

from __future__ import annotations

import hmac
import pathlib
import uuid
from typing import Any, Callable

from comerbem.app import ComerBemApp, Identity, Request, manifest
from comerbem.meals import load_catalog, plan_request
from comerbem.normalize import effective_expiry, today_br
from comerbem.storage import MemoryStore, SQLiteStore, apply_op_once, state_for_client

__all__ = ["ComerBem", "criar_wsgi", "identidade_por_cabecalho", "Identity", "Request", "manifest"]


class ComerBem:
    """One household, as a Python object. Every method returns plain dicts/lists (JSON-ready)."""

    def __init__(self, db: str | pathlib.Path | None = "comerbem.db", store: Any | None = None) -> None:
        self.store = store if store is not None else (MemoryStore() if db is None else SQLiteStore(db))
        self.catalog = load_catalog()

    def close(self) -> None:
        self.store.close()

    def __enter__(self) -> "ComerBem":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    # --- state ---
    def estado(self) -> dict[str, Any]:
        return state_for_client(self.store)

    def estoque(self) -> list[dict[str, Any]]:
        """Active lots with the ingredient name and effective expiry (FEFO order)."""
        ing = {g["id"]: g for g in self.catalog["ingredientes"]}
        out = []
        for lot in self.store.state()["lotes"]:
            if lot.get("status") != "ativo" or int(lot.get("excluido") or 0) or float(lot.get("quantidade") or 0) <= 0:
                continue
            g = ing.get(lot["ingrediente_id"], {"nome": lot["ingrediente_id"], "unidade_base": "un"})
            out.append({"id": lot["id"], "ingrediente_id": lot["ingrediente_id"], "nome": g["nome"],
                        "quantidade": float(lot["quantidade"]), "unidade": g["unidade_base"], "local": lot.get("local"),
                        "validade_efetiva": effective_expiry(lot, g) if "validade_padrao_dias" in g else lot.get("validade")})
        return sorted(out, key=lambda l: (l["validade_efetiva"] or "9999", l["nome"]))

    def aplicar(self, operacao: dict[str, Any], usuario: str | None = None) -> bool:
        """Apply one operation of the contract (idempotent by id). Returns False if already applied."""
        return apply_op_once(self.store, operacao, usuario_id=usuario)

    # --- the three main flows ---
    def analisar_texto(self, texto: str, **opcoes: Any) -> dict[str, Any]:
        """Preview a receipt or pantry note (nothing is written). Options as in receipts.preview_receipt."""
        from comerbem.receipts import preview_receipt

        return preview_receipt(self.store, texto, catalog=self.catalog, **opcoes)

    def importar_texto(self, texto: str, usuario: str | None = None, **opcoes: Any) -> dict[str, Any]:
        """Parse and import matched items into stock (idempotent: the same text imports once)."""
        from comerbem.receipts import import_receipt_text

        return import_receipt_text(self.store, texto, catalog=self.catalog, usuario_id=usuario, **opcoes)

    def planejar_semana(self, pessoas: int = 2, restricoes: dict[str, Any] | None = None, salvar: bool = False,
                        **opcoes: Any) -> dict[str, Any]:
        """Weekly plan. With ``restricoes`` (budget, per-day/per-week nutrient limits...) the optimizer runs;
        an infeasible request still returns the closest plan with ``status: "inviavel"`` and the reasons
        (``violacoes``, ``diagnostico.comprovado``, ``diagnostico.sugestoes``)."""
        body = {"pessoas": pessoas, "restricoes": restricoes if restricoes is not None else {}, **opcoes}
        plano = plan_request(self.store, body, catalog=self.catalog)
        if salvar:
            from comerbem.exemplo import saved_plan
            from comerbem.meals import build_default_week_slots

            slots = opcoes.get("slots") or build_default_week_slots(opcoes.get("hoje") or today_br().isoformat())
            apply_op_once(self.store, {"id": f"integracao:plano:{uuid.uuid4().hex}",
                                       "op": "plano.salvar", "t": f"{today_br().isoformat()}T12:00:00Z",
                                       "args": {"plano": saved_plan(plano, slots, pessoas)}})
        return plano

    def dividir_compras(self, max_lojas: int = 2, custo_viagem: float = 0.0,
                        itens: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        """Cheapest split of the shopping list (or ``itens``) across at most ``max_lojas`` stores, with
        per-store sub-lists by section and the savings vs. the best single store."""
        from comerbem.stores import split_request

        body: dict[str, Any] = {"max_lojas": max_lojas, "custo_viagem": custo_viagem}
        if itens is not None:
            body["itens"] = itens
        return split_request(self.store, body, catalog=self.catalog)

    def progresso(self, hoje: str | None = None) -> dict[str, Any]:
        from comerbem.conquistas import household_progress

        return household_progress(self.store, hoje or today_br().isoformat())["eu"]


def identidade_por_cabecalho(segredo: str, prefixo: str = "X-Zeal-") -> Callable[[Request], Identity | None]:
    """Trust identity headers set by a reverse proxy (the host program), guarded by a shared secret.

    Expects ``<prefixo>Token`` (== segredo), ``<prefixo>Usuario-Id``, ``<prefixo>Usuario-Nome``,
    ``<prefixo>Casa-Id`` and optionally ``<prefixo>Casa-Nome`` / ``<prefixo>Papel``. The proxy must strip
    these headers from client requests; the secret stops them from being forged anyway.
    """
    if not segredo or len(segredo) < 16:
        raise ValueError("use um segredo com pelo menos 16 caracteres")

    def autenticar(req: Request) -> Identity | None:
        h = lambda nome: (req.headers.get(prefixo + nome) or "").strip()  # noqa: E731
        if not hmac.compare_digest(h("Token").encode(), segredo.encode()):
            return None
        uid, cid = h("Usuario-Id"), h("Casa-Id")
        if not uid or not cid or not all(c.isalnum() or c in "-_" for c in uid + cid) or len(uid + cid) > 128:
            return None
        return Identity(usuario={"id": uid, "nome": h("Usuario-Nome") or uid},
                        casa={"id": cid, "nome": h("Casa-Nome") or "Casa"}, papel=h("Papel") or "membro")

    return autenticar


def criar_wsgi(
    db: str | pathlib.Path | None = None,
    contas: Any | None = None,
    autenticar: Callable[[Request], Identity | None] | None = None,
    ao_aplicar: Callable[[dict[str, Any], Identity | None], None] | None = None,
    pasta_casas: str | pathlib.Path = "casas",
    web_dir: pathlib.Path | None = None,
) -> ComerBemApp:
    """A WSGI application (``app(environ, start_response)``) with the web UI and the JSON API.

    * ``db``: single household (no login) — or
    * ``contas``: comerbem.contas.AccountStore (comerBem's own login), or
    * ``autenticar``: the host's identity; each ``Identity.casa["id"]`` gets ``<pasta_casas>/<id>.db``.
    """
    pasta = pathlib.Path(pasta_casas)
    store = SQLiteStore(db) if db is not None and contas is None and autenticar is None else None
    return ComerBemApp(store=store, contas=contas, autenticar=autenticar, ao_aplicar=ao_aplicar, web_dir=web_dir,
                       abrir_casa=lambda casa: SQLiteStore(pasta / f"{casa['id']}.db"))
