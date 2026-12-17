"""Headless browser suite (Playwright + Chromium) against the real local server on 127.0.0.1.

Covers: tab navigation (desktop and phone), Lumen/Neue + light/dark toggles, receipt paste ->
stock import (idempotent), constrained weekly plan with diagnostics, store split of the shopping
list (same numbers as Python), gamification numbers (same as Python), the standalone offline HTML
(file://), and the multi-user server (login, invite, phone shopping list, per-person XP).

Every page records console errors, uncaught exceptions, CSP violations and every network request:
the negative invariants "no error" and "nothing leaves 127.0.0.1 / the file" are checked after
each test. The module is skipped when Playwright or its Chromium build is not installed.
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import threading
import urllib.parse
import urllib.request

import pytest

COBERTURA_JS = os.environ.get("COMERBEM_JS_COBERTURA")
BROWSERS = pathlib.Path("/opt/pw-browsers")
if BROWSERS.is_dir():
    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(BROWSERS))
sync_api = pytest.importorskip("playwright.sync_api")

from comerbem.conquistas import household_progress  # noqa: E402
from comerbem.contas import AccountStore  # noqa: E402
from comerbem.exporter import export_standalone_html  # noqa: E402
from comerbem.normalize import today_br  # noqa: E402
from comerbem.server import create_server  # noqa: E402
from comerbem.stores import split_request  # noqa: E402

REPO = pathlib.Path(__file__).resolve().parent.parent
RECIBO = (REPO / "tests" / "fixtures" / "recibos" / "cupom_supermercado.txt").read_text(encoding="utf-8")
TABS = ["inicio", "estoque", "plano", "compras", "precos", "metas", "escanear", "atlas", "perfil"]   # desktop top bar
PHONE_TABS = ["inicio", "estoque", "plano", "compras", "perfil"]                  # phone tab bar
DOC_TITLES = {"estoque": "Estoque", "precos": "Mercados e Custos", "plano": "Plano", "compras": "Compras",
              "metas": "Metas", "escanear": "Escanear", "atlas": "Atlas", "progresso": "Progresso", "perfil": "Você"}
TITLES = {"estoque": "Estoque", "precos": "Mercados e Custos", "plano": "Plano da semana", "compras": "Compras",
          "metas": "Metas nutricionais", "escanear": "Escaneie", "atlas": "Atlas Culinário Mundial",
          "progresso": "Seu progresso", "ajustes": "Ajustes", "perfil": "Você"}


@pytest.fixture(scope="module")
def browser():
    try:
        with sync_api.sync_playwright() as p:
            try:
                b = p.chromium.launch()
            except Exception as exc:  # browser build missing
                pytest.skip(f"Chromium para Playwright indisponível: {exc}")
            yield b
            b.close()
    except Exception as exc:  # pragma: no cover - environment without Playwright drivers
        pytest.skip(f"Playwright indisponível: {exc}")


class Watch:
    """Console errors, page errors, CSP violations and requests of one browser context."""

    def __init__(self, ctx, allowed_prefixes: tuple[str, ...]) -> None:
        self.allowed = allowed_prefixes
        self.pages: list = []
        self.cdps: list = []
        self.errors: list[str] = []
        self.external: list[str] = []
        ctx.on("request", self._request)
        ctx.on("page", self.attach)

    def attach(self, page) -> None:
        page.on("console", lambda m: self.errors.append(f"console: {m.text}") if m.type == "error" else None)
        page.on("pageerror", lambda e: self.errors.append(f"pageerror: {e}"))
        if COBERTURA_JS and page not in self.pages:  # V8 precise coverage of the app's scripts (scripts/cobertura.py)
            try:
                cdp = page.context.new_cdp_session(page)
                cdp.send("Profiler.enable")
                cdp.send("Profiler.startPreciseCoverage", {"callCount": False, "detailed": True})
                self.pages.append(page)
                self.cdps.append(cdp)
            except Exception:  # noqa: BLE001 - coverage is best effort
                pass

    def coletar(self) -> None:
        """Append this context's JS coverage to $COMERBEM_JS_COBERTURA (JSON lines). Call before closing."""
        for cdp in self.cdps:
            try:
                result = cdp.send("Profiler.takePreciseCoverage")["result"]
            except Exception:  # noqa: BLE001 - page already gone
                continue
            with open(COBERTURA_JS, "a", encoding="utf-8") as fh:
                for script in result:
                    if "/js/" in script["url"] and script["url"].endswith(".js"):
                        fh.write(json.dumps({"url": script["url"].rsplit("/js/", 1)[1], "functions": script["functions"]}) + "\n")
        self.cdps.clear()

    def _request(self, req) -> None:
        if not req.url.startswith(self.allowed):
            self.external.append(req.url)

    def check(self) -> None:
        assert self.errors == [], self.errors
        assert self.external == [], f"requests outside the app: {self.external}"


def start(server) -> str:
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{server.server_address[1]}"


def stop(server) -> None:
    server.shutdown()
    server.server_close()
    server.close_stores()


@pytest.fixture()
def app(tmp_path, browser):
    """Single-user server with the pre-loaded example + a desktop page."""
    srv = create_server(db_path=tmp_path / "ui.db", host="127.0.0.1", port=0, exemplo=True)
    base = start(srv)
    ctx = browser.new_context(viewport={"width": 1280, "height": 900}, locale="pt-BR", timezone_id="America/Sao_Paulo")
    watch = Watch(ctx, (base, "data:", "blob:"))
    page = ctx.new_page()
    watch.attach(page)
    page.goto(base + "/")
    page.wait_for_selector(".ch-principal .ch-tela")
    yield page, base, srv, watch
    watch.coletar()
    ctx.close()
    stop(srv)
    watch.check()


def goto(page, base: str, tab: str) -> None:
    page.goto(f"{base}/#/{tab}")
    page.wait_for_function("t => document.querySelector('.ch').dataset.tela === t", arg=tab)


def api_state(base: str) -> dict:
    with urllib.request.urlopen(base + "/api/state", timeout=60) as resp:
        return json.loads(resp.read())["estado"]


def css_var(page, name: str) -> str:
    return page.evaluate("n => getComputedStyle(document.querySelector('.ch')).getPropertyValue(n).trim()", name)


def no_horizontal_overflow(page) -> bool:
    return page.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth + 1")


# ---------------------------------------------------------------------------
# navigation & appearance
# ---------------------------------------------------------------------------


