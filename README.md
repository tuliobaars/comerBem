# comerBem Engine

**English** · [Português (BR)](README.pt-BR.md)

> Renamed from **comerHoje** in v2.0. Legacy `python3 -m comerhoje` commands, `comerhoje.db` files, `COMERHOJE_*` variables, and saved browser data continue working seamlessly.

**Run a zero-waste, budget-smart household kitchen — 100% offline in pure Python 3.11+ (stdlib + `sqlite3`) with zero external dependencies.**

`comerBem` tracks pantry stock down to the individual lot and effective expiry date, imports Brazilian supermarket receipts and free-text pantry notes, plans weekly meals under budget and macro constraints, splits shopping lists across stores for maximum savings, and ships with a shared vanilla web UI (**Lumen** & **Neue** themes, light/dark, installable phone PWA, plus single-file offline HTML export) and a catalog of **4,288 ingredients** and **280 recipes**.

## Quick start

One command, nothing to install:

```bash
python3 -m comerbem quickstart
```

1. Creates `comerbem.db` with a pre-loaded example household (stock lots, nutrition goals, shopping list, weekly plan, and a month of cooking history — loaded only into an empty database).
2. Prints a terminal tour (cheapest store, recipe cost + macros, optimized weekly plan).
3. Exports `comerbem-offline.html`, a single-file app that runs with no server.
4. Launches the web app at <http://127.0.0.1:8080> (add `--lang en` or `export COMERBEM_LANG=en` for English CLI/API output).

---

## Pantry lots, expiry alerts & receipt import

Every package tracks `min(printed_or_estimated, opened_on + days_after_opening)` inside an idempotent SQLite operation log. Paste a Brazilian supermarket receipt (NFC-e text/HTML, weighed items, multipacks) or free pantry notes (*"leite 3x1L (val 20/11)"*) via **Estoque → Colar cupom** or `parse-receipt`, preview matches, and import without duplicates.

| | |
|---|---|
| ![Home & expiring alerts](docs/screenshots/01-home-pantry.jpg)<br>**Home dashboard, expiring alerts & weekly goal progress** | ![Pantry lots & expiry](docs/screenshots/02-view-2.jpg)<br>**Lot-level pantry inventory & effective expiry** |

---

## Weekly meal plan, nutrition goals & progress

Set per-person daily goals in **Metas** (energy, protein, carbs, fat, fiber, sugar, saturated fat, sodium, cholesterol) and run the **deterministic local-search optimizer** under weekly budget and macro constraints — minimizing missing purchases and expiring waste while printing **impossibility proofs and concrete fixes** when constraints conflict. Real kitchen actions earn XP, streaks, and 15 achievements in **Progresso**.

![Weekly meal plan](docs/screenshots/03-view-3.jpg)

---

## How it works

![comerBem architecture diagram](docs/images/architecture.svg)

- **Zero dependencies:** Pure Python 3.11+ stdlib + `sqlite3` on the backend; zero-CDN vanilla HTML/CSS/JS on the frontend with strict CSP and lossless JPEG/PNG EXIF stripping.
- **Engine + UI parity:** The exact multi-store split and gamification progress engines run identically in Python and JavaScript (tested for parity), so both features work offline in `comerbem-offline.html`.
- **Embeddable:** Use via CLI (`--json`), Python facade (`ComerBem`), WSGI mount (`criar_wsgi`), or HTTP API with delegated proxy headers.

---

## Shopping lists & exact multi-store splitting

Normalize prices to canonical `R$/kg`, `R$/L`, and `R$/un`, compare baskets across stores, and run the **exact multi-store splitter** (`--max-lojas`, `--custo-viagem`) to generate aisle-grouped sub-lists showing exact savings vs. shopping at a single store.

| | |
|---|---|
| ![Shopping list](docs/screenshots/04-view-4.jpg)<br>**Shared shopping list grouped by section** | ![Store price comparison](docs/screenshots/05-markets.jpg)<br>**Multi-store comparison & exact basket splitting** |

---

## Installable phone PWA, multi-user households & dark mode

Run `serve` on your home network (with optional `--contas` for multi-user logins, invites, and per-household SQLite files) and **Add to Home Screen** on iOS or Android. A service worker caches the app shell and compact ~210 KB gzipped columnar catalog, queuing offline edits until reconnected, with both **Lumen** and **Neue** styles in light and dark modes.

![Dark mode](docs/screenshots/06-dark-mode.jpg)

---

## Essential commands

```bash
python3 -m comerbem stock                                               # active lots & effective expiry
python3 -m comerbem parse-receipt cupom.txt --importar                  # parse & import receipt/pantry text
python3 -m comerbem plan --orcamento 120 --proteina-min 70              # constrained weekly meal optimizer
python3 -m comerbem meal-cost nhoque_ao_sugo --porcoes 2                # per-serving cost + macros
python3 -m comerbem compare --split --max-lojas 2 --custo-viagem 6      # exact multi-store basket split
python3 -m comerbem split-list --max-lojas 3                            # split saved shopping list
python3 -m comerbem serve --contas contas.db --host 0.0.0.0 --port 8080 # multi-user household server
python3 -m comerbem export-html -o comerbem-offline.html                # single-file offline web app
```

## Documentation & tests

- **[CLI, Optimizer & API Reference](docs/CLI_AND_OPTIMIZER.md)** — Full CLI flags, optimizer mechanics & infeasibility proofs, receipt parser, multi-user security, PWA HTTPS setup, host/WSGI integration, catalog maintenance (`catalogo`), health-authority profiles (`saude`), and project layout.
- **[Versão em Português (BR)](README.pt-BR.md)**

```bash
python3 -m pytest -q           # full Python, JS parity & Playwright UI suite
python3 scripts/verificar.py   # CLI smoke checks + negative invariants
python3 scripts/cobertura.py   # Python + V8 JS coverage report
```

## License

MIT — see [LICENSE](LICENSE).
