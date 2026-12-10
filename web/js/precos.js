// precos.js: multi-store basket comparison, unit-value ranking, pack-size normalizer, and meal costing/macros.
"use strict";
(() => {
  const I = (n, c) => CH.icone(n, c);
  const estado = {
    aba: "cesta",
    ingrediente: "arroz_branco",
    receita: "nhoque_ao_sugo",
    porcoes: 2,
    packTexto: "3x240g",
    packPreco: "10,50",
    dividir: { maxLojas: "2", viagem: "", fonte: "lista" },
  };

  function compararCestaLocal(itens) {
    const lojas = CH.dados.lojas();
    const resLojas = lojas.map((loja) => {
      let total = 0;
      let matched = 0;
      const linhas = [];
      for (const it of itens) {
        const baseReq = CH.dados.paraBase(it.quantidade, it.unidade, it.ingrediente_id);
        const cands = CH.dados.ofertasDe(it.ingrediente_id).filter((o) => o.loja === loja);
        if (!cands.length) continue;
        let melhor = null;
        for (const o of cands) {
          const norm = CH.core.normalizeUnitPrice(o.preco, o.quantidade, o.unidade);
          if (!norm) continue;
          const packs = Math.max(1, Math.ceil(baseReq / norm.baseQuantity));
          const custo = Math.round(packs * o.preco * 100) / 100;
          if (!melhor || custo < melhor.custo || (custo === melhor.custo && norm.pricePerBaseUnit < melhor.norm.pricePerBaseUnit)) {
            melhor = { o, norm, packs, custo };
          }
        }
        if (!melhor) continue;
        const { packs, custo } = melhor;
        total += custo;
        matched += 1;
        linhas.push({
          ingrediente_nome: CH.dados.nomeIng(it.ingrediente_id),
          produto: melhor.o.produto,
          embalagem: melhor.o.embalagem,
          packs,
          custo,
          unitario: melhor.norm.pricePerDisplayUnit,
          unidade: melhor.norm.displayUnit,
        });
      }
      return {
        loja,
        total_pack_cost: Math.round(total * 100) / 100,
        matched_count: matched,
        total_requested: itens.length,
        linhas,
      };
    });
    resLojas.sort((a, b) => b.matched_count - a.matched_count || a.total_pack_cost - b.total_pack_cost);
    const maxTotal = Math.max(...resLojas.map((s) => s.total_pack_cost), 0);
    return resLojas.map((s, idx) => ({
      ...s,
      rank: idx + 1,
      savings: Math.max(0, Math.round((maxTotal - s.total_pack_cost) * 100) / 100),
    }));
  }

  function rankingIngrediente(ingId) {
    const cands = CH.dados.ofertasDe(ingId);
    const rows = cands
      .map((o) => ({ offer: o, norm: CH.core.normalizeUnitPrice(o.preco, o.quantidade, o.unidade) }))
      .filter((x) => x.norm);
    rows.sort((a, b) => a.norm.pricePerBaseUnit - b.norm.pricePerBaseUnit);
    const maxU = rows.length ? Math.max(...rows.map((r) => r.norm.pricePerBaseUnit)) : 0;
    return rows.map((r, i) => ({
      rank: i + 1,
      ...r,
      economiaPct: maxU > 0 ? Math.round(((maxU - r.norm.pricePerBaseUnit) / maxU) * 1000) / 10 : 0,
    }));
  }

  function custoReceitaLocal(receitaId, porcoes) {
    const rec = CH.dados.receita(receitaId);
    if (!rec) return null;
    const scale = porcoes / rec.porcoes;
    const ofertas = CH.dados.ofertas();
    let total = 0;
    let kcal = 0;
    let prot = 0;
    let carb = 0;
    let gord = 0;
    const itens = [];
    for (const l of rec.ingredientes) {
      if (l.opcional) continue;
      const g = CH.dados.ing(l.ingrediente_id);
      const qtd = l.base * scale;
      const div = g.unidade_base === "un" ? 1 : 100;
      const f = qtd / div;
      kcal += (g.kcal_100 || 0) * f;
      prot += (g.proteina_100 || 0) * f;
      carb += (g.carbo_100 || 0) * f;
      gord += (g.gordura_100 || 0) * f;
      const rank = rankingIngrediente(g.id);
      const custo = rank.length && qtd > 0 ? Math.round(qtd * rank[0].norm.pricePerBaseUnit * 100) / 100 : null;
      if (custo != null) total += custo;
      itens.push({
        nome: g.nome,
        qtd,
        base: g.unidade_base,
        loja: rank.length ? rank[0].offer.loja : "—",
        custo,
      });
    }
    return {
      nome: rec.nome,
      porcoes,
      total: Math.round(total * 100) / 100,
      porPorcao: Math.round((total / porcoes) * 100) / 100,
      kcalPorcao: Math.round(kcal / porcoes),
      protPorcao: Math.round((prot / porcoes) * 10) / 10,
      carbPorcao: Math.round((carb / porcoes) * 10) / 10,
      gordPorcao: Math.round((gord / porcoes) * 10) / 10,
      itens,
    };
  }

  function cestaAtual() {
    const compras = CH.loja.get().compras.filter((c) => !c.excluido && c.ingrediente_id && c.quantidade > 0);
    if (compras.length >= 2) {
      return compras.map((c) => ({
        ingrediente_id: c.ingrediente_id,
        quantidade: c.quantidade,
        unidade: c.unidade || CH.dados.ing(c.ingrediente_id).unidade_base,
      }));
    }
    return [
      { ingrediente_id: "arroz_branco", quantidade: 2, unidade: "kg" },
      { ingrediente_id: "feijao_carioca", quantidade: 1, unidade: "kg" },
      { ingrediente_id: "peito_frango", quantidade: 1, unidade: "kg" },
      { ingrediente_id: "leite_uht", quantidade: 2, unidade: "l" },
      { ingrediente_id: "ovo", quantidade: 12, unidade: "un" },
      { ingrediente_id: "molho_tomate", quantidade: 480, unidade: "g" },
      { ingrediente_id: "tomate", quantidade: 1, unidade: "kg" },
      { ingrediente_id: "batata", quantidade: 1, unidade: "kg" },
    ];
  }

  function renderCesta() {
    const cesta = cestaAtual();
    const lojas = compararCestaLocal(cesta);
    if (!lojas.length) {
      return CH.ui.vazio("store", "Sem ofertas carregadas", "Nenhuma oferta sintética disponível.");
    }
    const melhor = lojas[0];
    const cards = lojas
      .map(
        (s) => `<article class="ch-cartao ch-loja-card${s.rank === 1 ? " ch-loja-card--melhor" : ""}">
          <header class="ch-cartao-topo"><h2 class="ch-sobrancelha">#${s.rank} ${CH.esc(s.loja)}</h2>
            ${s.rank === 1 ? CH.ui.chip("ok", "mais barato") : ""}</header>
          <p class="ch-loja-preco ch-num">${CH.fmt.brl(s.total_pack_cost)}</p>
          <p class="ch-item-meta">${s.matched_count}/${s.total_requested} itens · ${s.savings > 0 ? `economiza ${CH.fmt.brl(s.savings)}` : "referência máxima"}</p>
        </article>`
      )
      .join("");
    const tabela = `<article class="ch-cartao">
      <header class="ch-cartao-topo"><h2 class="ch-sobrancelha">Detalhamento no mais barato (${CH.esc(melhor.loja)})</h2>
        <span class="ch-suave ch-mono">${cesta.length} itens na cesta</span></header>
      <div class="ch-tabela-wrap"><table class="ch-tabela"><thead><tr><th>Item</th><th>Embalagem</th><th>Qtd</th><th>Unitário</th><th>Subtotal</th></tr></thead>
      <tbody>${melhor.linhas
        .map(
          (l) => `<tr><td>${CH.esc(l.ingrediente_nome)}</td><td>${CH.esc(l.embalagem)}</td><td class="ch-num">${l.packs}×</td>
            <td class="ch-num">${CH.fmt.brl(l.unitario)}/${l.unidade}</td><td class="ch-num">${CH.fmt.brl(l.custo)}</td></tr>`
        )
        .join("")}</tbody></table></div></article>`;
    return `<section class="ch-comparacao-grid">${cards}</section>${tabela}`;
  }

  // Split the basket (or the shopping list) across markets: CH.divisao (compras.js) + CH.core.dividirCesta.
  function renderDividir() {
    const E = estado.dividir;
    const lista = CH.divisao.cestaDaLista();
    const fonte = E.fonte === "lista" && lista.itens.length ? "lista" : "cesta";
    const itens = fonte === "lista" ? lista.itens : cestaAtual().map((it) => ({ ingrediente_id: it.ingrediente_id,
      quantidade: CH.dados.paraBase(it.quantidade, it.unidade, it.ingrediente_id), unidade: CH.dados.ing(it.ingrediente_id).unidade_base }));
    let corpo;
    try {
      const R = CH.divisao.calcular(itens, +E.maxLojas, CH.parseNum(E.viagem) || 0);
      corpo = CH.divisao.htmlResultado({ ...R, ignorados: fonte === "lista" ? lista.ignorados : [] }, { porIng: fonte === "lista" ? lista.porIng : null });
    } catch (e) {
      corpo = `<p class="ch-erro">${CH.esc(e.message)}</p>`;
    }
    return `<article class="ch-cartao ch-dividir ch-dividir--precos">
      <header class="ch-cartao-topo"><h2 class="ch-sobrancelha">${I("split")} Dividir a compra entre mercados</h2>
        ${CH.ui.seg("dividir-fonte", [["lista", `Minha lista (${lista.itens.length})`], ["cesta", "Cesta de exemplo"]], fonte, "O que dividir")}</header>
      ${CH.divisao.formDivisao("precos-dividir", E, "Atualizar")}${corpo}</article>`;
  }

  function resultadoPack() {
    const pack = CH.core.parsePackSize(estado.packTexto);
    const precoNum = CH.parseNum(estado.packPreco);
    const packNorm = pack && precoNum != null ? CH.core.normalizeUnitPrice(precoNum, pack.baseQuantity, pack.baseUnit) : null;
    return packNorm
      ? `<dl class="ch-detalhes">
          <div><dt>Quantidade base</dt><dd class="ch-num">${CH.fmt.enxuto(packNorm.baseQuantity)} ${packNorm.baseUnit}</dd></div>
          <div><dt>Preço normalizado</dt><dd class="ch-num"><b>${CH.fmt.brl(packNorm.pricePerDisplayUnit)} / ${packNorm.displayUnit}</b></dd></div>
        </dl>`
      : `<p class="ch-suave">Informe uma embalagem válida (kg, g, L, ml, un, dz) e o preço.</p>`;
  }

  function renderUnitario() {
    const ingsComOferta = CH.dados.ingredientesComOferta();
    if (ingsComOferta.length && !ingsComOferta.includes(estado.ingrediente)) estado.ingrediente = ingsComOferta[0];
    const rank = rankingIngrediente(estado.ingrediente);

    return `<div class="ch-grade">
      <article class="ch-cartao">
        <header class="ch-cartao-topo"><h2 class="ch-sobrancelha">Ranking de valor unitário</h2></header>
        <label class="ch-campo ch-autocompletar"><span class="ch-rotulo">Ingrediente (${CH.fmt.num(ingsComOferta.length)} com ofertas)</span>
          <input class="ch-entrada" id="ch-preco-busca" autocomplete="off" enterkeyhint="search" value="${CH.esc(CH.dados.nomeIng(estado.ingrediente))}"
            placeholder="Buscar: arroz, leite, tomate…">
          <div class="ch-sugestoes" id="ch-preco-sugestoes" role="listbox" hidden></div></label>
        <div class="ch-tabela-wrap" style="margin-top:14px"><table class="ch-tabela">
          <thead><tr><th>#</th><th>Mercado</th><th>Embalagem</th><th>Preço</th><th>Normalizado</th></tr></thead>
          <tbody>${rank
            .map(
              (r) => `<tr><td class="ch-num">${r.rank}</td><td>${CH.esc(r.offer.loja)}</td><td>${CH.esc(r.offer.embalagem)}</td>
                <td class="ch-num">${CH.fmt.brl(r.offer.preco)}</td>
                <td class="ch-num"><b>${CH.fmt.brl(r.norm.pricePerDisplayUnit)}/${r.norm.displayUnit}</b> ${r.rank === 1 ? CH.ui.chip("ok", "melhor") : ""}</td></tr>`
            )
            .join("")}</tbody></table></div>
      </article>
      <article class="ch-cartao">
        <header class="ch-cartao-topo"><h2 class="ch-sobrancelha">Normalizador de embalagem</h2></header>
        <div class="ch-form">
          <div class="ch-linha">
            <label class="ch-campo"><span class="ch-rotulo">Embalagem (ex.: 3x240g, 1,5 kg)</span>
              <input class="ch-entrada" id="ch-pack-txt" value="${CH.esc(estado.packTexto)}"></label>
            <label class="ch-campo"><span class="ch-rotulo">Preço (R$)</span>
              <input class="ch-entrada" id="ch-pack-preco" inputmode="decimal" value="${CH.esc(estado.packPreco)}"></label>
          </div>
          <div id="ch-pack-res" aria-live="polite">${resultadoPack()}</div>
        </div>
      </article>
    </div>`;
  }

  function renderRefeicoes() {
    const receitas = CH.dados.D.receitas || [];
    if (receitas.length && !CH.dados.receita(estado.receita)) estado.receita = receitas[0].id;
    const c = custoReceitaLocal(estado.receita, estado.porcoes);
    if (!c) return CH.ui.vazio("utensils", "Sem receitas", "Nenhuma receita carregada.");
    return `<article class="ch-cartao">
      <header class="ch-cartao-topo"><h2 class="ch-sobrancelha">Custo e macros da refeição</h2></header>
      <div class="ch-linha" style="margin-bottom:14px">
        <label class="ch-campo"><span class="ch-rotulo">Receita</span>
          <select class="ch-entrada" id="ch-custo-rec">${receitas
            .map((r) => `<option value="${r.id}" ${r.id === estado.receita ? "selected" : ""}>${CH.esc(r.nome)}</option>`)
            .join("")}</select></label>
        <label class="ch-campo" style="max-width:120px"><span class="ch-rotulo">Porções</span>
          <input class="ch-entrada" id="ch-custo-porc" type="number" min="1" max="12" value="${estado.porcoes}"></label>
      </div>
      <section class="ch-kpis">
        <div class="ch-kpi"><span class="ch-kpi-num ch-num">${CH.fmt.brl(c.porPorcao)}</span><span class="ch-kpi-rot">custo / porção</span></div>
        <div class="ch-kpi"><span class="ch-kpi-num ch-num">${CH.fmt.brl(c.total)}</span><span class="ch-kpi-rot">total (${c.porcoes} porções)</span></div>
        <div class="ch-kpi"><span class="ch-kpi-num ch-num">${c.kcalPorcao} kcal</span><span class="ch-kpi-rot">energia / porção</span></div>
        <div class="ch-kpi"><span class="ch-kpi-num ch-num">${CH.fmt.enxuto(c.protPorcao)} g</span><span class="ch-kpi-rot">proteína / porção</span></div>
      </section>
      <div class="ch-macros">
        <span class="ch-macro-pill">Carb <b>${CH.fmt.enxuto(c.carbPorcao)} g</b></span>
        <span class="ch-macro-pill">Gord <b>${CH.fmt.enxuto(c.gordPorcao)} g</b></span>
      </div>
      <div class="ch-tabela-wrap" style="margin-top:14px"><table class="ch-tabela">
        <thead><tr><th>Ingrediente</th><th>Quantidade</th><th>Melhor mercado</th><th>Custo est.</th></tr></thead>
        <tbody>${c.itens
          .map(
            (i) => `<tr><td>${CH.esc(i.nome)}</td><td class="ch-num">${CH.fmt.qtd(i.qtd, i.base)}</td><td>${CH.esc(i.loja)}</td>
              <td class="ch-num">${i.custo != null ? CH.fmt.brl(i.custo) : "—"}</td></tr>`
          )
          .join("")}</tbody></table></div>
    </article>`;
  }

  CH.telas.precos = {
    titulo: "Mercados e Custos",
    render() {
      const abas = [
        ["cesta", "Comparar cesta"],
        ["dividir", "Dividir compra"],
        ["unitario", "Valor unitário"],
        ["refeicoes", "Custo e macros"],
      ];
      const corpo =
        estado.aba === "cesta" ? renderCesta() : estado.aba === "dividir" ? renderDividir() : estado.aba === "unitario" ? renderUnitario() : renderRefeicoes();
      return `<header class="ch-tela-topo"><div><p class="ch-sobrancelha">4 mercados sintéticos · 100% offline</p><h1 class="ch-titulo">Mercados e Custos</h1></div></header>
        ${CH.ui.seg("precos-aba", abas, estado.aba, "Visão de preços")}
        ${corpo}`;
    },
  };

  CH.ui.registrar("preco-ing", (el) => { estado.ingrediente = el.dataset.id; CH.ui.render(); });
  CH.bus.on("seg", ({ nome, valor }) => {
    if (nome === "precos-aba") {
      estado.aba = valor;
      CH.ui.render();
    } else if (nome === "dividir-fonte") {
      estado.dividir.fonte = valor;
      CH.ui.render();
    } else if (nome === "precos-dividir-lojas") {
      estado.dividir.maxLojas = valor;
      CH.ui.render();
    }
  });
  CH.bus.on("submit", (e) => {
    if (!e.target.dataset || e.target.dataset.form !== "precos-dividir") return;
    estado.dividir.viagem = e.target.viagem.value;
    CH.ui.render();
  });
  CH.bus.on("change", (e) => {
    if (e.target.id === "ch-preco-ing") {
      estado.ingrediente = e.target.value;
      CH.ui.render();
    } else if (e.target.id === "ch-custo-rec") {
      estado.receita = e.target.value;
      CH.ui.render();
    } else if (e.target.id === "ch-custo-porc") {
      estado.porcoes = Math.max(1, parseInt(e.target.value || "2", 10));
      CH.ui.render();
    }
  });
  CH.bus.on("input", (e) => {
    if (e.target.id === "ch-preco-busca") {   // a few suggestions instead of a 4.000-option <select>
      const caixa = CH.$("#ch-preco-sugestoes");
      const r = CH.dados.buscar(e.target.value, 30).filter((g) => CH.dados.ofertasDe(g.id).length).slice(0, 8);
      caixa.hidden = !r.length;
      caixa.innerHTML = r.map((g) => `<button type="button" role="option" data-acao="preco-ing" data-id="${g.id}">${CH.esc(g.nome)}
        <small>${CH.dados.ofertasDe(g.id).length} ofertas</small></button>`).join("");
      return;
    }
    if (e.target.id === "ch-pack-txt" || e.target.id === "ch-pack-preco") {   // partial update: keeps the keyboard open
      if (e.target.id === "ch-pack-txt") estado.packTexto = e.target.value;
      else estado.packPreco = e.target.value;
      const res = CH.$("#ch-pack-res");
      if (res) res.innerHTML = resultadoPack();
    }
  });
})();
