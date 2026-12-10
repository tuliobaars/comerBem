# comerBem Engine

[English](README.md) · **Português (BR)**

> Antes se chamava **comerHoje** (renomeado na v2.0). O comando antigo `python3 -m comerhoje`, os arquivos `comerhoje.db`, as variáveis `COMERHOJE_*` e os dados salvos no navegador continuam funcionando.

Motor de cozinha doméstica **100% offline, em Python 3.11+ puro (biblioteca padrão + `sqlite3`)**. Faz estoque por lote com controle de validade, normalização de preço por unidade, comparação de cesta entre mercados, importação de cupons e listas da despensa, planejamento semanal FEFO e com orçamento e metas de macros, e custo de refeições. Vem com a interface web em HTML/CSS/JS puro (`web/`), um catálogo de 4.288 ingredientes e 280 receitas e uma casa de exemplo pré-carregada.

## Prévia

| | | |
|---|---|---|
| ![Início e alertas de validade](docs/screenshots/01-home-pantry.jpg)<br>**Início e alertas de validade** | ![Estoque por lote](docs/screenshots/02-view-2.jpg)<br>**Estoque por lote** | ![Plano semanal](docs/screenshots/03-view-3.jpg)<br>**Plano semanal** |
| ![Lista de compras](docs/screenshots/04-view-4.jpg)<br>**Lista de compras** | ![Comparação de mercados](docs/screenshots/05-markets.jpg)<br>**Comparação de mercados** | ![Modo escuro](docs/screenshots/06-dark-mode.jpg)<br>**Modo escuro** |

## Início rápido

Um comando, sem nada para instalar:

```bash
python3 -m comerbem quickstart
```

Ele executa estas etapas:

1. Cria o `comerbem.db` e carrega o **exemplo pré-carregado**: uma casa com estoque (inclusive variantes, como filé de peixe congelado), metas nutricionais, lista de compras, um plano semanal otimizado e um mês de histórico na cozinha (para o **Progresso** ter sequências e conquistas). O exemplo só entra em banco vazio e nunca volta depois que você apaga tudo (*Apagar tudo*), então rodar o quickstart de novo não tem problema.
2. Mostra um tour: mercado mais barato para uma cesta padrão, custo e macros de uma receita e um plano semanal otimizado.
3. Gera o `comerbem-offline.html`, um app de arquivo único que funciona sem servidor.
4. Abre o app em <http://127.0.0.1:8080>. Encerre com `Ctrl+C` e abra de novo depois com `python3 -m comerbem serve`.

Opções úteis: `--sem-servidor` (só prepara, sem servidor), `--abrir` (abre o navegador), `--port 8081` e `--lang en` (saída em inglês).

## Idioma (Português / English)

As mensagens para pessoas saem em português do Brasil (padrão) ou em inglês:

```bash
python3 -m comerbem --lang en quickstart  # por comando
export COMERBEM_LANG=en                        # para toda a sessão do terminal
```

Na API HTTP, envie `"idioma": "en"`. Só o texto lido por pessoas é traduzido (relatórios, avisos e diagnósticos do plano); chaves JSON, ids e códigos de status são os mesmos nos dois idiomas. A interface web ainda está só em português.

## Tarefas comuns

Todos os comandos usam o `comerbem.db` por padrão (troque com `--db caminho.db`) e aceitam `--json` para saída estruturada.

```bash
python3 -m comerbem stock                                 # lotes ativos com validade efetiva
python3 -m comerbem compare                               # cesta padrão nos 4 mercados
python3 -m comerbem meal-cost nhoque_ao_sugo --porcoes 2  # custo por porção + macros
python3 -m comerbem plan                                  # plano semanal guloso FEFO (v1)
python3 -m comerbem export-html -o comerbem-offline.html  # app offline de arquivo único
python3 -m comerbem serve --port 8080                     # servidor web local (exemplo em banco novo)
python3 -m comerbem serve --sem-exemplo                   # começar vazio
python3 -m comerbem export-html --vazio                   # app offline sem o exemplo
```

### Metas nutricionais, selos dos pratos e progresso da semana (app web)

Abra **Metas** no menu (ou `#/metas`):

