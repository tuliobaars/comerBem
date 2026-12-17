# comerBem Engine

[English](README.md) · **Português (BR)**

> Pré-1.0 (`v0.6.0`), antes chamado **comerHoje**. O comando antigo `python3 -m comerhoje`, os arquivos `comerhoje.db`, as variáveis `COMERHOJE_*` e os dados salvos no navegador continuam funcionando normalmente.

**Gerencie uma cozinha doméstica sem desperdício e dentro do orçamento — 100% offline, em Python 3.11+ puro (biblioteca padrão + `sqlite3`), sem nenhuma dependência externa.**

O `comerBem` controla o estoque por lote com validade efetiva, lê datas de validade e texto de etiquetas de balança por visão computacional clássica determinística (`#/escanear` / `scan-label`, com `decode_ean_scanlines` preparado via `BARCODE_SCANNER_PLACEHOLDER`), importa cupons fiscais brasileiros e anotações livres da despensa, otimiza o cardápio semanal respeitando orçamento e metas de macros, divide a lista de compras entre mercados para economizar mais e conecta sua despensa a um **Atlas Culinário Mundial de 300.000 AEC a 2026 EC** (`#/atlas` / `atlas`) — tudo em HTML/CSS/JS puro (temas **Lumen** e **Neue**, claro/escuro, app instalável no celular e HTML offline de arquivo único) com **4.288 ingredientes**, **280 receitas modernas** e **66 pratos históricos** em **45 regiões** e **9 épocas**.

## Início rápido

Um comando, sem nada para instalar:

```bash
python3 -m comerbem quickstart
```

1. Cria o `comerbem.db` com uma casa de exemplo pré-carregada (estoque por lote, metas nutricionais, lista de compras, plano semanal e um mês de histórico — carregado apenas em banco vazio).
2. Mostra um tour no terminal (mercado mais barato, custo e macros de uma receita e plano semanal otimizado).
3. Gera o `comerbem-offline.html`, um app de arquivo único que funciona sem servidor.
4. Sobe o app web em <http://127.0.0.1:8080> (use `--lang en` ou `export COMERBEM_LANG=en` para saída da CLI/API em inglês).

---

## Estoque por lote, alertas de validade e importação de cupom

Cada embalagem acompanha `min(impressa_ou_estimada, aberto_em + dias_após_aberto)` em um log transacional idempotente no SQLite. Cole um cupom de supermercado (texto/HTML da NFC-e, itens pesados, multipacks) ou notas livres da despensa (*"leite 3x1L (val 20/11)"*) em **Estoque → Colar cupom** ou via `parse-receipt`, revise as sugestões e importe sem duplicar.

| | |
|---|---|
| ![Início e alertas de validade](docs/screenshots/01-home-pantry.png)<br>**Painel inicial, alertas de validade e metas da semana** | ![Estoque por lote](docs/screenshots/02-view-2.png)<br>**Estoque por lote com validade efetiva** |

---

## Plano semanal, metas nutricionais e progresso

Defina metas diárias por pessoa em **Metas** (energia, proteína, carboidratos, gorduras, fibras, açúcar, gordura saturada, sódio e colesterol) e rode o **otimizador determinístico por busca local** sob restrições de orçamento e macros — minimizando compras e desperdício, com **provas de impossibilidade e sugestões práticas** quando as metas conflitam. Ações reais na cozinha rendem XP, sequências e 15 conquistas em **Progresso**.

![Plano semanal](docs/screenshots/03-view-3.png)

---

## Como funciona

![Diagrama de arquitetura do comerBem](docs/images/architecture.svg)

