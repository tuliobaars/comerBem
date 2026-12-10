"""Tiny PT-BR / English message catalog for human-facing engine output.

Language resolution order: explicit argument -> ``COMERBEM_LANG`` env var (legacy
``COMERHOJE_LANG`` still honoured) -> ``pt``.
Accepts ``pt``, ``pt-BR``, ``pt_BR``, ``en``, ``en-US``... Data fields (JSON keys, ids,
status codes) are never translated: only messages meant to be read by people.
"""

from __future__ import annotations

import os
import re
import string
from typing import Any

LANGS: tuple[str, ...] = ("pt", "en")
DEFAULT_LANG = "pt"


def resolve_lang(lang: str | None = None) -> str:
    """Normalize a language tag to 'pt' or 'en' (unknown tags raise ValueError)."""
    raw = lang if lang else os.environ.get("COMERBEM_LANG") or os.environ.get("COMERHOJE_LANG") or DEFAULT_LANG
    code = str(raw).strip().lower().replace("_", "-").split("-")[0]
    if code not in LANGS:
        raise ValueError(f"idioma não suportado / unsupported language: {raw} (use pt, en)")
    return code


MESSAGES: dict[str, dict[str, str]] = {
    # ---- receipts: item warnings / notes ----
    "rcb.nao_reconhecido": {"pt": "produto não reconhecido no catálogo", "en": "product not found in the catalog"},
    "rcb.nao_alimento": {"pt": "item não alimentício: não vai para o estoque", "en": "non-food item: not added to stock"},
    "rcb.medida_incompativel": {"pt": "medida {qtd:g} {unidade} incompatível com {base}", "en": "amount {qtd:g} {unidade} is incompatible with {base}"},
    "rcb.sem_conversao": {"pt": "sem conversão de {unidade} para {nome}", "en": "no conversion from {unidade} for {nome}"},
    "rcb.embalagem_incompativel": {"pt": "embalagem {embalagem} incompatível com {base}", "en": "pack size {embalagem} is incompatible with {base}"},
    "rcb.embalagem_tipica": {"pt": "tamanho da embalagem não informado: usado padrão de {qtd:g} {base}", "en": "pack size not given: assumed the usual {qtd:g} {base}"},
    "rcb.sem_quantidade": {"pt": "quantidade não identificada: informe manualmente", "en": "quantity not found: please enter it manually"},
    "rcb.assumida": {"pt": "quantidade não informada: assumida 1 unidade/embalagem", "en": "no quantity given: assumed 1 unit/pack"},
    "rcb.congelado": {"pt": "congelado: validade estimada em {dias} dias", "en": "frozen: expiry estimated at {dias} days"},
    "rcb.vencido": {"pt": "validade já passou", "en": "already past its expiry date"},
    "rcb.preco_difere": {"pt": "preço total {total:.2f} difere de qtd x unitário ({esperado:.2f})", "en": "total price {total:.2f} differs from qty x unit price ({esperado:.2f})"},
    "rcb.generico": {"pt": "termo genérico: assumido {nome}", "en": "generic term: assumed {nome}"},
    "rcb.ambiguo": {"pt": "ambíguo: também pode ser {nome}", "en": "ambiguous: could also be {nome}"},
    "rcb.desconto": {"pt": "desconto de R$ {valor:.2f} aplicado", "en": "discount of R$ {valor:.2f} applied"},
    "rcb.cancelado": {"pt": "item cancelado no cupom", "en": "item cancelled on the receipt"},
    "rcb.ignorado": {"pt": "ignorado pelo usuário", "en": "ignored by the user"},
    # ---- receipts: CLI preview ----
    "rcb.preview.cabecalho": {"pt": "Modo: {modo} · compra em {data}", "en": "Mode: {modo} · purchased on {data}"},
    "rcb.preview.nao_reconhecido": {"pt": "(não reconhecido)", "en": "(not recognized)"},
    "rcb.preview.sem_data": {"pt": "sem data", "en": "no date"},
    "rcb.preview.resumo": {"pt": "{importaveis}/{itens} itens prontos para importar · {ignoradas} linhas ignoradas", "en": "{importaveis}/{itens} items ready to import · {ignoradas} lines skipped"},
    "rcb.preview.total": {"pt": "Total do cupom R$ {total:.2f} · soma dos itens R$ {soma:.2f} ({conferencia})", "en": "Receipt total R$ {total:.2f} · item sum R$ {soma:.2f} ({conferencia})"},
    "rcb.preview.dica": {"pt": "(pré-visualização: use --importar para gravar no estoque)", "en": "(preview only: use --importar to save to stock)"},
    "rcb.importado": {"pt": "{lotes} lotes de estoque · {aplicadas} operações aplicadas · {duplicadas} já importadas antes · {puladas} itens pulados", "en": "{lotes} stock lots · {aplicadas} operations applied · {duplicadas} already imported · {puladas} items skipped"},
    # ---- meal-plan optimizer ----
    "plan.status.ok": {"pt": "Plano viável: todas as restrições atendidas.", "en": "Feasible plan: all constraints met."},
    "plan.status.inviavel": {"pt": "Nenhum plano atende a todas as restrições; mostrando o mais próximo.", "en": "No plan meets every constraint; showing the closest one."},
    "plan.viol.orcamento": {"pt": "Orçamento: compras estimadas R$ {obtido:.2f} > limite R$ {limite:.2f}", "en": "Budget: estimated purchases R$ {obtido:.2f} > limit R$ {limite:.2f}"},
    "plan.viol.dia_min": {"pt": "{dia}: {macro} {obtido:.1f} {unidade} < mínimo {limite:g} {unidade} por pessoa", "en": "{dia}: {macro} {obtido:.1f} {unidade} < minimum {limite:g} {unidade} per person"},
    "plan.viol.dia_max": {"pt": "{dia}: {macro} {obtido:.1f} {unidade} > máximo {limite:g} {unidade} por pessoa", "en": "{dia}: {macro} {obtido:.1f} {unidade} > maximum {limite:g} {unidade} per person"},
    "plan.viol.semana_min": {"pt": "Semana: {macro} {obtido:.1f} {unidade} < mínimo {limite:g} {unidade} por pessoa", "en": "Week: {macro} {obtido:.1f} {unidade} < minimum {limite:g} {unidade} per person"},
    "plan.viol.semana_max": {"pt": "Semana: {macro} {obtido:.1f} {unidade} > máximo {limite:g} {unidade} por pessoa", "en": "Week: {macro} {obtido:.1f} {unidade} > maximum {limite:g} {unidade} per person"},
    "plan.viol.variedade": {"pt": "Receitas insuficientes: {vagas} refeições a preencher, mas no máximo {capacidade} com {opcoes} receitas x {max_rep} repetições", "en": "Not enough recipes: {vagas} meals to fill, but at most {capacidade} with {opcoes} recipes x {max_rep} repeats"},
    "plan.prova.dia_min": {"pt": "Impossível: as melhores refeições somam no máximo {valor:.0f} {unidade} de {macro} por dia (mínimo pedido {limite:.0f})", "en": "Impossible: the best meals add up to at most {valor:.0f} {unidade} of {macro} per day (requested minimum {limite:.0f})"},
    "plan.prova.dia_max": {"pt": "Impossível: as refeições mais leves já somam {valor:.0f} {unidade} de {macro} por dia (máximo pedido {limite:.0f})", "en": "Impossible: the lightest meals already add up to {valor:.0f} {unidade} of {macro} per day (requested maximum {limite:.0f})"},
    "plan.prova.semana_min": {"pt": "Impossível: no máximo {valor:.0f} {unidade} de {macro} na semana (mínimo pedido {limite:.0f})", "en": "Impossible: at most {valor:.0f} {unidade} of {macro} for the week (requested minimum {limite:.0f})"},
    "plan.prova.semana_max": {"pt": "Impossível: no mínimo {valor:.0f} {unidade} de {macro} na semana (máximo pedido {limite:.0f})", "en": "Impossible: at least {valor:.0f} {unidade} of {macro} for the week (requested maximum {limite:.0f})"},
    "plan.sugestao.orcamento": {"pt": "Aumente o orçamento para cerca de R$ {valor:.2f} (plano mais barato encontrado que atende às metas nutricionais).", "en": "Raise the budget to about R$ {valor:.2f} (cheapest plan found that meets the nutrition targets)."},
    "plan.sugestao.orcamento_minimo": {"pt": "O plano mais barato encontrado custa R$ {valor:.2f} em compras, mesmo sem metas nutricionais.", "en": "The cheapest plan found costs R$ {valor:.2f} in purchases, even without nutrition targets."},
    "plan.sugestao.macro": {"pt": "As receitas disponíveis permitem de {minimo:.0f} a {maximo:.0f} {unidade} de {macro} por dia por pessoa.", "en": "The available recipes allow {minimo:.0f} to {maximo:.0f} {unidade} of {macro} per day per person."},
    "plan.sugestao.metas_inatingiveis": {"pt": "Mesmo sem orçamento, nenhum plano encontrado atinge as metas nutricionais com as receitas e repetições atuais.", "en": "Even without a budget, no plan found meets the nutrition targets with the current recipes and repeat limit."},
    "plan.prova.dias_min": {"pt": "Impossível: com até {max_rep} repetições por receita, {dias} dias completos somam no máximo {valor:.0f} {unidade} de {macro}, mas o mínimo diário exige {necessario:.0f}", "en": "Impossible: with at most {max_rep} repeats per recipe, {dias} full days add up to at most {valor:.0f} {unidade} of {macro}, but the daily minimum requires {necessario:.0f}"},
    "plan.prova.dias_max": {"pt": "Impossível: com até {max_rep} repetições por receita, a semana soma no mínimo {valor:.0f} {unidade} de {macro}, mas o máximo diário permite {permitido:.0f} em {dias} dias", "en": "Impossible: with at most {max_rep} repeats per recipe, the week adds up to at least {valor:.0f} {unidade} of {macro}, but the daily maximum allows {permitido:.0f} over {dias} days"},
    "plan.prova.orcamento": {"pt": "Impossível: mesmo usando todo o estoque, as compras custam no mínimo R$ {valor:.2f} (orçamento R$ {limite:.2f})", "en": "Impossible: even using all stock, purchases cost at least R$ {valor:.2f} (budget R$ {limite:.2f})"},
    "plan.sugestao.variedade": {"pt": "Aumente max_repeticoes para {valor} ou permita {livres} refeições livres (max_livres).", "en": "Raise max_repeticoes to {valor} or allow {livres} free meals (max_livres)."},
    "plan.aviso.preco_estimado": {"pt": "Preço estimado (sem oferta nas lojas) para: {itens}", "en": "Estimated price (no store offer) for: {itens}"},
    "plan.aviso.dias_parciais": {"pt": "Dias com menos refeições planejadas não têm mínimo diário cobrado: {dias}", "en": "Days with fewer planned meals are exempt from daily minimums: {dias}"},
    "plan.resumo": {"pt": "Compras estimadas R$ {custo:.2f} · {refeicoes} refeições · {kcal:.0f} kcal/dia e {proteina:.0f} g proteína/dia por pessoa (média)", "en": "Estimated purchases R$ {custo:.2f} · {refeicoes} meals · {kcal:.0f} kcal/day and {proteina:.0f} g protein/day per person (average)"},
    "plan.livre": {"pt": "livre/sobras", "en": "free/leftovers"},
    "plan.usa_estoque": {"pt": "usa estoque", "en": "uses stock"},
    "plan.em_risco": {"pt": "Estoque que vence sem uso no período: {itens}", "en": "Stock expiring unused in this period: {itens}"},
    "ref.cafe": {"pt": "café", "en": "breakfast"},
    "ref.almoco": {"pt": "almoço", "en": "lunch"},
    "ref.lanche": {"pt": "lanche", "en": "snack"},
    "ref.jantar": {"pt": "jantar", "en": "dinner"},
    "plan.tabela.dias": {"pt": "Por dia (por pessoa):", "en": "Per day (per person):"},
    "plan.tabela.dia": {"pt": "  {data}  {kcal:5.0f} kcal · {proteina:4.0f} g prot · {carbo:4.0f} g carb · {gordura:4.0f} g gord{parcial}", "en": "  {data}  {kcal:5.0f} kcal · {proteina:4.0f} g prot · {carbo:4.0f} g carb · {gordura:4.0f} g fat{parcial}"},
    "plan.tabela.parcial": {"pt": " (parcial)", "en": " (partial)"},
    "plan.tabela.compras": {"pt": "Lista de compras (estimativa):", "en": "Shopping list (estimate):"},
    "plan.tabela.estimado": {"pt": " *preço estimado", "en": " *estimated price"},
    "plan.tabela.refeicao": {"pt": "- {data} {refeicao}: {nome} · R$ {custo:.2f} · {kcal:.0f} kcal · {proteina:.0f} g prot{estoque}", "en": "- {data} {refeicao}: {nome} · R$ {custo:.2f} · {kcal:.0f} kcal · {proteina:.0f} g protein{estoque}"},
    "plan.guloso.linha": {"pt": "- {slot}: {receita}", "en": "- {slot}: {receita}"},
    "macro.kcal": {"pt": "energia", "en": "energy"},
    "macro.proteina": {"pt": "proteína", "en": "protein"},
    "macro.carbo": {"pt": "carboidratos", "en": "carbs"},
    "macro.gordura": {"pt": "gordura", "en": "fat"},
    "macro.fibra": {"pt": "fibras", "en": "fiber"},
    "macro.acucar": {"pt": "açúcar", "en": "sugar"},
    "macro.gordura_sat": {"pt": "gordura saturada", "en": "saturated fat"},
    "macro.sodio": {"pt": "sódio", "en": "sodium"},
    "macro.colesterol": {"pt": "colesterol", "en": "cholesterol"},
    # ---- general CLI output ----
    "cli.seed": {"pt": "Dados sintéticos carregados: {n} operações aplicadas em {db}.", "en": "Synthetic data loaded: {n} operations applied to {db}."},
    "cli.stock.linha": {"pt": "- {nome}: {qtd} {unidade} ({local}) · vale até {validade}", "en": "- {nome}: {qtd} {unidade} ({local}) · good until {validade}"},
    "cli.stock.sem_data": {"pt": "sem data", "en": "no date"},
    "cli.compare.mais_barato": {"pt": "Mercado mais barato: {loja} (R$ {total:.2f})", "en": "Cheapest store: {loja} (R$ {total:.2f})"},
    "cli.compare.economia": {"pt": "Economia potencial vs mais caro: R$ {valor:.2f}", "en": "Potential savings vs most expensive: R$ {valor:.2f}"},
    "cli.compare.loja": {"pt": "  #{rank} {loja}: R$ {total:.2f} ({itens}/{pedidos} itens)", "en": "  #{rank} {loja}: R$ {total:.2f} ({itens}/{pedidos} items)"},
    "cli.meal": {"pt": "{nome} ({porcoes} porções): R$ {total:.2f} total · R$ {porcao:.2f}/porção · {kcal:.0f} kcal · {proteina:.1f}g prot/porção", "en": "{nome} ({porcoes} servings): R$ {total:.2f} total · R$ {porcao:.2f}/serving · {kcal:.0f} kcal · {proteina:.1f}g protein/serving"},
    "cli.html": {"pt": "HTML offline exportado para {caminho}", "en": "Offline HTML exported to {caminho}"},
    "cli.json": {"pt": "JSON exportado para {caminho}", "en": "JSON exported to {caminho}"},
    "cli.csv": {"pt": "CSV exportado para {caminho}", "en": "CSV exported to {caminho}"},
    "cli.serve_contas": {"pt": "Modo multiusuário: contas em {contas}, cadastro por {registro}.{primeiro}", "en": "Multi-user mode: accounts in {contas}, registration: {registro}.{primeiro}"},
    "cli.serve_primeiro": {"pt": " Abra o endereço e crie a primeira conta (ela vira dona da casa).", "en": " Open the address and create the first account (it owns the household)."},
    "cli.serve_lan": {"pt": "No celular (mesma rede Wi-Fi): {url}", "en": "On a phone (same Wi-Fi): {url}"},
    "cli.aviso_rede": {"pt": "aviso: servindo em {host} SEM login: qualquer pessoa na rede vê e altera os dados. Use --contas contas.db para exigir login.", "en": "warning: serving on {host} WITHOUT login: anyone on the network can read and change the data. Use --contas contas.db to require login."},
    "cli.serve": {"pt": "comerBem offline em http://{host}:{port} (estilo: {estilo}) · Ctrl+C para sair", "en": "comerBem offline at http://{host}:{port} (style: {estilo}) · Ctrl+C to quit"},
    "cli.porta_ocupada": {"pt": "Não foi possível abrir {host}:{port} ({erro}). Tente --port {sugestao}.", "en": "Could not bind {host}:{port} ({erro}). Try --port {sugestao}."},
    "cli.erro": {"pt": "erro: {erro}", "en": "error: {erro}"},
    # ---- store-splitting shopping list ----
    "split.titulo": {"pt": "Melhor divisão em até {max} mercado(s) · custo por ida R$ {viagem:.2f}", "en": "Best split across up to {max} store(s) · trip cost R$ {viagem:.2f}"},
    "split.loja": {"pt": "{loja}: R$ {subtotal:.2f} em {n} item(ns) (+ R$ {viagem:.2f} de ida)", "en": "{loja}: R$ {subtotal:.2f} for {n} item(s) (+ R$ {viagem:.2f} trip)"},
    "split.linha": {"pt": "    - {nome}: {pacotes} x {embalagem} · R$ {custo:.2f}", "en": "    - {nome}: {pacotes} x {embalagem} · R$ {custo:.2f}"},
    "split.total": {"pt": "Total R$ {total:.2f} (itens R$ {itens:.2f} + idas R$ {viagens:.2f})", "en": "Total R$ {total:.2f} (items R$ {itens:.2f} + trips R$ {viagens:.2f})"},
    "split.economia": {"pt": "Economia de R$ {valor:.2f} vs comprar tudo em {loja} (R$ {unica:.2f})", "en": "Saves R$ {valor:.2f} vs buying everything at {loja} (R$ {unica:.2f})"},
    "split.sem_economia": {"pt": "Uma loja só já é o melhor: {loja} (R$ {unica:.2f})", "en": "A single store is already best: {loja} (R$ {unica:.2f})"},
    "split.incomparavel": {"pt": "Nenhuma loja sozinha tem todos os itens; a divisão cobre {cobertos} de {pedidos}", "en": "No single store carries every item; the split covers {cobertos} of {pedidos}"},
    "split.faltando": {"pt": "Sem oferta em nenhuma loja: {itens}", "en": "No store offers: {itens}"},
    "split.sem_itens": {"pt": "Lista de compras vazia: use --item ingrediente:qtd:unidade ou adicione itens à lista.", "en": "Shopping list is empty: use --item ingredient:qty:unit or add items to the list."},
    "split.ignorados": {"pt": "Itens da lista sem ingrediente do catálogo (fora da conta): {itens}", "en": "List items without a catalog ingredient (not priced): {itens}"},
    # ---- quickstart ----
    "qs.titulo": {"pt": "comerBem · início rápido (100% offline)", "en": "comerBem · quickstart (100% offline)"},
    "qs.banco": {"pt": "[1/5] Banco {db}: {aplicadas} operações de demonstração aplicadas ({lotes} lotes no estoque)", "en": "[1/5] Database {db}: {aplicadas} demo operations applied ({lotes} lots in stock)"},
    "qs.mercados": {"pt": "[2/5] Cesta padrão: mais barato em {loja} (R$ {total:.2f}), economia de R$ {economia:.2f}", "en": "[2/5] Default basket: cheapest at {loja} (R$ {total:.2f}), saves R$ {economia:.2f}"},
    "qs.refeicao": {"pt": "[3/5] {nome}: R$ {porcao:.2f}/porção · {kcal:.0f} kcal · {proteina:.1f} g proteína", "en": "[3/5] {nome}: R$ {porcao:.2f}/serving · {kcal:.0f} kcal · {proteina:.1f} g protein"},
    "qs.plano": {"pt": "[4/5] Plano semanal otimizado ({status}): compras R$ {custo:.2f}, {usa} refeições usam o estoque", "en": "[4/5] Optimized weekly plan ({status}): purchases R$ {custo:.2f}, {usa} meals use stock"},
    "qs.html": {"pt": "[5/5] App offline de arquivo único: {caminho}", "en": "[5/5] Single-file offline app: {caminho}"},
    "qs.servir": {"pt": "Abrindo o servidor local… (use --sem-servidor para só preparar)", "en": "Starting the local server… (use --sem-servidor to only prepare)"},
    "qs.pronto": {"pt": "Pronto. Para abrir depois: python3 -m comerbem --db {db} serve", "en": "Done. To open it later: python3 -m comerbem --db {db} serve"},
}

