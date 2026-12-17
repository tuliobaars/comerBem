"""Command-line interface for comerBem (stdlib argparse only)."""

from __future__ import annotations

import argparse
import json
import pathlib
import sys
import threading
from typing import Any, Sequence

from comerbem.exporter import export_standalone_html, export_stock_csv
from comerbem.fixtures import synthetic_default_basket, synthetic_household_operations
from comerbem.i18n import LANGS, resolve_lang, t
from comerbem.meals import (
    cost_recipe,
    format_optimized_plan,
    load_catalog,
    optimize_weekly_plan,
    plan_weekly_for_store,
)
from comerbem.models import NUTRIENT_UNITS, PLAN_MACROS, BasketItem, PlanConstraints
from comerbem.normalize import (
    effective_expiry,
    extract_dates,
    is_valid_ean,
    parse_num_br,
    parse_pack_size,
    parse_scale_barcode,
    today_br,
)
from comerbem.receipts import (
    MODES as RECEIPT_MODES,
    apply_adjustments,
    build_lot_operations,
    format_preview,
    import_receipt_text,
    parse_receipt_text,
)
from comerbem.server import create_server
from comerbem.stores import compare_basket, shopping_list_basket, split_basket
from comerbem.storage import (
    SQLiteStore,
    apply_ops_once,
    export_state_json,
    inspect_jpeg_metadata,
    strip_image_metadata_file,
)

EXIT_INFEASIBLE = 3  # `plan` with constraints that no plan satisfies


