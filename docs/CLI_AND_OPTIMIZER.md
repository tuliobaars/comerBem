# comerBem CLI, Optimizer & API Reference

Complete reference for the `comerBem` command-line interface, budget/macro meal optimizer, receipt parser, multi-store splitter, multi-user accounts, PWA offline setup, host integration, catalog maintenance, health-authority profiles, and project layout.

## Language (English / Português)

Human-readable output supports Brazilian Portuguese (default) and English:

```bash
python3 -m comerbem --lang en quickstart   # per command
export COMERBEM_LANG=en                    # whole shell session
```

HTTP API requests accept `"idioma": "en"`. Only human-readable strings are translated (reports, warnings, plan diagnostics); JSON keys, IDs, and status codes stay identical. The web UI is currently Portuguese-only.

## Common CLI commands

Every command uses `comerbem.db` by default (override with `--db path.db`) and supports `--json` for machine-readable output:

```bash
python3 -m comerbem quickstart                             # full setup + tour + offline HTML + server
python3 -m comerbem stock                                  # active lots with effective expiry
python3 -m comerbem compare                                # default basket across 4 stores
python3 -m comerbem meal-cost nhoque_ao_sugo --porcoes 2   # cost per serving + macros
python3 -m comerbem plan                                   # greedy FEFO weekly plan (v1)
python3 -m comerbem scan-label --listar-exemplos               # list 14 synthetic label fixtures
python3 -m comerbem scan-label --exemplo molho_dotmatrix_foil --json
python3 -m comerbem atlas epochs --json                      # 9 logarithmic epochs (-300000..2026)
python3 -m comerbem atlas rescue --latam --json              # match expiring pantry to Brazil/LatAm dishes
python3 -m comerbem export-html -o comerbem-offline.html   # standalone offline app
python3 -m comerbem serve --port 8080                      # local web server (loads example on empty db)
python3 -m comerbem serve --sem-exemplo                    # start with an empty household
python3 -m comerbem export-html --vazio                    # offline app without example data
```

Useful `quickstart` flags: `--sem-servidor` (prepare without serving), `--abrir` (open browser), `--port 8081`, `--lang en`.

## Budget- & macro-constrained weekly optimizer

Passing any constraint switches `plan` from the v1 greedy FEFO planner to the v2 optimizer. Nutrition limits are **per person** and count planned meals only:

```bash
python3 -m comerbem plan --orcamento 120 --kcal-min 1200 --kcal-max 1900 --proteina-min 70
python3 -m comerbem plan --proteina-semana-min 600 --gordura-semana-max 350 --max-repeticoes 2
python3 -m comerbem plan --otimizar --objetivo custo --dias 5 --refeicoes almoco,jantar --json
```

- **Meals:** A `prato_unico` is a standalone meal; a `mistura` pairs with `--acompanhamentos` (default `arroz_branco,feijao_carioca`; pass `''` for none).
- **Hard constraints:** Never broken — `--max-repeticoes` (default 2), no back-to-back repeats (`--permitir-seguidas` disables), and `--max-livres` free slots.
- **Soft targets:** Weekly budget (estimated purchases missing from stock) and daily/weekly min/max for `kcal`, `proteina`, `carbo`, `gordura`, `fibra`, `acucar`, `gordura-sat`, `sodio`, and `colesterol` (e.g. `--sodio-max 2000`, `--fibra-semana-min 120`).
- **Objective:** Minimizes missing-ingredient purchases plus the value of stock that would expire unused, minus a FEFO urgency bonus (`--peso-urgencia`). `--objetivo custo` minimizes purchases only. Items without a store offer fall back to household price history or category median (flagged as estimates).
- **Algorithm:** Deterministic local search with zero solver dependencies (multi-start greedy → coordinate descent, swaps, same-day pair moves → seeded iterated local search), verified against exhaustive search on small horizons in tests.
- **Infeasibility & proofs:** `status: "inviavel"` lists every violated constraint, proves impossibility via relaxation bounds when applicable (*"the best meals add up to at most 128 g protein/day"*), and suggests concrete fixes (*"raise the budget to ~R$ 96.71"*). Exits with code `3`.
- **HTTP / dispatcher:** `POST /api/plan/weekly` with `{"pessoas": 2, "restricoes": {"orcamento": 120, "proteina_dia_min": 70}, "idioma": "en"}` (omitting `restricoes` returns v1 greedy). Dispatcher op: `plano.otimizar`.

## Receipt & pantry text import