def test_tab_navigation_desktop_and_keyboard(app) -> None:
    page, base, _, _ = app
    for tab in TABS[1:]:
        page.click(f".ch-nav .ch-aba[data-tela='{tab}']")
        page.wait_for_function("t => document.querySelector('.ch').dataset.tela === t", arg=tab)
        assert page.get_attribute(f".ch-nav .ch-aba[data-tela='{tab}']", "aria-current") == "page"
        assert TITLES[tab] in page.inner_text(".ch-principal h1")
        assert page.title() == f"{DOC_TITLES[tab]} · comerBem"
    page.click(".ch-principal")  # keyboard shortcuts: 2 = Estoque, 3 = Plano
    page.keyboard.press("2")
    page.wait_for_function("() => document.querySelector('.ch').dataset.tela === 'estoque'")
    page.keyboard.press("3")
    page.wait_for_function("() => document.querySelector('.ch').dataset.tela === 'plano'")
    page.click(".ch-placar")  # header progress chip
    page.wait_for_function("() => document.querySelector('.ch').dataset.tela === 'progresso'")


def test_tab_navigation_on_a_phone(browser, tmp_path) -> None:
    srv = create_server(db_path=tmp_path / "m.db", host="127.0.0.1", port=0, exemplo=True)
    base = start(srv)
    ctx = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
    watch = Watch(ctx, (base, "data:", "blob:"))
    try:
        page = ctx.new_page()
        watch.attach(page)
        page.goto(base + "/")
        page.wait_for_selector(".ch-principal .ch-tela")
        assert page.is_hidden(".ch-nav") and page.is_visible(".ch-abas-baixo")
        assert [a.get_attribute("data-tela") for a in page.locator(".ch-abas-baixo .ch-aba").all()] == PHONE_TABS
        assert page.is_hidden("[data-acao='tema']") and page.is_hidden("a[href='#/ajustes'].ch-botao")  # moved to "Você"
        for tab in PHONE_TABS:
            page.tap(f".ch-abas-baixo .ch-aba[data-tela='{tab}']")
            page.wait_for_function("t => document.querySelector('.ch').dataset.tela === t", arg=tab)
            assert no_horizontal_overflow(page), tab
        # Mercados and Metas: quick actions on the home screen; Progresso: the header chip
        page.tap(".ch-abas-baixo .ch-aba[data-tela='inicio']")
        page.tap(".ch-atalhos--inicio a[href='#/precos']")
        page.wait_for_function("() => document.querySelector('.ch').dataset.tela === 'precos'")
        page.tap(".ch-placar")
        page.wait_for_function("() => document.querySelector('.ch').dataset.tela === 'progresso'")
        assert no_horizontal_overflow(page)
        assert page.get_attribute(".ch", "data-ch-efeitos") == "leve"  # touch screen: no blur/ambient by default
    finally:
        watch.coletar()
        ctx.close()
        stop(srv)
    watch.check()


def test_lumen_neue_and_light_dark_toggles(app) -> None:
    page, base, _, _ = app
    goto(page, base, "ajustes")
    assert page.get_attribute(".ch", "data-framework") == "lumen"
    lumen_accent = css_var(page, "--ch-acento")
    page.click("[data-nome='framework'][data-valor='neue']")
    assert page.get_attribute(".ch", "data-framework") == "neue"
    assert css_var(page, "--ch-acento").lower() == "#0a6f66" and lumen_accent.lower() == "#6d28d9"
    assert css_var(page, "--ch-grad") == "none"  # Neue: no gradients
    assert css_var(page, "--ch-fogo") and css_var(page, "--ch-secao")  # gamification colours come from the framework tokens
    assert page.is_visible(".ch-status")  # Neue keeps provenance visible
    # light <-> dark through the header button
    before = page.get_attribute(".ch", "data-theme")
    bg_before = css_var(page, "--ch-bg")
    page.click("[data-acao='tema']")
    assert page.get_attribute(".ch", "data-theme") != before and css_var(page, "--ch-bg") != bg_before
    # the choice survives a reload (localStorage), and every screen renders in Neue
    page.reload()
    page.wait_for_selector(".ch-principal .ch-tela")
    assert page.get_attribute(".ch", "data-framework") == "neue"
    for tab in TABS + ["progresso", "ajustes"]:
        goto(page, base, tab)
        assert page.locator(".ch-principal .ch-tela").count() == 1
    page.click("[data-acao='tema']")
    goto(page, base, "ajustes")
    page.click("[data-nome='framework'][data-valor='lumen']")
    assert page.get_attribute(".ch", "data-framework") == "lumen"


@pytest.mark.parametrize("framework", ["lumen", "neue"])
def test_no_horizontal_overflow_from_phone_to_desktop(app, framework) -> None:
    page, base, _, _ = app
    page.evaluate("f => CH.ap.definir('framework', f)", framework)
    problems = []
    for width in (360, 390, 768, 980, 1280, 1440):
        page.set_viewport_size({"width": width, "height": 800})
        for tab in TABS + ["progresso", "ajustes"]:
            goto(page, base, tab)
            if not no_horizontal_overflow(page):
                problems.append((width, tab, page.evaluate("document.documentElement.scrollWidth")))
    page.evaluate("() => CH.ap.definir('framework', 'lumen')")
    assert problems == []


# ---------------------------------------------------------------------------
# receipt paste -> stock
# ---------------------------------------------------------------------------