def _num(value: str) -> float:
    """argparse type accepting Brazilian decimals ('150,50')."""
    parsed = parse_num_br(value)
    if parsed is None:
        raise argparse.ArgumentTypeError(f"número inválido: {value!r}")
    return parsed


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="comerbem",
        description="comerBem — gestão de estoque doméstico, validades, comparação de mercados e custo de refeições (100% offline).",
    )
    parser.add_argument(
        "--db",
        default=None,
        help="Caminho do banco SQLite (padrão: comerbem.db; usa comerhoje.db de versões antigas se existir).",
    )
    parser.add_argument(
        "--lang", choices=LANGS, default=None,
        help="Idioma das mensagens / output language: pt | en (padrão: $COMERBEM_LANG ou pt).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_quick = sub.add_parser(
        "quickstart",
        help="Tudo em um: dados de exemplo, resumo, HTML offline e servidor local.",
    )
    p_quick.add_argument("--hoje", default=None, help="Data de referência AAAA-MM-DD.")
    p_quick.add_argument("--html", default="comerbem-offline.html", help="Arquivo HTML offline gerado.")
    p_quick.add_argument("--sem-servidor", action="store_true", help="Só prepara; não abre o servidor.")
    p_quick.add_argument("--abrir", action="store_true", help="Abre o navegador quando o servidor subir.")
    p_quick.add_argument("--host", default="127.0.0.1")
    p_quick.add_argument("--port", type=int, default=8080)
    p_quick.add_argument("--framework", choices=["lumen", "neue"], default="lumen")

    p_serve = sub.add_parser("serve", help="Inicia o servidor web local offline.")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8080)
    p_serve.add_argument("--framework", choices=["lumen", "neue"], default="lumen")
    p_serve.add_argument("--sem-exemplo", action="store_true", help="Não carrega o exemplo num banco novo.")
    p_serve.add_argument("--contas", default=None, metavar="CONTAS_DB",
                         help="Ativa login e várias pessoas/casas (ex.: contas.db). O --db vira a 1ª casa.")
    p_serve.add_argument("--registro", choices=["convite", "aberto"], default="convite",
                         help="Com --contas: novas contas só com convite (padrão) ou abertas.")
    p_serve.add_argument("--cookie-segura", action="store_true",
                         help="Com --contas atrás de HTTPS: marca o cookie de sessão como Secure.")
    p_serve.add_argument("--cert", default=None, help="Certificado PEM para servir em HTTPS (app instalável/offline no celular).")
    p_serve.add_argument("--chave", default=None, help="Chave privada PEM do --cert.")
    p_serve.add_argument("--identidade-cabecalho", default=None, metavar="SEGREDO",
                         help="Integração: confia nos cabeçalhos X-Zeal-* de um proxy (programa principal) com este segredo.")
    p_serve.add_argument("--casas", default="casas", help="Pasta dos bancos por casa (com --identidade-cabecalho).")

    p_acc = sub.add_parser("contas", help="Administra contas do modo multiusuário (serve --contas).")
    p_acc.add_argument("--contas", default="contas.db", metavar="CONTAS_DB")
    acc_sub = p_acc.add_subparsers(dest="acao_contas", required=True)
    acc_sub.add_parser("listar", help="Casas e pessoas.")
    a_inv = acc_sub.add_parser("convite", help="Gera um código de convite para a casa de um dono.")
    a_inv.add_argument("email", help="E-mail de quem é dono da casa.")
    a_inv.add_argument("--dias", type=int, default=7)
    a_inv.add_argument("--usos", type=int, default=1)
    a_pw = acc_sub.add_parser("senha", help="Define uma nova senha (encerra as sessões da pessoa).")
    a_pw.add_argument("email")

    p_seed = sub.add_parser("seed-demo", help="Popula o banco SQLite com dados sintéticos de demonstração.")
    p_seed.add_argument("--hoje", default=None, help="Data de referência AAAA-MM-DD.")

    p_stock = sub.add_parser("stock", help="Lista os lotes ativos do estoque com validade efetiva.")
    p_stock.add_argument("--json", action="store_true", dest="as_json")

    p_cmp = sub.add_parser("compare", help="Compara uma cesta de compras entre os mercados sintéticos.")
    p_cmp.add_argument(
        "--item",
        action="append",
        default=[],
        help="Item no formato ingrediente_id:quantidade:unidade (ex.: arroz_branco:2:kg).",
    )
    p_cmp.add_argument("--json", action="store_true", dest="as_json")
    _add_split_args(p_cmp, with_flag=True)

    p_split = sub.add_parser(
        "split-list",
        help="Divide a lista de compras entre mercados (padrão: a lista salva no banco).",
    )
    p_split.add_argument("--item", action="append", default=[], help="Item ingrediente_id:quantidade:unidade (substitui a lista salva).")
    p_split.add_argument("--json", action="store_true", dest="as_json")
    _add_split_args(p_split, with_flag=False)

    p_meal = sub.add_parser("meal-cost", help="Calcula custo por porção e macros de uma receita.")
    p_meal.add_argument("receita_id", help="ID da receita do catálogo (ex.: nhoque_ao_sugo).")
    p_meal.add_argument("--porcoes", type=int, default=None)
    p_meal.add_argument("--json", action="store_true", dest="as_json")

    p_plan = sub.add_parser(
        "plan",
        help="Plano semanal FEFO; com restrições (orçamento, macros) usa o otimizador.",
        description=(
            "Sem restrições: planejador guloso FEFO (compatível com a v1). Qualquer restrição abaixo, "
            "ou --otimizar, usa o otimizador com orçamento, limites de macros por pessoa, teto de "
            f"repetições e relatório de inviabilidade (código de saída {EXIT_INFEASIBLE} se inviável)."
        ),
    )
    p_plan.add_argument("--pessoas", type=int, default=2)
    p_plan.add_argument("--json", action="store_true", dest="as_json")
    opt = p_plan.add_argument_group("otimizador")
    opt.add_argument("--otimizar", action="store_true", help="Usa o otimizador mesmo sem restrições.")
    opt.add_argument("--objetivo", choices=["equilibrio", "custo"], default="equilibrio",
                     help="equilibrio: compras + desperdício - urgência FEFO; custo: só compras.")
    opt.add_argument("--orcamento", type=_num, default=None, help="Teto de compras estimadas no período (R$).")
    for macro in PLAN_MACROS:
        unit = "kcal" if macro == "kcal" else "g"
        for period, label in (("dia", "por dia"), ("semana", "na semana")):
            flag = f"--{macro.replace('_', '-')}" + ("" if period == "dia" else "-semana")
            for bound in ("min", "max"):
                opt.add_argument(
                    f"{flag}-{bound}", type=_num, default=None, dest=f"{macro}_{period}_{bound}",
                    help=f"{bound} de {macro} {label} por pessoa ({unit}).",
                )
    opt.add_argument("--max-repeticoes", type=int, default=None, help="Vezes que uma receita pode repetir (padrão 2).")
    opt.add_argument("--permitir-seguidas", action="store_true", help="Permite a mesma receita em refeições seguidas.")
    opt.add_argument("--max-livres", type=int, default=None, help="Refeições que podem ficar livres (sobras/fora).")
    opt.add_argument("--peso-urgencia", type=_num, default=None, help="R$ por unidade de urgência FEFO (padrão 15).")
    opt.add_argument("--acompanhamentos", default=None,
                     help="Receitas servidas com cada 'mistura' (padrão arroz_branco,feijao_carioca; '' = nenhum).")
    opt.add_argument("--tipos", default=None, help="Tipos de receita (padrão prato_unico,mistura).")
    opt.add_argument("--dias", type=int, default=7)
    opt.add_argument("--refeicoes", default="almoco,jantar", help="Refeições por dia (ex.: almoco,jantar).")
    opt.add_argument("--inicio", default=None, help="Primeiro dia do plano AAAA-MM-DD (padrão: hoje).")
    opt.add_argument("--hoje", default=None, help="Data de referência AAAA-MM-DD.")

    p_html = sub.add_parser("export-html", help="Exporta o aplicativo HTML autônomo 100%% offline.")
    p_html.add_argument("--output", "-o", default="comerbem-offline.html")
    p_html.add_argument("--framework", choices=["lumen", "neue"], default="lumen")
    p_html.add_argument("--vazio", action="store_true", help="Não embute o exemplo quando o banco está vazio.")

    p_exp = sub.add_parser("export-json", help="Exporta estado e ofertas em JSON.")
    p_exp.add_argument("--output", "-o", default="comerbem-estado.json")

    p_csv = sub.add_parser("export-csv", help="Exporta estoque ativo em CSV.")
    p_csv.add_argument("--output", "-o", default="comerbem-estoque.csv")

    p_meta = sub.add_parser("strip-metadata", help="Remove GPS e metadados EXIF de fotos JPEG/PNG sem perda.")
    p_meta.add_argument("caminhos", nargs="+")
    p_meta.add_argument("--saida", default=None)
    p_meta.add_argument("--verificar", action="store_true")

    p_date = sub.add_parser("parse-date", help="Extrai datas de validade de um texto de rótulo.")
    p_date.add_argument("texto")
    p_date.add_argument("--hoje", default=None)

    p_ean = sub.add_parser("parse-ean", help="Valida EAN/GTIN ou decodifica etiqueta de balança (prefixo 2).")
    p_ean.add_argument("codigo")

    p_pack = sub.add_parser("parse-pack", help="Interpreta tamanho de embalagem (ex.: 2x500g, 6x350ml).")
    p_pack.add_argument("embalagem")

    p_cat = sub.add_parser("catalogo", help="Mantém o catálogo: novos ingredientes/receitas (sempre pede a classificação).")
    cat_sub = p_cat.add_subparsers(dest="acao_catalogo", required=True)
    c_add = cat_sub.add_parser("adicionar", help="Reconhece o nome; salva como sinônimo, variante ou item novo.")
    c_add.add_argument("nomes", nargs="*", help="Nomes a adicionar.")
    c_add.add_argument("--arquivo", default=None, help="Arquivo com um nome por linha.")
    c_add.add_argument("--dados", default=None, help="Pasta de dados (padrão: comerbem/data).")
    c_rec = cat_sub.add_parser("adicionar-receita", help="Cadastra receita: 1ª linha 'Nome | tipo | porções', depois ingredientes.")
    c_rec.add_argument("arquivo", nargs="?", default="-", help="Arquivo de texto ('-' = entrada padrão).")
    c_rec.add_argument("--dados", default=None)
    c_chk = cat_sub.add_parser("verificar", help="Valida o catálogo (nomes únicos, unidades, receitas e conversões).")
    c_chk.add_argument("--dados", default=None)

    p_sau = sub.add_parser("saude", help="Perfis de autoridades de saúde (OMS, ANVISA...) -> metas e selos.")
    sau_sub = p_sau.add_subparsers(dest="acao_saude", required=True)
    s_list = sau_sub.add_parser("listar", help="Lista os perfis disponíveis.")
    s_show = sau_sub.add_parser("mostrar", help="Mostra as metas que o perfil geraria (sem gravar).")
    s_show.add_argument("perfil")
    s_new = sau_sub.add_parser("novo", help="Cria um perfil a partir do modelo (valores pendentes).")
    s_new.add_argument("perfil")
    s_new.add_argument("--nome", required=True)
    s_new.add_argument("--autoridade", required=True)
    s_val = sau_sub.add_parser("validar", help="Valida estrutura, citações e valores (todos ou um perfil).")
    s_val.add_argument("perfil", nargs="?", default=None)
    s_ver = sau_sub.add_parser("verificar", help="Registra que uma pessoa conferiu os valores com as publicações.")
    s_ver.add_argument("perfil")
    s_ver.add_argument("--por", required=True, help="Nome de quem conferiu.")
    s_app = sau_sub.add_parser("aplicar", help="Grava metas e selos do perfil no banco (--db).")
    s_app.add_argument("perfil")
    s_app.add_argument("--permitir-nao-verificado", action="store_true",
                       help="Aplica mesmo sem conferência (só para testes).")
    for sp in (s_list, s_show, s_new, s_val, s_ver, s_app):
        sp.add_argument("--pasta", default=None, help="Pasta dos perfis (padrão: comerbem/data/perfis_saude).")
    for sp in (s_show, s_app):
        sp.add_argument("--fracao", type=_num, default=None,
                        help="Parte do dia nas refeições planejadas (padrão 0,6 ~ almoço + jantar).")
        sp.add_argument("--peso", type=_num, default=None, help="Peso em kg (metas em g/kg).")

    p_rcpt = sub.add_parser(
        "parse-receipt",
        help="Interpreta cupom de mercado ou lista da despensa (texto livre) e prevê/importa lotes.",
    )
    p_rcpt.add_argument(
        "arquivo", nargs="?", default="-",
        help="Arquivo de texto ou HTML da NFC-e ('-' = entrada padrão).",
    )
    p_rcpt.add_argument("--texto", default=None, help="Texto direto (em vez de arquivo).")
    p_rcpt.add_argument("--modo", choices=RECEIPT_MODES, default="auto")
    p_rcpt.add_argument("--hoje", default=None, help="Data de referência AAAA-MM-DD (datas relativas).")
    p_rcpt.add_argument("--data-compra", default=None, help="Data da compra (padrão: do cupom ou hoje).")
    p_rcpt.add_argument(
        "--ajustes", default=None,
        help='Correções por chave de item em JSON ou arquivo .json (ex.: \'{"15": {"ingrediente_id": "leite_uht"}}\').',
    )
    p_rcpt.add_argument("--importar", action="store_true", help="Grava os lotes no banco (--db).")
    p_rcpt.add_argument("--incluir-incertos", action="store_true", help="Importa também itens 'incerto'.")
    p_rcpt.add_argument("--dividir-embalagens", action="store_true", help="Um lote por embalagem (ex.: 12 caixas de leite).")
    p_rcpt.add_argument("--aprender", action="store_true", help="Aprende sinônimos/GTINs das correções.")
    p_rcpt.add_argument("--json", action="store_true", dest="as_json")

    p_scan = sub.add_parser(
        "scan-label",
        help="Lê validade, código de barras e etiqueta de balança de uma imagem (visão clássica 100%% offline).",
    )
    p_scan.add_argument("caminho", nargs="?", default=None, help="Caminho da imagem (PNG/JPEG/PGM/PPM).")
    p_scan.add_argument("--exemplo", default=None, help="ID de uma amostra sintética (ex.: molho_dotmatrix_foil).")
    p_scan.add_argument("--listar-exemplos", action="store_true", help="Lista os IDs das amostras sintéticas.")
    p_scan.add_argument("--hoje", default=None, help="Data de referência AAAA-MM-DD.")
    p_scan.add_argument("--roi", default=None, help="Região normalizada x,y,w,h (ex.: 0.1,0.2,0.8,0.4).")
    p_scan.add_argument("--strip-out", default=None, help="Grava cópia da imagem sem metadados EXIF/GPS.")
    p_scan.add_argument("--json", action="store_true", dest="as_json")

    p_atlas = sub.add_parser(
        "atlas",
        help="Atlas culinário mundial (300.000 AEC - 2026 EC): épocas, globo, substituições e resgate FEFO.",
    )
    atlas_sub = p_atlas.add_subparsers(dest="acao_atlas", required=True)
    a_ep = atlas_sub.add_parser("epochs", help="Lista as 9 épocas históricas.")
    a_ep.add_argument("--json", action="store_true", dest="as_json")

    a_pins = atlas_sub.add_parser("pins", help="Lista e filtra pinos geográficos/históricos.")
    a_pins.add_argument("--epoch", default=None)
    a_pins.add_argument("--region", default=None)
    a_pins.add_argument("--latam", action="store_true")
    a_pins.add_argument("--search", default=None)
    a_pins.add_argument("--year", type=int, default=None)
    a_pins.add_argument("--json", action="store_true", dest="as_json")

    a_tune = atlas_sub.add_parser("tune", help="Encontra os pinos mais próximos de uma coordenada (lat, lon).")
    a_tune.add_argument("--lat", type=float, required=True)
    a_tune.add_argument("--lon", type=float, required=True)
    a_tune.add_argument("--epoch", default=None)
    a_tune.add_argument("--region", default=None)
    a_tune.add_argument("--latam", action="store_true")
    a_tune.add_argument("--limit", type=int, default=5)
    a_tune.add_argument("--json", action="store_true", dest="as_json")

    a_resc = atlas_sub.add_parser("rescue", help="Casa lotes ativos/próximos do vencimento com pratos históricos.")
    a_resc.add_argument("--hoje", default=None)
    a_resc.add_argument("--epoch", default=None)
    a_resc.add_argument("--region", default=None)
    a_resc.add_argument("--lineage", default=None)
    a_resc.add_argument("--latam", action="store_true")
    a_resc.add_argument("--limit", type=int, default=12)
    a_resc.add_argument("--json", action="store_true", dest="as_json")

    a_sub = atlas_sub.add_parser("substitute", help="Calcula substituições entre ingredientes ou plano de um prato.")
    a_sub.add_argument("source_key", nargs="?", default=None, help="Ingrediente de origem (ou omita com --dish).")
    a_sub.add_argument("--target", default=None)
    a_sub.add_argument("--dish", default=None, help="Gera plano de adaptação completo para um dish_id.")
    a_sub.add_argument("--diet", action="append", default=[])
    a_sub.add_argument("--exclude-allergen", action="append", default=[])
    a_sub.add_argument("--modern", action="store_true")
    a_sub.add_argument("--max-hops", type=int, default=4)
    a_sub.add_argument("--limit", type=int, default=10)
    a_sub.add_argument("--mode", choices=["dijkstra", "bfs"], default="dijkstra")
    a_sub.add_argument("--json", action="store_true", dest="as_json")

    a_scale = atlas_sub.add_parser("scale", help="Escala um prato do Atlas em medidas métricas e imperiais.")
    a_scale.add_argument("dish_id")
    a_scale.add_argument("--servings", type=float, default=None)
    a_scale.add_argument("--multiplier", type=float, default=None)
    a_scale.add_argument("--json", action="store_true", dest="as_json")

    a_cmp = atlas_sub.add_parser("compare", help="Compara dois pinos históricos/geográficos lado a lado.")
    a_cmp.add_argument("pin_a")
    a_cmp.add_argument("pin_b")
    a_cmp.add_argument("--json", action="store_true", dest="as_json")

    a_val = atlas_sub.add_parser("validate", help="Valida a integridade do corpus offline do Atlas.")
    a_val.add_argument("--json", action="store_true", dest="as_json")

    return parser