- **Metas.** Defina metas diárias por pessoa para as refeições planejadas: energia, proteína, carboidratos, gorduras, fibras, açúcar, gordura saturada, sódio e colesterol. Comece por um modelo (Equilibrado, Mais proteína, Leve). As metas marcadas com **“usar no plano”** entram no cálculo do plano semanal quando o servidor local está rodando; as outras geram os selos e o acompanhamento.
- **Cartões dos pratos.** O plano, a sugestão da tela inicial e a página de metas mostram cada prato por pessoa (a *mistura* já vem com arroz e feijão), com barras de kcal, proteína, carboidratos e gorduras em relação à parte da meta que cabe a uma refeição.
  - Selos positivos: **Rico em proteína**, **Rico em fibras**, **Carboidrato de qualidade** (carboidrato:fibra ≤ 10:1).
  - Selos negativos: **Muito sal**, **Muito açúcar**, **Muita gordura saturada**, **Colesterol alto** e outros. Passe o mouse sobre um selo para ver os números.
- **Painel.** O cartão **Metas da semana** na tela inicial mostra o total semanal do plano atual para cada meta, comparado com meta × dias.
- **Página de metas.** Mostra primeiro os 24 pratos que mais combinam com as suas metas; **Ver todos** lista o resto. Com um perfil de saúde aplicado (veja abaixo), a página diz qual é o perfil e acrescenta os selos **Alto em …**, que comparam o prato por 100 g com o limite do perfil. O peso do prato é aproximado: soma o peso cru dos ingredientes, com arroz, feijão e massas contados como cozidos.

Os valores nutricionais são aproximados (tabela sintética com números na faixa da TACO/USDA). Servem para comparar pratos, não para uso clínico. No HTML autônomo (sem servidor), o plano é feito no aparelho e não usa as metas.

### Plano semanal com orçamento e metas de macros

Qualquer restrição faz o `plan` usar o otimizador. As metas nutricionais são **por pessoa** e contam só as refeições planejadas:

```bash
python3 -m comerbem plan --orcamento 120 --kcal-min 1200 --kcal-max 1900 --proteina-min 70
python3 -m comerbem plan --proteina-semana-min 600 --gordura-semana-max 350 --max-repeticoes 2
python3 -m comerbem plan --otimizar --objetivo custo --dias 5 --refeicoes almoco,jantar --json
```

- **Refeições.** Um `prato_unico` é uma refeição por si só. Uma `mistura` vem com `--acompanhamentos` (padrão `arroz_branco,feijao_carioca`; use `''` para nenhum).
- **Restrições.** As regras rígidas nunca são quebradas: `--max-repeticoes` (padrão 2), nada de repetir em refeições seguidas (`--permitir-seguidas` desliga isso) e `--max-livres` refeições livres. O resto são metas: orçamento (compras estimadas do que falta no estoque) e mínimo/máximo diário ou semanal de `kcal`, `proteina`, `carbo`, `gordura`, `fibra`, `acucar`, `gordura-sat`, `sodio` e `colesterol` (ex.: `--sodio-max 2000`, `--fibra-semana-min 120`).
- **Objetivo.** Depois das restrições, o otimizador minimiza compras mais o valor do estoque que venceria sem uso, menos um bônus de urgência FEFO (`--peso-urgencia`). Com `--objetivo custo`, minimiza só as compras. Ingredientes sem oferta nas lojas recebem preço do histórico da casa ou da mediana da categoria, marcado como estimativa.
- **Busca.** Busca local determinística (gulosa com vários inícios → descida por coordenadas, trocas e pares no mesmo dia → busca local iterada com semente), sem depender de solver. Em horizontes pequenos, os testes a comparam com busca exaustiva.
- **Inviabilidade.** Com `status: "inviavel"`, lista toda restrição violada. Também prova a impossibilidade quando os limites de relaxação permitem ("as melhores refeições somam no máximo 128 g de proteína por dia") e sugere ajustes ("aumente o orçamento para cerca de R$ 96,71", "aumente max_repeticoes para 2"). O CLI sai com código `3` quando nenhum plano atende às restrições.
- **HTTP.** `POST /api/plan/weekly` com `{"pessoas": 2, "restricoes": {"orcamento": 120, "proteina_dia_min": 70}}`. Sem `restricoes`, devolve o plano guloso da v1, então quem já usava a API continua funcionando. Consulta no despachante: `plano.otimizar`.

### Importar cupom e lista da despensa

```bash
python3 -m comerbem parse-receipt cupom.txt             # só pré-visualiza, não grava nada
python3 -m comerbem parse-receipt cupom.txt --importar  # grava no estoque (idempotente)
python3 -m comerbem parse-receipt --texto "carne 1kg" --ajustes '{"1": {"ingrediente_id": "patinho"}}' --importar --aprender
```