```bash
python3 -m comerbem parse-receipt cupom.txt                # preview only
python3 -m comerbem parse-receipt cupom.txt --importar     # idempotent stock import
python3 -m comerbem parse-receipt --texto "carne 1kg" --ajustes '{"1": {"ingrediente_id": "patinho"}}' --importar --aprender
```

- **Input formats:** Supermarket slips (numbered lines, weighed items, NFC-e text or HTML) and free pantry notes (`2 pacotes de macarrão 500g`, `leite 3x1L (val 20/11)`, `Freezer:` headings). Handles multipacks, Brazilian decimals, discounts, cancelled items, expiry hints, and checks the item sum against the printed total.
- **Review & learning:** Every line gets a status (`pronto`, `revisar`, `incerto`, `nao_reconhecido`, …) and candidate matches. Passing `--aprender` saves user corrections (`ajustes`) as learned synonyms.
- **HTTP / web:** `POST /api/receipts/parse` and `POST /api/receipts/import` (`recibo.analisar` / `recibo.importar`). In the web UI (**Estoque → Colar cupom**), operation IDs are deterministic so pasting the same receipt twice adds nothing; standalone HTML falls back to a simpler one-item-per-line mode (*"modo simples"*).

## Classical label & expiry vision (`#/escanear` / `scan-label`)

```bash
python3 -m comerbem scan-label rotulo.png --hoje 2026-11-11 --json
python3 -m comerbem scan-label --exemplo panceta_balanca_termica --roi 0.05,0.5,0.9,0.45 --json
python3 -m comerbem scan-label foto.jpg --strip-out limpa.jpg
```

- **Zero external vision engines:** Pure Python 3.11+ stdlib (`comerbem/vision.py`) + HTML5 Canvas (`web/js/foto.js`, `web/js/escanear.js`) implementing EXIF/GPS inspection and removal, separable greyscale dot-matrix erosion, Otsu & Sauvola adaptive binarization, scale-tag text parsing, interactive ROI cropping, and projection-profile + 12x16 bitmap/4x4 zoning + hole/crossing template matching (`decode_ean_scanlines` is scaffolded via `BARCODE_SCANNER_PLACEHOLDER` in `v0.6.0`).
- **HTTP API:** `GET /api/vision/samples` (lists or loads the 14 synthetic fixtures from `comerbem/vision_fixtures.py`) and `POST /api/vision/scan` (`{imagem_base64, today, modo, roi}`).

## World Cuisine Atlas (`#/atlas` / `atlas`)

```bash
python3 -m comerbem atlas pins --latam --epoch precolumbian-medieval
python3 -m comerbem atlas tune --lat -22.9 --lon -43.2 --limit 5
python3 -m comerbem atlas rescue --latam --json
python3 -m comerbem atlas substitute garum --modern --max-hops 3 --json
python3 -m comerbem atlas scale tupi-guarani-moqueca-folha --servings 6
python3 -m comerbem atlas compare tupi-guarani-costa colonial-bahia-reconcavo
python3 -m comerbem atlas validate
```

- **Deep-time corpus (`comerbem/data/atlas/`):** **9 logarithmic epochs** (300,000 BCE – 2026 CE), **45 geographic pins** (11 Brazil, 13 Latin America, 6 Asia, 5 Africa, 5 Europe, 5 Middle East), **66 Public Domain / archaeobotanical dishes**, **291 ingredients** with Columbian Exchange lineage (`284` mapped to `comerbem_id`), **151 substitution edges** (Dijkstra/BFS multi-hop bridge with `HOP_FIDELITY_DECAY = 0.96`), and **126 Natural Earth coastline rings**.
- **HTTP API:** `GET /api/atlas/bootstrap`, `GET /api/atlas/tune`, `GET /api/atlas/rescue`, `GET /api/atlas/compare`, `POST /api/atlas/substitute`, `POST /api/atlas/scale`. All engines are mirrored in `web/js/globo.js` and `web/js/atlas.js` and embedded into `comerbem-offline.html`.

## Splitting shopping lists across stores

```bash
python3 -m comerbem compare --split --max-lojas 2 --custo-viagem 6   # default basket
python3 -m comerbem split-list --max-lojas 3                         # saved shopping list
python3 -m comerbem split-list --item arroz_branco:5:kg --item tomate:1:kg --json
```

Evaluates every store subset up to `--max-lojas` exactly, factoring in `--custo-viagem` per store visit, grouping sub-lists by section (*Hortifrúti, Açougue, Mercearia, …*), and reporting savings vs. the best single store.