def _add_split_args(p: argparse.ArgumentParser, with_flag: bool) -> None:
    if with_flag:
        p.add_argument("--split", action="store_true", help="Divide a cesta entre mercados em vez de comparar lojas inteiras.")
    p.add_argument("--max-lojas", type=int, default=2, dest="max_stores", help="Máximo de mercados a visitar (padrão 2).")
    p.add_argument("--custo-viagem", type=_num, default=0.0, dest="trip_cost", help="Custo de cada ida a um mercado em R$ (padrão 0).")


def _print_split(plan: Any, lang: str) -> None:
    print(t("split.titulo", lang, max=plan.max_stores, viagem=plan.trip_cost_brl))
    for sl in plan.lojas:
        print(t("split.loja", lang, loja=sl.loja, subtotal=sl.subtotal, n=len(sl.linhas), viagem=sl.custo_viagem))
        by_id = {line.ingrediente_id: line for line in sl.linhas}
        for sec in sl.secoes:
            print(f"  [{sec['secao']}]")
            for ing_id in sec["itens"]:
                line = by_id[ing_id]
                print(t("split.linha", lang, nome=line.ingrediente_nome, pacotes=line.packs_needed,
                        embalagem=line.offer.embalagem, custo=line.pack_cost))
    print(t("split.total", lang, total=plan.total, itens=plan.total_itens, viagens=plan.custo_viagens))
    if plan.economia_vs_loja_unica is None:
        print(t("split.incomparavel", lang, cobertos=plan.itens_cobertos, pedidos=plan.itens_pedidos))
    elif plan.economia_vs_loja_unica > 0:
        print(t("split.economia", lang, valor=plan.economia_vs_loja_unica, loja=plan.melhor_loja_unica, unica=plan.total_loja_unica))
    else:
        print(t("split.sem_economia", lang, loja=plan.melhor_loja_unica, unica=plan.total_loja_unica))
    if plan.itens_faltando:
        print(t("split.faltando", lang, itens=", ".join(plan.itens_faltando)))