def test_receipt_paste_preview_and_import_is_idempotent(app) -> None:
    page, base, _, _ = app
    before = api_state(base)
    n_before = len(before["lotes"])
    goto(page, base, "estoque")
    page.click("[data-acao='colar-cupom']")
    page.fill("textarea[name=texto]", RECIBO)
    page.click("form[data-form='colar'] button[type=submit]")
    page.wait_for_selector(".ch-colar-item")
    items = page.locator(".ch-colar-item")
    assert items.count() >= 10
    assert "total confere" in page.inner_text(".ch-colar-resumo")
    button = page.locator("[data-acao='colar-importar']")
    n_import = int(re.search(r"Importar (\d+)", button.inner_text()).group(1))
    # the user un-ticks one line: it is left out of the import
    skipped = page.locator(".ch-colar-item input[data-colar-incluir]:checked").first.get_attribute("data-colar-incluir")
    page.locator(f".ch-colar-item input[data-colar-incluir='{skipped}']").uncheck()
    page.wait_for_function("n => /Importar (\\d+)/.exec(document.querySelector('[data-acao=colar-importar]').textContent)[1] == n",
                           arg=str(n_import - 1))
    button.click()
    page.wait_for_selector(".ch-aviso--ok")
    page.wait_for_function("() => !document.querySelector('.ch-veu')")
    after = api_state(base)
    new = [l for l in after["lotes"] if l["id"].startswith("rcb_")]
    assert len(after["lotes"]) == n_before + n_import - 1 == n_before + len(new)
    assert all(l["quantidade"] > 0 and l["origem"] in ("nfce", "manual") for l in new)
    assert not [l for l in new if l["id"].endswith("_" + skipped.replace(".", "_"))]  # the un-ticked line stayed out
    assert "Arroz branco" in page.inner_text(".ch-principal")
    # negative invariant: pasting the same slip again adds nothing (deterministic operation ids)
    page.click("[data-acao='colar-cupom']")
    page.fill("textarea[name=texto]", RECIBO)
    page.click("form[data-form='colar'] button[type=submit]")
    page.wait_for_selector(".ch-colar-item")
    page.locator(f".ch-colar-item input[data-colar-incluir='{skipped}']").uncheck()
    page.wait_for_function("n => /Importar (\\d+)/.exec(document.querySelector('[data-acao=colar-importar]').textContent)[1] == n",
                           arg=str(n_import - 1))
    page.click("[data-acao='colar-importar']")
    page.wait_for_function("() => !document.querySelector('.ch-veu')")
    assert len(api_state(base)["lotes"]) == len(after["lotes"])


# ---------------------------------------------------------------------------
# constrained weekly plan
# ---------------------------------------------------------------------------


def open_constraints(page) -> None:
    if page.get_attribute("details[data-restricoes]", "open") is None:
        page.click("details[data-restricoes] summary")
    page.wait_for_selector("form[data-form='restricoes']")


def generate_plan(page, base: str) -> dict:
    """Submit the constraints form and wait for the new plan to reach the server."""
    old = page.evaluate("() => (CH.loja.get().plano || {}).id || null")
    page.click("form[data-form='restricoes'] button[type=submit]")
    page.wait_for_function("id => { const p = CH.loja.get().plano; return p && p.id !== id && CH.tr.status().pendentes === 0; }",
                           arg=old, timeout=60_000)
    new_id = page.evaluate("() => CH.loja.get().plano.id")
    plan = api_state(base)["plano"]
    assert plan["id"] == new_id
    page.wait_for_selector(".ch-diagnostico")
    return plan


def test_constrained_plan_generation_and_diagnostics(app) -> None:
    page, base, _, _ = app
    goto(page, base, "plano")
    open_constraints(page)
    page.fill("input[name=orcamento]", "80")
    page.fill("input[name=proteina_dia_min]", "60")
    page.fill("input[name=sodio_dia_max]", "4000")
    page.click("[data-nome='max-rep'][data-valor='2']")
    plan = generate_plan(page, base)
    assert plan["metodo"] == "otimizado"
    assert plan["restricoes"]["orcamento"] == 80 and plan["restricoes"]["proteina_dia_min"] == 60
    assert plan["restricoes"]["sodio_dia_max"] == 4000
    assert plan["totais"]["custo_compras"] <= 80 or plan["status"] != "ok"
    cards = page.locator(".ch-refeicao")
    assert cards.count() == len([r for r in plan["refeicoes"]])
    text = page.inner_text(".ch-diagnostico")
    assert "Compras estimadas" in text and ("dentro das restrições" in text or "não couberam" in text)
    # an impossible protein floor: the plan is still shown, with the proof and suggestions
    open_constraints(page)
    page.fill("input[name=proteina_dia_min]", "400")
    plan = generate_plan(page, base)
    page.wait_for_selector(".ch-diagnostico--inviavel")
    text = page.inner_text(".ch-diagnostico")
    assert "Impossível com o catálogo atual" in text and "proteína" in text
    assert plan["status"] == "inviavel"
    # constraints are kept in the household config (server)
    assert api_state(base)["config"]["plano_restricoes"]["proteina_dia_min"] == 400


# ---------------------------------------------------------------------------
# store split of the shopping list
# ---------------------------------------------------------------------------


def shown_total(page) -> float:
    raw = page.inner_text(".ch-dividir-total b")
    return float(raw.replace("R$", "").replace(".", "").replace(",", ".").strip())


def test_store_split_matches_python_and_ticks_the_list(app) -> None:
    page, base, srv, _ = app
    goto(page, base, "compras")
    page.click("details[data-dividir] summary")
    page.click("[data-nome='dividir-lojas'][data-valor='2']")
    assert page.get_attribute("details[data-dividir]", "open") is not None  # stays open while choosing
    page.fill("form[data-form='dividir'] input[name=viagem]", "0")
    page.click("form[data-form='dividir'] button[type=submit]")
    page.wait_for_selector(".ch-dividir-loja")
    py = split_request(srv.store, {"max_lojas": 2, "custo_viagem": 0}, catalog=srv.catalog)
    assert shown_total(page) == pytest.approx(py["total"], abs=0.005)
    assert page.locator(".ch-dividir-loja").count() == len(py["lojas"]) == 2
    assert [t.split("\n")[0].strip() for t in page.locator(".ch-dividir-loja-topo b").all_inner_texts()] == [l["loja"] for l in py["lojas"]]
    # a high trip cost collapses the plan to one market (same as Python)
    page.fill("form[data-form='dividir'] input[name=viagem]", "50")
    page.click("form[data-form='dividir'] button[type=submit]")
    page.wait_for_function("() => document.querySelectorAll('.ch-dividir-loja').length === 1")
    py50 = split_request(srv.store, {"max_lojas": 2, "custo_viagem": 50}, catalog=srv.catalog)
    assert len(py50["lojas"]) == 1 and shown_total(page) == pytest.approx(py50["total"], abs=0.005)
    # ticking an item in the store list marks it bought in the household list (server)
    box = page.locator(".ch-dividir-loja input[data-compra-grupo]").first
    ids = box.get_attribute("data-compra-grupo").split(",")
    box.check()
    page.wait_for_timeout(600)
    bought = {c["id"]: c["comprado"] for c in api_state(base)["compras"]}
    assert all(bought[i] for i in ids)
    # the Mercados tab offers the same split (device-side, works offline)
    goto(page, base, "precos")
    page.click("[data-nome='precos-aba'][data-valor='dividir']")
    page.wait_for_selector(".ch-dividir--precos .ch-dividir-loja")


