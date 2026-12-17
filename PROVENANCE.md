# Data, Media & Third-Party Provenance (`comerBem` v0.6.0)

Every asset, historical record, cartographic ring, and synthetic fixture shipped in `comerBem` is bundled locally for 100% offline execution under permissive Public Domain, CC0, OFL-1.1, or ISC terms. Zero runtime network requests are made.

## 1. Cartography (`comerbem/data/atlas/coastlines_110m.json`)

- **Natural Earth 110m Land Vectors (`ne_110m_land.geojson`)**
  - Source URL: <https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_110m_land.geojson>
  - License: **Public Domain** (Natural Earth)
  - Processing: Simplified and quantized once offline into 126 closed coastline rings (48.5 KB) for the 2D HTML5 Canvas orthographic globe (`web/js/globo.js`).

## 2. Historical Cookbooks & Manuscripts (`comerbem/data/atlas/`)

All culinary recipes and ingredient histories in `epochs.json`, `regions_pins.json`, `dishes_corpus.json`, `ingredients_atlas.json`, and `substitutions_atlas.json` are compiled from verified Public Domain texts and factual archaeobotanical literature:

- ***Cozinheiro Imperial*** (Rio de Janeiro, 1840) — Domínio Público Brasil / Biblioteca Nacional Digital (**Public Domain**)
- ***Cozinheiro Nacional*** (Rio de Janeiro, c. 1874) — Domínio Público Brasil (**Public Domain**)
- ***The Boston Cooking-School Cook Book*** (Fannie Merritt Farmer, 1896) — Project Gutenberg #65061 (**Public Domain**)
- ***The Book of Household Management*** (Isabella Beeton, 1861) — Project Gutenberg #10136 (**Public Domain**)
- ***The Forme of Cury*** (c. 1390 CE) — Project Gutenberg #8102 (**Public Domain**)
- **Apicius, *De re coquinaria*** (c. 4th–5th century CE) — Project Gutenberg #29728 (**Public Domain**)
- **Yale Babylonian Collection Culinary Tablets** (YBC 4644 & YBC 8958, c. 1700 BCE) — Public Domain scholarly translations and catalog records (**Public Domain**)
- **Classical & Medieval Culinary Texts**: *Kitab al-Tabikh* (1226 CE), *Shanjia Qinggong* (13th century CE), *Ryori Monogatari* (1643 CE) (**Public Domain** historical texts)

## 3. Archaeobotanical & Density References

- **Deep-Time Archaeobotanical Syntheses (300,000 BCE – 1500 CE)**: Published factual site syntheses for Jebel Irhoud, Klasies River / Blombos, Qesem Cave, Pedra Pintada, Lagoa Santa, Monte Verde, Laguna Sambaquis, Amazonian Terra Preta, Tehuacán Valley, Caral-Supe, Marajó, and Moche (**Public Domain** factual scientific record).
- **Food Composition & Density Figures**:
  - **USDA FoodData Central** (**CC0 1.0 Public Domain Dedication**) and **FAO/INFOODS Food Density Reference** used for metric/imperial mass-volume conversions in `ingredients_atlas.json`.
  - `comerbem/data/ingredientes.csv` uses rounded, approximate synthetic figures in the range of public TACO/USDA food-composition tables for everyday household dish comparison only.

## 4. Bundled UI Fonts & Icons (`web/`)

- **Inter Font** (`web/fonts/inter-400.woff2`, `inter-600.woff2`, `inter-700.woff2`) — **SIL Open Font License 1.1 (OFL-1.1)**
- **JetBrains Mono Font** (`web/fonts/jbmono-400.woff2`, `jbmono-600.woff2`) — **SIL Open Font License 1.1 (OFL-1.1)**
- **Lucide Icons** (`web/js/icons.js`, extracted SVG path snippets) — **ISC License**

## 5. Synthetic Test & Vision Fixtures

- **Synthetic Label & Expiry Fixtures (`comerbem/vision_fixtures.py`)**: 100% programmatically generated synthetic PNG and EXIF-tagged JPEG images (zero third-party or commercial packaging photographs).
- **Household, Store & Receipt Fixtures (`comerbem/fixtures.py`, `comerbem/exemplo.py`, `tests/fixtures/`)**: 100% synthetic Brazilian household scenarios, fictitious store names (`Mercado Norte`, `Super Centro`, `Atacado Sul`, `Feira Exemplo`), and RFC-2606 `@example.com` addresses.