def _run_split(args: argparse.Namespace, store: SQLiteStore, cat: dict[str, Any], lang: str, from_list: bool) -> int:
    skipped: list[str] = []
    if args.item:
        basket = _parse_basket_args(args.item)
    elif from_list:
        basket, skipped = shopping_list_basket(store, cat)
    else:
        basket = synthetic_default_basket()
    if not basket:
        print(t("split.sem_itens", lang), file=sys.stderr)
        return 1
    try:
        plan = split_basket(basket, store.store_offers(), cat, max_stores=args.max_stores, trip_cost_brl=args.trip_cost)
    except (KeyError, ValueError) as exc:
        print(t("cli.erro", lang, erro=exc.args[0] if exc.args else exc), file=sys.stderr)
        return 1
    if args.as_json:
        print(json.dumps({**plan.to_dict(), "ignorados": skipped}, indent=2, ensure_ascii=False))
    else:
        _print_split(plan, lang)
        if skipped:
            print(t("split.ignorados", lang, itens=", ".join(skipped)))
    return 0


def _parse_basket_args(raw_items: list[str]) -> list[BasketItem]:
    if not raw_items:
        return synthetic_default_basket()
    basket: list[BasketItem] = []
    for spec in raw_items:
        parts = spec.split(":")
        if len(parts) != 3:
            raise ValueError(f"item inválido (use id:qtd:unidade): {spec}")
        basket.append(BasketItem(ingrediente_id=parts[0], quantidade=float(parts[1]), unidade=parts[2]))
    return basket


# ---------- receipts ----------


def _read_receipt_input(args: argparse.Namespace) -> str:
    if args.texto is not None:
        return args.texto
    if args.arquivo == "-":
        return sys.stdin.read()
    return pathlib.Path(args.arquivo).read_text(encoding="utf-8")


def _load_adjustments(raw: str | None) -> dict[str, Any] | None:
    if not raw:
        return None
    candidate = pathlib.Path(raw)
    text = candidate.read_text(encoding="utf-8") if raw.endswith(".json") and candidate.is_file() else raw
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("ajustes deve ser um objeto JSON {chave: {...}}")
    return {str(k): v for k, v in data.items()}


def _run_parse_receipt(args: argparse.Namespace, lang: str) -> int:
    try:
        text = _read_receipt_input(args)
        ajustes = _load_adjustments(args.ajustes)
    except (OSError, ValueError) as exc:
        print(t("cli.erro", lang, erro=exc), file=sys.stderr)
        return 1

    db_path = pathlib.Path(args.db)
    # Preview never creates a database; it only reads learned synonyms if one exists.
    store = SQLiteStore(args.db) if (args.importar or db_path.is_file()) else None
    cat = load_catalog()
    try:
        if args.importar:
            result = import_receipt_text(
                store,
                text,
                modo=args.modo,
                ajustes=ajustes,
                incluir_incertos=args.incluir_incertos,
                dividir_embalagens=args.dividir_embalagens,
                aprender=args.aprender,
                today=args.hoje,
                data_compra=args.data_compra,
                catalog=cat,
                lang=lang,
            )
            if args.as_json:
                print(json.dumps(result, indent=2, ensure_ascii=False))
            else:
                print(t("rcb.importado", lang, lotes=len(result["lotes"]), aplicadas=result["aplicadas"],
                        duplicadas=result["duplicadas"], puladas=len(result["puladas"])))
                for skipped in result["puladas"]:
                    print(f"  - L{skipped['chave']} {skipped['descricao']} ({skipped['status']})")
            return 0

        analysis = parse_receipt_text(
            text, modo=args.modo, catalog=cat, store=store, today=args.hoje,
            data_compra=args.data_compra, lang=lang,
        )
        if ajustes:
            analysis = apply_adjustments(analysis, ajustes, catalog=cat, store=store)
        ops = build_lot_operations(
            analysis,
            incluir_incertos=args.incluir_incertos,
            dividir_embalagens=args.dividir_embalagens,
            aprender=args.aprender,
        )
        if args.as_json:
            print(json.dumps({"analise": analysis.to_dict(), "operacoes": ops}, indent=2, ensure_ascii=False))
        else:
            print(format_preview(analysis, lang))
            print(t("rcb.preview.dica", lang))
        return 0
    except (KeyError, ValueError) as exc:
        print(t("cli.erro", lang, erro=exc.args[0] if exc.args else exc), file=sys.stderr)
        return 1
    finally:
        if store is not None:
            store.close()


# ---------- meal plan ----------