- **HTTP / dispatcher:** `POST /api/stores/split` with `{"max_lojas": 2, "custo_viagem": 6}` (or `"itens": [...]`); dispatcher op: `lojas.dividir`.
- **Offline parity:** The web app runs a JavaScript port tested for identical output against Python on random baskets, so splitting also works inside the standalone HTML.
- Note: Included store prices (`Mercado Norte`, `Super Centro`, `Atacado Sul`, `Feira Exemplo`) are **synthetic examples** until you record real offers.

## Nutrition goals, badges & gamification

- **Nutrition goals (`#/metas`):** Set per-person daily goals for energy, protein, carbs, fat, fiber, sugar, saturated fat, sodium, and cholesterol (presets: *Equilibrado*, *Mais proteína*, *Leve*). Goals marked *"usar no plano"* constrain the server optimizer; all others drive dish badges (*Rico em proteína*, *Rico em fibras*, *Carboidrato de qualidade*, *Muito sal*, *Muito açúcar*, etc.) and the **Metas da semana** dashboard card. Nutrition figures are approximate (synthetic TACO/USDA-like table, for everyday household comparison only).
- **Progress & XP (`conquistas.py`):** Derived from the append-only stock movement log (identical results in Python and JS):
  - Cook a meal (**Feito** / **Vou fazer**): `+15 XP`
  - Use an item before expiry: `+5 XP`
  - Register a stock item: `+2 XP` (up to 10/day)
  - Default daily goal: `20 XP` (editable per person on **Você**; action XP rules editable by household owner), 6 levels (*Aprendiz … Lenda da cozinha*), 15 achievements, 18-week activity map, and weekly household leaderboard when accounts are enabled.

## Multi-user accounts & home network

```bash
python3 -m comerbem serve --contas contas.db --host 0.0.0.0 --port 8080
python3 -m comerbem contas --contas contas.db listar
python3 -m comerbem contas --contas contas.db convite ana@example.com
python3 -m comerbem contas --contas contas.db senha bruno@example.com
```

- **Households & invites:** With `--contas`, the first account creates the household (adopting an existing `comerbem.db` automatically). Owners invite members from **Você → Convidar** via one-use 7-day codes/links (`--registro aberto` allows open household creation). Each household gets its own SQLite file (`casas/<id>.db`).
- **Security:** PBKDF2-SHA256 (600,000 iterations), hashed random `HttpOnly` `SameSite=Lax` cookies, same-origin JSON writes, 15-minute lockout after 5 failed passwords, strict CSP.
- **Deployment limits:** Uses Python's stdlib HTTP server (ideal for LAN; place behind an HTTPS reverse proxy with `--cookie-segura` for internet exposure). No email password reset (use `contas senha`). Without `--contas`, binding non-locally warns because anyone on the network can edit data.

## Phone PWA & offline mode

Open `serve` on a phone and choose **Add to Home Screen**:

