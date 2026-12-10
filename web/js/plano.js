"use strict";
// 62-plano.js: weekly plan (greedy FEFO in the browser; MILP on the server when available),
// cooking (FEFO consumption) and leftovers.
(() => {
  const I = (n, c) => CH.icone(n, c);
  const NOMES_REF = { cafe: "Café", almoco: "Almoço", lanche: "Lanche", jantar: "Jantar" };

  function slotsSemana(dias = 7) {
    const cfg = CH.loja.get().config, refs = cfg.refeicoes || ["almoco", "jantar"], hoje = CH.hoje(), hora = new Date().getHours();
    const S = [];
    for (let d = 0; d < dias; d++) {
      const data = CH.core.somarDias(hoje, d);
      for (const r of refs) {
        if (d === 0 && ((r === "almoco" && hora >= 14) || (r === "cafe" && hora >= 10))) continue;
        S.push({ id: `${data}:${r}`, data, refeicao: r });
      }
    }
    return S;
  }
  function receitasPara(pessoas) {
    return CH.dados.D.receitas.filter((r) => ["prato_unico", "mistura"].includes(r.tipo)).map((r) => ({
      id: r.id, ingredientes: r.ingredientes.filter((l) => !l.opcional && !CH.dados.ing(l.ingrediente_id).basico && l.base > 0)
        .map((l) => ({ id: l.ingrediente_id, qtd: (l.base * pessoas) / r.porcoes })) })).filter((r) => r.ingredientes.length);
  }

  // ---------- constraints (budget / macros / variety) for the server optimizer ----------
  // Stored in config "plano_restricoes". Numbers are per person and per day (kcal, protein, sodium) or
  // for the whole week (budget = estimated purchases). Goals marked "usar no plano" (#/metas) are merged
  // in, and an explicit value here wins. The standalone HTML has no optimizer: the card explains that.
  const CAMPOS = [
    ["orcamento", "Orçamento da semana", "R$", "compras estimadas"],
    ["kcal_dia_min", "Energia mín.", "kcal/dia", "por pessoa"],
    ["kcal_dia_max", "Energia máx.", "kcal/dia", "por pessoa"],
    ["proteina_dia_min", "Proteína mín.", "g/dia", "por pessoa"],
    ["sodio_dia_max", "Sódio máx.", "mg/dia", "por pessoa"],
  ];
  const restricoesSalvas = () => CH.loja.get().config.plano_restricoes || {};
  const otimizadorDisponivel = () => !!(CH.tr && CH.tr.capacidades && CH.tr.capacidades.otimizador);
  let formAberto = null;   // null = automatic (open when there is no plan yet)
  function restricoesParaEnvio(R = restricoesSalvas()) {
    const base = R.usar_metas === false ? {} : CH.core.metasParaRestricoes(CH.nutri.metas());
    const out = { ...base };
    for (const [k] of CAMPOS) if (R[k] != null && R[k] !== "") out[k] = +R[k];
    if (R.max_repeticoes) out.max_repeticoes = +R.max_repeticoes;
    return out;
  }
  function lerRestricoes(form) {
    const R = { usar_metas: form.usar_metas.checked, objetivo: form.objetivo.value || "equilibrio", max_repeticoes: +form.max_repeticoes.value || 2 };
    for (const [k] of CAMPOS) {
      const v = CH.parseNum(form[k].value);
      if (v != null && v >= 0) R[k] = v;
    }
    if (R.kcal_dia_min != null && R.kcal_dia_max != null && R.kcal_dia_min > R.kcal_dia_max) throw new Error("energia mínima maior que a máxima");
    return R;
  }
  function cartaoRestricoes(P) {
    const R = restricoesSalvas(), pode = otimizadorDisponivel();
    const aberto = formAberto == null ? !P : formAberto;
    const ativos = Object.entries(restricoesParaEnvio(R)).filter(([k]) => k !== "max_repeticoes");
    const resumo = ativos.length ? ativos.map(([k, v]) => `${(CAMPOS.find((c) => c[0] === k) || [k, k.replace(/_/g, " ")])[1].toLowerCase()} ${CH.fmt.enxuto(v)}`).join(" · ") : "sem restrições";
    const val = (k) => (R[k] == null ? "" : CH.esc(CH.fmt.enxuto(R[k])));
    return `<details class="ch-cartao ch-restricoes" ${aberto ? "open" : ""} data-restricoes>
      <summary><span>${I("sliders-horizontal")} Restrições do plano</span><span class="ch-suave ch-restricoes-resumo">${pode ? CH.esc(resumo) : "só com o servidor local"}</span></summary>
      ${pode ? `<form class="ch-form" data-form="restricoes" novalidate>
        <div class="ch-restricoes-campos">${CAMPOS.map(([k, rot, un, ajuda]) => `<label class="ch-campo"><span class="ch-rotulo">${rot} <small class="ch-suave">${un}</small></span>
          <input class="ch-entrada" name="${k}" inputmode="decimal" autocomplete="off" value="${val(k)}" placeholder="—" aria-describedby="aj-${k}"><span class="ch-ajuda" id="aj-${k}">${ajuda}</span></label>`).join("")}</div>
        <div class="ch-restricoes-linha">
          <div class="ch-campo"><span class="ch-rotulo">Repetir um prato no máximo</span>${CH.ui.seg("max-rep", [["1", "1×"], ["2", "2×"], ["3", "3×"]], String(R.max_repeticoes || 2), "Repetições")}
            <input type="hidden" name="max_repeticoes" value="${R.max_repeticoes || 2}"></div>
          <div class="ch-campo"><span class="ch-rotulo">Prioridade</span>${CH.ui.seg("objetivo", [["equilibrio", "Estoque + custo"], ["custo", "Menor custo"]], R.objetivo || "equilibrio", "Objetivo")}
            <input type="hidden" name="objetivo" value="${R.objetivo || "equilibrio"}"></div>
        </div>
        <label class="ch-check"><input type="checkbox" name="usar_metas" ${R.usar_metas === false ? "" : "checked"}><span>Incluir as metas marcadas “usar no plano” (<a href="#/metas">Metas</a>)</span></label>
        <div class="ch-botoes"><button class="ch-botao ch-botao--primario" type="submit">${I("sparkles")} Gerar com restrições</button>
          <button class="ch-botao ch-botao--fantasma" data-acao="restricoes-limpar" type="button">Limpar</button></div>
      </form>` : `<p class="ch-suave">Orçamento e limites de energia, proteína e sódio usam o otimizador do servidor local
        (<code>python3 -m comerbem serve</code>). Neste arquivo offline, o plano usa primeiro o que vence antes.</p>`}</details>`;
  }

  // Diagnostics of the last optimized plan: status, totals, violated limits, proofs and suggestions.
  function cartaoDiagnostico(P) {
    if (P.metodo !== "otimizado" || !P.totais) return "";
    const T = P.totais, D = P.diagnostico || {}, ok = P.status === "ok";
    const itens = [
      ["Compras estimadas", CH.fmt.brl(T.custo_compras)],
      ["Do estoque", CH.fmt.brl(T.custo_estoque_usado)],
      ["Refeições com estoque", `${T.usam_estoque} de ${T.refeicoes_planejadas}`],
      ["Vence sem uso", CH.fmt.brl(T.valor_em_risco)],
    ];
    const lista = (titulo, L, cls = "") => (L && L.length ? `<h3 class="ch-sobrancelha">${titulo}</h3><ul class="ch-lista ch-lista--simples ${cls}">${L.map((x) => `<li>${CH.esc(x)}</li>`).join("")}</ul>` : "");
    return `<article class="ch-cartao ch-diagnostico ch-diagnostico--${ok ? "ok" : "inviavel"}" role="status">
      <header class="ch-cartao-topo"><h2 class="ch-sobrancelha">${I(ok ? "circle-check" : "triangle-alert")} Diagnóstico do plano</h2>
        ${ok ? CH.ui.chip("ok", "dentro das restrições") : CH.ui.chip("urgente", "restrições não couberam")}</header>
      <dl class="ch-diag-numeros">${itens.map(([a, b]) => `<div><dt>${a}</dt><dd class="ch-num">${b}</dd></div>`).join("")}</dl>
      ${lista("Não atendido", (P.metas_violadas || []).slice(0, 6))}
      ${lista("Impossível com o catálogo atual", (D.comprovado || []).map((c) => c.mensagem))}
      ${lista("Sugestões", D.sugestoes || [])}
      ${lista("Avisos", P.avisos || [], "ch-suave")}
      ${!ok ? `<div class="ch-botoes"><button class="ch-botao ch-botao--pequeno" data-acao="restricoes-abrir" type="button">${I("sliders-horizontal")} Ajustar restrições</button></div>` : ""}</article>`;
  }

  async function gerar() {
    const pessoas = +(CH.loja.get().config.pessoas || 2);
    const lotes = CH.loja.lotesAtivos().filter((l) => l.faixa !== "vencido" && !l.ing.basico);
    const slots = slotsSemana();
    let res = null, metodo = "guloso";
    const caps = (CH.tr && CH.tr.capacidades) || {};
    if (caps.otimizador) {   // local Python server: budget/macro-aware optimizer with the goals marked "usar no plano"
      try {
        res = await CH.tr.consulta("plano.otimizar", { pessoas, slots, hoje: CH.hoje(),
          restricoes: restricoesParaEnvio(), objetivo: restricoesSalvas().objetivo || "equilibrio" });
        metodo = "otimizado";
      } catch (e) {
        CH.ui.aviso("Otimizador do servidor indisponível; usando o método do aparelho.", "info");
      }
    }
    if (!res) res = CH.core.planejarGuloso(lotes.map((l) => ({ id: l.id, ingrediente: l.ing.planejar_como || l.ingrediente_id, qtd: l.quantidade, validade_efetiva: l.validade_efetiva })),
      receitasPara(pessoas), slots);
    const porSlot = Object.fromEntries(res.plano.map((p, i) => [p.slot || slots[i].id, p]));   // optimizer sorts slots
    const plano = { id: CH.uuid(), inicio: slots[0].data, fim: slots[slots.length - 1].data, metodo, pessoas,
      status: res.status || null,
      metas_violadas: (res.violacoes || []).map((v) => v.mensagem),
      totais: res.totais || null, diagnostico: res.diagnostico || null, avisos: res.avisos || [],
      restricoes: metodo === "otimizado" ? restricoesParaEnvio() : null,
      refeicoes: slots.map((s) => {
        const p = porSlot[s.id] || {};
        return { id: s.id, data: s.data, refeicao: s.refeicao, receita_id: p.receita || null, status: "planejado",
          componentes: p.componentes && p.componentes.length ? p.componentes : undefined,
          usa: (p.uso || []).map((u) => u.lote) };
      }),
      compras: Object.entries(res.compras || {}).map(([id, q]) => ({ id, q: Math.round(q) })) };
    CH.tr.op("plano.salvar", { plano });
    CH.ui.aviso(metodo === "otimizado"
      ? (res.status === "ok" ? "Plano gerado dentro das metas marcadas." : "Plano gerado, mas nem todas as metas couberam: veja o aviso no topo.")
      : "Plano da semana gerado no aparelho.", res.status && res.status !== "ok" ? "info" : "ok");
  }

  // FEFO consumption for a recipe, with explicit operations (the server receives the same ones)
  CH.cozinhar = (receitaId, refeicaoId = null) => {
    const r = CH.dados.receita(receitaId); if (!r) return;
    const pessoas = +(CH.loja.get().config.pessoas || 2);
    const lotes = CH.loja.lotesAtivos().filter((l) => l.faixa !== "vencido");
    const usos = [];
    for (const ing of r.ingredientes) {
      if (ing.opcional || CH.dados.ing(ing.ingrediente_id).basico || !ing.base) continue;
      let falta = (ing.base * pessoas) / r.porcoes;
      for (const l of lotes.filter((x) => (x.ing.planejar_como || x.ingrediente_id) === ing.ingrediente_id)) {   // sorted by expiry; variants count
        if (falta <= 1e-9) break;
        const q = Math.min(falta, l.quantidade); falta -= q; l.quantidade -= q;
        usos.push({ l, q });
      }
    }
    CH.ui.folha(`Cozinhar: ${CH.esc(r.nome)}`, `
      <p class="ch-suave">Isto sai do estoque (${pessoas} porções, primeiro o que vence antes):</p>
      <ul class="ch-lista ch-lista--simples">${usos.length ? usos.map(({ l, q }) => `<li><span>${CH.esc(l.ing.nome)}</span><span class="ch-num">${CH.fmt.qtd(q, l.ing.unidade_base, l.ingrediente_id)}</span></li>`).join("")
        : `<li class="ch-suave">Nada do estoque (só básicos).</li>`}</ul>
      <label class="ch-campo"><span class="ch-rotulo">Sobrou alguma porção para depois?</span>
        <span class="ch-linha"><input class="ch-entrada" id="ch-sobras" inputmode="numeric" placeholder="0"> <span class="ch-suave">porções (vale 3 dias na geladeira)</span></span></label>
      <button class="ch-botao ch-botao--primario ch-botao--bloco" data-acao="confirmar-cozinhar" type="button">Feito</button>`);
    CH.ui.registrar("confirmar-cozinhar", () => {
      const refeicao = refeicaoId || `avulsa:${CH.uuid()}`;   // a cooked meal counts once for XP, planned or not
      for (const { l, q } of usos) CH.tr.op("lote.baixar", { id: l.id, quantidade: q, tipo: "consumo", validade_efetiva: l.validade_efetiva, refeicao_id: refeicao });
      const s = parseInt(CH.$("#ch-sobras").value || "0", 10);
      if (s > 0) CH.tr.op("sobra.salvar", { sobra: { id: CH.uuid(), receita_id: r.id, descricao: r.nome, porcoes: s, feita_em: CH.hoje(), validade: CH.core.somarDias(CH.hoje(), 3), local: "geladeira" } });
      if (refeicaoId) CH.tr.op("refeicao.marcar", { id: refeicaoId, status: "feito" });
      CH.ui.fecharFolha();
      CH.ui.aviso(`Bom apetite! ${usos.length} ${usos.length === 1 ? "item baixado" : "itens baixados"} do estoque.`, "ok");
    });
  };

  CH.telas.plano = {
    titulo: "Plano",
    render() {
      const P = CH.loja.get().plano, hoje = CH.hoje();
      const topo = `<header class="ch-tela-topo"><div><p class="ch-sobrancelha">${P ? `${CH.fmt.data(P.inicio, true)} a ${CH.fmt.data(P.fim, true)} · ${P.pessoas || 2} pessoas` : "7 dias"}</p><h1 class="ch-titulo">Plano da semana</h1></div>
        <button class="ch-botao ch-botao--primario" data-acao="gerar-plano" type="button">${I("sparkles")} ${P ? "Refazer" : "Gerar plano"}</button></header>`;
      if (!P) return topo + cartaoRestricoes(P) + CH.ui.vazio("calendar-days", "Nenhum plano ainda", "O plano usa primeiro o que vence antes e lista só o que falta comprar.",
        `<button class="ch-botao ch-botao--primario" data-acao="gerar-plano" type="button">Gerar plano da semana</button>`);
      const L = CH.loja.lotesAtivos(), porDia = {};
      for (const r of P.refeicoes) (porDia[r.data] = porDia[r.data] || []).push(r);
      const dias = Object.keys(porDia).sort();
      const faixa = `<div class="ch-semana" role="list">${dias.map((d) => `<a role="listitem" class="ch-dia${d === hoje ? " ch-dia--hoje" : ""}" href="#/plano/${d}">
          <span>${CH.fmt.diaSemana(d)}</span><b class="ch-num">${+d.slice(8)}</b></a>`).join("")}</div>`;
      const cartoes = dias.map((d) => `<section class="ch-dia-bloco" id="dia-${d}"><h2 class="ch-sobrancelha">${CH.fmt.diaSemana(d, true)}, ${CH.fmt.data(d, true)}</h2>
        <div class="ch-grade ch-grade--refeicoes">${porDia[d].map((r) => {
          const rec = r.receita_id && CH.dados.receita(r.receita_id);
          const salva = (r.usa || []).map((id) => L.find((l) => l.id === id)).filter((l) => l && l.dias != null && l.dias <= 3);
          const chips = r.status === "feito" ? CH.ui.chip("ok", "feito") : r.status === "pulado" ? CH.ui.chip("sem", "pulado")
            : salva.length === 1 ? CH.ui.chip("urgente", "salva " + salva[0].ing.nome.toLowerCase())
            : salva.length ? `<span title="${CH.esc(salva.map((l) => l.ing.nome).join(", "))}">${CH.ui.chip("urgente", `salva ${salva.length} itens`)}</span>` : "";
          if (!rec) return `<article class="ch-cartao ch-refeicao ch-refeicao--${r.status}">
            <header class="ch-cartao-topo"><span class="ch-sobrancelha">${NOMES_REF[r.refeicao] || r.refeicao}</span>${chips}</header>
            <h3 class="ch-receita-nome"><span class="ch-suave">Sobras ou livre</span></h3></article>`;
          const acoes = r.status === "planejado" ? `<div class="ch-botoes"><button class="ch-botao ch-botao--pequeno" data-acao="feito" data-id="${r.id}" data-receita="${rec.id}" type="button">${I("check")} Feito</button>
              <button class="ch-botao ch-botao--pequeno ch-botao--fantasma" data-acao="pular" data-id="${r.id}" type="button">Pular</button></div>` : "";
          return CH.nutri.cartaoPrato(rec.id, { componentes: r.componentes, sobrancelha: NOMES_REF[r.refeicao] || r.refeicao,
            chips, acoes, classe: `ch-refeicao ch-refeicao--${r.status}` }); }).join("")}</div></section>`).join("");
      const falta = (P.compras || []).filter((c) => c.q > 0);
      const compras = falta.length ? `<article class="ch-cartao"><header class="ch-cartao-topo"><h2 class="ch-sobrancelha">Falta comprar para este plano</h2>
          <button class="ch-botao ch-botao--pequeno" data-acao="plano-para-compras" type="button">${I("shopping-cart")} Pôr na lista</button></header>
          <ul class="ch-lista ch-lista--simples">${falta.map((c) => `<li><span>${CH.esc(CH.dados.nomeIng(c.id))}</span><span class="ch-num">${CH.fmt.qtd(c.q, CH.dados.ing(c.id).unidade_base, c.id)}</span></li>`).join("")}</ul></article>` : "";
      const nota = `<p class="ch-suave ch-legenda">${P.metodo === "otimizado" ? "Otimizado no servidor local: metas marcadas, validade e custo." : "Calculado no aparelho: primeiro o que vence antes (sem usar as metas)."} Macros por pessoa, com acompanhamentos. Básicos (sal, óleo, açúcar…) não entram na lista de compras.</p>`;
      const alerta = P.metodo === "otimizado" && P.status && P.status !== "ok"
        ? `<article class="ch-cartao ch-alerta-metas" role="status"><header class="ch-cartao-topo"><h2 class="ch-sobrancelha">${I("triangle-alert")} Nem todas as metas couberam no plano</h2>
            <a class="ch-link" href="#/metas">Ajustar metas ${I("chevron-right")}</a></header>
            <ul class="ch-lista ch-lista--simples">${(P.metas_violadas || []).slice(0, 5).map((m) => `<li>${CH.esc(m)}</li>`).join("")}</ul></article>` : "";
      return topo + cartaoRestricoes(P) + (P.totais ? cartaoDiagnostico(P) : alerta) + CH.nutri.cartaoSemana() + faixa + cartoes + compras + nota;
    },
  };
  CH.planejarSemana = gerar;   // also used by tests/web_harness.js
  CH.bus.on("seg", ({ nome, valor, el }) => {
    if (nome !== "max-rep" && nome !== "objetivo") return;
    const f = el.closest("form");
    f[nome === "max-rep" ? "max_repeticoes" : "objetivo"].value = valor;
    CH.$$(`[data-nome='${nome}']`, f).forEach((b) => b.setAttribute("aria-checked", b.dataset.valor === valor));
  });
  CH.bus.on("submit", async (e) => {
    if (!e.target.dataset || e.target.dataset.form !== "restricoes") return;
    let R;
    try { R = lerRestricoes(e.target); } catch (err) { CH.ui.aviso(CH.esc(err.message), "erro"); return; }
    await CH.tr.op("config.salvar", { chave: "plano_restricoes", valor: R });
    formAberto = false;
    await gerar();
  });
  document.addEventListener("toggle", (e) => {   // remember whether the constraints card is open across re-renders
    if (e.target && e.target.matches && e.target.matches("[data-restricoes]")) formAberto = e.target.open;
  }, true);
  CH.ui.registrar("restricoes-limpar", () => { formAberto = true; CH.tr.op("config.salvar", { chave: "plano_restricoes", valor: {} }); });
  CH.ui.registrar("restricoes-abrir", () => { formAberto = true; CH.ui.render(); const f = CH.$("[data-restricoes]"); if (f && f.scrollIntoView) f.scrollIntoView({ block: "start" }); });
  CH.ui.registrar("gerar-plano", gerar);
  CH.ui.registrar("feito", (el) => CH.cozinhar(el.dataset.receita, el.dataset.id));
  CH.ui.registrar("pular", (el) => CH.tr.op("refeicao.marcar", { id: el.dataset.id, status: "pulado" }));
  CH.ui.registrar("plano-para-compras", () => {
    const P = CH.loja.get().plano, atuais = CH.loja.get().compras.filter((c) => !c.excluido);
    let n = 0;
    for (const c of P.compras || []) {
      if (c.q <= 0 || atuais.some((a) => a.ingrediente_id === c.id && !a.comprado)) continue;
      CH.tr.op("compras.salvar", { item: { id: CH.uuid(), ingrediente_id: c.id, descricao: CH.dados.nomeIng(c.id), quantidade: c.q, unidade: CH.dados.ing(c.id).unidade_base, origem: "plano" } });
      n++;
    }
    CH.ui.aviso(n ? `${n} ${n === 1 ? "item adicionado" : "itens adicionados"} à lista de compras.` : "Tudo já estava na lista.", "ok");
  });
})();