def _plan_constraints(args: argparse.Namespace) -> dict[str, Any] | None:
    """Collect optimizer constraints from flags; None when the greedy v1 planner applies."""
    data: dict[str, Any] = {}
    if args.orcamento is not None:
        data["orcamento"] = args.orcamento
    for macro in PLAN_MACROS:
        for period in ("dia", "semana"):
            for bound in ("min", "max"):
                key = f"{macro}_{period}_{bound}"
                if getattr(args, key) is not None:
                    data[key] = getattr(args, key)
    for key in ("max_repeticoes", "max_livres", "peso_urgencia"):
        if getattr(args, key) is not None:
            data[key] = getattr(args, key)
    if args.permitir_seguidas:
        data["sem_repetir_seguidas"] = False
    if args.acompanhamentos is not None:
        data["acompanhamentos"] = args.acompanhamentos
    if args.tipos is not None:
        data["tipos"] = args.tipos
    if not data and not args.otimizar and args.objetivo == "equilibrio":
        return None
    return data


def _run_plan(args: argparse.Namespace, store: SQLiteStore, cat: dict[str, Any], lang: str) -> int:
    constraints = _plan_constraints(args)
    if constraints is None:
        plan = plan_weekly_for_store(store, people=args.pessoas, catalog=cat)
        if args.as_json:
            print(json.dumps(plan, indent=2, ensure_ascii=False))
        else:
            for entry in plan["plano"]:
                print(t("plan.guloso.linha", lang, slot=entry["slot"], receita=entry.get("receita") or t("plan.livre", lang)))
        return 0
    try:
        result = optimize_weekly_plan(
            store,
            people=args.pessoas,
            constraints=PlanConstraints.from_dict(constraints),
            catalog=cat,
            today=args.hoje,
            lang=lang,
            days=args.dias,
            meals=[m.strip() for m in args.refeicoes.split(",") if m.strip()],
            start_date=args.inicio,
            objective=args.objetivo,
        )
    except (KeyError, ValueError) as exc:
        print(t("cli.erro", lang, erro=exc.args[0] if exc.args else exc), file=sys.stderr)
        return 1
    if args.as_json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print(format_optimized_plan(result, lang))
    return 0 if result["status"] == "ok" else EXIT_INFEASIBLE


# ---------- catalog maintenance ----------


def _ask(question: str) -> str:
    return input(question)  # looked up at call time (tests replace builtins.input)


def _run_catalog(args: argparse.Namespace) -> int:
    from comerbem.catalogo import CatalogFiles, add_ingredient_interactive, add_recipe_interactive, check_catalog

    files = CatalogFiles(args.dados)
    try:
        if args.acao_catalogo == "verificar":
            problems, stats = check_catalog(files)
            print(f"{stats['ingredientes']} ingredientes · {stats['receitas']} receitas · {stats['conversoes']} conversões")
            for problem in problems:
                print(f"  ! {problem}")
            return 1 if problems else 0
        if args.acao_catalogo == "adicionar":
            names = list(args.nomes)
            if args.arquivo:
                names += [l.strip() for l in pathlib.Path(args.arquivo).read_text(encoding="utf-8").splitlines() if l.strip()]
            if not names:
                names = [input("Nome do ingrediente: ")]
            for name in names:
                add_ingredient_interactive(name, files, ask=_ask)
            return 0
        if args.arquivo == "-":
            text = sys.stdin.read()
            try:  # the recipe came through stdin: read the answers from the terminal
                tty = open("/dev/tty", encoding="utf-8")  # noqa: SIM115
            except OSError:
                tty = None

            def ask_tty(question: str) -> str:
                if tty is None:
                    raise EOFError
                print(question, end="", flush=True)
                line = tty.readline()
                if not line:
                    raise EOFError
                return line.rstrip("\n")

            try:
                add_recipe_interactive(text, files, ask=ask_tty)
            finally:
                if tty is not None:
                    tty.close()
        else:
            add_recipe_interactive(pathlib.Path(args.arquivo).read_text(encoding="utf-8"), files, ask=_ask)
        return 0
    except (KeyError, ValueError, OSError) as exc:
        print(f"erro: {exc.args[0] if exc.args else exc}", file=sys.stderr)
        return 1
    except (EOFError, KeyboardInterrupt):
        print("\ncancelado", file=sys.stderr)
        return 1


# ---------- health-authority profiles ----------


def _run_saude(args: argparse.Namespace) -> int:
    from comerbem import saude

    folder = pathlib.Path(args.pasta) if args.pasta else None
    fracao = saude.DEFAULT_FRACAO if getattr(args, "fracao", None) is None else float(args.fracao)
    try:
        if args.acao_saude == "listar":
            for p in saude.list_profiles(folder):
                status = "conferido" if p["verificado"] else "NÃO conferido"
                print(f"{p['id']:<28} {status:<14} {p['metas']} metas · {p['selos']} selos  {p['nome']}")
            return 0
        if args.acao_saude == "novo":
            path = saude.new_profile(args.perfil, args.nome, args.autoridade, folder)
            print(f"criado: {path}\npreencha publicações, valores e 'ref' de cada valor; depois: saude validar {args.perfil}")
            return 0
        if args.acao_saude == "validar":
            if args.perfil:
                targets = [saude.load_profile(args.perfil, folder)]
            else:
                targets = [saude.load_profile(p["arquivo"]) for p in saude.list_profiles(folder)]
            bad = 0
            for prof in targets:
                rep = saude.validate_profile(prof)
                flag = "ok" if rep.ok else "ERRO"
                print(f"{prof.get('id')}: {flag} ({len(rep.erros)} erros, {len(rep.avisos)} avisos)"
                      + ("" if prof.get("verificado") else " — não conferido"))
                for e in rep.erros:
                    print(f"  ! {e}")
                for a in rep.avisos:
                    print(f"  - {a}")
                bad += not rep.ok
            return 1 if bad else 0
        if args.acao_saude == "verificar":
            prof = saude.mark_verified(args.perfil, args.por, folder)
            print(f"{prof['id']}: conferido por {prof['verificado_por']} em {prof['verificado_em']}")
            return 0
        prof = saude.load_profile(args.perfil, folder)
        if args.acao_saude == "mostrar":
            goals, limits, notes = saude.profile_to_goals(prof, fracao=fracao, peso_kg=args.peso)
            print(f"{prof['nome']} — {prof['autoridade']}"
                  + ("" if prof.get("verificado") else "  [NÃO conferido com as publicações]"))
            for nutrient, spec in goals.items():
                unit = NUTRIENT_UNITS[nutrient]
                lo = "-" if spec["min"] is None else f"{spec['min']:g}"
                hi = "-" if spec["max"] is None else f"{spec['max']:g}"
                print(f"  {nutrient:<12} min {lo:>7}  max {hi:>7} {unit}/pessoa (refeições planejadas)")
            for nutrient, value in limits.items():
                print(f"  selo 'alto em {nutrient}': >= {value:g} {NUTRIENT_UNITS[nutrient]}/100 g")
            for note in notes:
                print(f"  · {note}")
            return 0
        # aplicar
        store = SQLiteStore(args.db)
        try:
            current = (store.state().get("config") or {}).get("metas")
            ops = saude.apply_operations(prof, fracao=fracao, peso_kg=args.peso,
                                         permitir_nao_verificado=args.permitir_nao_verificado,
                                         metas_atuais=current)
            applied = apply_ops_once(store, ops)
        finally:
            store.close()
        aviso = "" if prof.get("verificado") else " (perfil NÃO conferido)"
        print(f"{prof['id']}: {applied} operações gravadas em {args.db}{aviso}")
        return 0
    except (KeyError, ValueError, OSError) as exc:
        print(f"erro: {exc.args[0] if exc.args else exc}", file=sys.stderr)
        return 1