- **Zero dependências:** Python 3.11+ puro + `sqlite3` no motor; HTML/CSS/JS puro sem CDNs externas na interface, com CSP estrita e remoção de EXIF de fotos JPEG/PNG sem perda.
- **Visão clássica offline de rótulos e validade (`#/escanear` / `scan-label`):** Remoção local de metadados EXIF/GPS, filtro matricial por erosão em escala de cinza, binarização Otsu e Sauvola, seleção interativa de região (ROI) no canvas, leitura de texto de balança e extração determinística de datas sobre 14 amostras sintéticas — sem redes neurais ou dependências externas (`decode_ean_scanlines` fica preparado via `BARCODE_SCANNER_PLACEHOLDER` para a sessão de barras/QR).
- **Atlas Culinário Mundial (`#/atlas` / `atlas`):** Globo ortográfico 2D em HTML5 Canvas com **9 épocas logarítmicas (300.000 AEC – 2026 EC)**, **45 regiões geográficas** (**11 no Brasil** e **13 na América Latina**), **66 pratos em domínio público / arqueobotânica**, **291 ingredientes com linhagem do Intercâmbio Colombiano** (`284` mapeados ao `comerbem_id`), **151 arestas de substituição** (ponte Dijkstra/BFS para resgate de lotes prestes a vencer), conversor Métrico/Imperial por densidade e comparação lado a lado.
- **Paridade Python ↔ JS:** A divisão exata entre mercados, o cálculo de conquistas, a visão clássica e o motor do Atlas rodam no Python e no JavaScript, funcionando também no `comerbem-offline.html`.
- **Integrável:** Use via CLI (`--json`), API Python (`ComerBem`), montagem WSGI (`criar_wsgi`) ou API HTTP com identidade delegada por cabeçalho.

---

## Lista de compras e divisão exata entre mercados

Normalize ofertas para `R$/kg`, `R$/L` e `R$/un`, compare cestas entre mercados e rode o **divisor exato de compras** (`--max-lojas`, `--custo-viagem`) para gerar sublistas agrupadas por seção mostrando a economia real frente a comprar em um único mercado.

| | |
|---|---|
| ![Lista de compras](docs/screenshots/04-view-4.png)<br>**Lista de compras compartilhada por seção** | ![Comparação de mercados](docs/screenshots/05-markets.png)<br>**Comparação de mercados e divisão exata da compra** |

---

## App instalável no celular, contas da casa e modo escuro

Rode `serve` na rede de casa (com `--contas` opcional para login multiusuário, convites e banco SQLite por casa) e use **Adicionar à tela inicial** no iOS ou Android. Um service worker armazena o app e o catálogo colunar compacto (~210 KB com gzip), enfileirando edições offline até reconectar, nos temas **Lumen** e **Neue** (claro e escuro).

![Modo escuro](docs/screenshots/06-dark-mode.png)

---

## Comandos essenciais

```bash
python3 -m comerbem stock                                               # lotes ativos e validade efetiva
python3 -m comerbem scan-label --exemplo molho_dotmatrix_foil --json    # visão clássica offline de rótulos e validade
python3 -m comerbem atlas rescue --latam                                # casa lotes próximos do vencimento com Brasil/LatAm
python3 -m comerbem parse-receipt cupom.txt --importar                  # lê e importa cupom ou lista da despensa
python3 -m comerbem plan --orcamento 120 --proteina-min 70              # otimizador semanal com orçamento e macros
python3 -m comerbem meal-cost nhoque_ao_sugo --porcoes 2                # custo por porção + macros
python3 -m comerbem compare --split --max-lojas 2 --custo-viagem 6      # divisão exata da cesta entre mercados
python3 -m comerbem split-list --max-lojas 3                            # divide sua lista de compras salva
python3 -m comerbem serve --contas contas.db --host 0.0.0.0 --port 8080 # servidor multiusuário na rede local
python3 -m comerbem export-html -o comerbem-offline.html                # app web offline de arquivo único
```

## Documentação e testes

- **[Referência completa da CLI, Otimizador e API (EN)](docs/CLI_AND_OPTIMIZER.md)** — Todas as flags da CLI, detalhes do otimizador e provas de inviabilidade, visão clássica e Atlas, leitor de cupons, segurança multiusuário, PWA com HTTPS, integração WSGI/host, manutenção do catálogo (`catalogo`), perfis de saúde (`saude`) e estrutura do projeto.
- **[Proveniência de Dados e Fontes (EN)](PROVENANCE.md)** e **[Avisos de Terceiros](COPYRIGHTS)** — Atribuições Domínio Público, CC0, OFL-1.1 e ISC.
- **[English README](README.md)**

```bash
python3 -m pytest -q           # suíte completa Python, paridade JS e UI Playwright
python3 scripts/verificar.py   # smoke checks da CLI + invariantes negativas
python3 scripts/cobertura.py   # cobertura Python + JavaScript (V8)
```

## Licença

MIT — veja [LICENSE](LICENSE).