# ---------------------------------------------------------------------------
# gamification numbers
# ---------------------------------------------------------------------------


def test_progress_page_shows_the_same_numbers_as_python(app) -> None:
    page, base, srv, _ = app
    expected = household_progress(srv.store, today_br().isoformat())["eu"]
    goto(page, base, "progresso")
    page.wait_for_selector(".ch-conquista")
    header = page.inner_text("#ch-placar")
    assert str(expected["sequencia"]) in header
    tiles = page.inner_text(".ch-placar-tiles")
    assert f"{expected['xp']}" in tiles.replace(".", "") and f"{expected['estatisticas']['refeicoes']}" in tiles
    assert page.locator(".ch-conquista.ch-ganha").count() == expected["ganhas"] > 0
    assert page.locator(".ch-mapa i:not(.ch-vazia)").count() == 126
    # cooking a meal from the home suggestion gives +15 (meal) and +5 per item used in time
    goto(page, base, "inicio")
    xp_before = expected["xp"]
    page.click("[data-acao='cozinhar']")
    page.click("[data-acao='confirmar-cozinhar']")
    page.wait_for_function(
        "x => { const b = document.querySelector('#ch-placar .ch-placar-xp b'); return b && +b.textContent.replace(/\\./g, '') > x; }",
        arg=xp_before)
    after = household_progress(srv.store, today_br().isoformat())["eu"]
    assert after["xp"] >= xp_before + 15 and after["estatisticas"]["refeicoes"] == expected["estatisticas"]["refeicoes"] + 1


# ---------------------------------------------------------------------------
# standalone offline HTML (file://)
# ---------------------------------------------------------------------------


def test_standalone_html_works_offline_without_external_requests(browser, tmp_path) -> None:
    path = export_standalone_html(tmp_path / "comerbem-offline.html")
    html = path.read_text(encoding="utf-8")
    external = {u for u in re.findall(r"https?://[^\s\"'<>)]+", html)
                if not u.startswith(("http://127.0.0.1", "http://localhost"))}
    assert not {u for u in external if "w3.org" not in u}, sorted(external)[:10]
    ctx = browser.new_context(viewport={"width": 1280, "height": 900}, offline=True)  # no network at all
    watch = Watch(ctx, ("file://", "data:", "blob:"))
    try:
        page = ctx.new_page()
        watch.attach(page)
        page.goto(path.as_uri())
        page.wait_for_selector(".ch-principal .ch-tela")
        assert page.get_attribute(".ch", "data-mode") == "html"
        for tab in TABS + ["progresso"]:
            page.evaluate("t => { location.hash = '#/' + t; }", tab)
            page.wait_for_function("t => document.querySelector('.ch').dataset.tela === t", arg=tab)
        # the example works here too: XP from the embedded history, local store split
        page.evaluate("() => { location.hash = '#/progresso'; }")
        assert page.locator(".ch-conquista.ch-ganha").count() > 0
        page.evaluate("() => { location.hash = '#/compras'; }")
        page.click("details[data-dividir] summary")
        page.click("form[data-form='dividir'] button[type=submit]")
        page.wait_for_selector(".ch-dividir-loja")
        # simple paste reader (no server): one item per line
        page.evaluate("() => { location.hash = '#/estoque'; }")
        page.click("[data-acao='colar-cupom']")
        page.fill("textarea[name=texto]", "2 pacotes de macarrão espaguete 500g\n6 ovos\nxyzzy plim")
        page.click("form[data-form='colar'] button[type=submit]")
        page.wait_for_selector(".ch-colar-item")
        assert "modo simples" in page.inner_text(".ch-colar-resumo")
        assert page.locator(".ch-colar-item--nao_reconhecido").count() == 1
        page.click("[data-acao='colar-importar']")
        page.wait_for_function("() => !document.querySelector('.ch-veu')")
        stored = page.evaluate("() => JSON.parse(localStorage.getItem('comerbem:v3:html:estado'))")
        lots = [l for l in stored["lotes"] if l["id"].startswith("colar_")]
        assert sorted((l["ingrediente_id"], l["quantidade"]) for l in lots) == [("macarrao_espaguete", 1000), ("ovo", 6)]
        # wipe everything, then bring the example back from the home screen (device-side loader)
        page.evaluate("() => { location.hash = '#/ajustes'; }")
        page.click("[data-acao='apagar']")
        page.click("[data-acao='apagar-sim']")
        page.evaluate("() => { location.hash = '#/inicio'; }")
        page.wait_for_selector("[data-acao='exemplo']")
        assert page.evaluate("() => CH.loja.lotesAtivos().length") == 0
        page.click("[data-acao='exemplo']")
        page.wait_for_function("() => CH.loja.lotesAtivos().length >= 10")
        # plan constraints need the server: the card says so
        page.evaluate("() => { location.hash = '#/plano'; }")
        assert "só com o servidor local" in page.inner_text("details[data-restricoes] summary")
        # switching to Neue works offline too
        page.evaluate("() => { location.hash = '#/ajustes'; }")
        page.click("[data-nome='framework'][data-valor='neue']")
        assert page.get_attribute(".ch", "data-framework") == "neue"
        # offline #/escanear and #/atlas work in standalone HTML without any server
        page.evaluate("() => { location.hash = '#/escanear'; }")
        page.wait_for_selector("[data-nome='scan-modo']")
        page.click("[data-nome='scan-modo'][data-valor='exemplo']")
        page.wait_for_selector("[data-acao='amostra-scan']")
        page.click("[data-acao='amostra-scan']")
        page.wait_for_selector("#ch-scan-canvas")
        assert page.input_value("form[data-form='scan'] input[name=validade]")
        page.evaluate("() => { location.hash = '#/atlas'; }")
        page.wait_for_selector("#ch-globo-canvas")
        assert page.locator(".ch-atlas-epoca").count() == 10
        assert page.locator(".ch-atlas-prato").count() == 1
    finally:
        watch.coletar()
        ctx.close()
    watch.check()


# ---------------------------------------------------------------------------
# multi-user server: login, invite, the shopping list on a phone, per-person XP
# ---------------------------------------------------------------------------


