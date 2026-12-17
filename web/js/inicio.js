// inicio.js: home screen (Lumen headline + dot story + big numbers; Neue KPI tiles + use-first table).
"use strict";
(() => {
  const I = (n, c) => CH.icone(n, c);

  CH.sugestaoHoje = () => {
    const lotes = CH.loja.lotesAtivos().filter((l) => l.faixa !== "vencido" && !l.ing.basico);
    if (!lotes.length) return null;
    const pessoas = +(CH.loja.get().config.pessoas || 2);
    const receitas = CH.dados.D.receitas
      .filter((r) => ["prato_unico", "mistura"].includes(r.tipo))
      .map((r) => ({
        id: r.id,
        ingredientes: r.ingredientes
          .filter((l) => !l.opcional && !CH.dados.ing(l.ingrediente_id).basico && l.base > 0)
          .map((l) => ({ id: l.ingrediente_id, qtd: (l.base * pessoas) / r.porcoes })),
      }))
      .filter((r) => r.ingredientes.length);
    const P = CH.core.planejarGuloso(
      lotes.map((l) => ({ id: l.id, ingrediente: l.ing.planejar_como || l.ingrediente_id, qtd: l.quantidade, validade_efetiva: l.validade_efetiva })),
      receitas,
      [{ id: "hoje", data: CH.hoje() }],
      { semRepetir: 0 }
    );
    const p = P.plano[0];
    if (!p || !p.receita) return null;
    const r = CH.dados.receita(p.receita);
    const usados = [...new Set((p.uso || []).map((u) => lotes.find((l) => l.id === u.lote)).filter(Boolean))];
    const salva = usados.filter((l) => l.dias != null && l.dias <= 3);
    return {
      receita: r,
      usados,
      salva,
      falta: Object.entries(P.compras).map(([id, q]) => ({ id, q })),
      cobertura: p.cobertura,
    };
  };

  function pontos(lotes) {
    const colunas = [
      ["vencido", "Vencidos"],
      ["urgente", "Até 3 dias"],
      ["atencao", "Esta semana"],
      ["ok", "Depois"],
    ];
    return `<div class="ch-pontos" role="img" aria-label="${lotes.length} itens no estoque">
      ${colunas
        .map(([f, t]) => {
          const L = lotes.filter((l) => l.faixa === f || (f === "ok" && l.faixa === "sem"));
          return `<div class="ch-pontos-col"><div class="ch-pontos-grade">${L.map(
            (l) => `<i class="ch-ponto ch-ponto--${l.faixa}" title="${CH.esc(l.ing.nome)} · ${CH.esc(CH.fmt.validade(l.dias))}"></i>`
          ).join("")}</div>
          <div class="ch-pontos-rotulo"><b class="ch-num">${L.length}</b><span>${t}</span></div></div>`;
        })
        .join("")}
    </div>`;
  }

  function cartaoSugestao(s) {
    if (!s) {
      return `<article class="ch-cartao"><header class="ch-cartao-topo"><h2 class="ch-sobrancelha">Sugestão para hoje</h2></header>
      <p class="ch-suave">Sem receita com cobertura suficiente agora. Adicione itens ao estoque ou carregue o exemplo sintético.</p></article>`;
    }
    const pessoas = +(CH.loja.get().config.pessoas || 2);
    return `<article class="ch-cartao ch-cartao--sugestao">
      <header class="ch-cartao-topo"><h2 class="ch-sobrancelha">${new Date().getHours() < 15 ? "Sugestão para o almoço" : "Sugestão para o jantar"}</h2>
        ${s.salva.length ? CH.ui.chip("urgente", "salva " + s.salva.length + (s.salva.length > 1 ? " itens" : " item")) : ""}</header>
      <h3 class="ch-receita-nome">${CH.esc(s.receita.nome)}</h3>
      ${CH.nutri.resumoPrato(s.receita.id)}
      <p class="ch-receita-linha">${I("check")}<span>usa: ${s.usados
      .map((l) => `${CH.esc(l.ing.nome.toLowerCase())}${l.dias != null && l.dias <= 3 ? ` <span class="ch-suave">(${CH.fmt.validade(l.dias)})</span>` : ""}`)
      .join(", ")}</span></p>
      ${s.falta.length
        ? `<p class="ch-receita-linha ch-suave">${I("shopping-cart")}<span>falta: ${s.falta
            .map((f) => `${CH.esc(CH.dados.nomeIng(f.id).toLowerCase())} ${CH.fmt.qtd(f.q, CH.dados.ing(f.id).unidade_base, f.id)}`)
            .join(", ")}</span></p>`
        : ""}
      <div class="ch-botoes"><button class="ch-botao ch-botao--primario" data-acao="cozinhar" data-receita="${s.receita.id}" type="button">Vou fazer · ${pessoas} porções</button>
        <a class="ch-botao ch-botao--fantasma" href="#/plano">Ver a semana</a></div></article>`;
  }

  // Quick actions (phones: Mercados, Metas, Escanear and Atlas are not in the tab bar)
  const atalhos = () => `<nav class="ch-atalhos ch-atalhos--inicio" aria-label="Ações rápidas">
      <a class="ch-atalho" href="#/escanear">${I("scan-line")}<span>Escanear</span></a>
      <a class="ch-atalho" href="#/atlas">${I("globe")}<span>Atlas</span></a>
      <button class="ch-atalho" data-acao="colar-cupom-inicio" type="button">${I("clipboard-paste")}<span>Colar cupom</span></button>
      <a class="ch-atalho" href="#/compras">${I("shopping-cart")}<span>Lista</span></a>
      <a class="ch-atalho" href="#/precos">${I("store")}<span>Mercados</span></a>
      <a class="ch-atalho" href="#/metas">${I("target")}<span>Metas</span></a></nav>`;
  CH.ui.registrar("colar-cupom-inicio", () => { location.hash = "#/estoque"; setTimeout(() => CH.colarCupom.abrir(), 0); });

  CH.telas.inicio = {
    titulo: "Início",
    render() {
      const lumen = CH.ap.framework === "lumen";
      const L = CH.loja.lotesAtivos();
      const urg = L.filter((l) => l.faixa === "urgente" || l.faixa === "vencido");
      const res = CH.loja.resumoMes();
      const s = CH.sugestaoHoje();
      const hoje = CH.hoje();

      if (!L.length) {
        return `${lumen
          ? `<section class="ch-hero"><p class="ch-sobrancelha">${CH.fmt.extenso(hoje)}</p>
              <h1 class="ch-display">Comer bem,<br><span class="ch-grad">sem desperdício.</span></h1>
              <p class="ch-lede">Registre cada embalagem com sua validade, compare preços entre mercados sintéticos e calcule o custo real das refeições — 100% offline.</p></section>`
          : `<header class="ch-tela-topo"><div><p class="ch-sobrancelha">${CH.fmt.extenso(hoje)}</p><h1 class="ch-titulo">Início</h1></div></header>`}
          ${CH.ui.vazio(
            "package",
            "Sua cozinha ainda está vazia aqui",
            "Adicione um item manualmente, compare preços entre mercados ou carregue o conjunto de exemplo sintético.",
            `<button class="ch-botao ch-botao--primario ch-botao--grande" data-acao="exemplo" type="button">${I("sparkles")} Carregar exemplo</button>
             <a class="ch-botao ch-botao--fantasma" href="#/precos">${I("store")} Comparar mercados</a>`
          )}`;
      }

      const lista = (L.filter((l) => l.faixa !== "ok" && l.faixa !== "sem").length
        ? L.filter((l) => l.faixa !== "ok" && l.faixa !== "sem")
        : L
      ).slice(0, 5);
      const usePrimeiro = `<article class="ch-cartao ch-cartao--use">
        <header class="ch-cartao-topo"><h2 class="ch-sobrancelha">Use primeiro</h2><a class="ch-link" href="#/estoque">Estoque ${I("chevron-right")}</a></header>
        <ul class="ch-lista">${lista.map(CH.ui.itemLote).join("")}</ul></article>`;
      const tiles = [
        { v: CH.fmt.brl(res.evitado), t: "evitados", d: `Valor usado antes de vencer em ${CH.fmt.mes(hoje)}.` },
        { v: CH.fmt.brl(res.descartado), t: "descartados", d: res.kgDesc ? `${CH.fmt.enxuto(res.kgDesc)} kg descartados este mês.` : "O que foi descartado este mês." },
        { v: res.aproveitamento == null ? "—" : CH.fmt.num(res.aproveitamento * 100) + " %", t: "aproveitamento", d: "Parcela das saídas usada dentro da validade." },
      ];

      if (lumen) {
        const frase = urg.length
          ? `${urg.length} ${urg.length === 1 ? "item vence" : "itens vencem"} nos próximos 3 dias.${s && s.salva.length ? ` ${CH.esc(s.receita.nome)} aproveita parte deles.` : ""}`
          : `Nada vence nos próximos 3 dias. ${L.length} itens no estoque.`;
        return `<section class="ch-hero"><p class="ch-sobrancelha">${CH.fmt.extenso(hoje)}</p>
            <h1 class="ch-display">Comer bem,<br><span class="ch-grad">sem desperdício.</span></h1>
            <p class="ch-lede">${frase}</p>
            <div class="ch-botoes"><a class="ch-botao ch-botao--primario ch-botao--grande" href="#/precos">${I("store")} Comparar mercados</a>
              <a class="ch-botao ch-botao--fantasma ch-botao--grande" href="#/escanear">${I("scan-line")} Escanear rótulo</a>
              <a class="ch-botao ch-botao--fantasma ch-botao--grande" href="#/atlas">${I("globe")} Atlas culinário</a>
              <a class="ch-botao ch-botao--fantasma ch-botao--grande" href="#/estoque">Ver estoque</a></div></section>
          ${atalhos()}
          <div class="ch-grade ch-grade--inicio">${CH.progresso ? CH.progresso.cartaoDia() : ""}${usePrimeiro}${cartaoSugestao(s)}${CH.nutri.cartaoSemana()}
            <article class="ch-cartao ch-cartao--historia"><header class="ch-cartao-topo"><h2 class="ch-sobrancelha">Sua cozinha, item por item</h2></header>
              ${pontos(L)}<p class="ch-suave ch-legenda">Cada ponto representa uma embalagem acompanhada por validade.</p></article>
            ${tiles.map((x) => `<article class="ch-cartao ch-tile"><p class="ch-tile-num ch-num">${x.v}</p><p class="ch-tile-rot">${x.t}</p><p class="ch-tile-exp">${x.d}</p></article>`).join("")}
          </div>`;
      }

      const kpis = [
        { v: L.length, t: "itens ativos", href: "#/estoque" },
        { v: urg.length, t: "vencem em ≤ 3 dias", href: "#/estoque", cls: urg.length ? "ch-kpi--alerta" : "" },
        { v: CH.fmt.brl(res.evitado), t: `evitados em ${CH.fmt.mes(hoje)}`, href: "#/estoque" },
        { v: CH.fmt.brl(res.descartado), t: "descartados", href: "#/estoque" },
      ];
      return `<header class="ch-tela-topo"><div><p class="ch-sobrancelha">${CH.fmt.extenso(hoje)}</p><h1 class="ch-titulo">Resumo da cozinha</h1></div>
          <div class="ch-botoes ch-botoes--topo"><a class="ch-botao ch-botao--fantasma" href="#/escanear">${I("scan-line")} Escanear</a>
            <a class="ch-botao ch-botao--fantasma" href="#/atlas">${I("globe")} Atlas</a>
            <a class="ch-botao ch-botao--primario" href="#/precos">${I("store")} Mercados</a></div></header>
        <section class="ch-kpis" aria-label="Resumo">${kpis
          .map((k) => `<a class="ch-kpi ${k.cls || ""}" href="${k.href}"><span class="ch-kpi-num ch-num">${k.v}</span><span class="ch-kpi-rot">${k.t}</span></a>`)
          .join("")}</section>
        ${atalhos()}
        <div class="ch-grade ch-grade--inicio">${CH.progresso ? CH.progresso.cartaoDia() : ""}${usePrimeiro}${cartaoSugestao(s)}${CH.nutri.cartaoSemana()}
          <article class="ch-cartao"><header class="ch-cartao-topo"><h2 class="ch-sobrancelha">Por validade</h2></header>${pontos(L)}</article></div>`;
    },
  };

  CH.ui.registrar("cozinhar", (el) => CH.cozinhar(el.dataset.receita));
})();