- **Entrada.** Aceita cupons de supermercado (linhas numeradas, itens pesados, NFC-e em texto ou HTML) e anotações livres da despensa (`2 pacotes de macarrão 500g`, `leite 3x1L (val 20/11)`, seções `Freezer:`). Trata multipacks, decimais brasileiros, descontos, itens cancelados e dicas de validade. A soma dos itens é conferida com o total impresso.
- **Revisão.** Cada linha recebe um status (`pronto`, `revisar`, `incerto`, `nao_reconhecido`, …) e alternativas. Correções (`ajustes`) são aplicadas antes de importar, e `--aprender` as transforma em sinônimos aprendidos.
- **HTTP.** `POST /api/receipts/parse` e `POST /api/receipts/import` com `{"texto": "...", "ajustes": {...}, "simular": false}`. Consultas no despachante: `recibo.analisar` e `recibo.importar`.
- **App web.** **Estoque → Colar cupom** abre uma folha: cole o cupom ou a lista, confira a prévia (status por linha, troque o ingrediente, desmarque linhas) e importe. Com o servidor, as linhas são lidas por este leitor. Os ids das operações são determinísticos, então colar o mesmo cupom duas vezes não acrescenta nada. O HTML autônomo não tem servidor e usa um leitor bem mais simples, um item por linha, marcado como "modo simples".

### Dividir a lista de compras entre mercados

```bash
python3 -m comerbem compare --split --max-lojas 2 --custo-viagem 6   # cesta padrão
python3 -m comerbem split-list --max-lojas 3                         # sua lista de compras salva
python3 -m comerbem split-list --item arroz_branco:5:kg --item tomate:1:kg --json
```

Calcula o jeito mais barato de comprar tudo em no máximo `--max-lojas` mercados. Todas as combinações de mercados são testadas, então a resposta é ótima para as ofertas conhecidas. Cada ida custa `--custo-viagem`, e com um custo de ida alto o plano fica em um mercado só. As sublistas saem agrupadas por seção (Hortifrúti, Açougue, Mercearia, …), e o relatório mostra a economia em relação ao melhor mercado único. Pela API HTTP, use `POST /api/stores/split` com `{"max_lojas": 2, "custo_viagem": 6}` (ou `"itens": [...]`); a consulta no despachante é `lojas.dividir`. No app web, abra **Compras → Dividir a lista entre mercados** ou **Mercados → Dividir compra**. O app calcula a divisão no próprio aparelho, com uma versão em JavaScript do mesmo algoritmo. Os testes conferem que ela dá resultados idênticos aos da versão em Python em cestas aleatórias, por isso a divisão funciona também no HTML autônomo. No mercado, vá marcando os itens na sublista de cada loja: eles são marcados como comprados na lista compartilhada.

Os preços dos mercados são **exemplos sintéticos** até você registrar os reais.

### Restrições e diagnóstico do plano (app web)

**Plano → Restrições do plano** define o orçamento da semana, energia mínima e máxima, proteína mínima e sódio máximo por pessoa por dia, quantas vezes um prato pode repetir e se o foco é menor custo ou usar o estoque. As metas marcadas "usar no plano" em **Metas** também entram, e o valor digitado aqui tem prioridade. O otimizador do servidor roda em **Gerar com restrições**, e depois o cartão **Diagnóstico do plano** mostra:

- compras estimadas, estoque usado e o valor que vai vencer sem uso;
- os limites que não foram atendidos;
- provas de impossibilidade quando o catálogo não alcança um limite (ex.: "as melhores refeições somam no máximo 199 g de proteína por dia");
- sugestões.

O HTML autônomo não tem otimizador, e o cartão explica que o plano ali só usa primeiro o que vence antes.

### Contas para várias pessoas (celulares na rede de casa)

```bash
python3 -m comerbem serve --contas contas.db --host 0.0.0.0 --port 8080
python3 -m comerbem contas --contas contas.db listar
python3 -m comerbem contas --contas contas.db convite ana@exemplo.com
python3 -m comerbem contas --contas contas.db senha bruno@exemplo.com
```

