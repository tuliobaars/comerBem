"use strict";
// compras.js: shopping list grouped by market section (walking order) + split between markets.
(() => {
  const I = (n, c) => CH.icone(n, c);

  // ---------- split the list between markets ----------
  // Exact store split (CH.core.dividirCesta, parity with comerbem/stores.py::split_basket) computed on
  // the device from the offers loaded with the app, so it also works in the standalone offline HTML.
  // The result is kept until "Recalcular": in the store, ticking items off does not reshuffle the lists.
  const divisao = { maxLojas: "2", viagem: "", resultado: null, erro: null, aberto: false };
  const aux = () => ({ ing: (id) => CH.dados.ing(id), categoria: (id) => CH.dados.categoria(id), paraBase: (q, u, id) => CH.dados.paraBase(q, u, id) });
  // Pending list -> basket (base units); items without quantity count as one package (same as the CLI).
  function cestaDaLista() {
    const itens = [], ignorados = [], porIng = {};
    for (const c of CH.loja.get().compras.filter((x) => !x.excluido && !x.comprado)) {
      const g = c.ingrediente_id && CH.dados.idx.ing.get(c.ingrediente_id);
      if (!g) { ignorados.push(c.descricao); continue; }
      itens.push({ ingrediente_id: g.id, quantidade: c.quantidade > 0 ? c.quantidade : 1, unidade: g.unidade_base });
      (porIng[g.id] = porIng[g.id] || []).push(c.id);
    }
    return { itens, ignorados, porIng };
  }
  const calcular = (itens, maxLojas, viagem) => CH.core.dividirCesta(itens, CH.dados.ofertas(), aux(), maxLojas, viagem);

  function dividir() {
    const { itens, ignorados, porIng } = cestaDaLista();
    if (!itens.length) { CH.ui.aviso("Nenhum item do catálogo na lista para dividir.", "erro"); return; }
    try {
      const r = calcular(itens, +divisao.maxLojas, CH.parseNum(divisao.viagem) || 0);
      divisao.resultado = { ...r, ignorados, porIng };
      divisao.erro = null;
    } catch (e) {
      divisao.resultado = null; divisao.erro = (e && e.message) || String(e);
    }
    CH.ui.render();
  }

  // Shared renderer (also used by the "Dividir compra" tab in precos.js). porIng: ingredient -> list item ids
  // (checkboxes tick the shopping list itself).
  function htmlResultado(R, { porIng = null } = {}) {
    const compras = porIng ? new Map(CH.loja.get().compras.map((c) => [c.id, c])) : null;
    const economia = R.economia_vs_loja_unica;
    const resumo = `<div class="ch-dividir-resumo"><p class="ch-dividir-total"><b class="ch-num">${CH.fmt.brl(R.total)}</b>
        <span>em ${R.lojas.length} ${R.lojas.length === 1 ? "mercado" : "mercados"} · itens ${CH.fmt.brl(R.total_itens)} + idas ${CH.fmt.brl(R.custo_viagens)}</span></p>
      ${R.melhor_loja_unica ? `<p class="ch-suave">Tudo no ${CH.esc(R.melhor_loja_unica)}: ${CH.fmt.brl(R.total_loja_unica)}${R.max_stores > 1 && R.lojas.length === 1 ? " (dividir não compensa)" : ""}</p>` : ""}
      ${economia != null && economia > 0 ? CH.ui.chip("ok", "economia de " + CH.fmt.brl(economia)) : ""}</div>`;
    const linha = (l) => {
      const ids = porIng ? porIng[l.ingrediente_id] || [] : [];
      const feito = ids.length && ids.every((id) => compras.get(id) && compras.get(id).comprado);
      const caixa = ids.length ? `<label class="ch-check"><input type="checkbox" data-compra-grupo="${CH.esc(ids.join(","))}" ${feito ? "checked" : ""}><span>${CH.esc(l.ingrediente_nome)}</span></label>`
        : `<span>${CH.esc(l.ingrediente_nome)}</span>`;
      return `<li class="ch-compra${feito ? " ch-compra--ok" : ""}">${caixa}
        <span class="ch-dividir-emb ch-suave">${l.packs_needed}× ${CH.esc(l.offer.embalagem || "")}</span><span class="ch-num">${CH.fmt.brl(l.pack_cost)}</span></li>`;
    };
    const lojas = R.lojas.map((L) => `<section class="ch-dividir-loja"><h3 class="ch-dividir-loja-topo">${I("store")} <b>${CH.esc(L.loja)}</b>
        <span class="ch-suave">${L.n_itens} ${L.n_itens === 1 ? "item" : "itens"}</span><span class="ch-num">${CH.fmt.brl(L.subtotal)}</span></h3>
      ${L.secoes.map((S) => `<p class="ch-sobrancelha ch-dividir-secao">${CH.esc(S.secao)}</p><ul class="ch-lista">${S.itens.map(linha).join("")}</ul>`).join("")}</section>`).join("");
    const faltam = R.itens_faltando.length ? `<p class="ch-suave">Sem oferta em nenhum mercado: ${CH.esc(R.itens_faltando.map((id) => CH.dados.nomeIng(id)).join(", "))}.</p>` : "";
    const ign = R.ignorados && R.ignorados.length ? `<p class="ch-suave">Fora do catálogo (não entram na conta): ${CH.esc(R.ignorados.join(", "))}.</p>` : "";
    return resumo + `<div class="ch-dividir-lojas">${lojas}</div>` + faltam + ign +
      `<p class="ch-suave ch-legenda">Combinações de mercados testadas: ${R.combinacoes_avaliadas} (resultado exato para as ofertas conhecidas). Preços sintéticos de exemplo até você registrar os reais.</p>`;
  }
  function formDivisao(nomeForm, estado, rotuloBotao) {
    return `<form class="ch-form ch-form--linha ch-dividir-form" data-form="${nomeForm}">
        <div class="ch-campo"><span class="ch-rotulo">Até quantos mercados</span>${CH.ui.seg(nomeForm + "-lojas", [["1", "1"], ["2", "2"], ["3", "3"], ["4", "4"]], estado.maxLojas, "Máximo de mercados")}</div>
        <label class="ch-campo ch-campo--curto"><span class="ch-rotulo">Custo de cada ida (R$)</span>
          <input class="ch-entrada ch-entrada--curta" name="viagem" inputmode="decimal" placeholder="0,00" value="${CH.esc(estado.viagem)}"></label>
        <button class="ch-botao ch-botao--primario" type="submit">${I("split")} ${rotuloBotao}</button></form>`;
  }
  function htmlDivisao() {
    const R = divisao.resultado;
    const corpo = divisao.erro ? `<p class="ch-erro">${CH.esc(divisao.erro)}</p>` : R ? htmlResultado(R, { porIng: R.porIng }) : "";
    return `<details class="ch-cartao ch-dividir" ${R || divisao.erro || divisao.aberto ? "open" : ""} data-dividir><summary>${I("split")} Dividir a lista entre mercados
        ${R ? `<span class="ch-suave ch-num">${CH.fmt.brl(R.total)} · ${R.lojas.length} ${R.lojas.length === 1 ? "mercado" : "mercados"}</span>` : ""}</summary>
      ${formDivisao("dividir", divisao, R ? "Recalcular" : "Dividir entre mercados")}${corpo}</details>`;
  }
  CH.bus.on("seg", ({ nome, valor }) => { if (nome === "dividir-lojas") { divisao.maxLojas = valor; CH.ui.render(); } });
  CH.bus.on("input", (e) => { const f = e.target.closest && e.target.closest('[data-form="dividir"]'); if (f && e.target.name === "viagem") divisao.viagem = e.target.value; });
  CH.bus.on("submit", (e) => { if (e.target.dataset && e.target.dataset.form === "dividir") dividir(); });
  CH.bus.on("change", (e) => {
    const grupo = e.target.dataset && e.target.dataset.compraGrupo;
    if (grupo) for (const id of grupo.split(",")) CH.tr.op("compras.marcar", { id, comprado: e.target.checked });
  });
  document.addEventListener("toggle", (e) => {   // keep the card open across re-renders (e.g. choosing 1/2/3 markets)
    if (e.target && e.target.matches && e.target.matches("[data-dividir]")) divisao.aberto = e.target.open;
  }, true);
  CH.divisao = { calcular, htmlResultado, formDivisao, cestaDaLista };

  CH.telas.compras = {
    titulo: "Compras",
    render() {
      const itens = CH.loja.get().compras.filter((c) => !c.excluido);
      const topo = `<header class="ch-tela-topo"><div><p class="ch-sobrancelha">${itens.filter((c) => !c.comprado).length} a comprar</p><h1 class="ch-titulo">Compras</h1></div>
        ${itens.some((c) => c.comprado) ? `<button class="ch-botao ch-botao--primario" data-acao="comprados-estoque" type="button">${I("package")} Comprados → estoque</button>` : ""}</header>
        <form class="ch-form ch-form--linha" data-form="compra">
          <label class="ch-campo ch-autocompletar ch-cresce"><span class="ch-rotulo ch-so-leitor">Adicionar item</span>
            <input class="ch-entrada" name="item" placeholder="Adicionar: tomate, nata, pão de trigo…" autocomplete="off"><input type="hidden" name="ingrediente_id">
            <div class="ch-sugestoes" role="listbox" hidden></div></label>
          <input class="ch-entrada ch-entrada--curta" name="quantidade" inputmode="decimal" placeholder="1,5 kg" aria-label="Quantidade (ex.: 1,5 kg, 500 g, 6)">
          <button class="ch-botao ch-botao--icone ch-botao--primario" aria-label="Adicionar">${I("plus")}</button></form>`;
      if (!itens.length) return topo + CH.ui.vazio("shopping-cart", "Lista vazia", "Gere o plano da semana para listar o que falta, ou adicione itens acima.");
      const secoes = {};
      for (const c of itens) {
        const cat = c.ingrediente_id ? CH.dados.categoria(CH.dados.ing(c.ingrediente_id).categoria_id) : { secao_mercado: "Outros", ordem: 99 };
        (secoes[cat.secao_mercado] = secoes[cat.secao_mercado] || { ordem: cat.ordem, itens: [] }).itens.push(c);
      }
      return topo + htmlDivisao() + Object.entries(secoes).sort((a, b) => a[1].ordem - b[1].ordem).map(([s, g]) => `<section class="ch-grupo"><h2 class="ch-sobrancelha">${CH.esc(s)}</h2>
        <ul class="ch-lista">${g.itens.sort((a, b) => a.comprado - b.comprado).map((c) => `<li class="ch-compra${c.comprado ? " ch-compra--ok" : ""}">
          <label class="ch-check"><input type="checkbox" data-compra="${c.id}" ${c.comprado ? "checked" : ""}><span>${CH.esc(c.descricao)}</span></label>
          <span class="ch-num ch-suave">${c.quantidade ? (c.ingrediente_id ? CH.fmt.qtd(c.quantidade, CH.dados.ing(c.ingrediente_id).unidade_base, c.ingrediente_id) : CH.fmt.enxuto(c.quantidade)) : ""}</span>
          <button class="ch-botao ch-botao--icone ch-botao--fantasma" data-acao="compra-excluir" data-id="${c.id}" type="button" aria-label="Remover ${CH.esc(c.descricao)}">${I("x")}</button></li>`).join("")}</ul></section>`).join("");
    },
  };
  CH.bus.on("change", (e) => { const id = e.target.dataset && e.target.dataset.compra; if (id) CH.tr.op("compras.marcar", { id, comprado: e.target.checked }); });
  CH.ui.registrar("compra-excluir", (el) => CH.tr.op("compras.excluir", { id: el.dataset.id }));
  CH.bus.on("submit", (e) => {
    const f = e.target; if (f.dataset.form !== "compra" || !f.item.value.trim()) return;
    let id = f.ingrediente_id.value;
    if (!id) { const m = CH.dados.casar(f.item.value); if (m.length && m[0].escore >= 0.8) id = m[0].id; }
    let q;
    try { q = quantidadeDaLista(f.quantidade.value, id); } catch (err) { CH.ui.aviso(CH.esc(err.message), "erro"); return; }
    CH.tr.op("compras.salvar", { item: { id: CH.uuid(), ingrediente_id: id || null, descricao: id ? CH.dados.nomeIng(id) : f.item.value.trim(),
      quantidade: q, unidade: id ? CH.dados.ing(id).unidade_base : null, origem: "manual" } });
    f.reset(); f.ingrediente_id.value = ""; f.item.focus();
  });
  // "1,5 kg", "500 g", "2 L", "6" -> base unit. A bare number is kg/L when small (nobody buys 1,5 g of
  // tomato) and g/mL otherwise; for items counted in units it is the count.
  function quantidadeDaLista(texto, ingId) {
    const t = String(texto || "").trim();
    if (!t) return null;
    const n = CH.parseNum(t);
    if (!ingId) return n;
    const base = CH.dados.ing(ingId).unidade_base;
    const m = t.toLowerCase().match(/(kg|g|ml|l|un|dz)\.?$/);
    if (m) return CH.dados.paraBase(n, m[1], ingId);
    if (n == null) return null;
    if (base === "un") return n;
    return n <= 10 ? CH.dados.paraBase(n, base === "g" ? "kg" : "l", ingId) : n;
  }
  CH.compras = { cestaDaLista, dividir, divisao, quantidadeDaLista };   // also used by tests/web_harness.js and the UI tests
  CH.ui.registrar("comprados-estoque", () => {
    const itens = CH.loja.get().compras.filter((c) => !c.excluido && c.comprado);
    let n = 0;
    for (const c of itens) {
      if (c.ingrediente_id) {
        const g = CH.dados.ing(c.ingrediente_id);
        CH.tr.op("lote.salvar", { lote: { id: CH.uuid(), ingrediente_id: g.id, descricao: g.nome, quantidade: c.quantidade || (g.unidade_base === "un" ? 1 : 500),
          local: g.armazenamento, validade: null, validade_origem: "estimada", data_compra: CH.hoje(), origem: "manual" } });
        n++;
      }
      CH.tr.op("compras.excluir", { id: c.id });
    }
    CH.ui.aviso(`${n} ${n === 1 ? "item foi" : "itens foram"} para o estoque com validade estimada. Escaneie os rótulos para ficar exato.`, "ok", 5200);
  });
})();
