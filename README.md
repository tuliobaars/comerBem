# comerBem Engine

**English** · [Português (BR)](README.pt-BR.md)

> Renamed from **comerHoje** in v2.0. The old `python3 -m comerhoje` command, `comerhoje.db` files, `COMERHOJE_*` variables, and browser data keep working.

A **100% offline, pure Python 3.11+ (stdlib + `sqlite3`)** household kitchen engine: lot-level stock and expiry tracking, unit-price normalization, multi-store basket comparison, receipt/pantry text import, FEFO and budget/macro-constrained weekly meal planning, and meal costing. It ships with a preserved vanilla HTML/CSS/JS frontend (`web/`), a catalog of 4,288 ingredients and 280 recipes, and a pre-loaded example household.

## Preview

| | | |
|---|---|---|
| ![Home & expiring alerts](docs/screenshots/01-home-pantry.jpg)<br>**Home & expiring alerts** | ![Pantry lots & expiry](docs/screenshots/02-view-2.jpg)<br>**Pantry lots & expiry** | ![Weekly meal plan](docs/screenshots/03-view-3.jpg)<br>**Weekly meal plan** |
| ![Shopping list](docs/screenshots/04-view-4.jpg)<br>**Shopping list** | ![Store price comparison](docs/screenshots/05-markets.jpg)<br>**Store comparison** | ![Dark mode](docs/screenshots/06-dark-mode.jpg)<br>**Dark mode** |

## Quick Start

One command, no dependencies to install:

```bash
python3 -m comerbem quickstart
```

It runs these steps:

1. Creates `comerbem.db` and loads the **pre-loaded example**: a household with stock (including variants such as frozen fish fillets), nutrition goals, a shopping list, an optimized weekly plan, and a month of cooking history (so **Progresso** has streaks and achievements to show). It is loaded only into an empty database and never again after you clear everything (*Apagar tudo*), so running quickstart again is safe.
2. Prints a tour: cheapest store for a default basket, cost and macros for a recipe, and an optimized weekly plan.
3. Writes `comerbem-offline.html`, a single-file app that works without any server.
4. Serves the app at <http://127.0.0.1:8080>. Stop it with `Ctrl+C` and reopen it later with `python3 -m comerbem serve`.