- **Primeira conta.** Com `--contas`, toda página pede login. A primeira conta cria a casa. Se o `comerbem.db` (`--db`) já existe, ele vira o banco dessa casa, então nada se perde.
- **Convites.** Quem é dono convida pela página **Você** (**Convidar**). Isso gera um código de uso único, válido por 7 dias, e um link para abrir no outro celular. Por padrão, contas novas precisam de convite; `--registro aberto` deixa qualquer pessoa criar a própria casa.
- **Dados.** Cada casa tem seu próprio arquivo SQLite (`casas/<id>.db`), com as mesmas operações e o mesmo esquema do banco de uma pessoa só. O servidor registra quem aplicou cada operação.
- **Segurança.**
  - As senhas usam PBKDF2-SHA256 (600.000 iterações).
  - O cookie de sessão é aleatório, `HttpOnly` e `SameSite=Lax`; só o hash dele fica guardado.
  - As escritas precisam ser JSON, e pedidos de outra origem são recusados.
  - Depois de 5 senhas erradas, o login fica bloqueado por 15 minutos.
  - As páginas são servidas com uma Content-Security-Policy estrita.
- **Limites (leve em conta antes de publicar):**
  - É o servidor HTTP da biblioteca padrão do Python. Serve bem na rede de casa, mas não foi preparado para a internet aberta.
  - Em HTTP simples, qualquer pessoa no mesmo Wi-Fi consegue ler senhas e dados. Coloque atrás de um proxy HTTPS e use `--cookie-segura` se for sair de casa.
  - Não há verificação nem recuperação de senha por e-mail: use `contas senha`.
  - O celular precisa alcançar o servidor. Se a conexão cair com o app aberto, as mudanças ficam na fila e são enviadas quando ela volta, mas reabrir o app exige o servidor (ainda não há instalação offline nem service worker).
  - Sem `--contas`, servir num endereço que não é local mostra um aviso, porque aí qualquer pessoa na rede lê e altera os dados.

### Progresso, sequências e conquistas

**Progresso** (o selo de chama/XP no topo) transforma as ações reais da casa em pontos (valores padrão; dá para editar, veja abaixo):

| Ação | XP |
| --- | --- |
| cozinhar uma refeição (**Feito** no plano ou **Vou fazer**) | +15 |
| usar um item antes de vencer | +5 |
| registrar um item no estoque | +2 (até 10 por dia) |

- **Meta do dia e sequências.** A meta do dia é 20 XP. A sequência conta dias seguidos na meta; o dia de hoje só entra quando a meta é batida.
- **Níveis e conquistas.** São 6 níveis (Aprendiz … Lenda da cozinha) e 15 conquistas, como "Salvou a tempo", "Semana sem desperdício" e "Cozinha em família". Descartes não dão pontos, mas são contados, para o desperdício continuar visível.
- **O que a página mostra.** Números principais, o anel de hoje e a semana, um mapa de atividade de 18 semanas, o XP dos últimos 14 dias e a grade de conquistas com a data de cada uma.
- **Várias pessoas.** Com contas, cada pessoa vê os próprios números, e a casa ordena os membros pelo XP da semana.
- **De onde vêm os números.** Tudo sai do registro de movimentos do estoque, que só recebe acréscimos, então o histórico não muda depois; **Apagar tudo** zera. As versões em Python (`conquistas.py`) e em JavaScript são testadas para dar resultados idênticos.
- **Exemplo.** O exemplo pré-carregado traz um mês de histórico, para a página não começar vazia.
- **Editável (página "Você").** Cada pessoa define a própria **meta diária de XP** (botões − / + e atalhos 10/20/30/50; com contas, ela é pessoal, guardada em `gamificacao:<pessoa>`). Os **pontos por ação** (refeição, item usado a tempo, item registrado, limite diário) são regras da casa (config `gamificacao`): com contas, só quem é dono muda, e todo o histórico é recalculado com os novos valores. O editor das **metas nutricionais** fica na mesma página.

### App no celular (instalar, offline, desempenho)

O mesmo `serve` é um app web instalável: abra no celular e use **Adicionar à tela inicial**.

- **Layout.** Barra de abas embaixo, com 5 abas (Início · Estoque · Plano · Compras · Você) ao alcance do polegar. Mercados e Metas são ações rápidas no Início; o Progresso é o selo do topo. Todo alvo de toque tem pelo menos 44 px, não há atraso de zoom por toque duplo, e as áreas seguras (entalhe, barra inicial) são respeitadas.
- **Offline.** Um service worker (`web/sw.js`) guarda o app e o catálogo, então o app reabre sem conexão e mostra o último estado salvo no celular. As mudanças feitas offline ficam na fila e são enviadas quando o servidor volta.
  - Os navegadores só permitem service worker em **HTTPS ou localhost**. Em `http://192.168…` simples o app funciona online, mas não instala para uso offline. Use `serve --cert cert.pem --chave key.pem` (por exemplo com um certificado local no estilo [mkcert] em que o celular confia) ou um proxy HTTPS.