# ---------- classical vision (scan-label) ----------


def _parse_roi_arg(raw: str | None) -> tuple[float, float, float, float] | None:
    if not raw:
        return None
    parts = [p.strip() for p in raw.split(",")]
    if len(parts) != 4:
        raise ValueError("roi deve ter 4 números separados por vírgula: x,y,w,h")
    vals = tuple(float(p) for p in parts)
    return (vals[0], vals[1], vals[2], vals[3])


def _run_scan_label(args: argparse.Namespace, lang: str) -> int:
    from comerbem.vision import read_label_image, strip_metadata_safely
    from comerbem.vision_fixtures import get_synthetic_sample, list_synthetic_samples

    if args.listar_exemplos:
        samples = list_synthetic_samples()
        if args.as_json:
            print(json.dumps(samples, indent=2, ensure_ascii=False))
        else:
            for s in samples:
                print(f"{s['id']:<28} {s.get('formato', ''):<5} {s.get('titulo', '')}")
        return 0

    try:
        roi = _parse_roi_arg(args.roi)
        if args.exemplo:
            sample = get_synthetic_sample(args.exemplo)
            image_bytes = sample["bytes"]
        elif args.caminho:
            image_bytes = pathlib.Path(args.caminho).read_bytes()
        else:
            raise ValueError("informe o caminho da imagem, --exemplo <id> ou --listar-exemplos")
    except (OSError, KeyError, ValueError) as exc:
        print(t("cli.erro", lang, erro=exc.args[0] if exc.args else exc), file=sys.stderr)
        return 1

    if args.strip_out:
        clean_bytes, _ = strip_metadata_safely(image_bytes)
        pathlib.Path(args.strip_out).write_bytes(clean_bytes)

    db_path = pathlib.Path(args.db)
    store = SQLiteStore(args.db) if db_path.is_file() else None
    cat = load_catalog()
    try:
        res = read_label_image(image_bytes, today=args.hoje, roi=roi, store=store, catalog=cat)
    except (KeyError, ValueError) as exc:
        print(t("cli.erro", lang, erro=exc.args[0] if exc.args else exc), file=sys.stderr)
        return 1
    finally:
        if store is not None:
            store.close()

    if args.as_json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        val = res.get("validade") or "não identificada"
        conf = int(round((res.get("confianca") or 0) * 100))
        print(f"Validade: {val} ({conf}% confiança)")
        if res.get("gtin"):
            print(f"GTIN: {res['gtin']}")
        if res.get("produto_sugerido"):
            prod = res["produto_sugerido"]
            print(f"Produto: {prod.get('nome') or prod.get('ingrediente_id')} ({prod.get('via', '')})")
        if res.get("receitas_sugeridas"):
            print("Receitas: " + ", ".join(r.get("nome", "") for r in res["receitas_sugeridas"][:3]))
    return 0


# ---------- world cuisine atlas (atlas) ----------


def _run_atlas(args: argparse.Namespace, lang: str) -> int:
    from comerbem import atlas

    try:
        if args.acao_atlas == "epochs":
            rows = atlas.list_epochs()
            if args.as_json:
                print(json.dumps(rows, indent=2, ensure_ascii=False))
            else:
                for ep in rows:
                    print(f"{ep['order']}. {ep['id']:<24} {ep['start_year']}..{ep['end_year']}  {ep.get('name_pt') or ep.get('name')}")
            return 0

        if args.acao_atlas == "pins":
            rows = atlas.list_pins(
                epoch_id=args.epoch, region_group=args.region, focus_latam=args.latam,
                search=args.search, year=args.year,
            )
            if args.as_json:
                print(json.dumps(rows, indent=2, ensure_ascii=False))
            else:
                for p in rows:
                    print(f"{p['id']:<28} {p['region_group']:<14} {p['start_year']}..{p['end_year']}  {p['name']}")
            return 0

        if args.acao_atlas == "tune":
            rows = atlas.nearest_pins(
                args.lat, args.lon, epoch_id=args.epoch, region_group=args.region,
                focus_latam=args.latam, limit=args.limit,
            )
            if args.as_json:
                print(json.dumps(rows, indent=2, ensure_ascii=False))
            else:
                for p in rows:
                    print(f"{p['id']:<28} {p['distance_km']:>8.1f} km  {p['name']}")
            return 0

        if args.acao_atlas == "rescue":
            store = SQLiteStore(args.db)
            cat = load_catalog()
            try:
                lots = store.state()["lotes"]
                rows = atlas.match_pantry_to_atlas(
                    lots, catalog=cat, today=args.hoje, epoch_id=args.epoch,
                    region_group=args.region, lineage=args.lineage, focus_latam=args.latam, limit=args.limit,
                )
            finally:
                store.close()
            if args.as_json:
                print(json.dumps(rows, indent=2, ensure_ascii=False))
            else:
                for m in rows:
                    d = m["dish"]
                    print(f"{d['id']:<30} score={m['score']} cov={m['coverage']} rescue={m['rescue_count']}  {d.get('name_pt') or d['name']}")
            return 0

        if args.acao_atlas == "substitute":
            if args.dish:
                res = atlas.generate_recipe_plan(
                    args.dish, required_dietary=tuple(args.diet), exclude_allergens=tuple(args.exclude_allergen),
                    prefer_modern=args.modern, max_hops=args.max_hops,
                )
                if args.as_json:
                    print(json.dumps(res, indent=2, ensure_ascii=False))
                else:
                    print(f"{res['dish_id']}: fidelity={res['overall_fidelity']} subs={res['substituted_count']}")
                return 0
            if not args.source_key:
                raise ValueError("informe source_key ou --dish <dish_id>")
            paths = atlas.find_substitutions(
                args.source_key, target_key=args.target, required_dietary=tuple(args.diet),
                exclude_allergens=tuple(args.exclude_allergen), modern_only=args.modern,
                max_hops=args.max_hops, limit=args.limit, mode=args.mode,
            )
            if args.as_json:
                print(json.dumps(paths, indent=2, ensure_ascii=False))
            else:
                for p in paths:
                    print(f"{p['source_name']} -> {p['target_name']} (hops={p['hops']}, fid={p['fidelity_score']})")
            return 0

        if args.acao_atlas == "scale":
            res = atlas.scale_dish(args.dish_id, target_servings=args.servings, multiplier=args.multiplier)
            if args.as_json:
                print(json.dumps(res, indent=2, ensure_ascii=False))
            else:
                print(f"{res['dish_id']} ({res['target_servings']} porções, ~{res['total_grams']} g):")
                for it in res["ingredients"]:
                    print(f"  - {it['ingredient_name']}: {it['metric_display']} / {it['imperial_display']}")
            return 0

        if args.acao_atlas == "compare":
            res = atlas.compare_pins(args.pin_a, args.pin_b)
            if args.as_json:
                print(json.dumps(res, indent=2, ensure_ascii=False))
            else:
                print(f"{res['pin_a']['name']} vs {res['pin_b']['name']} ({res['distance_km']} km, {res['year_gap_years']} anos)")
            return 0

        if args.acao_atlas == "validate":
            rep = atlas.validate_atlas_corpus()
            if args.as_json:
                print(json.dumps(rep, indent=2, ensure_ascii=False))
            else:
                print(f"atlas: {'ok' if rep['ok'] else 'ERRO'} ({rep['epochs']} épocas, {rep['pins']} pinos, {rep['dishes']} pratos, {rep['ingredients']} ingredientes, {rep['substitutions']} substituições)")
            return 0 if rep["ok"] else 1
    except (KeyError, ValueError, OSError) as exc:
        print(t("cli.erro", lang, erro=exc.args[0] if exc.args else exc), file=sys.stderr)
        return 1
    return 0


