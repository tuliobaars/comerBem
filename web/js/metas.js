// metas.js: nutrition goals page (#/metas), dish card with macros + badges, weekly goal progress.
// All numbers are per person. Goals are per day for the planned meals (Ajustes > Planejar).
// Badge and goal math lives in core.js (parity with comerbem/meals.py); this file only renders.
"use strict";
(() => {
  const I = (n, c) => CH.icone(n, c);
  const C = () => CH.core;

  const NOMES = { kcal: "Energia", proteina: "Proteína", carbo: "Carboidratos", gordura: "Gorduras", fibra: "Fibras",
    acucar: "Açúcar", gordura_sat: "Gordura saturada", sodio: "Sódio (sal)", colesterol: "Colesterol" };
  const CURTOS = { kcal: "kcal", proteina: "Prot.", carbo: "Carb.", gordura: "Gord." };
  // Which bounds each nutrient offers in the form (the data model accepts both everywhere).
  const LIMITES = { kcal: ["min", "max"], proteina: ["min"], carbo: ["min", "max"], gordura: ["max"], fibra: ["min"],
    acucar: ["max"], gordura_sat: ["max"], sodio: ["max"], colesterol: ["max"] };
  const SELOS = { proteina_alta: "Rico em proteína", fibra_alta: "Rico em fibras", carbo_qualidade: "Carboidrato de qualidade",
    kcal_alto: "Muito calórico", proteina_alto: "Muita proteína", carbo_alto: "Muito carboidrato", gordura_alto: "Muita gordura",
    fibra_alto: "Muita fibra", acucar_alto: "Muito açúcar", gordura_sat_alto: "Muita gordura saturada", sodio_alto: "Muito sal",
    colesterol_alto: "Colesterol alto" };
  // Per-100 g badges from a health profile (config.selos_100g), e.g. sodio_alto_em -> "Alto em sódio".
  const ALTO_EM = { kcal: "energia", proteina: "proteína", carbo: "carboidratos", gordura: "gorduras", fibra: "fibras",
    acucar: "açúcar", gordura_sat: "gordura saturada", sodio: "sódio", colesterol: "colesterol" };
  const rotuloSelo = (c) => SELOS[c] || (c.endsWith("_alto_em") ? `Alto em ${ALTO_EM[c.slice(0, -8)] || c.slice(0, -8)}` : c);
  const PRATOS_INICIAIS = 24;   // goals page shows the best-matching dishes first; "Ver todos" shows the rest
  const PRESETS = [["equilibrado", "Equilibrado"], ["mais_proteina", "Mais proteína"], ["leve", "Leve"]];
  const NOMES_REF = { cafe: "café", almoco: "almoço", lanche: "lanche", jantar: "jantar" };

  const fmtN = (n, v) => CH.fmt.num(v, n === "kcal" || n === "sodio" || n === "colesterol" || v >= 100 ? 0 : 1).replace(/,0$/, "");
  const comUnidade = (n, v) => `${fmtN(n, v)} ${C().UNIDADES_NUTRIENTES[n]}`;

  // ---------- state helpers ----------
  const definidas = () => CH.loja.get().config.metas || null;            // null = user never saved goals
  const metas = () => C().validarMetas(definidas()).metas;               // falls back to the default preset
  const refeicoesPorDia = () => (CH.loja.get().config.refeicoes || ["almoco", "jantar"]).length;
  const limites100g = () => CH.loja.get().config.selos_100g || null;   // set by `comerbem saude aplicar`
  const perfilSaude = () => CH.loja.get().config.perfil_saude || null;
  const nomesRefeicoes = () => (CH.loja.get().config.refeicoes || ["almoco", "jantar"]).map((r) => NOMES_REF[r] || r);

  // Nutrition of a meal depends only on the (static) catalog: memoized per recipe + sides.
  const memoRefeicao = new Map();
  let memoCatalogo = null;
  function refeicao(receitaId, componentes) {
    const r = CH.dados.receita(receitaId);
    if (!r) return null;
    if (memoCatalogo !== CH.dados.D.receitas) { memoRefeicao.clear(); memoCatalogo = CH.dados.D.receitas; }
    const comps = componentes && componentes.length ? componentes : C().componentesRefeicao(r);
    const chave = comps.join("|");
    let R = memoRefeicao.get(chave);
    if (!R) {
      const ing = (id) => CH.dados.idx.ing.get(id);
      R = { receita: r, componentes: comps, nutricao: C().nutricaoRefeicao(comps, CH.dados.receita, ing),
        peso: C().pesoRefeicao(comps, CH.dados.receita, ing) };
      memoRefeicao.set(chave, R);
    }
    return R;
  }
  const selos = (nutricao, M = metas(), peso = null) => C().selosNutricionais(nutricao, M, refeicoesPorDia(), limites100g(), peso);

  // pt-BR numbers for goals: "1.100" is one thousand one hundred (dot-grouped thousands), "1,5"/"1.5" are decimals.
  const numMeta = (v) => {
    const s = String(v == null ? "" : v).trim();
    return /^\d{1,3}(\.\d{3})+$/.test(s) ? +s.replace(/\./g, "") : CH.parseNum(s);
  };
  // Form fields {proteina_min: "60", proteina_planejar: true, ...} -> goals (pure; tested in Node).
  function deCampos(campos) {
    const out = {};
    for (const n of C().NUTRIENTES) {
      const lo = numMeta(campos[`${n}_min`]), hi = numMeta(campos[`${n}_max`]);
      if (lo == null && hi == null) continue;
      out[n] = { min: lo, max: hi, planejar: !!campos[`${n}_planejar`] };
    }
    return out;
  }

  // ---------- rendering pieces ----------
  function htmlSelos(lista, max = 4) {
    if (!lista.length) return "";
    const porDia = refeicoesPorDia();
    const itens = lista.map((s) => {
      const dica = s.codigo.endsWith("_alto_em")
        ? `${NOMES[s.nutriente]}: ${comUnidade(s.nutriente, s.valor)} por 100 g do prato (peso aproximado) · limite “alto em” do perfil de saúde: ${comUnidade(s.nutriente, s.referencia)} por 100 g`
        : s.codigo === "carbo_qualidade"
        ? `${fmtN("carbo", s.valor)} g de carboidrato, ${CH.fmt.num(s.referencia, 1)} g para cada 1 g de fibra (até 10)`
        : `${NOMES[s.nutriente]}: ${comUnidade(s.nutriente, s.valor)} por pessoa · sua meta por refeição: ${s.tipo === "bom" ? "≥" : "até"} ${comUnidade(s.nutriente, s.referencia)} (meta diária ÷ ${porDia})`;
      return `<li class="ch-selo ch-selo--${s.tipo}" title="${CH.esc(dica)}">${I(s.tipo === "bom" ? "circle-check" : "circle-alert")}<span>${CH.esc(rotuloSelo(s.codigo))}</span></li>`;
    });
    const extra = itens.length > max
      ? `<li class="ch-selo ch-selo--mais" title="${CH.esc(lista.slice(max).map((s) => rotuloSelo(s.codigo)).join(", "))}">+${itens.length - max}</li>` : "";
    return `<ul class="ch-selos" aria-label="Destaques nutricionais">${itens.slice(0, max).join("")}${extra}</ul>`;
  }

  // Four main macros; the bar shows this dish against one meal's part of the daily goal.
  function htmlMacros(nut, M) {
    const porDia = refeicoesPorDia();
    return `<dl class="ch-macros">${["kcal", "proteina", "carbo", "gordura"].map((n) => {
      const m = M[n] || {}, ref = m.max != null ? m.max : m.min;
      const pct = ref ? Math.round((nut[n] / (ref / porDia)) * 100) : null;
      const ruim = m.max != null && nut[n] > m.max / porDia, bom = m.min != null && m.max == null && nut[n] >= m.min / porDia;
      const dica = ref ? `${pct}% da sua meta por refeição (${m.max != null ? "até" : "mín."} ${comUnidade(n, ref / porDia)})` : "sem meta definida";
      return `<div class="ch-macro" title="${CH.esc(dica)}"><dt>${CURTOS[n]}</dt><dd class="ch-num">${fmtN(n, nut[n])}<small>${n === "kcal" ? "" : " g"}</small></dd>
        <span class="ch-barra ch-barra--${ruim ? "ruim" : bom ? "bom" : "neutro"}" aria-hidden="true"><i style="width:${pct == null ? 0 : Math.min(100, pct)}%"></i></span></div>`;
    }).join("")}</dl>`;
  }

  const htmlDetalhes = (nut) => `<details class="ch-nutri-mais"><summary>Mais nutrientes</summary><dl>${["fibra", "acucar", "gordura_sat", "sodio", "colesterol"]
    .map((n) => `<div><dt>${NOMES[n]}</dt><dd class="ch-num">${comUnidade(n, nut[n])}</dd></div>`).join("")}</dl></details>`;
  const nomeAcomp = (comps) => comps.slice(1).map((id) => (CH.dados.receita(id) || { nome: id }).nome.toLowerCase());

  // Dish card: name, sides, 4 macros with goal bars, badges, optional extra nutrients and actions.
  function cartaoPrato(receitaId, { componentes, metas: M = metas(), sobrancelha = "", chips = "", acoes = "", classe = "", detalhes = true } = {}) {
    const R = refeicao(receitaId, componentes);
    if (!R) return "";
    const acomp = nomeAcomp(R.componentes);
    return `<article class="ch-cartao ch-prato ${classe}" data-receita="${CH.esc(receitaId)}">
      <header class="ch-cartao-topo"><span class="ch-sobrancelha">${sobrancelha}</span>${chips}</header>
      <h3 class="ch-receita-nome">${CH.esc(R.receita.nome)}</h3>
      ${acomp.length ? `<p class="ch-prato-acomp">com ${CH.esc(acomp.join(" e "))}</p>` : ""}
      ${htmlMacros(R.nutricao, M)}
      ${htmlSelos(selos(R.nutricao, M, R.peso))}
      ${detalhes ? htmlDetalhes(R.nutricao) : ""}
      ${acoes}</article>`;
  }

  // Compact block (macros + badges) for cards that already have their own layout.
  function resumoPrato(receitaId, componentes) {
    const R = refeicao(receitaId, componentes);
    if (!R) return "";
    const M = metas();
    return `<div class="ch-prato-resumo">${htmlMacros(R.nutricao, M)}${htmlSelos(selos(R.nutricao, M, R.peso))}</div>`;
  }

  // Weekly progress of the current plan vs goals x days (dashboard + goals page).
  function progressoSemana(M = metas()) {
    const P = CH.loja.get().plano;
    if (!P || !P.refeicoes || !P.refeicoes.length) return null;
    const refs = P.refeicoes.filter((r) => r.receita_id).map((r) => {
      const R = refeicao(r.receita_id, r.componentes);
      return { data: r.data, status: r.status, nutricao: R && R.nutricao };
    });
    const dias = new Set(P.refeicoes.map((r) => r.data)).size;
    return { linhas: C().progressoMetas(refs, M, dias), dias, plano: P };
  }

  function cartaoSemana({ titulo = "Metas da semana", link = true, metas: M = metas() } = {}) {
    const topo = `<header class="ch-cartao-topo"><h2 class="ch-sobrancelha">${titulo}</h2>${link ? `<a class="ch-link" href="#/metas">Editar metas ${I("chevron-right")}</a>` : ""}</header>`;
    const prog = progressoSemana(M);
    if (!prog) {
      return `<article class="ch-cartao ch-cartao--metas">${topo}<p class="ch-suave">Gere o plano da semana para ver quanto ele entrega de cada meta.</p>
        <a class="ch-botao ch-botao--pequeno" href="#/plano">${I("calendar-days")} Ir para o plano</a></article>`;
    }
    const ROT = { ok: ["ok", "na meta"], abaixo: ["urgente", "abaixo"], acima: ["vencido", "acima"] };
    const linhas = prog.linhas.map((l) => {
      const ref = l.max != null ? l.max : l.min;
      const pct = ref ? Math.min(100, Math.round((l.planejado / ref) * 100)) : 0;
      const meta = l.min != null && l.max != null ? `${fmtN(l.nutriente, l.min)}–${comUnidade(l.nutriente, l.max)}`
        : l.min != null ? `≥ ${comUnidade(l.nutriente, l.min)}` : `≤ ${comUnidade(l.nutriente, l.max)}`;
      const marca = l.min != null && l.max != null ? `<b class="ch-barra-marca" style="left:${Math.round((l.min / l.max) * 100)}%"></b>` : "";
      return `<li class="ch-progresso ch-progresso--${l.estado}">
        <div class="ch-progresso-topo"><span>${NOMES[l.nutriente]}</span>${CH.ui.chip(ROT[l.estado][0], ROT[l.estado][1])}</div>
        <span class="ch-barra ch-barra--${l.estado === "ok" ? "bom" : "ruim"}" aria-hidden="true"><i style="width:${pct}%"></i>${marca}</span>
        <div class="ch-progresso-num"><span class="ch-num">${comUnidade(l.nutriente, l.planejado)}</span><span class="ch-suave">meta ${meta}</span></div>
        ${l.feito > 0 ? `<div class="ch-progresso-feito ch-suave">já feito: ${comUnidade(l.nutriente, l.feito)}</div>` : ""}</li>`;
    }).join("");
    const n = prog.linhas.filter((l) => l.estado === "ok").length;
    return `<article class="ch-cartao ch-cartao--metas">${topo}
      <p class="ch-metas-resumo"><b class="ch-num">${n}/${prog.linhas.length}</b> metas atendidas pelo plano · ${prog.dias} dias · por pessoa</p>
      <ul class="ch-lista-progresso">${linhas}</ul>
      <p class="ch-suave ch-legenda">Soma das refeições planejadas (${CH.esc(nomesRefeicoes().join(" e "))}); refeições puladas não contam.</p></article>`;
  }

  // ---------- goals page ----------
  let rascunho = null;   // unsaved edits (preset click or typing)
  let verTodos = false;  // goals page: all dishes instead of the first PRATOS_INICIAIS

  function gradePratos(M) {
    const ordenados = CH.dados.D.receitas.filter((r) => ["prato_unico", "mistura"].includes(r.tipo)).map((r) => {
      const R = refeicao(r.id), S = selos(R.nutricao, M, R.peso);
      return { r, saldo: S.filter((s) => s.tipo === "bom").length - S.filter((s) => s.tipo === "ruim").length };
    }).sort((a, b) => b.saldo - a.saldo || a.r.nome.localeCompare(b.r.nome, "pt-BR"));
    const visiveis = verTodos ? ordenados : ordenados.slice(0, PRATOS_INICIAIS);
    const cartoes = visiveis.map(({ r }) => cartaoPrato(r.id, { metas: M, sobrancelha: r.tipo === "mistura" ? "mistura" : "prato único", detalhes: false })).join("");
    const botao = ordenados.length > PRATOS_INICIAIS
      ? `<div class="ch-ver-todos"><button class="ch-botao ch-botao--fantasma" type="button" data-acao="metas-ver-todos" aria-expanded="${verTodos}">
          ${verTodos ? `Mostrar só os ${PRATOS_INICIAIS} primeiros` : `Ver todos (${ordenados.length})`}</button></div>` : "";
    return cartoes + botao;
  }

  function avisoPerfil() {
    const P = perfilSaude();
    if (!P) return "";
    return `<p class="ch-perfil-saude ch-suave">${I("shield-check")} Metas baseadas em <b>${CH.esc(P.nome || P.id)}</b> (${CH.esc(P.autoridade || "")})
      ${P.verificado ? "" : CH.ui.chip("urgente", "valores não conferidos")}</p>`;
  }

  function linhaMeta(n, m, porDia) {
    const campo = (b) => `<label class="ch-meta-campo"><span>${b === "min" ? "mín." : "máx."}</span>
      <input class="ch-entrada" name="${n}_${b}" inputmode="decimal" autocomplete="off" value="${m && m[b] != null ? CH.esc(CH.fmt.enxuto(m[b])) : ""}" aria-label="${NOMES[n]} ${b === "min" ? "mínimo" : "máximo"} por dia"></label>`;
    return `<div class="ch-meta-linha">
      <span class="ch-meta-nome">${NOMES[n]} <small>${C().UNIDADES_NUTRIENTES[n]}/dia</small></span>
      <span class="ch-meta-campos">${LIMITES[n].map(campo).join("")}</span>
      <label class="ch-meta-planejar"><input type="checkbox" name="${n}_planejar" ${m && m.planejar ? "checked" : ""}> usar no plano</label>
      <span class="ch-meta-ref ch-suave" data-ref="${n}">${refPorRefeicao(n, m, porDia)}</span></div>`;
  }
  const refPorRefeicao = (n, m, porDia) => (!m ? "" : m.max != null ? `até ${comUnidade(n, m.max / porDia)} por refeição`
    : m.min != null ? `≥ ${comUnidade(n, m.min / porDia)} por refeição` : "");

  // Goals editor card (used by #/metas and by the "Você" page).
  function cartaoFormMetas({ titulo = null } = {}) {
    const M = rascunho ? C().validarMetas(rascunho).metas : metas(), porDia = refeicoesPorDia();
    const presetAtual = PRESETS.find(([k]) => JSON.stringify(C().validarMetas(C().PRESETS_METAS[k]).metas) === JSON.stringify(M));
    const servidor = CH.tr && CH.tr.capacidades && CH.tr.capacidades.otimizador;
    const refs = CH.esc(nomesRefeicoes().join(" e "));
    return `<article class="ch-cartao ch-cartao--form-metas">
        <header class="ch-cartao-topo"><h2 class="ch-sobrancelha">${titulo || (definidas() || rascunho ? "Suas metas" : "Metas sugeridas (ainda não salvas)")}</h2>${rascunho ? CH.ui.chip("urgente", "não salvo") : ""}</header>
        ${avisoPerfil()}
        <div class="ch-campo"><span class="ch-rotulo">Ponto de partida</span>${CH.ui.seg("preset-metas", PRESETS, presetAtual ? presetAtual[0] : "", "Modelos de metas")}</div>
        <form class="ch-form ch-form-metas" data-form="metas" novalidate>
          ${C().NUTRIENTES.map((n) => linhaMeta(n, M[n], porDia)).join("")}
          <p class="ch-ajuda">Por pessoa, por dia, nas refeições que o app planeja (${refs}), não no dia inteiro.
            ${servidor ? "Metas marcadas com “usar no plano” entram no cálculo do plano da semana; as outras geram os selos e o acompanhamento."
              : "Neste modo (só navegador) o plano não usa as metas: elas geram os selos e o acompanhamento. Com o servidor local (<code>python3 -m comerbem serve</code>) o plano respeita as metas marcadas."}</p>
          <div class="ch-botoes"><button class="ch-botao ch-botao--primario" type="submit">${I("check")} Salvar metas</button>
            ${rascunho ? `<button class="ch-botao ch-botao--fantasma" data-acao="metas-descartar" type="button">Descartar</button>` : ""}</div>
        </form>
      </article>`;
  }

  CH.telas.metas = {
    titulo: "Metas",
    render() {
      const M = rascunho ? C().validarMetas(rascunho).metas : metas(), porDia = refeicoesPorDia();
      const refs = CH.esc(nomesRefeicoes().join(" e "));
      return `<header class="ch-tela-topo"><div><p class="ch-sobrancelha">Por pessoa, por dia · ${refs}</p><h1 class="ch-titulo">Metas nutricionais</h1></div>
          <a class="ch-botao ch-botao--fantasma" href="#/plano">${I("calendar-days")} Plano</a></header>
        <div class="ch-grade ch-grade--metas">
          ${cartaoFormMetas()}
          ${cartaoSemana({ titulo: "Plano atual × metas", link: false, metas: M })}
        </div>
        <section class="ch-secao-pratos"><header class="ch-cartao-topo"><h2 class="ch-sobrancelha">Pratos × suas metas</h2><span class="ch-suave">por pessoa, com acompanhamentos</span></header>
          <div class="ch-grade ch-grade--pratos" id="ch-metas-pratos">${gradePratos(M)}</div></section>
        <details class="ch-cartao ch-como-selos"><summary>Como os selos funcionam</summary>
          <p>Cada prato é comparado com a parte de uma refeição da sua meta diária (meta ÷ ${porDia} refeições).</p>
          <ul><li><b>Rico em proteína / fibras</b>: pelo menos 125% da parte da refeição na meta mínima.</li>
            <li><b>Carboidrato de qualidade</b>: 15 g ou mais de carboidrato com no máximo 10 g para cada 1 g de fibra.</li>
            <li><b>Muito sal, açúcar, gordura…</b>: passa da parte da refeição em uma meta máxima.</li>
            ${limites100g() && Object.keys(limites100g()).length ? `<li><b>Alto em …</b>: por 100 g do prato, no limite do perfil de saúde ou acima (${Object.entries(limites100g()).map(([n, v]) => `${ALTO_EM[n] || n} ${comUnidade(n, v)}`).join(", ")}). O peso do prato é aproximado (grãos e massas contam como cozidos).</li>` : ""}</ul>
          <p class="ch-suave">Valores nutricionais aproximados (tabela sintética), bons para comparar pratos; não substituem orientação profissional.</p></details>`;
    },
  };

  function lerFormulario(form) {
    const campos = {};
    for (const el of form.elements) if (el.name) campos[el.name] = el.type === "checkbox" ? el.checked : el.value;
    return deCampos(campos);
  }
  const formMetas = (el) => el && el.closest && el.closest('[data-form="metas"]');

  CH.bus.on("seg", ({ nome, valor }) => {
    if (nome !== "preset-metas") return;
    rascunho = JSON.parse(JSON.stringify(C().PRESETS_METAS[valor]));
    CH.ui.render();
  });
  function previa(form) {   // live preview: update hints and dish badges without re-rendering the form (keeps focus)
    rascunho = lerFormulario(form);
    const V = C().validarMetas(rascunho), porDia = refeicoesPorDia();
    if (!V.ok) return;
    for (const n of C().NUTRIENTES) {
      const el = CH.$(`[data-ref="${n}"]`);
      if (el) el.textContent = refPorRefeicao(n, V.metas[n], porDia);
    }
    const grade = CH.$("#ch-metas-pratos");
    if (grade) grade.innerHTML = gradePratos(V.metas);
  }
  CH.bus.on("input", (e) => { const f = formMetas(e.target); if (f) previa(f); });
  CH.bus.on("change", (e) => { const f = formMetas(e.target); if (f && e.target.type === "checkbox") previa(f); });
  CH.bus.on("submit", (e) => {
    if (!e.target.matches || !e.target.matches('[data-form="metas"]')) return;
    const V = C().validarMetas(lerFormulario(e.target));
    if (!V.ok) { CH.ui.aviso("Confira as metas: " + CH.esc(V.erros.join("; ")), "erro", 5000); return; }
    if (!Object.keys(V.metas).length) { CH.ui.aviso("Defina pelo menos uma meta.", "erro"); return; }
    rascunho = null;
    CH.tr.op("config.salvar", { chave: "metas", valor: V.metas });
    CH.ui.aviso("Metas salvas. Os selos dos pratos e o painel já usam os novos valores.", "ok");
  });
  CH.ui.registrar("metas-descartar", () => { rascunho = null; CH.ui.render(); });
  function alternarTodos() {
    verTodos = !verTodos;
    const grade = CH.$("#ch-metas-pratos");
    if (grade) grade.innerHTML = gradePratos(rascunho ? C().validarMetas(rascunho).metas : metas());
    else CH.ui.render();
  }
  CH.ui.registrar("metas-ver-todos", alternarTodos);

  CH.nutri = { NOMES, SELOS, rotuloSelo, refeicao, selos, metas, definidas, refeicoesPorDia, deCampos, cartaoPrato, resumoPrato,
    htmlSelos, htmlMacros, progressoSemana, cartaoSemana, alternarTodos, cartaoFormMetas };
})();