Useful flags: `--sem-servidor` (prepare only, don't serve), `--abrir` (open the browser), `--port 8081`, and `--lang en` (English output).

## Language (English / Português)

Human-readable output is available in Brazilian Portuguese (default) and English:

```bash
python3 -m comerbem --lang en quickstart  # per command
export COMERBEM_LANG=en                        # for the whole shell session
```

HTTP API requests accept `"idioma": "en"`. Only messages meant for people are translated (reports, warnings, plan diagnostics); JSON keys, ids, and status codes stay the same in both languages. The web UI is currently Portuguese-only.

## Common Tasks

Each command works on `comerbem.db` by default (change it with `--db path.db`) and accepts `--json` for machine-readable output.

```bash
python3 -m comerbem stock                                 # active lots with effective expiry
python3 -m comerbem compare                               # default basket across 4 stores
python3 -m comerbem meal-cost nhoque_ao_sugo --porcoes 2  # cost per serving + macros
python3 -m comerbem plan                                  # greedy FEFO weekly plan (v1)
python3 -m comerbem export-html -o comerbem-offline.html  # standalone offline app
python3 -m comerbem serve --port 8080                     # local web server (example on a fresh db)
python3 -m comerbem serve --sem-exemplo                   # start empty instead
python3 -m comerbem export-html --vazio                   # offline app without the example
```

### Nutrition goals, dish badges, and weekly progress (web app)

Open **Metas** in the navigation (or `#/metas`):

- **Goals.** Set per-person daily goals for the planned meals: energy, protein, carbs, fat, fiber, sugar, saturated fat, sodium, and cholesterol. Start from a preset (Equilibrado, Mais proteína, Leve). Goals marked **“usar no plano”** constrain the weekly plan when the local server runs; the rest only drive badges and progress.
- **Dish cards.** The plan, the home suggestion, and the goals page show each dish per person (a *mistura* includes rice and beans), with kcal, protein, carbs, and fat bars against one meal's share of the goal.
  - Positive badges: **Rico em proteína**, **Rico em fibras**, **Carboidrato de qualidade** (carbs:fiber ≤ 10:1).
  - Negative badges: **Muito sal**, **Muito açúcar**, **Muita gordura saturada**, **Colesterol alto**, and others. Hover a badge to see the numbers.
- **Dashboard.** The home screen's **Metas da semana** card shows the current plan's weekly total for each goal against goal × days.
- **Goals page.** Shows the 24 dishes that best match your goals first; **Ver todos** lists all of them. When a health profile is applied (see below), the page names it and adds **Alto em …** badges, which compare the dish per 100 g with the profile's limit. The dish weight is approximate: raw ingredient weights, with rice, beans, and pasta counted as cooked.

Nutrition values are approximate (a synthetic table with TACO/USDA-like figures). They are useful for comparing dishes, not for clinical use. In the standalone HTML (no server), plans are made on the device and do not use the goals.

### Budget- & macro-constrained weekly plan

Passing any constraint switches `plan` to the optimizer. Nutrition limits are **per person** and count the planned meals only:

```bash
python3 -m comerbem plan --orcamento 120 --kcal-min 1200 --kcal-max 1900 --proteina-min 70
python3 -m comerbem plan --proteina-semana-min 600 --gordura-semana-max 350 --max-repeticoes 2
python3 -m comerbem plan --otimizar --objetivo custo --dias 5 --refeicoes almoco,jantar --json
```

- **Meals.** A `prato_unico` is a meal on its own. A `mistura` is served with `--acompanhamentos` (default `arroz_branco,feijao_carioca`; pass `''` for none).
- **Constraints.** Hard rules are never broken: `--max-repeticoes` (default 2), no back-to-back repeats (`--permitir-seguidas` turns that off), and `--max-livres` free slots. The rest are soft targets: budget (estimated purchases of ingredients missing from stock) and daily/weekly min/max for `kcal`, `proteina`, `carbo`, `gordura`, `fibra`, `acucar`, `gordura-sat`, `sodio`, and `colesterol` (e.g. `--sodio-max 2000`, `--fibra-semana-min 120`).
- **Objective.** After all constraints, the optimizer minimizes purchases plus the value of stock that would expire unused, minus a FEFO urgency bonus (`--peso-urgencia`). `--objetivo custo` minimizes purchases only. Ingredients without a store offer are priced from household price history or the category median and flagged as estimates.
- **Search.** Deterministic local search (multi-start greedy → coordinate descent, swaps, same-day pair moves → seeded iterated local search), with no solver dependency. On small horizons the test suite checks it against exhaustive search.
- **Infeasibility.** `status: "inviavel"` lists every violated constraint. It also proves impossibility when relaxation bounds allow ("the best meals add up to at most 128 g protein/day"), and suggests fixes ("raise the budget to ~R$ 96.71", "raise max_repeticoes to 2"). The CLI exits with code `3` when no plan meets the constraints.
- **HTTP.** `POST /api/plan/weekly` with `{"pessoas": 2, "restricoes": {"orcamento": 120, "proteina_dia_min": 70}, "idioma": "en"}`. Without `restricoes` it returns the v1 greedy plan, so existing callers keep working. Dispatcher query: `plano.otimizar`.

### Receipt & pantry text import

```bash
python3 -m comerbem parse-receipt cupom.txt             # preview only, writes nothing
python3 -m comerbem parse-receipt cupom.txt --importar  # add to stock (idempotent)
python3 -m comerbem parse-receipt --texto "carne 1kg" --ajustes '{"1": {"ingrediente_id": "patinho"}}' --importar --aprender
```

- **Input.** Accepts supermarket slips (numbered item lines, weighed items, NFC-e text or HTML) and free pantry notes (`2 pacotes de macarrão 500g`, `leite 3x1L (val 20/11)`, `Freezer:` sections). It handles multipacks, Brazilian decimals, discounts, cancelled items, and expiry hints. The item sum is checked against the printed total.
- **Review.** Every line gets a status (`pronto`, `revisar`, `incerto`, `nao_reconhecido`, …) and alternatives. Corrections (`ajustes`) are applied before import, and `--aprender` turns them into learned synonyms.
- **HTTP.** `POST /api/receipts/parse` and `POST /api/receipts/import` with `{"texto": "...", "ajustes": {...}, "simular": false}`. Dispatcher queries: `recibo.analisar` and `recibo.importar`.
- **Web app.** **Estoque → Colar cupom** opens a sheet: paste the slip or the list, check the preview (status per line, choose another ingredient, untick lines), then import. With the server, the lines are read by this parser. The operation ids are deterministic, so pasting the same slip twice adds nothing. The standalone HTML has no server, so it falls back to a much simpler one-item-per-line reader and labels it "modo simples".

### Splitting the shopping list across stores

```bash
python3 -m comerbem compare --split --max-lojas 2 --custo-viagem 6   # default basket
python3 -m comerbem split-list --max-lojas 3                         # your saved shopping list
python3 -m comerbem split-list --item arroz_branco:5:kg --item tomate:1:kg --json
```

This finds the cheapest way to buy everything from at most `--max-lojas` stores. It checks every combination of stores exactly, so the answer is optimal for the offers it knows about. Each trip costs `--custo-viagem`, so a high trip cost collapses the plan to a single store. Sub-lists are grouped by store section (Hortifrúti, Açougue, Mercearia, …), and the report shows the savings against the best single store. Over HTTP, use `POST /api/stores/split` with `{"max_lojas": 2, "custo_viagem": 6}` (or `"itens": [...]`); the dispatcher query is `lojas.dividir`. In the web app, open **Compras → Dividir a lista entre mercados** or **Mercados → Dividir compra**. The web app computes the split on the device with a JavaScript port of the same algorithm. The test suite checks that the port gives identical results to the Python version on random baskets, so the split also works in the standalone HTML. In the store, tick items off in each store's sub-list: they are marked as bought in the shared list.

The store prices are **synthetic examples** until you record real ones.

### Plan constraints and diagnostics (web app)

**Plano → Restrições do plano** sets a weekly budget, min/max energy, minimum protein and maximum sodium per person per day, how often a dish may repeat, and whether to minimize cost or use up stock first. Goals marked "usar no plano" in **Metas** are added as well, and a value typed here wins over them. The server optimizer runs on **Gerar com restrições**, and a **Diagnóstico do plano** card then shows:

- estimated purchases, stock used, and the value that will expire unused;
- the limits that were not met;
- proofs of impossibility when the catalog cannot meet a limit (e.g. "the best meals add up to at most 199 g of protein per day");
- suggestions.

The standalone HTML has no optimizer, so the card explains that its plan only uses up what expires first.

### Accounts for several people (phones on the home network)

```bash
python3 -m comerbem serve --contas contas.db --host 0.0.0.0 --port 8080
python3 -m comerbem contas --contas contas.db listar
python3 -m comerbem contas --contas contas.db convite ana@exemplo.com
python3 -m comerbem contas --contas contas.db senha bruno@exemplo.com
```

- **First account.** With `--contas`, every page asks for a login. The first account creates the household. If `comerbem.db` (`--db`) already exists, it becomes that household's database, so nothing is lost.
- **Invites.** The owner invites people from the **Você** page (**Convidar**). This creates a one-use code that is valid for 7 days, plus a link to open on the other phone. By default new accounts need an invite; `--registro aberto` lets anyone create their own household.
- **Data.** Each household has its own SQLite file (`casas/<id>.db`), with the same operations and schema as the single-user database. The server records who applied each operation.
- **Security.**
  - Passwords use PBKDF2-SHA256 (600,000 iterations).
  - The session cookie is random, `HttpOnly` and `SameSite=Lax`; only its hash is stored.
  - Writes must be JSON, and requests from another origin are refused.
  - After 5 wrong passwords, the login is locked for 15 minutes.
  - Pages are sent with a strict Content-Security-Policy.
- **Limits (plan for them before deploying):**
  - This is the Python standard-library HTTP server. It is fine on a home network, but it has not been hardened for the open internet.
  - On plain HTTP, anyone on the same Wi-Fi can read passwords and data. Put it behind an HTTPS reverse proxy and use `--cookie-segura` if it leaves your home.
  - There is no e-mail verification or e-mail reset: use `contas senha`.
  - A phone needs to reach the server. If the connection drops while the app is open, changes are queued and sent when it comes back, but reopening the app needs the server (there is no offline install/service worker yet).
  - Without `--contas`, binding to a non-local address prints a warning, because then anyone on the network can read and change the data.

### Progress, streaks and achievements

**Progresso** (the flame/XP chip in the header) turns the household's real actions into points (default values; they are editable, see below):

| Action | XP |
| --- | --- |
| cook a meal (plan **Feito** or **Vou fazer**) | +15 |
| use an item before it expires | +5 |
| register an item in stock | +2 (up to 10 per day) |

- **Daily goal and streaks.** The daily goal is 20 XP. A streak counts consecutive days on goal; today only counts once it is reached.
- **Levels and achievements.** There are 6 levels (Aprendiz … Lenda da cozinha) and 15 achievements, such as "Salvou a tempo", "Semana sem desperdício" and "Cozinha em família". Discards give no points but are counted, so waste stays visible.
- **Page contents.** Stat tiles, today's ring and the week, an 18-week activity map, XP for the last 14 days, and the achievement grid with the date each was earned.
- **Several people.** With accounts, each person sees their own numbers and the household ranks its members by XP this week.
- **Where the numbers come from.** Everything is derived from the append-only stock movement log, so history never changes afterwards; **Apagar tudo** resets it. The Python (`conquistas.py`) and JavaScript versions are tested to give identical results.
- **Example.** The pre-loaded example includes a month of history, so the page is not empty.
- **Editable (page "Você").** Everyone sets their own **daily XP goal** (a stepper with 10/20/30/50 presets; with accounts it is personal, stored under `gamificacao:<user>`). The **points per action** (meal, item used in time, item registered, daily cap) are household rules (config `gamificacao`): only the owner edits them with accounts, and the whole history is recounted with the new values. The **nutrition goals** editor is on the same page.

### Phone web app (install, offline, performance)

The same `serve` is an installable web app: open it on the phone and use **Add to Home Screen**.

- **Layout.** A bottom tab bar with 5 tabs (Início · Estoque · Plano · Compras · Você) within thumb reach. Mercados and Metas are quick actions on Início; Progresso is the header chip. All tap targets are at least 44 px, there is no double-tap zoom delay, and safe areas (notch, home bar) are respected.
- **Offline.** A service worker (`web/sw.js`) caches the app shell and the catalog, so the app reopens without a connection, showing the last state saved on the phone. Changes made offline are queued and sent when the server is reachable again.
  - Browsers only allow service workers on **HTTPS or localhost**. On plain `http://192.168…` the app works online but cannot be installed for offline use. Use `serve --cert cert.pem --chave key.pem` (e.g. with a [mkcert]-style local certificate the phone trusts) or an HTTPS reverse proxy.
- **Light on data and battery.**
  - The catalog and offers (4 MB of JSON in the old format) travel once per version as a compact columnar payload: about 210 KB gzipped, with ETag and `immutable` caching.
  - The bootstrap only carries the household state, and every response is gzip-compressed.
  - Effects are **light by default on touch screens**: no glass blur, ambient light or looping animation (Ajustes → Efeitos).
  - Screens avoid re-rendering while you type, long lists are trimmed, and nutrition and lot computations are memoized.

[mkcert]: https://github.com/FiloSottile/mkcert

### Integrating with a host program (e.g. the main "Zeal" app)

comerBem can live inside another program in four ways. All of them are covered by tests.

```python
from comerbem.integracao import ComerBem, criar_wsgi, identidade_por_cabecalho

with ComerBem("casa.db") as cb:                       # 1. Python API (JSON-ready dicts)
    cb.importar_texto(texto_do_cupom)                  #    receipt/pantry text -> stock (idempotent)
    cb.planejar_semana(restricoes={"orcamento": 120, "proteina_dia_min": 60})  # or status "inviavel" + why
    cb.dividir_compras(max_lojas=2, custo_viagem=6)    #    per-store lists + savings vs one store

app = criar_wsgi(autenticar=identidade_por_cabecalho(SEGREDO),   # 2. WSGI app: UI + API under /comerbem/
                 ao_aplicar=lambda op, quem: ...)                 #    hook after every new operation
```

1. **Python API.** `ComerBem` wraps one household: `importar_texto`, `analisar_texto`, `planejar_semana`, `dividir_compras`, `estoque`, `progresso`, `aplicar`.
2. **WSGI mount.** `criar_wsgi(...)` returns a standard WSGI application. Mount it under any prefix (all URLs in the web app are relative). The host keeps its own login:
   - `autenticar=` any function from the request to an `Identity` (user + household), or
   - `identidade_por_cabecalho(segredo)`, which trusts `X-Zeal-Usuario-Id`, `X-Zeal-Casa-Id`, … headers set by a reverse proxy when `X-Zeal-Token` matches the secret.
   Each household gets its own SQLite file. `ao_aplicar(op, identity)` lets the host mirror events, for example to award its own XP.
3. **HTTP + JSON.** Use `python3 -m comerbem serve --identidade-cabecalho SEGREDO` behind the host's proxy, or the plain API. `GET /api/manifest` lists the endpoints, operations and queries.
4. **CLI** with `--json`, for hosts written in other languages.

I don't know the Zeal program's stack, so these are generic hooks; tell me how Zeal is built (Python/WSGI, another language, a proxy…) and the adapter can be made specific.

### Catalog: size, provenance, and adding items

The catalog has 4,288 ingredients and 280 recipes. 212 ingredients and 23 recipes are the hand-written core (`origem=nucleo`). The rest (`origem=ampliado`) comes from `scripts/gerar_catalogo_ampliado.py`, which is deterministic: running it again reproduces the same files byte for byte. The generated part is curated food families plus rule-based variants that exist in Brazilian supermarkets (frozen, organic, light, …), together with synthetic offers for the 4 example stores. Keep these limits in mind:

- Nutrition for generated items is a **family-level approximation** (`fonte_nutricional=perfil_familia_aproximado`), not measured data. Prices are synthetic too.
- A variant such as *Filé de corvina congelado* points to its base item (`equivale_a`), so its stock counts for recipes and plans.
- Fuzzy matching (one typo allowed) helps with messy receipts but can pick a neighbour on very short names. The receipt parser turns it off for multi-word lines.

To add a name the app does not recognize:

```bash
python3 -m comerbem catalogo adicionar "Tucumã em conserva"       # asks questions, then saves
python3 -m comerbem catalogo adicionar-receita minha_receita.txt  # 1st line: Nome | tipo | porções
python3 -m comerbem catalogo verificar                            # consistency check
```

The tool first checks whether the name already exists. If it is the **same food** as a similar item, it is saved as a synonym. If it is a **variant**, it is created and linked to the base item. Otherwise it is a new item. **Classification is always asked** (category, base unit, storage, shelf life, days after opening, staple, synonyms, optional nutrition), with suggestions taken from similar items. New rows are written with `origem=manual`, which the generator never touches. Use `--dados DIR` to edit a copy of the data folder.

### Health-authority profiles (goals from official publications)

```bash
python3 -m comerbem saude listar
python3 -m comerbem saude mostrar oms_adultos --fracao 0,6        # preview the goals it would set
python3 -m comerbem saude novo ms_guia --nome "Guia X" --autoridade "Ministério da Saúde"
python3 -m comerbem saude validar
python3 -m comerbem saude verificar ms_guia --por "Nome de quem conferiu"
python3 -m comerbem saude aplicar ms_guia --peso 70
```

A profile is a JSON file in `comerbem/data/perfis_saude/` (start from `_modelo.json`). It lists the publications, and each value cites one of them. Values can be absolute, a % of energy, or g per kg of body weight. It can also set **"alto em" limits per 100 g** for badges. `aplicar` converts whole-day values into goals for the planned meals using `--fracao` (default 0.6, roughly lunch plus dinner, which is an assumption you can change). It keeps your other goals and writes `metas`, `selos_100g`, and `perfil_saude` to the database.

**Governance:** a profile can only be applied after a person has checked every value against the cited publications, filled in the links, and run `verificar`. `--permitir-nao-verificado` exists for testing only. The two profiles shipped (`oms_adultos`, `anvisa_rotulagem_frontal`) are **unverified drafts transcribed from memory without internet access**. Check them against the current official texts before relying on them.

## Features

- **Lot-level expiry & kitchen operations (`storage.py`)**
  - Effective expiry is `min(printed_or_estimated, opened_on + days_after_opening)`.
  - Idempotent transactional operation log over SQLite (WAL, FK constraints) or an in-memory store.
  - Three-way sync merge with FNV-1a hashing, and a lossless JPEG/PNG metadata stripper.
- **Label, code & unit normalization (`normalize.py`)**
  - Brazilian label dates with anchor classification and multi-reading voting.
  - EAN/GTIN validation, scale barcodes, NFC-e keys and HTML, unit conversions, and multipack sizes.
- **Pricing & stores (`pricing.py`, `stores.py`)**
  - Canonical `R$/kg`, `R$/L`, `R$/un` prices with unit-value ranking.
  - Basket comparison across 4 synthetic stores (`Mercado Norte`, `Super Centro`, `Atacado Sul`, `Feira Exemplo`).
  - Exact store-splitting optimizer (max stores, trip cost, section-grouped sub-lists).
- **Receipts (`receipts.py`)**: the PT-BR slip and pantry parser described above.
- **Meals (`meals.py`)**
  - Catalog: 4,288 ingredients (212 core), 280 recipes (23 core), 29 units, 82 conversions, and 9 nutrients per item (approximate).
  - Greedy FEFO planner, the constrained weekly optimizer, and per-serving costing with macros.
- **Catalog maintenance (`catalogo.py`)**, **pre-loaded example (`exemplo.py`)**, and **health profiles (`saude.py`)**.
- **Accounts (`contas.py`)** and **gamification (`conquistas.py`)**: multi-user households, invites, per-person XP, streaks and achievements.
- **Language (`i18n.py`)**: PT-BR / English message catalog for CLI and API output.
- **Frontend (`web/`)**
  - Vanilla HTML/CSS/JS with **Lumen** and **Neue** design tokens and zero external requests (strict CSP, no inline scripts).
  - Exports to a single-file offline HTML app (`exporter.py`).

## Development

```bash
python3 -m pip install pytest
python3 -m pytest -q
python3 scripts/verificar.py   # CLI smoke checks + negative invariants, in a temporary folder
python3 scripts/cobertura.py   # full suite once + Python line coverage + JavaScript (V8) coverage
```

- `tests/test_ui_playwright.py` drives Chromium headlessly against the real server on `127.0.0.1`. It covers tab navigation on desktop and phone, Lumen/Neue and light/dark, receipt paste → stock, the constrained plan, the store split, progress, the standalone HTML via `file://` with networking off, and login/invite/phone list in multi-user mode.
- Every page in that suite also fails the test on console errors, uncaught exceptions, or any request that leaves the app.
- The suite needs `pip install playwright` plus a Chromium build (`python3 -m playwright install chromium`). It is skipped when they are missing.
- Node is used (without a browser) for the JS/Python parity tests.
- `tests/test_tamanho_repo.py` keeps the repository under 50 MB, with no file over 10 MB (the generated offline HTML included).
- `scripts/gerar_icones.py` re-renders the app icons from the logo (dev only).

## Project Layout

```text
comerbem-engine/
├── comerbem/           Pure Python 3.11+ package (stdlib + sqlite3 only)
│   ├── data/            CSV catalog, synthetic offers, perfis_saude/ & SQLite schema.sql
│   ├── models.py        Typed domain dataclasses (incl. PlanConstraints)
│   ├── normalize.py     Text, dates, EAN/scale/NFC-e, pack sizes & units
│   ├── pricing.py       Canonical unit-price normalization & unit-value ranking
│   ├── stores.py        Multi-store basket comparison & cheapest-store ranking
│   ├── meals.py         Catalog, matching, FEFO planner, constrained optimizer, costing & macros
│   ├── receipts.py      PT-BR receipt & pantry free-text parser → previewable lote.salvar ops
│   ├── catalogo.py      Catalog maintenance (catalogo adicionar / adicionar-receita / verificar)
│   ├── exemplo.py       Pre-loaded example household
│   ├── contas.py        Accounts, households, sessions & invites (serve --contas)
│   ├── conquistas.py    XP, daily goal, streaks, levels & achievements
│   ├── saude.py         Health-authority profiles → goals and "alto em" limits
│   ├── i18n.py          PT-BR / English messages (--lang, COMERBEM_LANG, "idioma")
│   ├── storage.py       MemoryStore, SQLiteStore, ops, 3-way sync & EXIF stripper
│   ├── fixtures.py      100% synthetic offline stores, offers, pantry & JPEG generator
│   ├── exporter.py      Standalone offline HTML, CSV & JSON exporters
│   ├── app.py           Web app core: one request handler for the API + UI (also a WSGI app)
│   ├── integracao.py    Host-program integration: Python facade, WSGI mount, delegated identity
│   ├── server.py        Local stdlib HTTP(S) server around app.py
│   └── cli.py           Command-line interface (quickstart, plan, parse-receipt, …)
├── scripts/             gerar_catalogo_ampliado.py (catalog generator), verificar.py (smoke + invariants)
├── web/                 Vanilla HTML/CSS/JS web app (Lumen + Neue tokens, local fonts, manifest, sw.js, icons)
├── tests/               Pytest suite + sanitized golden JSON/HTML/receipt fixtures
├── pyproject.toml
├── LICENSE
├── README.md            English
└── README.pt-BR.md      Português (BR)
```

## License

MIT — see [LICENSE](LICENSE).
