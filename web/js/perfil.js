// perfil.js: the "Você" page (phone tab bar: last tab; desktop: avatar). Who you are, your level and
// streak, and everything you can edit about goals: the daily XP goal (yours), the XP each action is
// worth (household rules), and the nutrition goals. Also the household, the account and the app
// (install, appearance, data). Rules are read by CH.core.regrasXp / comerbem/conquistas.py::regras.
"use strict";
(() => {
  const I = (n, c) => CH.icone(n, c);
  const ACOES_XP = [
    ["refeicao", "Refeição cozinhada", "Feito no plano ou “Vou fazer”"],
    ["a_tempo", "Item usado antes de vencer", "cada item baixado dentro da validade"],
    ["entrada", "Item registrado no estoque", "compra, cupom colado ou item avulso"],
    ["limite_entrada_dia", "Limite diário dos registros", "teto de XP por dia vindo de registros"],
  ];
  const PRESETS_META = [10, 20, 30, 50];

  const cfg = () => CH.loja.get().config || {};
  const usuarioId = () => (CH.sessao ? CH.sessao.usuario.id : null);
  const regras = () => CH.core.regrasXp(cfg(), usuarioId());
  const podeEditarRegras = () => !CH.sessao || CH.sessao.papel === "dono";
  let rascunhoMeta = null;   // daily goal being edited (stepper) before "Salvar"

  function salvarMeta(valor) {
    const v = Math.max(1, Math.min(CH.core.XP_MAX, Math.round(valor)));
    if (CH.sessao) CH.tr.op("config.salvar", { chave: `gamificacao:${usuarioId()}`, valor: { meta_diaria: v } });
    else CH.tr.op("config.salvar", { chave: "gamificacao", valor: { ...(cfg().gamificacao || {}), meta_diaria: v } });
    rascunhoMeta = null;
    CH.ui.aviso(`Meta do dia: ${v} XP.`, "ok");
  }
  function salvarRegras(xp) {
    const atual = cfg().gamificacao && typeof cfg().gamificacao === "object" ? cfg().gamificacao : {};
    CH.tr.op("config.salvar", { chave: "gamificacao", valor: { ...atual, xp } });
    CH.ui.aviso("Pontos por ação salvos. O histórico é recalculado com os novos valores.", "ok", 4200);
  }

  function hero(p) {
    const S = CH.sessao, n = p.nivel;
    const nome = S ? S.usuario.nome : "Você";
    const av = S ? CH.conta.avatar(S.usuario, "ch-avatar--xl") : `<span class="ch-avatar ch-avatar--app ch-avatar--xl" aria-hidden="true">${I("user")}</span>`;
    return `<section class="ch-perfil-hero">${av}
      <div class="ch-perfil-id"><p class="ch-sobrancelha">${S ? CH.esc(S.casa.nome) : "Neste aparelho"}</p>
        <h1 class="ch-titulo">${CH.esc(nome)}</h1>
        <p class="ch-perfil-linha">${CH.ui.chip("acento", `Nível ${n.indice} · ${n.nome}`)}
          <span class="ch-num">${I("gem")} ${CH.fmt.num(p.xp)} XP</span><span class="ch-num">${I("flame")} ${p.sequencia}</span>
          <span class="ch-num">${I("trophy")} ${p.ganhas}</span></p>
        <span class="ch-barra ch-barra--nivel" role="img" aria-label="${Math.round(n.progresso * 100)}% até ${CH.esc(n.proximo || "o topo")}"><i style="width:${Math.round(n.progresso * 100)}%"></i></span>
        <p class="ch-suave ch-legenda">${n.proximo ? `${CH.fmt.num(n.xp_proximo - p.xp)} XP para ${CH.esc(n.proximo)}` : "Nível máximo."}</p></div></section>
      <nav class="ch-atalhos" aria-label="Atalhos">
        <a class="ch-atalho" href="#/progresso">${I("trophy")}<span>Progresso</span></a>
        <a class="ch-atalho" href="#/metas">${I("target")}<span>Pratos × metas</span></a>
        <a class="ch-atalho" href="#/precos">${I("store")}<span>Mercados</span></a>
        <a class="ch-atalho" href="#/ajustes">${I("settings")}<span>Ajustes</span></a></nav>`;
  }

  function cartaoMetaXp(p) {
    const R = regras(), valor = rascunhoMeta == null ? R.meta_diaria : rascunhoMeta;
    const pessoal = !!CH.sessao;
    return `<article class="ch-cartao ch-cartao--meta-xp">
      <header class="ch-cartao-topo"><h2 class="ch-sobrancelha">${I("target")} Meta diária de XP</h2>${rascunhoMeta != null ? CH.ui.chip("urgente", "não salvo") : ""}</header>
      <form class="ch-form" data-form="meta-xp" novalidate>
        <div class="ch-stepper" role="group" aria-label="Meta diária de XP">
          <button class="ch-botao ch-botao--icone ch-botao--contorno" type="button" data-acao="meta-xp-passo" data-passo="-5" aria-label="Menos 5">−</button>
          <label class="ch-stepper-valor"><input class="ch-entrada ch-num" name="meta" inputmode="numeric" autocomplete="off" value="${valor}" aria-label="XP por dia"><span>XP/dia</span></label>
          <button class="ch-botao ch-botao--icone ch-botao--contorno" type="button" data-acao="meta-xp-passo" data-passo="5" aria-label="Mais 5">+</button>
        </div>
        <div class="ch-chips-filtro" role="radiogroup" aria-label="Sugestões">${PRESETS_META.map((v) =>
          `<button type="button" role="radio" aria-checked="${v === +valor}" data-acao="meta-xp-preset" data-valor="${v}">${v} XP</button>`).join("")}</div>
        <p class="ch-ajuda">Hoje: ${p.xp_hoje} de ${p.meta_diaria} XP. ${pessoal ? "Esta meta é só sua; as outras pessoas da casa têm a delas." : ""}
          Uma refeição cozinhada (${R.xp.refeicao}) + um item usado a tempo (${R.xp.a_tempo}) = ${R.xp.refeicao + R.xp.a_tempo} XP.</p>
        <div class="ch-botoes"><button class="ch-botao ch-botao--primario" type="submit">${I("check")} Salvar meta</button></div>
      </form></article>`;
  }

  function cartaoRegras() {
    const R = regras(), pode = podeEditarRegras(), padrao = CH.core.XP_PADRAO;
    const mudou = Object.keys(padrao).some((k) => R.xp[k] !== padrao[k]);
    return `<article class="ch-cartao ch-cartao--regras">
      <header class="ch-cartao-topo"><h2 class="ch-sobrancelha">${I("gem")} Pontos por ação</h2>${mudou ? CH.ui.chip("acento", "personalizado") : ""}</header>
      <form class="ch-form" data-form="regras-xp" novalidate>
        ${ACOES_XP.map(([k, rot, ajuda]) => `<label class="ch-regra"><span class="ch-regra-texto"><b>${rot}</b><small class="ch-suave">${ajuda}</small></span>
          <span class="ch-regra-valor"><input class="ch-entrada ch-entrada--curta ch-num" name="${k}" inputmode="numeric" autocomplete="off" value="${R.xp[k]}" ${pode ? "" : "disabled"}
            aria-label="${rot} (XP)"><small>XP</small></span></label>`).join("")}
        <p class="ch-ajuda">${pode ? "Valem para a casa toda e recalculam todo o histórico (o log de movimentos não muda)." : "Só quem é dono da casa muda os pontos."}</p>
        ${pode ? `<div class="ch-botoes"><button class="ch-botao ch-botao--primario" type="submit">${I("check")} Salvar pontos</button>
          ${mudou ? `<button class="ch-botao ch-botao--fantasma" data-acao="regras-padrao" type="button">Restaurar padrão</button>` : ""}</div>` : ""}
      </form></article>`;
  }

  function cartaoCasa() {
    const S = CH.sessao;
    if (!S) {
      return `<article class="ch-cartao"><header class="ch-cartao-topo"><h2 class="ch-sobrancelha">${I("users")} Casa</h2></header>
        <p class="ch-suave">Uma pessoa, neste aparelho. Para cada pessoa usar no próprio celular, com XP próprio:</p>
        <p><code>python3 -m comerbem serve --contas contas.db --host 0.0.0.0</code></p></article>`;
    }
    return `<article class="ch-cartao"><header class="ch-cartao-topo"><h2 class="ch-sobrancelha">${I("users")} ${CH.esc(S.casa.nome)}</h2>${CH.ui.chip("sem", S.papel)}</header>
      <ul class="ch-lista ch-lista--simples">${S.membros.map((m) => `<li><span class="ch-pessoa">${CH.conta.avatar(m)}<span>${CH.esc(m.nome)}${m.id === S.usuario.id ? " <small class=\"ch-suave\">(você)</small>" : ""}</span></span>${CH.ui.chip(m.papel === "dono" ? "acento" : "sem", m.papel)}</li>`).join("")}</ul>
      <div class="ch-grade-botoes">${S.papel === "dono" ? `<button class="ch-botao" data-acao="conta-convidar" type="button">${I("user-plus")} Convidar</button>` : ""}
        <button class="ch-botao" data-acao="conta" type="button">${I("key-round")} Conta</button>
        <button class="ch-botao ch-botao--perigo" data-acao="conta-sair" type="button">${I("log-out")} Sair</button></div>
      <div id="ch-convite"></div></article>`;
  }

  function cartaoApp() {
    const st = CH.tr ? CH.tr.status() : { fonte: "—", pendentes: 0, online: true };
    return `<article class="ch-cartao"><header class="ch-cartao-topo"><h2 class="ch-sobrancelha">${I("smartphone")} App</h2></header>
      <ul class="ch-lista ch-lista--simples">
        <li><span>Dados</span><span class="ch-num">${CH.esc(st.fonte)}${st.pendentes ? ` · ${st.pendentes} pendentes` : ""}</span></li>
        <li><span>Conexão</span>${CH.ui.chip(st.online && !CH.offline ? "ok" : "urgente", st.online && !CH.offline ? "online" : "offline")}</li>
        <li><span>Instalado</span>${CH.ui.chip(window.matchMedia && matchMedia("(display-mode: standalone)").matches ? "ok" : "sem",
          window.matchMedia && matchMedia("(display-mode: standalone)").matches ? "sim" : "não")}</li></ul>
      <div class="ch-grade-botoes">${CH.instalar ? `<button class="ch-botao ch-botao--primario" data-acao="instalar" type="button">${I("download")} Instalar app</button>` : ""}
        <a class="ch-botao" href="#/ajustes">${I("palette")} Aparência e dados</a></div>
      ${CH.instalar ? "" : `<p class="ch-ajuda">No celular: menu do navegador → “Adicionar à tela inicial”. O modo offline completo precisa de HTTPS (ou localhost).</p>`}</article>`;
  }

  CH.telas.perfil = {
    titulo: "Você",
    render() {
      const p = CH.progresso.dados().eu;
      return `${hero(p)}
        <div class="ch-grade ch-grade--perfil">${cartaoMetaXp(p)}${cartaoRegras()}</div>
        <section class="ch-perfil-metas">${CH.nutri.cartaoFormMetas({ titulo: `${I("target")} Metas nutricionais` })}</section>
        <div class="ch-grade ch-grade--perfil">${cartaoCasa()}${cartaoApp()}</div>`;
    },
  };

  // ---------- events ----------
  const formMeta = () => CH.$("[data-form='meta-xp']");
  function mostrarRascunho(v) {
    rascunhoMeta = v;
    const f = formMeta();
    if (f) {
      f.meta.value = v;
      CH.$$("[data-acao='meta-xp-preset']", f).forEach((b) => b.setAttribute("aria-checked", String(+b.dataset.valor === v)));
    }
  }
  CH.ui.registrar("meta-xp-passo", (el) => {
    const atual = CH.parseNum(formMeta().meta.value) || regras().meta_diaria;
    mostrarRascunho(Math.max(1, Math.min(CH.core.XP_MAX, Math.round(atual + +el.dataset.passo))));
  });
  CH.ui.registrar("meta-xp-preset", (el) => mostrarRascunho(+el.dataset.valor));
  CH.ui.registrar("regras-padrao", () => salvarRegras({ ...CH.core.XP_PADRAO }));
  CH.ui.registrar("instalar", async () => {
    if (!CH.instalar) return;
    CH.instalar.prompt();
    try { await CH.instalar.userChoice; } catch (e) { /* dismissed */ }
    CH.instalar = null;
    CH.ui.render();
  });
  CH.bus.on("instalavel", () => { if (CH.ui.tela === "perfil") CH.ui.render(); });
  CH.bus.on("input", (e) => { if (e.target.name === "meta" && e.target.closest("[data-form='meta-xp']")) rascunhoMeta = e.target.value; });
  CH.bus.on("submit", (e) => {
    const f = e.target, tipo = f.dataset && f.dataset.form;
    if (tipo === "meta-xp") {
      const v = CH.parseNum(f.meta.value);
      if (!v || v < 1 || v > CH.core.XP_MAX) { CH.ui.aviso(`Use um número entre 1 e ${CH.core.XP_MAX}.`, "erro"); return; }
      salvarMeta(v);
    } else if (tipo === "regras-xp") {
      const xp = {};
      for (const [k] of ACOES_XP) {
        const v = CH.parseNum(f[k].value);
        if (v == null || v < 0 || v > CH.core.XP_MAX || Math.round(v) !== v) { CH.ui.aviso(`Pontos: use números inteiros de 0 a ${CH.core.XP_MAX}.`, "erro"); return; }
        xp[k] = v;
      }
      salvarRegras(xp);
    }
  });
  CH.perfil = { salvarMeta, salvarRegras, regras };
})();
