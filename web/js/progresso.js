// progresso.js: gamification UI — header streak/XP chips, "Meta do dia" card, #/progresso page
// (stats, activity, achievements, household ranking). The numbers come from CH.core.progresso
// (parity with comerbem/conquistas.py) or, with the Python server, from GET /api/progresso (full
// history + per-person attribution in multi-user mode).
"use strict";
(() => {
  const I = (n, c) => CH.icone(n, c);
  const DIAS = ["seg", "ter", "qua", "qui", "sex", "sáb", "dom"];
  let remoto = null;          // last /api/progresso answer (server modes)
  let anterior = null;        // previous snapshot (celebrations)
  let carregando = null;

  const local = () => CH.core.progresso(CH.loja.get(), CH.hoje(), { membros: 1 });
  function dados() {
    if (remoto && remoto.eu) return { eu: remoto.eu, casa: remoto.casa, membros: remoto.membros || [] };
    return { eu: local(), casa: null, membros: [] };
  }

  async function atualizar(celebrar = false) {
    if (!CH.tr || CH.tr.nome !== "servidor") { depois(celebrar); return; }
    if (carregando) return carregando;
    carregando = (async () => {
      try {
        const r = await fetch(`api/progresso?hoje=${CH.hoje()}`, { headers: { Accept: "application/json" } });
        if (r.ok) remoto = await r.json();
      } catch (e) { /* offline: keep the last answer or compute locally */ }
      carregando = null;
      depois(celebrar);
    })();
    return carregando;
  }
  let assinatura = "";
  function depois(celebrar) {
    const D = dados(), d = D.eu;
    if (celebrar && anterior) comemorar(anterior, d);
    anterior = d;
    cabecalho();
    const nova = JSON.stringify(D);
    if (nova !== assinatura && (CH.ui.tela === "progresso" || CH.ui.tela === "inicio")) CH.ui.render();
    assinatura = nova;
  }

  function comemorar(a, b) {
    const novas = b.conquistas.filter((c) => c.ganha && !a.conquistas.find((x) => x.id === c.id && x.ganha));
    for (const c of novas) CH.ui.aviso(`${I(c.icone)} Conquista: <b>${CH.esc(c.nome)}</b>`, "ok", 5200);
    if (!a.meta_hoje && b.meta_hoje) CH.ui.aviso(`Meta do dia batida! ${b.sequencia} ${b.sequencia === 1 ? "dia" : "dias"} seguidos.`, "ok", 5200);
    if (b.nivel.indice > a.nivel.indice) CH.ui.aviso(`Novo nível: <b>${CH.esc(b.nivel.nome)}</b>`, "ok", 5200);
  }

  // ---------- pieces ----------
  const anel = (frac, conteudo, cls = "") =>
    `<span class="ch-anel ${cls}" style="--p:${Math.max(0, Math.min(1, frac)).toFixed(3)}" role="img" aria-label="${Math.round(Math.min(1, frac) * 100)}% da meta do dia">${conteudo}</span>`;

  function cabecalho() {
    const el = CH.$("#ch-placar");
    if (!el) return;
    const p = dados().eu;
    el.innerHTML = `${anel(p.xp_hoje / p.meta_diaria, "", "ch-anel--mini")}
      <span class="ch-placar-item ch-placar-fogo" title="Dias seguidos na meta">${I("flame")}<b class="ch-num">${p.sequencia}</b></span>
      <span class="ch-placar-item ch-placar-xp" title="XP total">${I("gem")}<b class="ch-num">${CH.fmt.num(p.xp)}</b></span>`;
    el.setAttribute("aria-label", `Progresso: ${p.sequencia} dias seguidos, ${p.xp} XP, ${p.xp_hoje} de ${p.meta_diaria} XP hoje`);
  }

  function semana(p) {
    return `<ol class="ch-semana-meta" aria-label="Dias desta semana na meta">${p.semana.map((d, k) => `<li class="${d.meta ? "ch-ok" : ""}${d.hoje ? " ch-hoje" : ""}">
      <span class="ch-bolinha" title="${CH.fmt.data(d.dia, true)}: ${d.xp} XP">${d.meta ? I("flame") : ""}</span><small>${DIAS[k]}</small></li>`).join("")}</ol>`;
  }

  // Home card: today's goal ring, streak and the week.
  function cartaoDia() {
    const p = dados().eu, falta = Math.max(0, p.meta_diaria - p.xp_hoje);
    return `<article class="ch-cartao ch-cartao--dia">
      <div class="ch-dia-meta">${anel(p.xp_hoje / p.meta_diaria, `<b class="ch-num">${p.xp_hoje}</b><small>/ ${p.meta_diaria} XP</small>`, "ch-anel--grande")}
        <div class="ch-dia-texto"><p class="ch-sobrancelha">Meta do dia</p>
          <h2 class="ch-dia-titulo">${p.meta_hoje ? "Meta batida. Boa!" : `Faltam ${falta} XP`}</h2>
          <p class="ch-sequencia">${I("flame")}<b class="ch-num">${p.sequencia}</b> <span>${p.sequencia === 1 ? "dia seguido" : "dias seguidos"}</span></p>
          ${semana(p)}</div></div>
      <p class="ch-suave ch-legenda">${p.meta_hoje ? "Continue amanhã para manter a sequência." : "Cozinhe uma refeição (+15) e use um item antes de vencer (+5)."}
        <a class="ch-link" href="#/progresso">Progresso ${I("chevron-right")}</a></p></article>`;
  }

  function tiles(p) {
    const e = p.estatisticas;
    const T = [
      ["gem", CH.fmt.num(p.xp), "XP", p.nivel.proximo ? `${CH.fmt.num(p.nivel.xp_proximo - p.xp)} para ${p.nivel.proximo}` : "nível máximo"],
      ["flame", p.sequencia, "dias seguidos", `melhor: ${p.melhor_sequencia}`],
      ["chef-hat", e.refeicoes, "refeições feitas", `${p.dias_na_meta} dias na meta`],
      ["clock", e.a_tempo, "usados a tempo", `${e.descartes} ${e.descartes === 1 ? "descarte" : "descartes"}`],
      ["piggy-bank", CH.fmt.brl(e.valor_salvo), "salvos", "valor do que foi usado a tempo"],
      ["gauge", e.aproveitamento == null ? "—" : CH.fmt.num(e.aproveitamento * 100) + "%", "aproveitamento", "saídas usadas dentro da validade"],
    ];
    return `<section class="ch-placar-tiles" aria-label="Números">${T.map(([ic, v, r, d]) => `<article class="ch-cartao ch-ptile">
      <span class="ch-ptile-icone">${I(ic)}</span><p class="ch-ptile-num ch-num">${v}</p><p class="ch-ptile-rot">${r}</p><p class="ch-ptile-exp">${CH.esc(d)}</p></article>`).join("")}</section>`;
  }

  function nivel(p) {
    const n = p.nivel;
    return `<article class="ch-cartao ch-cartao--nivel"><header class="ch-cartao-topo"><h2 class="ch-sobrancelha">Nível ${n.indice}</h2>${CH.ui.chip("acento", n.nome)}</header>
      <p class="ch-nivel-nome">${CH.esc(n.nome)}</p>
      <span class="ch-barra ch-barra--nivel" aria-hidden="true"><i style="width:${Math.round(n.progresso * 100)}%"></i></span>
      <p class="ch-suave ch-legenda">${n.proximo ? `${CH.fmt.num(p.xp)} de ${CH.fmt.num(n.xp_proximo)} XP para <b>${CH.esc(n.proximo)}</b>` : "Você chegou ao topo."}</p></article>`;
  }

  function atividade(p) {
    const max = Math.max(p.meta_diaria * 1.25, ...p.dias.map((d) => d.xp));
    const nivelCor = (xp) => (xp <= 0 ? 0 : xp < p.meta_diaria / 2 ? 1 : xp < p.meta_diaria ? 2 : xp < p.meta_diaria * 2 ? 3 : 4);
    // heatmap: columns = weeks (Mon..Sun), last column = this week
    const A = p.atividade, primeiro = A[0].dia, pad = (CH.core.parseISO(primeiro).getUTCDay() + 6) % 7;
    const celulas = [...Array(pad).fill(null), ...A];
    const semanas = [];
    for (let i = 0; i < celulas.length; i += 7) semanas.push(celulas.slice(i, i + 7));
    const mapa = `<div><div class="ch-mapa" role="img" aria-label="XP por dia nas últimas ${Math.ceil(A.length / 7)} semanas">${semanas.map((s) =>
      `<div class="ch-mapa-col">${s.map((d) => d ? `<i class="ch-n${nivelCor(d.xp)}" title="${CH.fmt.data(d.dia, true)}: ${d.xp} XP"></i>` : `<i class="ch-vazia"></i>`).join("")}</div>`).join("")}</div>
      <p class="ch-mapa-legenda ch-suave">menos <i class="ch-n0"></i><i class="ch-n1"></i><i class="ch-n2"></i><i class="ch-n3"></i><i class="ch-n4"></i> mais</p></div>`;
    const barras = `<div class="ch-barras" role="img" aria-label="XP nos últimos 14 dias">
      <span class="ch-barras-meta" style="bottom:${(p.meta_diaria / max) * 100}%"><b>${p.meta_diaria}</b></span>
      ${p.dias.map((d) => `<div class="ch-barras-col${d.dia === CH.hoje() ? " ch-hoje" : ""}"><i class="${d.xp >= p.meta_diaria ? "ch-ok" : ""}" style="height:${Math.max(d.xp ? 4 : 0, (d.xp / max) * 100)}%" title="${CH.fmt.data(d.dia, true)}: ${d.xp} XP"></i>
        <small>${d.dia === CH.hoje() ? "hoje" : +d.dia.slice(8)}</small></div>`).join("")}</div>`;
    return `<article class="ch-cartao ch-cartao--atividade"><header class="ch-cartao-topo"><h2 class="ch-sobrancelha">Atividade</h2>
        <span class="ch-suave">meta batida em ${p.dias_na_meta} ${p.dias_na_meta === 1 ? "dia" : "dias"}</span></header>
      <div class="ch-atividade">${mapa}<div><p class="ch-sobrancelha ch-centro">XP por dia, últimos 14 dias</p>${barras}</div></div></article>`;
  }

  function conquistas(p) {
    return `<article class="ch-cartao ch-cartao--conquistas"><header class="ch-cartao-topo"><h2 class="ch-sobrancelha">Conquistas</h2>
        <span class="ch-num"><b>${p.ganhas}</b> de ${p.conquistas.length}</span></header>
      <ul class="ch-conquistas">${p.conquistas.map((c) => `<li class="ch-conquista${c.ganha ? " ch-ganha" : ""}" data-conquista="${c.id}">
        <span class="ch-medalha">${I(c.icone)}</span><b>${CH.esc(c.nome)}</b>
        <small>${c.ganha ? (c.dia ? CH.fmt.data(c.dia) : "conquistada") : CH.esc(c.descricao)}</small>
        ${!c.ganha && c.alvo > 1 ? `<span class="ch-barra ch-barra--mini" aria-label="${CH.fmt.enxuto(c.progresso)} de ${CH.fmt.enxuto(c.alvo)}"><i style="width:${Math.round((c.progresso / c.alvo) * 100)}%"></i></span>` : ""}</li>`).join("")}</ul></article>`;
  }

  function casa(D) {
    if (!D.membros.length) return "";
    return `<article class="ch-cartao ch-cartao--casa"><header class="ch-cartao-topo"><h2 class="ch-sobrancelha">${I("users")} ${CH.esc((CH.sessao && CH.sessao.casa.nome) || "Casa")}</h2>
        <span class="ch-suave">${D.casa ? `${CH.fmt.num(D.casa.xp)} XP juntos · ${D.casa.sequencia} dias seguidos` : ""}</span></header>
      <div class="ch-tabela-wrap"><table class="ch-tabela ch-ranking"><thead><tr><th>#</th><th>Pessoa</th><th>XP na semana</th><th>Sequência</th><th>Refeições</th><th>Nível</th></tr></thead>
      <tbody>${D.membros.map((m, k) => `<tr${m.eu ? ' class="ch-eu"' : ""}><td class="ch-num">${k + 1}</td>
        <td><span class="ch-pessoa">${CH.conta ? CH.conta.avatar(m) : ""}<span>${CH.esc(m.nome)}${m.eu ? " <small>(você)</small>" : ""}</span></span></td>
        <td class="ch-num"><b>${m.xp_semana}</b></td><td class="ch-num">${I("flame")} ${m.sequencia}</td><td class="ch-num">${m.refeicoes}</td>
        <td>${CH.esc(m.nivel)}</td></tr>`).join("")}</tbody></table></div>
      ${CH.sessao && CH.sessao.papel === "dono" ? `<div class="ch-botoes"><button class="ch-botao ch-botao--pequeno" data-acao="conta-convidar" type="button">${I("user-plus")} Convidar alguém</button></div>` : ""}</article>`;
  }

  const comoGanhar = `<details class="ch-cartao ch-como-selos"><summary>Como ganhar XP</summary>
    <ul><li><b>+15</b> por refeição cozinhada (botão “Feito” no plano ou “Vou fazer”).</li>
      <li><b>+5</b> por item usado antes de vencer.</li>
      <li><b>+2</b> por item registrado no estoque (até 10 por dia).</li></ul>
    <p class="ch-suave">A meta do dia é ${CH.core.META_DIARIA_PADRAO} XP. Descartes não tiram pontos: registrar o que foi fora é o que permite medir e reduzir o desperdício.</p></details>`;

  CH.telas.progresso = {
    titulo: "Progresso",
    render() {
      const D = dados(), p = D.eu, nome = CH.sessao ? CH.sessao.usuario.nome : null;
      return `<section class="ch-hero ch-hero--pequeno"><p class="ch-sobrancelha">${CH.fmt.extenso(CH.hoje())}</p>
          <h1 class="ch-display ch-display--m">${nome ? `Progresso de ${CH.esc(nome.split(" ")[0])}` : "Seu progresso"}</h1>
          <p class="ch-lede ch-lede--pequena">${CH.esc(p.nivel.nome)} · ${CH.fmt.num(p.xp)} XP · ${p.ganhas} ${p.ganhas === 1 ? "conquista" : "conquistas"}</p></section>
        ${tiles(p)}
        <div class="ch-grade ch-grade--progresso">${cartaoDia()}${nivel(p)}</div>
        ${atividade(p)}
        ${casa(D)}
        ${conquistas(p)}
        ${comoGanhar}`;
    },
  };

  CH.progresso = { dados, atualizar, cartaoDia, cabecalho, local };
  // refresh after every change (debounced); celebrate only changes caused in this session
  let iniciado = false;
  CH.bus.on("estado", CH.debounce(() => { atualizar(iniciado); iniciado = true; }, 400));
  CH.bus.on("pendentes", (n) => { if (!n) atualizar(true); });
  // other people in the household may have scored meanwhile: refresh when the page is opened
  CH.bus.on("rota", (tela) => { if (tela === "progresso" && CH.tr) atualizar(false); });
})();