from comerbem.models import NUTRIENT_UNITS as MACRO_UNITS  # noqa: E402  (re-exported)


class _LocaleFormatter(string.Formatter):
    """Fixed-point numbers in PT-BR style (1.090,4) when lang == 'pt'; English unchanged."""

    def __init__(self, lang: str) -> None:
        super().__init__()
        self.lang = lang

    def format_field(self, value: Any, format_spec: str) -> str:
        if (
            self.lang == "pt"
            and isinstance(value, (int, float))
            and not isinstance(value, bool)
            and format_spec.endswith("f")
            and "," not in format_spec
        ):
            m = re.fullmatch(r"(.*?)(\.\d+)?f", format_spec)  # grouping goes right before .precision
            text = format(value, f"{m.group(1)},{m.group(2) or ''}f")
            return text.replace(",", "\0").replace(".", ",").replace("\0", ".")
        return super().format_field(value, format_spec)


def t(key: str, lang: str | None = None, **params: Any) -> str:
    """Render message `key` in `lang` (falls back to Portuguese, then to the key itself)."""
    code = resolve_lang(lang)
    entry = MESSAGES.get(key)
    if entry is None:
        return key
    template = entry.get(code) or entry.get(DEFAULT_LANG) or key
    return _LocaleFormatter(code).format(template, **params) if params else template


def macro_name(macro: str, lang: str | None = None) -> str:
    return t(f"macro.{macro}", lang)
