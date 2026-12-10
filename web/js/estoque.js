"use strict";
// 61-estoque.js: stock (lists by urgency, lot sheet with actions, add form).
(() => {
  const I = (n, c) => CH.icone(n, c);
  const filtro = { local: "todos", busca: "" };
  const GRUPOS = [["vencido", "Vencidos: confira antes de usar"], ["urgente", "Vence em até 3 dias"], ["atencao", "Esta semana"], ["ok", "Mais tarde"], ["sem", "Sem data"]];
  const LOCAIS = [["geladeira", "Geladeira"], ["freezer", "Freezer"], ["despensa", "Despensa"], ["fruteira", "Fruteira"]];

  function filtrados() {
    const t = CH.core.normalizarTermo(filtro.busca);
    return CH.loja.lotesAtivos().filter((l) => (filtro.local === "todos" || l.local === filtro.local) &&
      (!t || CH.core.normalizarTermo(l.ing.nome + " " + (l.descricao || "") + " " + (l.ing.sinonimos || "")).includes(t)));
  }
  function grupos() {
    const L = filtrados();
    if (!L.length) return CH.ui.vazio("package", filtro.busca ? "Nada encontrado" : "Nada aqui ainda",
      filtro.busca ? `Nenhum item com “${CH.esc(filtro.busca)}”.` : "Escaneie a validade ou adicione um item.",
      `<button class="ch-botao ch-botao--primario" data-acao="novo-lote" type="button">${I("plus")} Adicionar item</button>`);
    return GRUPOS.map(([f, t]) => { const G = L.filter((l) => l.faixa === f); return G.length
      ? `<section class="ch-grupo ch-grupo--${f}"><h2 class="ch-sobrancelha">${t} <span class="ch-num">${G.length}</span></h2><ul class="ch-lista">${G.map(CH.ui.itemLote).join("")}</ul></section>` : ""; }).join("");
  }

  CH.telas.estoque = {
    titulo: "Estoque",
    depois() {   // #/estoque/colar (app shortcut): open the paste sheet once
      if (CH.ui.params && CH.ui.params[0] === "colar") {
        history.replaceState(null, "", "#/estoque");
        CH.ui.params = [];
        setTimeout(() => CH.colarCupom.abrir(), 0);
      }
    },
    render() {
      const L = CH.loja.lotesAtivos(), n = (loc) => L.filter((l) => loc === "todos" || l.local === loc).length;
      return `<header class="ch-tela-topo"><div><p class="ch-sobrancelha">${L.length} ${L.length === 1 ? "item" : "itens"}</p><h1 class="ch-titulo">Estoque</h1></div>
          <div class="ch-botoes ch-botoes--topo"><button class="ch-botao" data-acao="colar-cupom" type="button">${I("clipboard-paste")} Colar cupom</button>
          <button class="ch-botao ch-botao--primario" data-acao="novo-lote" type="button">${I("plus")} Adicionar</button></div></header>
        <div class="ch-filtros">
          <label class="ch-busca">${I("search")}<input class="ch-entrada" id="ch-busca-estoque" type="search" placeholder="Buscar no estoque" value="${CH.esc(filtro.busca)}" autocomplete="off" enterkeyhint="search"></label>
          <div class="ch-chips-filtro" role="radiogroup" aria-label="Local">${[["todos", "Todos"], ...LOCAIS].map(([v, t]) =>
            `<button type="button" role="radio" aria-checked="${filtro.local === v}" data-acao="filtro-local" data-valor="${v}">${t} <span class="ch-num">${n(v)}</span></button>`).join("")}</div>
        </div>
        <div id="ch-grupos">${grupos()}</div>`;
    },
  };
  CH.bus.on("input", (e) => {
    if (e.target.id !== "ch-busca-estoque") return;
    filtro.busca = e.target.value;
    const g = CH.$("#ch-grupos"); if (g) g.innerHTML = grupos();          // partial update: keeps the focus
  });
  CH.ui.registrar("filtro-local", (el) => { filtro.local = el.dataset.valor; CH.ui.render(); });

  // ---------- lot sheet ----------
  CH.abrirLote = (id) => {
    const l = CH.loja.lotesAtivos().find((x) => x.id === id) || CH.loja.get().lotes.find((x) => x.id === id);
    if (!l) return;
    const g = CH.dados.ing(l.ingrediente_id), ve = l.validade_efetiva || CH.core.validadeEfetiva(l, g);
    const linhas = [
      ["Quantidade", CH.fmt.qtd(l.quantidade, g.unidade_base, l.ingrediente_id)],
      ["Local", l.local],
      ["Validade do rótulo", l.validade ? CH.fmt.data(l.validade) : "—"],
      l.aberto_em ? ["Aberto em", `${CH.fmt.data(l.aberto_em)}${g.aberto_dias != null ? ` · ${g.aberto_dias} dias após aberto` : ""}`] : null,
      ["Vale até", `<b>${CH.fmt.data(ve)}</b> · ${CH.fmt.validade(CH.dias(ve))}${!l.validade ? " (estimada pelo catálogo)" : ""}`],
      l.preco_total != null ? ["Preço pago", CH.fmt.brl(l.preco_total)] : null,
      l.descricao && l.descricao !== g.nome ? ["Descrição", CH.esc(l.descricao)] : null,
      l.gtin ? ["Código", `<span class="ch-mono">${CH.esc(l.gtin)}</span>`] : null,
    ].filter(Boolean);
    CH.ui.folha(CH.esc(g.nome), `
      <dl class="ch-detalhes">${linhas.map(([a, b]) => `<div><dt>${a}</dt><dd>${b}</dd></div>`).join("")}</dl>
      <div class="ch-grade-botoes">
        <button class="ch-botao ch-botao--primario" data-acao="usei" data-id="${l.id}" data-tudo="1" type="button">${I("check")} Usei tudo</button>
        <button class="ch-botao" data-acao="usei" data-id="${l.id}" type="button">${I("utensils")} Usei parte</button>
        ${l.aberto_em ? "" : `<button class="ch-botao" data-acao="abri" data-id="${l.id}" type="button">${I("package-open")} Abri hoje</button>`}
        <button class="ch-botao" data-acao="mover" data-id="${l.id}" type="button">${I(l.local === "freezer" ? "refrigerator" : "snowflake")} ${l.local === "freezer" ? "Tirar do freezer" : "Congelar"}</button>
        <button class="ch-botao ch-botao--perigo" data-acao="descartar" data-id="${l.id}" type="button">${I("trash-2")} Descartar</button>
        <button class="ch-botao ch-botao--fantasma" data-acao="editar-lote" data-id="${l.id}" type="button">${I("pencil")} Editar</button>
      </div>`);
  };
  CH.ui.registrar("lote", (el) => CH.abrirLote(el.dataset.id));

  const lote = (id) => CH.loja.lotesAtivos().find((x) => x.id === id);
  CH.ui.registrar("usei", (el) => {
    const l = lote(el.dataset.id); if (!l) return;
    if (el.dataset.tudo) { baixar(l, l.quantidade, "consumo"); return; }
    CH.ui.folha(`Usei parte: ${CH.esc(l.ing.nome)}`, `<form class="ch-form" data-form="usei" data-id="${l.id}">
      <label class="ch-campo"><span class="ch-rotulo">Quanto usou?</span>
        <span class="ch-linha"><input class="ch-entrada" name="q" inputmode="decimal" autocomplete="off" autofocus placeholder="ex.: 200">
        <select class="ch-entrada" name="u">${CH.dados.unidadesPara(l.ingrediente_id).map((u) => `<option ${u === l.ing.unidade_base ? "selected" : ""}>${u}</option>`).join("")}</select></span>
        <span class="ch-ajuda">Tem ${CH.fmt.qtd(l.quantidade, l.ing.unidade_base, l.ingrediente_id)}.</span></label>
      <button class="ch-botao ch-botao--primario ch-botao--bloco">Registrar</button></form>`);
  });
  function baixar(l, q, tipo, motivo) {
    CH.tr.op("lote.baixar", { id: l.id, quantidade: q, tipo, motivo: motivo || null, validade_efetiva: l.validade_efetiva });
    CH.ui.fecharFolha();
    CH.ui.aviso(tipo === "descarte" ? `${CH.esc(l.ing.nome)} descartado. Obrigado por registrar: isso mede o desperdício.`
      : `${CH.esc(l.ing.nome)}: ${CH.fmt.qtd(q, l.ing.unidade_base, l.ingrediente_id)} usados${l.dias != null && l.dias >= 0 ? " a tempo" : ""}.`, "ok");
  }
  CH.ui.registrar("abri", (el) => {
    const l = lote(el.dataset.id); if (!l) return;
    CH.tr.op("lote.abrir", { id: l.id, data: CH.hoje() });
    const ve = CH.core.validadeEfetiva({ ...l, aberto_em: CH.hoje() }, l.ing);
    CH.ui.fecharFolha();
    CH.ui.aviso(l.ing.aberto_dias != null ? `${CH.esc(l.ing.nome)} aberto: use até ${CH.fmt.data(ve, true)} (${l.ing.aberto_dias} dias após aberto).` : `${CH.esc(l.ing.nome)} marcado como aberto.`, "info", 5000);
  });
  CH.ui.registrar("mover", (el) => {
    const l = lote(el.dataset.id); if (!l) return;
    if (l.local === "freezer") CH.tr.op("lote.mover", { id: l.id, local: "geladeira", validade: CH.core.somarDias(CH.hoje(), 2), validade_origem: "estimada" });
    else CH.tr.op("lote.mover", { id: l.id, local: "freezer", validade: CH.core.somarDias(CH.hoje(), l.ing.categoria_id === "carnes" || l.ing.categoria_id === "peixes" ? 90 : 60), validade_origem: "estimada" });
    CH.ui.fecharFolha();
    CH.ui.aviso(l.local === "freezer" ? "Descongelado: use em até 2 dias." : "Congelado: validade estendida (estimativa).", "ok");
  });
  CH.ui.registrar("descartar", (el) => {
    const l = lote(el.dataset.id); if (!l) return;
    const motivos = [["venceu", "Venceu"], ["estragou", "Estragou antes"], ["sobra_esquecida", "Esqueci"], ["nao_gostou", "Não gostamos"], ["outro", "Outro"]];
    CH.ui.folha(`Descartar ${CH.esc(l.ing.nome)}`, `<p class="ch-suave">Por quê? Isso ajuda a medir e reduzir o desperdício.</p>
      <div class="ch-grade-botoes">${motivos.map(([m, t]) => `<button class="ch-botao" data-acao="descartar-motivo" data-id="${l.id}" data-motivo="${m}" type="button">${t}</button>`).join("")}</div>`);
  });
  CH.ui.registrar("descartar-motivo", (el) => { const l = lote(el.dataset.id); if (l) baixar(l, l.quantidade, "descarte", el.dataset.motivo); });

  // ---------- add / edit ----------
  CH.formLote = (pre = {}) => {
    const g = pre.ingrediente_id ? CH.dados.ing(pre.ingrediente_id) : null;
    const uni = g ? CH.dados.unidadesPara(g.id) : ["un", "g", "kg", "ml", "l"];
    CH.ui.folha(pre.id ? "Editar item" : "Adicionar item", `<form class="ch-form" data-form="lote">
      <input type="hidden" name="id" value="${CH.esc(pre.id || "")}">
      <input type="hidden" name="ingrediente_id" value="${CH.esc(pre.ingrediente_id || "")}">
      <label class="ch-campo ch-autocompletar"><span class="ch-rotulo">Item</span>
        <input class="ch-entrada" name="item" autocomplete="off" ${g ? "" : "autofocus"} placeholder="ex.: feijão, aipim, nata…" value="${CH.esc(g ? g.nome : "")}">
        <div class="ch-sugestoes" role="listbox" hidden></div></label>
      <div class="ch-linha">
        <label class="ch-campo"><span class="ch-rotulo">Quantidade</span><input class="ch-entrada" name="quantidade" inputmode="decimal" autocomplete="off"
          value="${pre.quantidade != null ? CH.esc(String(pre.quantidade).replace(".", ",")) : ""}" placeholder="ex.: 500"></label>
        <label class="ch-campo"><span class="ch-rotulo">Unidade</span><select class="ch-entrada" name="unidade">${uni.map((u) => `<option ${u === (pre.unidade || (g && g.unidade_base)) ? "selected" : ""}>${u}</option>`).join("")}</select></label>
      </div>
      <div class="ch-campo"><span class="ch-rotulo">Local</span>${CH.ui.seg("form-local", LOCAIS, pre.local || (g && g.armazenamento) || "geladeira", "Local")}<input type="hidden" name="local" value="${pre.local || (g && g.armazenamento) || "geladeira"}"></div>
      <div class="ch-linha">
        <label class="ch-campo"><span class="ch-rotulo">Validade</span><input class="ch-entrada" name="validade" type="date" value="${pre.validade || ""}">
          <span class="ch-ajuda" id="ch-ajuda-validade">${g && !pre.validade ? `Sem data? Estimamos ${g.validade_padrao_dias} dias (${g.armazenamento}).` : ""}</span></label>
        <label class="ch-campo"><span class="ch-rotulo">Preço pago (R$)</span><input class="ch-entrada" name="preco" inputmode="decimal" autocomplete="off" value="${pre.preco_total != null ? CH.fmt.num(pre.preco_total, 2) : ""}"></label>
      </div>
      <label class="ch-check"><input type="checkbox" name="aberto" ${pre.aberto_em ? "checked" : ""}><span>Já está aberto</span></label>
      <button class="ch-botao ch-botao--primario ch-botao--bloco">${pre.id ? "Salvar" : "Adicionar ao estoque"}</button>
    </form>`);
  };

  // ---------- paste a supermarket slip or a pantry note -> preview -> lote.salvar operations ----------
  // With the Python server: comerbem/receipts.py (multipacks, weighed items, discounts, NFC-e, expiry
  // hints...) via the dispatcher query "recibo.analisar"; the returned operations have deterministic ids,
  // so importing the same slip twice adds nothing. Standalone HTML: a simple one-item-per-line reader.
  const colar = { texto: "", modo: "auto", res: null, ajustes: {}, carregando: false, erro: null };
  const comServidor = () => !!(CH.tr && CH.tr.capacidades && CH.tr.capacidades.recibos);
  const ROT_STATUS = { pronto: ["ok", "pronto"], revisar: ["urgente", "revisar"], incerto: ["urgente", "incerto"],
    sem_quantidade: ["urgente", "sem quantidade"], nao_reconhecido: ["sem", "não reconhecido"], nao_alimento: ["sem", "não é alimento"],
    cancelado: ["sem", "cancelado"], ignorado: ["sem", "não importar"] };
  const EXEMPLO = "SUPERMERCADO EXEMPLO LTDA\n001 ARROZ TIPO 1 5KG        1 UN x 24,90   24,90\n002 LEITE UHT INTEGRAL 1L   12 UN x 4,49   53,88\n003 TOMATE KG             0,820 KG x 7,90   6,48\n004 BANANA PRATA KG       1,150 KG x 5,99   6,89\nTOTAL R$ 92,15";

  // simple offline reader: "2 pacotes de macarrão 500g", "leite 3x1L val 20/12", "6 ovos"
  function analisarSimples(texto) {
    const hoje = CH.hoje(), itens = [], ops = [], dig = CH.core.fnv1a(texto + "|" + hoje);
    const linhas = texto.split(/\r?\n/);
    linhas.forEach((bruta, i) => {
      const linha = bruta.replace(/^\s*[-*•]\s*/, "").trim();
      if (!linha || /^(total|subtotal|troco|cpf|cnpj|forma de pag|cart[aã]o|dinheiro)/i.test(linha) || /:\s*$/.test(linha)) return;
      const chave = String(i + 1);
      const datas = CH.core.extrairDatas(linha, hoje);
      let resto = linha.replace(/\b(val(idade)?\.?|vence)\s*/gi, " ");
      for (const c of datas.candidatos || []) resto = resto.replace(c.trecho, " ");
      const pack = CH.core.parsePackSize(resto);
      if (pack) resto = resto.replace(pack.rawText, " ");
      const mq = resto.match(/^\s*(\d+(?:[.,]\d+)?)\s*(x|un|unid(?:ades)?|pacotes?|pct|latas?|caixas?|garrafas?|potes?|vidros?|sacos?|d[uú]zias?|dz)?\s*(?:de\s+)?/i);
      let contagem = null;
      if (mq && mq[0].trim()) { contagem = parseFloat(mq[1].replace(",", ".")); if (/^d/i.test(mq[2] || "")) contagem *= 12; resto = resto.slice(mq[0].length); }
      const nome = resto.replace(/\s+/g, " ").trim();
      const m = CH.dados.casar(nome);
      const g = m.length ? CH.dados.ing(m[0].id) : null;
      let q = null;
      if (g) {
        if (pack && pack.baseUnit === g.unidade_base) q = pack.baseQuantity * (contagem || 1);
        else if (g.unidade_base === "un") q = contagem || 1;
        else if (contagem && !pack) {
          const ofs = CH.dados.ofertasDe(g.id).map((o) => CH.core.normalizeUnitPrice(o.preco, o.quantidade, o.unidade)).filter(Boolean);
          q = contagem * (ofs.length ? Math.min(...ofs.map((n) => n.baseQuantity)) : 500);
        }
      }
      const status = !g ? "nao_reconhecido" : q == null ? "sem_quantidade" : m[0].escore >= 0.85 && (pack || g.unidade_base === "un") ? "pronto" : "revisar";
      const it = { chave, linha: i + 1, texto: bruta.trim(), descricao: nome, ingrediente_id: g ? g.id : null, ingrediente_nome: g ? g.nome : null,
        alternativas: m.slice(1, 4).map((x) => ({ id: x.id, nome: CH.dados.nomeIng(x.id), escore: x.escore })),
        quantidade_base: q, unidade_base: g ? g.unidade_base : null, validade: datas.validade, local: g ? g.armazenamento : null, status,
        avisos: !g ? [] : pack || g.unidade_base === "un" ? [] : ["quantidade estimada pela embalagem típica"] };
      itens.push(it);
    });
    return { analise: { itens, resumo: { itens: itens.length, importaveis: itens.filter((x) => x.status === "pronto" || x.status === "revisar").length, conferencia: "sem_total" } },
      operacoes: [], digest: dig };
  }
  function opsSimples(res) {
    const t = CH.agora(), hoje = CH.hoje();
    return res.analise.itens.filter((it) => (it.status === "pronto" || it.status === "revisar") && it.quantidade_base > 0).map((it) => ({
      id: `colar:${res.digest}:${it.chave}`, op: "lote.salvar", t, args: { lote: { id: `colar_${res.digest}_${it.chave}`, ingrediente_id: it.ingrediente_id,
        descricao: it.descricao, quantidade: it.quantidade_base, local: it.local, validade: it.validade, validade_origem: it.validade ? "rotulo" : "estimada",
        data_compra: hoje, origem: "manual" } } }));
  }
  function ajustarSimples(res) {   // apply the user's corrections on the device
    for (const it of res.analise.itens) {
      const a = colar.ajustes[it.chave];
      if (!a) continue;
      if (a.ignorar) { it.status = "ignorado"; continue; }
      if (a.ingrediente_id && a.ingrediente_id !== it.ingrediente_id) {
        const g = CH.dados.ing(a.ingrediente_id);
        it.ingrediente_id = g.id; it.ingrediente_nome = g.nome; it.local = g.armazenamento;
        if (it.unidade_base !== g.unidade_base) { it.quantidade_base = g.unidade_base === "un" ? 1 : 500; it.unidade_base = g.unidade_base; }
      }
      if (it.ingrediente_id && it.quantidade_base > 0) it.status = "pronto";
    }
    return res;
  }

  async function analisar() {
    if (!colar.texto.trim()) { colar.res = null; desenharPrevia(); return; }
    colar.carregando = true; colar.erro = null; desenharPrevia();
    try {
      if (comServidor()) {
        colar.res = await CH.tr.consulta("recibo.analisar", { texto: colar.texto, modo: colar.modo, hoje: CH.hoje(), ajustes: colar.ajustes });
      } else {
        const r = ajustarSimples(analisarSimples(colar.texto));
        r.operacoes = opsSimples(r);
        colar.res = r;
      }
    } catch (e) {
      colar.erro = (e && e.message) || String(e);
    }
    colar.carregando = false;
    desenharPrevia();
  }

  function previa() {
    if (colar.erro) return `<p class="ch-erro" role="alert">${I("triangle-alert")} ${CH.esc(colar.erro)}</p>`;
    if (colar.carregando) return `<p class="ch-suave">${I("loader")} Lendo…</p>`;
    const R = colar.res;
    if (!R) return "";
    const A = R.analise, lotes = (R.operacoes || []).filter((o) => o.op === "lote.salvar");
    const resumo = A.resumo || {};
    const conf = resumo.conferencia === "ok" ? CH.ui.chip("ok", `total confere: ${CH.fmt.brl(resumo.total_declarado)}`)
      : resumo.conferencia === "divergente" ? CH.ui.chip("urgente", `total do cupom ${CH.fmt.brl(resumo.total_declarado)} ≠ itens ${CH.fmt.brl(resumo.total_itens)}`) : "";
    const linhas = A.itens.map((it) => {
      const [faixa, rot] = ROT_STATUS[it.status] || ["sem", it.status];
      const incluido = lotes.some((o) => o.args.lote.id.endsWith("_" + it.chave.replace(/[^0-9a-z]+/gi, "_")) || o.id.endsWith(":" + it.chave));
      const opcoes = [[it.ingrediente_id, it.ingrediente_nome], ...(it.alternativas || []).map((a) => [a.id, a.nome])].filter(([id]) => id);
      const vistos = new Set();
      const sel = `<select class="ch-entrada ch-entrada--compacta" data-colar-ing="${CH.esc(it.chave)}" aria-label="Ingrediente para ${CH.esc(it.descricao || it.texto)}">
        ${it.ingrediente_id ? "" : `<option value="">— escolha —</option>`}
        ${opcoes.filter(([id]) => !vistos.has(id) && vistos.add(id)).map(([id, nome]) => `<option value="${CH.esc(id)}" ${id === it.ingrediente_id ? "selected" : ""}>${CH.esc(nome)}</option>`).join("")}
        <option value="__buscar">Outro (buscar)…</option></select>`;
      const podeIncluir = !!it.ingrediente_id && it.status !== "cancelado";
      return `<li class="ch-colar-item ch-colar-item--${it.status}${incluido ? "" : " ch-colar-item--fora"}">
        <label class="ch-check ch-colar-incluir"><input type="checkbox" data-colar-incluir="${CH.esc(it.chave)}" ${incluido ? "checked" : ""} ${podeIncluir ? "" : "disabled"}
          aria-label="Importar ${CH.esc(it.descricao || it.texto)}"></label>
        <div class="ch-colar-corpo"><span class="ch-colar-texto-orig ch-mono">${CH.esc(it.texto)}</span>
          <div class="ch-colar-linha">${sel}
            <span class="ch-num ch-colar-qtd">${it.quantidade_base != null && it.unidade_base ? CH.fmt.qtd(it.quantidade_base, it.unidade_base, it.ingrediente_id) : "—"}</span>
            ${it.validade ? `<span class="ch-suave ch-num">val ${CH.fmt.data(it.validade, true)}</span>` : ""}
            ${CH.ui.chip(faixa, rot)}</div>
          ${(it.avisos || []).length ? `<p class="ch-ajuda">${CH.esc(it.avisos.join(" · "))}</p>` : ""}</div></li>`;
    }).join("");
    return `<div class="ch-colar-resumo"><b>${A.itens.length}</b> ${A.itens.length === 1 ? "linha" : "linhas"} de produto · <b>${lotes.length}</b> para importar ${conf}
        ${comServidor() ? "" : CH.ui.chip("sem", "modo simples (sem servidor)")}</div>
      <ul class="ch-colar-itens">${linhas}</ul>
      <div class="ch-botoes"><button class="ch-botao ch-botao--primario ch-botao--grande" data-acao="colar-importar" type="button" ${lotes.length ? "" : "disabled"}>
        ${I("package")} Importar ${lotes.length} ${lotes.length === 1 ? "item" : "itens"}</button></div>`;
  }
  function desenharPrevia() {
    const el = CH.$("#ch-colar-previa");
    if (el) el.innerHTML = previa();
  }
  function abrirColar() {
    CH.ui.folha("Colar cupom ou lista da despensa", `<form class="ch-form" data-form="colar">
        <label class="ch-campo"><span class="ch-rotulo">Texto do cupom (ou da NFC-e) ou a lista da despensa</span>
          <textarea class="ch-entrada ch-colar-area ch-mono" name="texto" rows="8" autofocus placeholder="${CH.esc(EXEMPLO)}">${CH.esc(colar.texto)}</textarea></label>
        <div class="ch-colar-controles">${CH.ui.seg("colar-modo", [["auto", "Automático"], ["recibo", "Cupom"], ["despensa", "Despensa"]], colar.modo, "Tipo de texto")}
          <button class="ch-botao ch-botao--primario" type="submit">${I("scan-line")} Ler texto</button></div>
        <p class="ch-ajuda">${comServidor() ? "Lido pelo servidor local: multipacks (6x1L), itens pesados, descontos, cancelamentos e datas de validade. Nada é gravado até você importar."
          : "Modo simples deste arquivo (sem servidor): um item por linha, ex.: “2 pacotes de macarrão 500g”, “leite 3x1L val 20/12”."}</p>
      </form><div id="ch-colar-previa" aria-live="polite">${previa()}</div>`, { largura: "larga" });
  }
  async function importar() {
    const ops = ((colar.res && colar.res.operacoes) || []);
    const n = ops.filter((o) => o.op === "lote.salvar").length;
    for (const op of ops) await CH.tr.opComId(op);
    CH.ui.fecharFolha();
    CH.ui.aviso(`${n} ${n === 1 ? "item importado" : "itens importados"} para o estoque.`, "ok", 4200);
    colar.texto = ""; colar.res = null; colar.ajustes = {};
  }
  CH.ui.registrar("colar-cupom", () => { colar.res = colar.texto ? colar.res : null; abrirColar(); });
  CH.ui.registrar("colar-importar", importar);
  CH.bus.on("seg", ({ nome, valor, el }) => {
    if (nome !== "colar-modo") return;
    colar.modo = valor;
    CH.$$("[data-nome='colar-modo']", el.closest(".ch-seg")).forEach((b) => b.setAttribute("aria-checked", b.dataset.valor === valor));
    if (colar.res) analisar();
  });
  CH.bus.on("input", (e) => { if (e.target.name === "texto" && e.target.closest("[data-form='colar']")) colar.texto = e.target.value; });
  CH.bus.on("submit", (e) => {
    if (!e.target.dataset || e.target.dataset.form !== "colar") return;
    colar.texto = e.target.texto.value; colar.ajustes = {};
    analisar();
  });
  CH.bus.on("change", (e) => {
    const d = e.target.dataset || {};
    if (d.colarIng) {
      if (e.target.value === "__buscar") {
        const termo = prompt("Buscar ingrediente (nome ou sinônimo):");
        const achado = termo && CH.dados.buscar(termo, 1)[0];
        if (!achado) { CH.ui.aviso("Nada encontrado no catálogo.", "erro"); desenharPrevia(); return; }
        colar.ajustes[d.colarIng] = { ...(colar.ajustes[d.colarIng] || {}), ingrediente_id: achado.id, ignorar: false };
      } else if (e.target.value) colar.ajustes[d.colarIng] = { ...(colar.ajustes[d.colarIng] || {}), ingrediente_id: e.target.value, ignorar: false };
      for (const k of Object.keys(colar.ajustes[d.colarIng] || {})) if (colar.ajustes[d.colarIng][k] === false) delete colar.ajustes[d.colarIng][k];
      analisar();
    } else if (d.colarIncluir) {
      const a = { ...(colar.ajustes[d.colarIncluir] || {}) };
      if (e.target.checked) { delete a.ignorar; a.confirmar = true; } else { a.ignorar = true; delete a.confirmar; }
      colar.ajustes[d.colarIncluir] = a;
      analisar();
    }
  });
  CH.colarCupom = { abrir: abrirColar, estado: colar, analisarSimples };

  CH.ui.registrar("novo-lote", () => CH.formLote());
  CH.ui.registrar("editar-lote", (el) => { const l = CH.loja.get().lotes.find((x) => x.id === el.dataset.id); if (l) CH.formLote({ ...l, unidade: CH.dados.ing(l.ingrediente_id).unidade_base }); });

  // autocomplete (catalog + regional synonyms)
  CH.bus.on("input", (e) => {
    if (e.target.name !== "item" || !e.target.closest("[data-form]")) return;
    const caixa = e.target.parentElement.querySelector(".ch-sugestoes");
    const r = CH.dados.buscar(e.target.value, 6);
    caixa.hidden = !r.length;
    caixa.innerHTML = r.map((g) => `<button type="button" role="option" data-acao="escolher-ing" data-id="${g.id}">${CH.esc(g.nome)} <small>${CH.esc(CH.dados.categoria(g.categoria_id).nome)}</small></button>`).join("");
  });
  CH.ui.registrar("escolher-ing", (el) => {
    const f = el.closest("form"), g = CH.dados.ing(el.dataset.id);
    f.item.value = g.nome; f.ingrediente_id.value = g.id;
    if (f.unidade) f.unidade.innerHTML = CH.dados.unidadesPara(g.id).map((u) => `<option ${u === g.unidade_base ? "selected" : ""}>${u}</option>`).join("");
    if (f.local) f.local.value = g.armazenamento;   // the shopping-list form has no unit/place fields
    CH.$$(".ch-seg [data-nome='form-local']", f).forEach((b) => b.setAttribute("aria-checked", b.dataset.valor === g.armazenamento));
    const aj = CH.$("#ch-ajuda-validade"); if (aj) aj.textContent = `Sem data? Estimamos ${g.validade_padrao_dias} dias (${g.armazenamento}).`;
    el.parentElement.hidden = true;
    f.quantidade.focus();
  });
  CH.bus.on("seg", ({ nome, valor, el }) => {
    if (nome !== "form-local") return;
    const f = el.closest("form"); f.local.value = valor;
    CH.$$("[data-nome='form-local']", f).forEach((b) => b.setAttribute("aria-checked", b.dataset.valor === valor));
  });

  CH.bus.on("submit", (e) => {
    const f = e.target, tipo = f.dataset.form;
    if (tipo === "usei") {
      const l = lote(f.dataset.id), q = CH.parseNum(f.q.value);
      if (!l || !q) return CH.ui.aviso("Informe a quantidade.", "erro");
      let base; try { base = CH.dados.paraBase(q, f.u.value, l.ingrediente_id); } catch (err) { return CH.ui.aviso(err.message, "erro"); }
      return baixar(l, Math.min(base, l.quantidade), "consumo");
    }
    if (tipo !== "lote") return;
    let ingId = f.ingrediente_id.value;
    if (!ingId) { const m = CH.dados.casar(f.item.value); if (m.length && m[0].escore >= 0.6) ingId = m[0].id; }
    if (!ingId) return CH.ui.aviso("Escolha um item da lista (o catálogo tem nomes regionais: aipim, bergamota, nata…).", "erro", 5000);
    const q = CH.parseNum(f.quantidade.value);
    if (!q) return CH.ui.aviso("Informe a quantidade.", "erro");
    let base; try { base = CH.dados.paraBase(q, f.unidade.value, ingId); } catch (err) { return CH.ui.aviso(err.message, "erro"); }
    const preco = CH.parseNum(f.preco.value);
    const novo = { id: f.id.value || CH.uuid(), ingrediente_id: ingId, descricao: CH.dados.nomeIng(ingId), quantidade: base, local: f.local.value,
      validade: f.validade.value || null, validade_origem: f.validade.value ? "usuario" : "estimada",
      data_compra: f.id.value ? undefined : CH.hoje(), aberto_em: f.aberto.checked ? CH.hoje() : null, preco_total: preco, origem: "manual" };
    if (novo.data_compra === undefined) delete novo.data_compra;
    CH.tr.op("lote.salvar", { lote: novo });
    CH.ui.fecharFolha();
    CH.ui.aviso(`${CH.esc(CH.dados.nomeIng(ingId))} ${f.id.value ? "atualizado" : "no estoque"}.`, "ok");
  });
})();