- **Leve em dados e bateria.**
  - O catálogo e as ofertas (4 MB de JSON no formato antigo) vão uma vez por versão, num formato compacto em colunas: cerca de 210 KB com gzip, com ETag e cache `immutable`.
  - O bootstrap só leva o estado da casa, e toda resposta vai com gzip.
  - Os efeitos são **leves por padrão em telas de toque**: sem desfoque de vidro, luz ambiente ou animação em loop (Ajustes → Efeitos).
  - As telas não redesenham enquanto você digita, listas longas são encurtadas, e os cálculos de nutrição e de lotes são memorizados.

[mkcert]: https://github.com/FiloSottile/mkcert

### Integração com um programa principal (ex.: o app "Zeal")

O comerBem pode funcionar dentro de outro programa de quatro jeitos. Todos são cobertos por testes.

```python
from comerbem.integracao import ComerBem, criar_wsgi, identidade_por_cabecalho

with ComerBem("casa.db") as cb:                       # 1. API Python (dicts prontos para JSON)
    cb.importar_texto(texto_do_cupom)                  #    cupom/despensa -> estoque (idempotente)
    cb.planejar_semana(restricoes={"orcamento": 120, "proteina_dia_min": 60})  # ou status "inviavel" + motivos
    cb.dividir_compras(max_lojas=2, custo_viagem=6)    #    listas por mercado + economia vs um mercado só

app = criar_wsgi(autenticar=identidade_por_cabecalho(SEGREDO),   # 2. app WSGI: interface + API em /comerbem/
                 ao_aplicar=lambda op, quem: ...)                 #    gancho depois de cada operação nova
```

1. **API Python.** `ComerBem` representa uma casa: `importar_texto`, `analisar_texto`, `planejar_semana`, `dividir_compras`, `estoque`, `progresso`, `aplicar`.
2. **Montagem WSGI.** `criar_wsgi(...)` devolve um app WSGI padrão. Monte-o em qualquer prefixo (todas as URLs do app web são relativas). O programa principal mantém o próprio login:
   - `autenticar=` qualquer função que receba a requisição e devolva uma `Identity` (pessoa + casa), ou
   - `identidade_por_cabecalho(segredo)`, que confia nos cabeçalhos `X-Zeal-Usuario-Id`, `X-Zeal-Casa-Id`, … postos por um proxy quando `X-Zeal-Token` bate com o segredo.
   Cada casa ganha o próprio arquivo SQLite. `ao_aplicar(op, identidade)` deixa o programa principal espelhar eventos, por exemplo para dar o próprio XP.
3. **HTTP + JSON.** Use `python3 -m comerbem serve --identidade-cabecalho SEGREDO` atrás do proxy do programa principal, ou a API simples. `GET /api/manifest` lista endpoints, operações e consultas.
4. **CLI** com `--json`, para programas em outras linguagens.

Não sei como o programa Zeal é feito, então estes são ganchos genéricos; me conte a arquitetura dele (Python/WSGI, outra linguagem, um proxy…) e o adaptador pode ficar específico.

### Catálogo: tamanho, origem e como acrescentar itens

O catálogo tem 4.288 ingredientes e 280 receitas. 212 ingredientes e 23 receitas são o núcleo escrito à mão (`origem=nucleo`). O resto (`origem=ampliado`) vem do `scripts/gerar_catalogo_ampliado.py`, que é determinístico: rodar de novo gera os mesmos arquivos, byte a byte. A parte gerada tem famílias de alimentos curadas e variantes criadas por regras, só as que existem em supermercados brasileiros (congelado, orgânico, light, …), além de ofertas sintéticas para os 4 mercados de exemplo. Tenha em mente estes limites:

- A nutrição dos itens gerados é uma **aproximação por família** (`fonte_nutricional=perfil_familia_aproximado`), não um valor medido. Os preços também são sintéticos.
- Uma variante como *Filé de corvina congelado* aponta para o item base (`equivale_a`), então o estoque dela conta nas receitas e nos planos.
- O casamento aproximado (aceita um erro de digitação) ajuda com cupons bagunçados, mas pode escolher um vizinho em nomes muito curtos. O leitor de cupons desliga esse recurso em linhas com várias palavras.