- 5-tab bottom bar (*Início · Estoque · Plano · Compras · Você*), ≥ 44 px tap targets, safe-area insets, touch-light visual effects by default.
- Service worker (`web/sw.js`) caches the app shell and compact columnar catalog (~210 KB gzipped with `ETag` + `immutable`, down from 4 MB JSON), queuing offline writes until reconnected.
- Service workers require **HTTPS or localhost**; on a LAN IP use `serve --cert cert.pem --chave key.pem` (e.g. via [mkcert](https://github.com/FiloSottile/mkcert)) or an HTTPS reverse proxy.

## Integrating with a host program

Four tested integration surfaces (`comerbem/integracao.py`):

```python
from comerbem.integracao import ComerBem, criar_wsgi, identidade_por_cabecalho

with ComerBem("casa.db") as cb:
    cb.importar_texto(receipt_text)
    cb.planejar_semana(restricoes={"orcamento": 120, "proteina_dia_min": 60})
    cb.dividir_compras(max_lojas=2, custo_viagem=6)

app = criar_wsgi(
    autenticar=identidade_por_cabecalho(SECRET),
    ao_aplicar=lambda op, who: ...,
)
```

1. **Python API (`ComerBem`):** `importar_texto`, `analisar_texto`, `planejar_semana`, `dividir_compras`, `estoque`, `progresso`, `aplicar`.
2. **WSGI mount (`criar_wsgi`):** Mount under any URL prefix (all UI links are relative) with custom `autenticar=` or `identidade_por_cabecalho(secret)` (`X-Zeal-Usuario-Id`, `X-Zeal-Casa-Id`, `X-Zeal-Token`) and `ao_aplicar` event hooks.
3. **HTTP + JSON:** `serve --identidade-cabecalho SECRET`, plus `GET /api/manifest` listing all endpoints, ops, and queries.
4. **CLI `--json`:** For non-Python host applications.

## Catalog maintenance & health profiles

The catalog contains **4,288 ingredients** (212 hand-curated core + deterministic rule-based Brazilian supermarket variants from `scripts/gerar_catalogo_ampliado.py`) and **280 recipes** (23 core). Generated variants link to base items (`equivale_a`) and use approximate family-level nutrition.

```bash
python3 -m comerbem catalogo adicionar "Tucumã em conserva"
python3 -m comerbem catalogo adicionar-receita minha_receita.txt
python3 -m comerbem catalogo verificar
```

### Health-authority profiles

```bash
python3 -m comerbem saude listar
python3 -m comerbem saude mostrar oms_adultos --fracao 0,6
python3 -m comerbem saude novo ms_guia --nome "Guia X" --autoridade "Ministério da Saúde"
python3 -m comerbem saude validar
python3 -m comerbem saude verificar ms_guia --por "Reviewer Name"
python3 -m comerbem saude aplicar ms_guia --peso 70
```

Profiles live in `comerbem/data/perfis_saude/` (see `_modelo.json`) and can define daily targets (absolute, % energy, or g/kg) and *"alto em"* per-100 g limits. **Governance:** profiles require human verification (`saude verificar`) before `aplicar` (`--permitir-nao-verificado` is for tests only). The two bundled drafts (`oms_adultos`, `anvisa_rotulagem_frontal`) are **unverified placeholders** — verify them against current official publications before relying on them.

## Development & testing

```bash
python3 -m pip install pytest
python3 -m pytest -q
python3 scripts/verificar.py   # CLI smoke checks + negative invariants
python3 scripts/cobertura.py   # full suite + Python & V8 JS coverage
```

- `tests/test_ui_playwright.py` tests desktop/phone tabs, Lumen/Neue + light/dark, receipt paste, constrained plan, store split, progress, offline `file://` HTML, and multi-user login/invites (fails on any console error or external network request; skipped if Playwright/Chromium is absent).
- Node runs JS/Python parity tests without a browser; `tests/test_tamanho_repo.py` enforces < 50 MB repo size and < 10 MB per file.

## Project layout

```text
comerbem/
├── data/            CSV catalog, synthetic offers, perfis_saude/ & SQLite schema.sql
├── models.py        Typed domain dataclasses (incl. PlanConstraints)
├── normalize.py     Text, dates, EAN/scale/NFC-e, pack sizes & units
├── pricing.py       Canonical unit-price normalization & ranking
├── stores.py        Multi-store basket comparison & exact splitting
├── meals.py         Catalog, matching, FEFO planner, constrained optimizer, costing & macros
├── receipts.py      PT-BR receipt & pantry free-text parser
├── vision.py        Classical offline label, expiry & EXIF vision engine (barcode scanlines scaffolded via BARCODE_SCANNER_PLACEHOLDER)
├── vision_fixtures.py 14 deterministic synthetic PNG/JPEG label fixtures
├── atlas.py         300k BCE-2026 CE World Cuisine Atlas & pantry rescue bridge
├── atlas_ingest.py  Offline Atlas corpus validator & local PD text importer
├── catalogo.py      Catalog maintenance CLI
├── exemplo.py       Pre-loaded example household
├── contas.py        Accounts, households, sessions & invites
├── conquistas.py    XP, streaks, levels & achievements
├── saude.py         Health-authority profiles
├── i18n.py          PT-BR / English CLI & API messages
├── storage.py       MemoryStore, SQLiteStore, ops, 3-way sync & EXIF stripper
├── fixtures.py      Synthetic offline stores, offers, pantry & JPEG generator
├── exporter.py      Standalone offline HTML, CSV & JSON exporters
├── app.py           Unified HTTP/WSGI API + UI handler
├── integracao.py    Host integration (Python facade, WSGI mount, delegated identity)
├── server.py        Stdlib HTTP(S) server
└── cli.py           Command-line interface
scripts/             Catalog generator, smoke verifier, coverage, icon renderer
web/                 Vanilla HTML/CSS/JS PWA (Lumen + Neue tokens, local fonts, sw.js)
tests/               Pytest suite + golden fixtures + Playwright E2E
```