def test_multi_user_login_invite_phone_list_and_ranking(browser, tmp_path) -> None:
    acc = AccountStore(tmp_path / "contas.db", iterations=2_000)
    srv = create_server(host="127.0.0.1", port=0, contas=acc)
    base = start(srv)
    desk = browser.new_context(viewport={"width": 1280, "height": 900})
    phone = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
    w1, w2 = Watch(desk, (base, "data:", "blob:")), Watch(phone, (base, "data:", "blob:"))
    try:
        ana = desk.new_page()
        w1.attach(ana)
        ana.goto(base + "/")
        ana.wait_for_selector(".ch-login-form")
        assert "Primeiro acesso" in ana.inner_text(".ch-login-form")
        # negative: the API refuses anonymous calls
        req = urllib.request.Request(base + "/api/state")
        with pytest.raises(urllib.error.HTTPError) as err:
            urllib.request.urlopen(req, timeout=30)
        assert err.value.code == 401
        ana.fill("[name=nome]", "Ana Lima")
        ana.fill("[name=email]", "ana@example.com")
        ana.fill("[name=senha]", "senha-boa-1")
        ana.click(".ch-login-form button[type=submit]")
        ana.wait_for_selector("#ch-conta:not([hidden])")
        assert ana.inner_text("#ch-conta") == "AL"
        assert ana.get_attribute("#ch-conta", "href") == "#/perfil"
        # Ana adds to the shopping list and invites Bruno
        goto(ana, base, "compras")
        ana.fill("form[data-form='compra'] input[name=item]", "tomate")
        ana.click(".ch-sugestoes [data-acao='escolher-ing'][data-id='tomate']")  # autocomplete
        ana.fill("form[data-form='compra'] input[name=quantidade]", "1,5")  # bare number: kg for small values
        ana.click("form[data-form='compra'] > button[aria-label='Adicionar']")
        ana.wait_for_selector(".ch-compra >> text=Tomate")
        ana.click("#ch-conta")   # "Você" page: household card with the invite button
        ana.wait_for_function("() => document.querySelector('.ch').dataset.tela === 'perfil'")
        ana.click("[data-acao='conta-convidar']")
        code = ana.inner_text(".ch-convite-codigo").strip()
        link = ana.get_attribute("[data-acao='conta-copiar']", "data-texto")
        assert re.fullmatch(r"[A-Z0-9]{4}-[A-Z0-9]{4}", code) and link.endswith("?convite=" + urllib.parse.quote(code))
        # Bruno opens the link on his phone, creates his account and sees the list
        bruno = phone.new_page()
        w2.attach(bruno)
        bruno.goto(link)
        bruno.wait_for_selector(".ch-login-form")
        assert bruno.input_value("[name=convite]") == code
        bruno.fill("[name=nome]", "Bruno Costa")
        bruno.fill("[name=email]", "bruno@example.com")
        bruno.fill("[name=senha]", "senha-boa-2")
        bruno.tap(".ch-login-form button[type=submit]")
        bruno.wait_for_selector("#ch-conta:not([hidden])")
        assert "convite" not in bruno.url
        bruno.tap(".ch-abas-baixo .ch-aba[data-tela='compras']")
        bruno.wait_for_selector(".ch-compra >> text=Tomate")
        assert "1,5 kg" in bruno.inner_text(".ch-principal") and no_horizontal_overflow(bruno)
        bruno.evaluate("() => CH.ap.definir('framework', 'neue')")  # the denser Neue header also fits the phone
        assert no_horizontal_overflow(bruno)
        bruno.evaluate("() => CH.ap.definir('framework', 'lumen')")
        # Bruno registers and cooks something: the XP is his, the household ranking shows both
        bruno.goto(base + "/#/estoque")
        bruno.tap("[data-acao='colar-cupom']")
        bruno.fill("textarea[name=texto]", "tomate 1kg\n6 ovos")
        bruno.tap("form[data-form='colar'] button[type=submit]")
        bruno.wait_for_selector(".ch-colar-item")
        bruno.tap("[data-acao='colar-importar']")
        bruno.wait_for_function("() => !document.querySelector('.ch-veu')")
        bruno.goto(base + "/#/progresso")
        bruno.wait_for_selector(".ch-ranking")
        bruno.wait_for_function("() => /Bruno Costa/.test(document.querySelector('.ch-ranking').textContent)")
        rows = bruno.locator(".ch-ranking tbody tr")
        assert rows.count() == 2
        assert "Bruno Costa" in rows.nth(0).inner_text() and "(você)" in rows.nth(0).inner_text()
        ana.goto(base + "/#/progresso")
        ana.wait_for_selector(".ch-ranking")
        assert "Progresso de Ana" in ana.inner_text(".ch-principal h1")
        assert "Cozinha em família" in ana.inner_text(".ch-conquista.ch-ganha")
        # his own daily XP goal (a separate key: Ana's goal is untouched); only the owner edits the XP rules
        bruno.tap("#ch-conta")
        bruno.wait_for_selector("[data-form='meta-xp']")
        assert bruno.is_disabled("[data-form='regras-xp'] input[name=refeicao]")
        bruno.tap("[data-acao='meta-xp-preset'][data-valor='50']")
        bruno.tap("[data-form='meta-xp'] button[type=submit]")
        bruno.wait_for_function("() => CH.tr.status().pendentes === 0")
        cfg = srv.household(srv.contas.households_of(srv.contas.user_by_email("bruno@example.com")["id"])[0])[0].state()["config"]
        bruno_id = srv.contas.user_by_email("bruno@example.com")["id"]
        assert cfg[f"gamificacao:{bruno_id}"] == {"meta_diaria": 50} and "gamificacao" not in cfg
        # password change from the account sheet (other sessions end; this one stays)
        bruno.tap("[data-acao='conta']")
        bruno.tap("summary >> text=Trocar senha")
        bruno.fill("form[data-form='senha'] input[name=atual]", "senha-boa-2")
        bruno.fill("form[data-form='senha'] input[name=nova]", "outra-senha-22")
        bruno.tap("form[data-form='senha'] button")
        bruno.wait_for_selector(".ch-aviso >> text=Senha trocada")
        assert srv.contas.authenticate("bruno@example.com", "outra-senha-22")
        # logout on the shared phone: back to the login, nothing cached for that person
        bruno.goto(base + "/#/perfil")
        bruno.wait_for_selector("[data-acao='conta-sair']")
        bruno.tap("[data-acao='conta-sair']")
        bruno.wait_for_selector(".ch-login-form")
        keys = bruno.evaluate("() => Object.keys(localStorage)")
        assert not [k for k in keys if k.endswith(":estado")], keys
        assert "comerbem:ultima-sessao" not in keys
        # the owner removes him from the household
        ana.on("dialog", lambda d: d.accept())
        ana.goto(base + "/#/perfil")
        ana.wait_for_function("() => CH.sessao.membros.length === 2")   # refreshed when the page opens
        ana.click("[data-acao='conta']")
        ana.click("[data-acao='conta-remover']")
        ana.wait_for_function("() => CH.sessao.membros.length === 1")
        assert [m["nome"] for m in srv.contas.members(srv.contas.households_of(srv.contas.user_by_email("ana@example.com")["id"])[0]["id"])] == ["Ana Lima"]
    finally:
        w1.coletar()
        w2.coletar()
        desk.close()
        phone.close()
        stop(srv)
    w1.check()
    w2.check()