Para acrescentar um nome que o app não reconhece:

```bash
python3 -m comerbem catalogo adicionar "Tucumã em conserva"       # faz perguntas e salva
python3 -m comerbem catalogo adicionar-receita minha_receita.txt  # 1ª linha: Nome | tipo | porções
python3 -m comerbem catalogo verificar                            # confere a consistência
```

Primeiro a ferramenta confere se o nome já existe. Se for o **mesmo alimento** que um item parecido, vira sinônimo dele. Se for uma **variante**, é criado e ligado ao item base. Se não for nenhum dos dois, vira um item novo. **A classificação é sempre perguntada** (categoria, unidade base, onde guardar, validade, dias após aberto, básico, sinônimos e, se quiser, nutrição), com sugestões tiradas de itens parecidos. As linhas novas levam `origem=manual`, que o gerador nunca altera. Use `--dados PASTA` para editar uma cópia da pasta de dados.

### Perfis de autoridades de saúde (metas a partir de publicações oficiais)

```bash
python3 -m comerbem saude listar
python3 -m comerbem saude mostrar oms_adultos --fracao 0,6        # prévia das metas, sem gravar
python3 -m comerbem saude novo ms_guia --nome "Guia X" --autoridade "Ministério da Saúde"
python3 -m comerbem saude validar
python3 -m comerbem saude verificar ms_guia --por "Nome de quem conferiu"
python3 -m comerbem saude aplicar ms_guia --peso 70
```

Um perfil é um arquivo JSON em `comerbem/data/perfis_saude/` (comece pelo `_modelo.json`). Ele lista as publicações, e cada valor cita uma delas. Os valores podem ser absolutos, em % da energia ou em g por kg de peso. O perfil também pode definir **limites "alto em" por 100 g** para os selos. O `aplicar` converte os valores do dia inteiro em metas para as refeições planejadas usando `--fracao` (padrão 0,6, mais ou menos almoço e jantar, uma suposição que você pode mudar). Ele mantém as suas outras metas e grava `metas`, `selos_100g` e `perfil_saude` no banco.

**Governança:** um perfil só pode ser aplicado depois que uma pessoa conferiu cada valor com as publicações citadas, preencheu os links e rodou `verificar`. O `--permitir-nao-verificado` existe só para testes. Os dois perfis incluídos (`oms_adultos` e `anvisa_rotulagem_frontal`) são **rascunhos não conferidos, transcritos de memória sem acesso à internet**. Confira com os textos oficiais vigentes antes de confiar neles.

## Recursos

- **Validade por lote e operações de cozinha (`storage.py`)**
  - Validade efetiva é `min(impressa_ou_estimada, aberto_em + dias_após_aberto)`.
  - Log de operações idempotente e transacional, sobre SQLite (WAL, chaves estrangeiras) ou memória.
  - Mesclagem de sincronização em três vias com hash FNV-1a, e remoção de metadados de fotos JPEG/PNG sem perda.
- **Normalização de rótulos, códigos e unidades (`normalize.py`)**
  - Datas de rótulos brasileiros com classificação de âncoras e votação entre leituras.
  - Validação de EAN/GTIN, etiquetas de balança, chave e HTML da NFC-e, conversões de unidade e tamanhos de multipack.
- **Preços e mercados (`pricing.py`, `stores.py`)**
  - Preços canônicos em `R$/kg`, `R$/L` e `R$/un`, com ranking por valor unitário.
  - Comparação de cesta em 4 mercados sintéticos (`Mercado Norte`, `Super Centro`, `Atacado Sul`, `Feira Exemplo`).
  - Divisão exata da compra entre mercados (máximo de mercados, custo por ida, sublistas por seção).
- **Cupons (`receipts.py`)**: o leitor de cupons e listas da despensa descrito acima.
- **Refeições (`meals.py`)**
  - Catálogo: 4.288 ingredientes (212 do núcleo), 280 receitas (23 do núcleo), 29 unidades, 82 conversões e 9 nutrientes por item (aproximados).
  - Planejador guloso FEFO, otimizador semanal com restrições e custo por porção com macros.