# ---------- accounts (multi-user server) ----------


def _run_accounts(args: argparse.Namespace) -> int:
    import getpass

    from comerbem.contas import AccountStore, AuthError

    if not pathlib.Path(args.contas).exists():
        print(f"erro: {args.contas} não existe (crie com: serve --contas {args.contas})", file=sys.stderr)
        return 1
    contas = AccountStore(args.contas)
    try:
        if args.acao_contas == "listar":
            for casa in contas.summary():
                print(f"{casa['nome']}  [{casa['id']}]  {casa['arquivo']}")
                for m in casa["membros"]:
                    print(f"  - {m['nome']} <{m['email']}> ({m['papel']})")
            return 0
        user = contas.user_by_email(args.email)
        if user is None:
            raise AuthError(f"nenhuma conta com {args.email}")
        if args.acao_contas == "convite":
            casas = [c for c in contas.households_of(user["id"]) if c["papel"] == "dono"]
            if not casas:
                raise AuthError("esta pessoa não é dona de nenhuma casa")
            inv = contas.create_invite(casas[0]["id"], user["id"], days=args.dias, usos=args.usos)
            print(f"Convite para {casas[0]['nome']}: {inv['codigo']} (vale até {inv['expira_em'][:10]}, {inv['usos']} uso(s))")
            return 0
        nova = getpass.getpass("Nova senha: ")
        if nova != getpass.getpass("Repita a nova senha: "):
            raise AuthError("as senhas não conferem")
        contas.set_password(user["id"], nova)
        print(f"Senha de {user['email']} trocada; sessões encerradas.")
        return 0
    except AuthError as exc:
        print(f"erro: {exc}", file=sys.stderr)
        return 1
    finally:
        contas.close()


# ---------- server & quickstart ----------


def _lan_ip() -> str | None:
    """This computer's address on the local network (UDP 'connect' sends no packet)."""
    import socket

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("10.255.255.255", 1))
            ip = sock.getsockname()[0]
    except OSError:
        return None
    return None if ip.startswith("127.") else ip


def _serve(db: str, host: str, port: int, framework: str, lang: str, open_browser: bool = False,
           exemplo: bool = True, contas_db: str | None = None, registro: str = "convite",
           cookie_segura: bool = False, cert: str | None = None, chave: str | None = None,
           segredo: str | None = None, casas: str = "casas") -> int:
    contas = None
    autenticar = None
    if segredo:
        from comerbem.integracao import identidade_por_cabecalho

        try:
            autenticar = identidade_por_cabecalho(segredo)
        except ValueError as exc:
            print(f"erro: {exc}", file=sys.stderr)
            return 1
    if contas_db:
        from comerbem.contas import AccountStore

        # the single-user database (if it exists) becomes the first household: nothing is lost
        first = db if pathlib.Path(db).exists() else None
        contas = AccountStore(contas_db, registro=registro, primeira_casa_db=first)
    elif host not in ("127.0.0.1", "localhost", "::1") and not segredo:
        print(t("cli.aviso_rede", lang, host=host), file=sys.stderr)
    try:
        srv = create_server(db_path=db, host=host, port=port, framework=framework,
                            exemplo=exemplo and contas is None and autenticar is None, contas=contas,
                            cookie_segura=cookie_segura, cert=cert, chave=chave, autenticar=autenticar, pasta_casas=casas)
    except OSError as exc:
        print(t("cli.porta_ocupada", lang, host=host, port=port, erro=exc.strerror or exc, sugestao=port + 1), file=sys.stderr)
        return 1
    url = f"{'https' if cert else 'http'}://{host}:{srv.server_address[1]}"
    print(t("cli.serve", lang, host=host, port=srv.server_address[1], estilo=framework))
    if contas is not None:
        print(t("cli.serve_contas", lang, contas=contas_db, registro=registro,
                primeiro=t("cli.serve_primeiro", lang) if contas.user_count() == 0 else ""))
    if host in ("0.0.0.0", "::"):
        lan = _lan_ip()
        if lan:
            print(t("cli.serve_lan", lang, url=f"http://{lan}:{srv.server_address[1]}"))
    if open_browser:
        import webbrowser

        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
        srv.close_stores()
    return 0


def _run_quickstart(args: argparse.Namespace, lang: str) -> int:
    """Seed demo data, show what the engine does, export the offline HTML, then serve."""
    hoje = args.hoje or today_br().isoformat()
    print(t("qs.titulo", lang))
    store = SQLiteStore(args.db)
    cat = load_catalog()
    try:
        from comerbem.exemplo import ensure_example

        applied = ensure_example(store, hoje)
        active = [l for l in store.state()["lotes"] if l.get("status") == "ativo" and not int(l.get("excluido") or 0)]
        print(t("qs.banco", lang, db=args.db, aplicadas=applied, lotes=len(active)))

        report = compare_basket(synthetic_default_basket(), store.store_offers(), cat)
        print(t("qs.mercados", lang, loja=report.cheapest_store, total=report.cheapest_total or 0.0,
                economia=report.potential_savings))

        meal = cost_recipe("nhoque_ao_sugo", servings=2, offers=store.store_offers(), store=store, catalog=cat)
        print(t("qs.refeicao", lang, nome=meal.nome, porcao=meal.cost_per_serving, kcal=meal.kcal_per_serving,
                proteina=meal.proteina_per_serving))

        plan = optimize_weekly_plan(store, people=2, catalog=cat, today=hoje, lang=lang)
        print(t("qs.plano", lang, status=plan["status"], custo=plan["totais"]["custo_compras"],
                usa=plan["totais"]["usam_estoque"]))

        path = export_standalone_html(args.html, framework=args.framework, store=store, catalog=cat)
        print(t("qs.html", lang, caminho=path))
    finally:
        store.close()

    if args.sem_servidor:
        print(t("qs.pronto", lang, db=args.db))
        return 0
    print(t("qs.servir", lang))
    return _serve(args.db, args.host, args.port, args.framework, lang, open_browser=args.abrir)