# ---------------------------------------------------------------------------
# "Você": goals and XP are editable
# ---------------------------------------------------------------------------


def test_profile_edits_daily_xp_goal_xp_rules_and_nutrition_goals(app) -> None:
    page, base, srv, _ = app
    goto(page, base, "perfil")
    assert "Você" in page.inner_text(".ch-principal h1")
    # daily goal: stepper + save -> household config; the numbers follow (Python computes the same)
    page.click("[data-acao='meta-xp-passo'][data-passo='5']")
    page.click("[data-acao='meta-xp-passo'][data-passo='5']")
    assert page.input_value("[data-form='meta-xp'] input[name=meta]") == "30"
    page.click("[data-form='meta-xp'] button[type=submit]")
    page.wait_for_function("() => CH.tr.status().pendentes === 0 && CH.progresso.dados().eu.meta_diaria === 30")
    assert api_state(base)["config"]["gamificacao"]["meta_diaria"] == 30
    # XP rules: a cooked meal is now worth 40 XP; the whole history is recounted on both sides
    before = household_progress(srv.store, today_br().isoformat())["eu"]
    page.fill("[data-form='regras-xp'] input[name=refeicao]", "40")
    page.click("[data-form='regras-xp'] button[type=submit]")
    page.wait_for_function("() => CH.tr.status().pendentes === 0")
    after = household_progress(srv.store, today_br().isoformat())["eu"]
    assert after["xp"] == before["xp"] + 25 * before["estatisticas"]["refeicoes"]
    assert after["regras"]["xp"]["refeicao"] == 40 and after["meta_diaria"] == 30
    page.wait_for_function("x => +document.querySelector('#ch-placar .ch-placar-xp b').textContent.replace(/\\./g, '') === x", arg=after["xp"])
    page.wait_for_selector("[data-acao='regras-padrao']")
    assert page.locator("[data-acao='regras-padrao']").count() == 1
    # invalid values are refused, nothing is saved
    page.fill("[data-form='regras-xp'] input[name=entrada]", "-3")
    page.click("[data-form='regras-xp'] button[type=submit]")
    page.wait_for_selector(".ch-aviso--erro")
    assert api_state(base)["config"]["gamificacao"]["xp"]["entrada"] == 2
    page.click("[data-acao='regras-padrao']")
    page.wait_for_function("() => CH.perfil.regras().xp.refeicao === 15")
    # nutrition goals are edited on the same page
    page.click("[data-nome='preset-metas'][data-valor='mais_proteina']")
    page.click("form[data-form='metas'] button[type=submit]")
    page.wait_for_function("() => CH.tr.status().pendentes === 0")
    assert api_state(base)["config"]["metas"]["proteina"]["min"] == 90


# ---------------------------------------------------------------------------
# installable web app: manifest, service worker, offline reopen, sync back
# ---------------------------------------------------------------------------


def test_installable_webapp_reopens_offline_and_syncs_back(browser, tmp_path) -> None:
    srv = create_server(db_path=tmp_path / "pwa.db", host="127.0.0.1", port=0, exemplo=True)
    base = start(srv)
    ctx = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True,
                              service_workers="allow")
    watch = Watch(ctx, (base, "data:", "blob:"))
    try:
        page = ctx.new_page()
        watch.attach(page)
        page.goto(base + "/")
        page.wait_for_selector(".ch-principal .ch-tela")
        manifest = page.evaluate("() => fetch('manifest.webmanifest').then(r => r.json())")
        assert manifest["display"] == "standalone" and manifest["start_url"].startswith("./")
        for icon in manifest["icons"]:
            assert page.evaluate("u => fetch(u).then(r => r.ok && r.headers.get('content-type'))", icon["src"]) == "image/png"
        assert page.evaluate("() => navigator.serviceWorker.ready.then(r => !!r.active)")
        page.reload()   # now controlled by the worker: shell + catalog get cached
        page.wait_for_selector(".ch-principal .ch-tela")
        page.wait_for_function("() => !!navigator.serviceWorker.controller")
        page.wait_for_function("() => caches.keys().then(k => k.some(n => n.startsWith('comerbem-shell-')) && k.includes('comerbem-catalogo'))")
        n_lots = page.evaluate("() => CH.loja.lotesAtivos().length")
        # offline: the app reopens from the cache with the last state, and queues a change
        ctx.set_offline(True)
        page.reload()
        page.wait_for_selector(".ch-principal .ch-tela")
        assert page.evaluate("() => CH.offline === true && CH.loja.lotesAtivos().length") == n_lots
        page.wait_for_selector(".ch-aviso >> text=Sem conexão")
        page.evaluate("""() => CH.tr.op('compras.salvar', {item: {id: 'offline-1', ingrediente_id: 'tomate', descricao: 'Tomate',
            quantidade: 1000, unidade: 'g', origem: 'manual'}})""")
        page.wait_for_function("() => CH.tr.status().pendentes === 1")
        assert "offline-1" not in {c["id"] for c in api_state(base)["compras"]}
        # back online: the queued change reaches the server
        ctx.set_offline(False)
        page.evaluate("() => window.dispatchEvent(new Event('online'))")
        page.wait_for_function("() => CH.tr.status().pendentes === 0", timeout=30_000)
        assert "offline-1" in {c["id"] for c in api_state(base)["compras"]}
    finally:
        watch.coletar()
        ctx.close()
        stop(srv)
    # the offline reload logs failed requests to the server; nothing else may go wrong
    watch.errors = [e for e in watch.errors if "ERR_INTERNET_DISCONNECTED" not in e and "Failed to fetch" not in e
                    and "Servidor indisponível" not in e]
    watch.check()