- **Manutenção do catálogo (`catalogo.py`)**, **exemplo pré-carregado (`exemplo.py`)** e **perfis de saúde (`saude.py`)**.
- **Contas (`contas.py`)** e **gamificação (`conquistas.py`)**: casas com várias pessoas, convites, XP por pessoa, sequências e conquistas.
- **Idioma (`i18n.py`)**: catálogo de mensagens PT-BR / inglês para CLI e API.
- **Interface (`web/`)**
  - HTML/CSS/JS puro com os tokens de design **Lumen** e **Neue**, sem nenhuma requisição externa (CSP estrita, sem script inline).
  - Exporta para um app HTML offline de arquivo único (`exporter.py`).

## Desenvolvimento

```bash
python3 -m pip install pytest
python3 -m pytest -q
python3 scripts/verificar.py   # verificações rápidas da CLI + invariantes negativas, numa pasta temporária
python3 scripts/cobertura.py   # a suíte inteira uma vez + cobertura Python (linhas) e JavaScript (V8)
```

- `tests/test_ui_playwright.py` controla o Chromium sem janela contra o servidor real em `127.0.0.1`. Ele cobre navegação no computador e no celular, Lumen/Neue e claro/escuro, cupom colado → estoque, plano com restrições, divisão entre mercados, progresso, o HTML autônomo via `file://` sem rede e login/convite/lista no celular no modo multiusuário.
- Cada página dessa suíte também reprova o teste se houver erro no console, exceção não tratada ou qualquer requisição que saia do app.
- A suíte precisa de `pip install playwright` e de um Chromium (`python3 -m playwright install chromium`); sem eles, é pulada.
- O Node é usado (sem navegador) nos testes de paridade JS/Python.
- `tests/test_tamanho_repo.py` mantém o repositório abaixo de 50 MB, sem arquivo acima de 10 MB (incluindo o HTML offline gerado).
- `scripts/gerar_icones.py` gera de novo os ícones do app a partir do logo (só para desenvolvimento).

## Estrutura do projeto

```text
comerbem-engine/
├── comerbem/           Pacote Python 3.11+ puro (só biblioteca padrão + sqlite3)
│   ├── data/            Catálogo CSV, ofertas sintéticas, perfis_saude/ e schema.sql do SQLite
│   ├── models.py        Dataclasses de domínio (incl. PlanConstraints)
│   ├── normalize.py     Texto, datas, EAN/balança/NFC-e, embalagens e unidades
│   ├── pricing.py       Normalização de preço por unidade e ranking de valor
│   ├── stores.py        Comparação de cesta e mercado mais barato
│   ├── meals.py         Catálogo, casamento, planejador FEFO, otimizador, custos e macros
│   ├── receipts.py      Leitor de cupons e listas da despensa → operações lote.salvar
│   ├── catalogo.py      Manutenção do catálogo (catalogo adicionar / adicionar-receita / verificar)
│   ├── exemplo.py       Casa de exemplo pré-carregada
│   ├── contas.py        Contas, casas, sessões e convites (serve --contas)
│   ├── conquistas.py    XP, meta do dia, sequências, níveis e conquistas
│   ├── saude.py         Perfis de autoridades de saúde → metas e limites "alto em"
│   ├── i18n.py          Mensagens PT-BR / inglês (--lang, COMERBEM_LANG, "idioma")
│   ├── storage.py       MemoryStore, SQLiteStore, operações, sync em 3 vias e EXIF
│   ├── fixtures.py      Mercados, ofertas, despensa e foto JPEG 100% sintéticos
│   ├── exporter.py      Exportadores de HTML offline, CSV e JSON
│   ├── app.py           Núcleo do app web: um só tratador para API + interface (também app WSGI)
│   ├── integracao.py    Integração com programa principal: API Python, montagem WSGI, identidade delegada
│   ├── server.py        Servidor HTTP(S) local (biblioteca padrão) em volta do app.py
│   └── cli.py           Linha de comando (quickstart, plan, parse-receipt, …)
├── scripts/             gerar_catalogo_ampliado.py (gerador do catálogo), verificar.py (smoke + invariantes)
├── web/                 App web em HTML/CSS/JS (tokens Lumen + Neue, fontes locais, manifest, sw.js, ícones)
├── tests/               Testes pytest + fixtures sanitizadas (JSON/HTML/cupons)
├── pyproject.toml
├── LICENSE
├── README.md            English
└── README.pt-BR.md      Português (BR)
```

## Licença

MIT — veja [LICENSE](LICENSE).