def main(argv: Sequence[str] | None = None) -> int:
    try:
        return _main(argv)
    except BrokenPipeError:  # e.g. `comerbem plan | head`: the reader left, exit quietly
        import os

        devnull = os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, sys.stdout.fileno())
        return 1


DEFAULT_DB = "comerbem.db"
LEGACY_DB = "comerhoje.db"  # default database name before the rename to comerBem


def _resolve_db(explicit: str | None) -> str:
    """Explicit --db wins; otherwise comerbem.db, or a pre-rename comerhoje.db if that is all there is."""
    if explicit:
        return explicit
    if not pathlib.Path(DEFAULT_DB).exists() and pathlib.Path(LEGACY_DB).exists():
        print(f"aviso: usando {LEGACY_DB} (nome antigo); renomeie para {DEFAULT_DB}", file=sys.stderr)
        return LEGACY_DB
    return DEFAULT_DB


def _main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    lang = resolve_lang(args.lang)
    args.db = _resolve_db(args.db)

    if args.command == "parse-date":
        res = extract_dates(args.texto, today=args.hoje)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0

    if args.command == "parse-ean":
        valid = is_valid_ean(args.codigo)
        scale = parse_scale_barcode(args.codigo)
        print(json.dumps({"codigo": args.codigo, "valido": valid, "balanca": scale}, indent=2, ensure_ascii=False))
        return 0

    if args.command == "parse-pack":
        pack = parse_pack_size(args.embalagem)
        print(json.dumps(pack.to_dict() if pack else None, indent=2, ensure_ascii=False))
        return 0

    if args.command == "parse-receipt":
        return _run_parse_receipt(args, lang)

    if args.command == "quickstart":
        return _run_quickstart(args, lang)

    if args.command == "catalogo":
        return _run_catalog(args)

    if args.command == "saude":
        return _run_saude(args)

    if args.command == "strip-metadata":
        if args.verificar:
            out = {p: inspect_jpeg_metadata(p) for p in args.caminhos}
            print(json.dumps(out, indent=2, ensure_ascii=False))
            return 0
        res = strip_image_metadata_file(args.caminhos, dest_dir=args.saida)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0

    if args.command == "serve":
        return _serve(args.db, args.host, args.port, args.framework, lang, exemplo=not args.sem_exemplo,
                      contas_db=args.contas, registro=args.registro, cookie_segura=args.cookie_segura,
                      cert=args.cert, chave=args.chave, segredo=args.identidade_cabecalho, casas=args.casas)

    if args.command == "contas":
        return _run_accounts(args)

    if args.command == "scan-label":
        return _run_scan_label(args, lang)

    if args.command == "atlas":
        return _run_atlas(args, lang)

    store = SQLiteStore(args.db)
    cat = load_catalog()
    try:
        if args.command == "seed-demo":
            ops = synthetic_household_operations(today_iso=args.hoje or today_br().isoformat())
            applied = apply_ops_once(store, ops)
            print(t("cli.seed", lang, n=applied, db=args.db))
            return 0

        if args.command == "stock":
            ing_map = {g["id"]: g for g in cat["ingredientes"]}
            active = [
                {
                    "id": l["id"],
                    "ingrediente_id": l["ingrediente_id"],
                    "nome": ing_map[l["ingrediente_id"]]["nome"],
                    "quantidade": l["quantidade"],
                    "unidade": ing_map[l["ingrediente_id"]]["unidade_base"],
                    "local": l["local"],
                    "validade_efetiva": effective_expiry(l, ing_map[l["ingrediente_id"]]),
                }
                for l in store.state()["lotes"]
                if l.get("status") == "ativo" and int(l.get("excluido") or 0) == 0
            ]
            if args.as_json:
                print(json.dumps(active, indent=2, ensure_ascii=False))
            else:
                for row in active:
                    print(t("cli.stock.linha", lang, nome=row["nome"], qtd=row["quantidade"], unidade=row["unidade"],
                            local=row["local"], validade=row["validade_efetiva"] or t("cli.stock.sem_data", lang)))
            return 0

        if args.command == "split-list":
            return _run_split(args, store, cat, lang, from_list=True)

        if args.command == "compare":
            if args.split:
                return _run_split(args, store, cat, lang, from_list=False)
            basket = _parse_basket_args(args.item)
            report = compare_basket(basket, store.store_offers(), cat)
            if args.as_json:
                print(json.dumps(report.to_dict(), indent=2, ensure_ascii=False))
            else:
                print(t("cli.compare.mais_barato", lang, loja=report.cheapest_store, total=report.cheapest_total))
                print(t("cli.compare.economia", lang, valor=report.potential_savings))
                for st in report.stores:
                    print(t("cli.compare.loja", lang, rank=st.rank, loja=st.loja, total=st.total_pack_cost,
                            itens=st.matched_count, pedidos=st.total_requested))
            return 0

        if args.command == "meal-cost":
            breakdown = cost_recipe(
                args.receita_id,
                servings=args.porcoes,
                offers=store.store_offers(),
                store=store,
                catalog=cat,
            )
            if args.as_json:
                print(json.dumps(breakdown.to_dict(), indent=2, ensure_ascii=False))
            else:
                print(t("cli.meal", lang, nome=breakdown.nome, porcoes=breakdown.servings, total=breakdown.total_cost,
                        porcao=breakdown.cost_per_serving, kcal=breakdown.kcal_per_serving,
                        proteina=breakdown.proteina_per_serving))
            return 0

        if args.command == "plan":
            return _run_plan(args, store, cat, lang)

        if args.command == "export-html":
            path = export_standalone_html(args.output, framework=args.framework, store=store, catalog=cat,
                                          exemplo_se_vazio=not args.vazio)
            print(t("cli.html", lang, caminho=path))
            return 0

        if args.command == "export-json":
            path = export_state_json(store, args.output)
            print(t("cli.json", lang, caminho=path))
            return 0

        if args.command == "export-csv":
            path = export_stock_csv(store, args.output, catalog=cat)
            print(t("cli.csv", lang, caminho=path))
            return 0
    finally:
        store.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