# ---------------------------------------------------------------------------
# integration: the whole app mounted under a prefix of a host program (WSGI)
# ---------------------------------------------------------------------------


def test_app_mounted_under_a_prefix_of_a_host_program(browser, tmp_path) -> None:
    from socketserver import ThreadingMixIn
    from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server

    from comerbem.integracao import criar_wsgi

    comerbem_app = criar_wsgi(db=tmp_path / "host.db")

    def host(environ, start_response):   # the "main program": owns "/", mounts comerBem at /comerbem
        path = environ.get("PATH_INFO", "")
        if path == "/comerbem" or path.startswith("/comerbem/"):
            environ = {**environ, "SCRIPT_NAME": "/comerbem", "PATH_INFO": path[len("/comerbem"):]}
            return comerbem_app(environ, start_response)
        start_response("200 OK", [("Content-Type", "text/plain")])
        return [b"programa principal"]

    class Quiet(WSGIRequestHandler):
        def log_message(self, *args):
            pass

    class ThreadedWSGI(ThreadingMixIn, WSGIServer):
        daemon_threads = True
        request_queue_size = 64

    httpd = make_server("127.0.0.1", 0, host, server_class=ThreadedWSGI, handler_class=Quiet)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    ctx = browser.new_context(viewport={"width": 1280, "height": 900})
    watch = Watch(ctx, (base + "/comerbem", "data:", "blob:"))   # only the mounted app (incl. the redirect)
    try:
        page = ctx.new_page()
        watch.attach(page)
        page.goto(base + "/comerbem")   # redirected to /comerbem/ (relative URLs)
        page.wait_for_selector(".ch-principal .ch-tela")
        assert page.url.startswith(base + "/comerbem/")
        page.evaluate("() => { location.hash = '#/estoque'; }")
        page.click("[data-acao='colar-cupom']")
        page.fill("textarea[name=texto]", "arroz 5kg\nleite 6x1L")
        page.click("form[data-form='colar'] button[type=submit]")
        page.wait_for_selector(".ch-colar-item")
        page.click("[data-acao='colar-importar']")
        page.wait_for_function("() => !document.querySelector('.ch-veu') && CH.tr.status().pendentes === 0")
        with urllib.request.urlopen(base + "/comerbem/api/state", timeout=30) as resp:
            ids = {l["ingrediente_id"] for l in json.loads(resp.read())["estado"]["lotes"]}
        assert {"arroz_branco", "leite_uht"} <= ids
    finally:
        watch.coletar()
        ctx.close()
        httpd.shutdown()
        comerbem_app.close()
    watch.check()


# ---------------------------------------------------------------------------
# everyday stock actions on a phone, Mercados tabs, command bar
# ---------------------------------------------------------------------------


def lot_by(base: str, ing: str) -> dict | None:
    return next((l for l in api_state(base)["lotes"] if l["ingrediente_id"] == ing and l["status"] == "ativo" and not l["excluido"]), None)


def test_stock_actions_on_a_phone(browser, tmp_path) -> None:
    srv = create_server(db_path=tmp_path / "lotes.db", host="127.0.0.1", port=0)
    base = start(srv)
    ctx = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
    watch = Watch(ctx, (base, "data:", "blob:"))
    try:
        page = ctx.new_page()
        watch.attach(page)
        page.goto(base + "/#/estoque")
        page.wait_for_selector(".ch-principal .ch-tela")
        def synced() -> None:   # the sheet closed and the server has every operation
            page.wait_for_function("() => !document.querySelector('.ch-veu') && CH.tr.status().pendentes === 0")
            page.wait_for_timeout(150)

        # add an item with the form (autocomplete, quantity in kg, price in BRL format)
        page.tap("[data-acao='novo-lote']")
        page.fill("form[data-form='lote'] input[name=item]", "aipim")
        page.tap(".ch-sugestoes [data-acao='escolher-ing']")
        page.fill("form[data-form='lote'] input[name=quantidade]", "1,5")
        page.select_option("form[data-form='lote'] select[name=unidade]", "kg")
        page.fill("form[data-form='lote'] input[name=preco]", "7,90")
        page.tap("form[data-form='lote'] button.ch-botao--primario")
        synced()
        lot = next(l for l in api_state(base)["lotes"] if l["origem"] == "manual")
        ing = lot["ingrediente_id"]
        assert lot["quantidade"] == 1500 and lot["preco_total"] == 7.9
        # used part of it, opened it, froze it, then the rest went bad
        page.tap(f"[data-acao='lote'][data-id='{lot['id']}']")
        page.tap("[data-acao='usei']:not([data-tudo])")
        page.fill("form[data-form='usei'] input[name=q]", "500")
        page.tap("form[data-form='usei'] button")
        synced()
        assert lot_by(base, ing)["quantidade"] == 1000
        page.tap(f"[data-acao='lote'][data-id='{lot['id']}']")
        page.tap("[data-acao='abri']")
        synced()
        assert lot_by(base, ing)["aberto_em"]
        page.tap(f"[data-acao='lote'][data-id='{lot['id']}']")
        page.tap("[data-acao='mover']")
        synced()
        assert lot_by(base, ing)["local"] == "freezer"
        page.tap("[data-acao='filtro-local'][data-valor='freezer']")
        assert page.locator(".ch-item").count() == 1
        page.fill("#ch-busca-estoque", "zzz")
        assert "Nada encontrado" in page.inner_text("#ch-grupos")
        page.fill("#ch-busca-estoque", "")
        page.tap(f"[data-acao='lote'][data-id='{lot['id']}']")
        page.tap("[data-acao='editar-lote']")
        page.fill("form[data-form='lote'] input[name=quantidade]", "900")
        page.tap("form[data-form='lote'] button.ch-botao--primario")
        synced()
        assert lot_by(base, ing)["quantidade"] == 900
        page.tap(f"[data-acao='lote'][data-id='{lot['id']}']")
        page.tap("[data-acao='descartar']")
        page.tap("[data-acao='descartar-motivo'][data-motivo='estragou']")
        synced()
        assert lot_by(base, ing) is None
        movs = [m["tipo"] for m in srv.store.activity_state()["movimentos"]]
        assert movs == ["entrada", "consumo", "descarte"]
        # cooking from the suggestion; shopping list: add, tick, bought -> stock
        page.tap(".ch-abas-baixo .ch-aba[data-tela='compras']")
        page.fill("form[data-form='compra'] input[name=item]", "tomate")
        page.tap(".ch-sugestoes [data-acao='escolher-ing'][data-id='tomate']")
        page.fill("form[data-form='compra'] input[name=quantidade]", "500 g")
        page.tap("form[data-form='compra'] > button[aria-label^='Adicionar']")
        page.wait_for_selector(".ch-compra >> text=Tomate")
        assert "500 g" in page.inner_text(".ch-principal")
        page.tap("input[data-compra]")
        page.tap("[data-acao='comprados-estoque']")
        synced()
        assert lot_by(base, "tomate")["quantidade"] == 500
        assert no_horizontal_overflow(page)
    finally:
        watch.coletar()
        ctx.close()
        stop(srv)
    watch.check()


def test_mercados_tabs_and_typing_keeps_the_keyboard_open(app) -> None:
    page, base, _, _ = app
    goto(page, base, "precos")
    assert page.locator(".ch-loja-card").count() == 4 and "mais barato" in page.inner_text(".ch-comparacao-grid")
    page.click("[data-nome='precos-aba'][data-valor='unitario']")
    page.fill("#ch-preco-busca", "leite")
    page.click("#ch-preco-sugestoes [data-acao='preco-ing']")
    assert page.locator(".ch-tabela tbody tr").count() >= 3 and "melhor" in page.inner_text(".ch-tabela")
    page.fill("#ch-pack-txt", "")
    page.type("#ch-pack-txt", "6x1L")   # each keystroke updates the result without re-rendering the page
    page.fill("#ch-pack-preco", "29,40")
    assert page.evaluate("() => document.activeElement && document.activeElement.id") == "ch-pack-preco"
    assert "R$ 4,90 / L" in page.inner_text("#ch-pack-res")
    page.click("[data-nome='precos-aba'][data-valor='refeicoes']")
    page.select_option("#ch-custo-rec", "nhoque_ao_sugo")
    page.fill("#ch-custo-porc", "4")
    page.dispatch_event("#ch-custo-porc", "change")
    assert "total (4 porções)" in page.inner_text(".ch-principal")
    page.click("[data-nome='precos-aba'][data-valor='dividir']")
    page.click("[data-nome='dividir-fonte'][data-valor='cesta']")
    page.click("[data-nome='precos-dividir-lojas'][data-valor='1']")
    assert page.locator(".ch-dividir--precos .ch-dividir-loja").count() == 1


def test_command_bar_and_shortcuts(app) -> None:
    page, base, _, _ = app
    page.click(".ch-principal")
    page.keyboard.press("Control+k")
    page.wait_for_selector("#ch-cmd-q")
    page.keyboard.type("compras")
    page.keyboard.press("Enter")
    page.wait_for_function("() => document.querySelector('.ch').dataset.tela === 'compras'")
    page.keyboard.press("/")
    page.keyboard.type("tomate")
    page.wait_for_selector("#ch-cmd-lista >> text=Adicionar Tomate")
    page.keyboard.press("ArrowDown")
    page.keyboard.press("ArrowUp")
    page.click("#ch-cmd-lista >> text=Adicionar Tomate")
    page.wait_for_function("() => CH.loja.get().compras.some((c) => c.ingrediente_id === 'tomate' && c.origem === 'manual' && !c.quantidade)")
    page.keyboard.press("?")
    page.wait_for_selector(".ch-atalhos")
    assert "Início, Estoque, Plano, Compras, Mercados, Metas, Você, Escanear, Atlas" in page.inner_text(".ch-folha")
    page.keyboard.press("Escape")
    page.keyboard.press("t")   # theme shortcut
    assert page.get_attribute(".ch", "data-theme") == "dark"
    page.keyboard.press("n")   # new item
    page.wait_for_selector("form[data-form='lote']")


def test_escanear_synthetic_sample_and_save_lot(app) -> None:
    page, base, _, _ = app
    goto(page, base, "escanear")
    page.click("[data-nome='scan-modo'][data-valor='exemplo']")
    page.wait_for_selector("[data-acao='amostra-scan'][data-sample='molho_dotmatrix_foil']")
    page.click("[data-acao='amostra-scan'][data-sample='molho_dotmatrix_foil']")
    page.wait_for_selector("form[data-form='scan']")
    assert "Sem EXIF/GPS" in page.inner_text(".ch-scan-visao")
    assert page.input_value("form[data-form='scan'] input[name=validade]") == "2027-03-19"
    assert page.input_value("form[data-form='scan'] input[name=ingrediente_id]") == "molho_tomate"
    assert page.locator(".ch-scan-receitas .ch-scan-rcard").count() >= 1
    before_count = len(api_state(base)["lotes"])
    page.click("form[data-form='scan'] button[type=submit]")
    page.wait_for_function(
        "n => CH.loja.get().lotes.length > n",
        arg=before_count,
    )
    assert any(l["origem"] == "scan_rotulo" and l["validade"] == "2027-03-19" for l in api_state(base)["lotes"])


def test_atlas_globe_epochs_rescue_and_compras(app) -> None:
    page, base, _, _ = app
    goto(page, base, "atlas")
    page.wait_for_selector("#ch-globo-canvas")
    assert page.locator(".ch-atlas-epoca").count() == 10  # "Todas (9)" + 9 epochs
    page.click("[data-acao='atlas-preset'][data-preset='africa300k']")
    page.wait_for_function("() => /East African Rift|Jebel Irhoud|Klasies|Blombos|Qesem/i.test(document.querySelector('#ch-atlas-inspetor').textContent)")
    page.click("[data-acao='atlas-epoca'][data-epoca='']")
    page.click("[data-acao='atlas-latam']")
    assert page.locator(".ch-atlas-resgate-card").count() >= 1
    page.click("[data-acao='atlas-linhagem'][data-lin='new_world']")
    page.click("[data-acao='atlas-porcao'][data-delta='1']")
    page.click("[data-nome='atlas-unidade'][data-valor='both']")
    assert page.locator(".ch-atlas-tabela thead th").count() == 5
    page.select_option("[data-atlas-cmp='a']", "tupi-guarani-costa")
    page.select_option("[data-atlas-cmp='b']", "colonial-bahia-reconcavo")
    assert page.locator(".ch-atlas-cmp-col").count() == 2
    assert no_horizontal_overflow(page)
