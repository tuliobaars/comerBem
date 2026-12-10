// conta.js: accounts (multi-user server: `python3 -m comerbem serve --contas contas.db`).
// Login / sign-up screen, avatar + account sheet (household members, invites, password, logout).
// Everything talks to same-origin /api/auth/* and /api/casa/*; the session is an HttpOnly cookie.
"use strict";
(() => {
  const I = (n, c) => CH.icone(n, c);
  CH.sessao = null;

  const iniciais = (nome) => String(nome || "?").trim().split(/\s+/).map((p) => p[0]).slice(0, 2).join("").toUpperCase();
  const avatar = (u, cls = "") => `<span class="ch-avatar ch-avatar--${CH.esc(u.cor || "violeta")} ${cls}" aria-hidden="true">${CH.esc(iniciais(u.nome))}</span>`;

  async function post(url, body) {
    const r = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
    let data = {};
    try { data = await r.json(); } catch (e) { /* empty */ }
    if (!r.ok || data.ok === false) throw new Error(data.erro || `Erro HTTP ${r.status}`);
    return data;
  }

  // ---------- login / sign-up (rendered instead of the app when /api/bootstrap answers 401) ----------
  function telaLogin(raiz, info) {
    const params = new URLSearchParams(location.search);
    const convite = params.get("convite") || "";
    const primeiro = !!info.primeiro_usuario;
    let modo = primeiro || convite ? "criar" : "entrar";
    const desenhar = (erro = "") => {
      const criar = modo === "criar";
      raiz.innerHTML = `<div class="ch-ambiente" aria-hidden="true"><i></i><i></i><i></i></div>
      <main class="ch-login" id="ch-principal">
        <a class="ch-marca" href="./" aria-label="comerBem"><span class="ch-logo">${I("leaf")}</span>
          <span class="ch-marca-texto"><span class="ch-marca-nome">comer<b>Bem</b></span><span class="ch-marca-sub">cozinha sem desperdício</span></span></a>
        <section class="ch-login-grade">
          <div class="ch-login-texto">
            <h1 class="ch-display">Comer bem,<br><span class="ch-grad">juntos.</span></h1>
            <p class="ch-lede">Estoque, plano da semana e lista de compras da casa, no celular de cada um. Cada pessoa ganha XP ao cozinhar e usar o que vence antes.</p>
            <p class="ch-suave ch-login-nota">${I("shield-check")} Os dados ficam no servidor da sua casa. Nenhum serviço externo.</p>
          </div>
          <form class="ch-cartao ch-form ch-login-form" data-login="${modo}" novalidate>
            ${primeiro ? `<p class="ch-chip ch-chip--acento">Primeiro acesso: esta conta cria a casa</p>` : ""}
            ${CH.ui.seg("login-modo", [["entrar", "Entrar"], ["criar", "Criar conta"]], modo, "Entrar ou criar conta")}
            ${criar ? `<label class="ch-campo"><span class="ch-rotulo">Seu nome</span><input class="ch-entrada" name="nome" autocomplete="name" required maxlength="60"></label>` : ""}
            <label class="ch-campo"><span class="ch-rotulo">E-mail</span><input class="ch-entrada" name="email" type="email" autocomplete="email" required autofocus></label>
            <label class="ch-campo"><span class="ch-rotulo">Senha</span><input class="ch-entrada" name="senha" type="password" autocomplete="${criar ? "new-password" : "current-password"}" required minlength="8">
              ${criar ? `<span class="ch-ajuda">Pelo menos 8 caracteres.</span>` : ""}</label>
            ${criar && !primeiro ? `<label class="ch-campo"><span class="ch-rotulo">Código de convite${info.registro === "aberto" ? " (opcional)" : ""}</span>
              <input class="ch-entrada ch-mono" name="convite" value="${CH.esc(convite)}" placeholder="ABCD-EFGH" autocomplete="off" autocapitalize="characters">
              <span class="ch-ajuda">${info.registro === "aberto" ? "Sem código, você cria uma casa nova." : "Peça o código a quem já usa o comerBem na sua casa."}</span></label>` : ""}
            ${erro ? `<p class="ch-erro" role="alert">${I("triangle-alert")} ${CH.esc(erro)}</p>` : ""}
            <button class="ch-botao ch-botao--primario ch-botao--grande ch-botao--bloco" type="submit">${criar ? `${I("user-plus")} Criar conta` : `${I("log-in")} Entrar`}</button>
          </form>
        </section>
      </main>`;
    };
    raiz.addEventListener("click", (e) => {
      const b = e.target.closest("[data-acao='seg'][data-nome='login-modo']");
      if (b) { e.preventDefault(); modo = b.dataset.valor; desenhar(); }
    });
    raiz.addEventListener("submit", async (e) => {
      e.preventDefault();
      const f = e.target;
      const v = (n) => (f[n] ? f[n].value.trim() : "");
      const botao = f.querySelector("button[type=submit]");
      botao.disabled = true;
      try {
        if (f.dataset.login === "criar") await post("api/auth/registrar", { nome: v("nome"), email: v("email"), senha: f.senha.value, convite: v("convite") || null });
        else await post("api/auth/entrar", { email: v("email"), senha: f.senha.value });
        location.replace(location.pathname + location.hash);   // drop ?convite=… and boot the app with the cookie
      } catch (err) {
        const dados = { nome: v("nome"), email: v("email"), convite: v("convite") };
        desenhar(err.message);
        for (const [k, val] of Object.entries(dados)) { const el = raiz.querySelector(`[name=${k}]`); if (el && val) el.value = val; }
      }
    });
    desenhar();
  }

  // ---------- header avatar + account sheet ----------
  function cabecalho() {   // header avatar: your initials with accounts, a generic person otherwise
    const el = CH.$("#ch-conta");
    if (!el) return;
    el.innerHTML = CH.sessao ? avatar(CH.sessao.usuario) : `<span class="ch-avatar ch-avatar--app" aria-hidden="true">${I("user")}</span>`;
    el.setAttribute("aria-label", CH.sessao ? `Você: ${CH.sessao.usuario.nome}` : "Você");
    if (CH.ui.tela === "perfil") el.setAttribute("aria-current", "page"); else el.removeAttribute("aria-current");
  }

  function folhaConta() {
    const S = CH.sessao;
    if (!S) return;
    const dono = S.papel === "dono";
    CH.ui.folha("Sua conta", `
      <div class="ch-conta-topo">${avatar(S.usuario, "ch-avatar--grande")}<div><b>${CH.esc(S.usuario.nome)}</b><br><span class="ch-suave">${CH.esc(S.usuario.email)}</span></div></div>
      <section class="ch-grupo"><h3 class="ch-sobrancelha">${I("house")} ${CH.esc(S.casa.nome)}</h3>
        <ul class="ch-lista ch-lista--simples">${S.membros.map((m) => `<li><span class="ch-pessoa">${avatar(m)}<span>${CH.esc(m.nome)}${m.id === S.usuario.id ? " <small class=\"ch-suave\">(você)</small>" : ""}</span></span>
          <span>${CH.ui.chip(m.papel === "dono" ? "acento" : "sem", m.papel)}${dono && m.id !== S.usuario.id ? ` <button class="ch-botao ch-botao--pequeno ch-botao--fantasma" data-acao="conta-remover" data-id="${m.id}" data-nome="${CH.esc(m.nome)}" type="button">Remover</button>` : ""}</span></li>`).join("")}</ul>
        ${dono ? `<button class="ch-botao ch-botao--bloco" data-acao="conta-convidar" type="button">${I("user-plus")} Convidar alguém para a casa</button>` : ""}
        <div id="ch-convite"></div></section>
      ${S.casas.length > 1 ? `<section class="ch-grupo"><h3 class="ch-sobrancelha">Trocar de casa</h3><div class="ch-grade-botoes">${S.casas.map((c) =>
        `<button class="ch-botao${c.id === S.casa.id ? " ch-botao--primario" : ""}" data-acao="conta-casa" data-id="${c.id}" type="button">${CH.esc(c.nome)}</button>`).join("")}</div></section>` : ""}
      <details class="ch-grupo"><summary class="ch-sobrancelha">${I("key-round")} Trocar senha</summary>
        <form class="ch-form" data-form="senha" style="margin-top:10px">
          <label class="ch-campo"><span class="ch-rotulo">Senha atual</span><input class="ch-entrada" name="atual" type="password" autocomplete="current-password"></label>
          <label class="ch-campo"><span class="ch-rotulo">Nova senha</span><input class="ch-entrada" name="nova" type="password" autocomplete="new-password" minlength="8"></label>
          <button class="ch-botao" type="submit">Salvar senha</button></form></details>
      <div class="ch-botoes"><a class="ch-botao ch-botao--fantasma" href="#/progresso">${I("trophy")} Progresso</a>
        <button class="ch-botao ch-botao--perigo" data-acao="conta-sair" type="button">${I("log-out")} Sair</button></div>`);
  }

  async function convidar() {
    try {
      const r = await post("api/casa/convite", { dias: 7, usos: 1 });
      const link = `${location.origin}${location.pathname}?convite=${encodeURIComponent(r.codigo)}`;
      const html = `<div class="ch-convite"><p class="ch-sobrancelha">Código de convite</p><p class="ch-convite-codigo ch-mono">${CH.esc(r.codigo)}</p>
        <p class="ch-suave">Vale por 7 dias, para 1 pessoa. No celular dela, abra <span class="ch-mono">${CH.esc(link)}</span> e crie a conta.</p>
        <button class="ch-botao ch-botao--pequeno" data-acao="conta-copiar" data-texto="${CH.esc(link)}" type="button">${I("copy")} Copiar link</button></div>`;
      const alvo = CH.$("#ch-convite");
      if (alvo) alvo.innerHTML = html;
      else CH.ui.folha("Convidar alguém", html);
    } catch (e) {
      CH.ui.aviso(CH.esc(e.message), "erro");
    }
  }

  async function sair() {
    try { if (CH.tr && CH.tr.sincronizar && CH.tr.status().pendentes) await CH.tr.sincronizar(); } catch (e) { /* try to send what is pending */ }
    try { await post("api/auth/sair", {}); } catch (e) { /* already logged out */ }
    if (CH.tr && CH.tr.status().pendentes === 0 && CH.transporte.limpar) CH.transporte.limpar();   // shared phones: no data left behind
    if (CH.esquecerSessao) CH.esquecerSessao();
    location.replace(location.pathname);
  }

  CH.ui.registrar("conta", folhaConta);
  CH.ui.registrar("conta-convidar", convidar);
  CH.ui.registrar("conta-sair", sair);
  CH.ui.registrar("conta-copiar", async (el) => {
    try { await navigator.clipboard.writeText(el.dataset.texto); CH.ui.aviso("Link copiado.", "ok"); }
    catch (e) { CH.ui.aviso("Não deu para copiar: selecione o link e copie.", "info"); }
  });
  CH.ui.registrar("conta-casa", async (el) => {
    try { await post("api/casa/trocar", { casa_id: el.dataset.id }); location.reload(); }
    catch (e) { CH.ui.aviso(CH.esc(e.message), "erro"); }
  });
  CH.ui.registrar("conta-remover", async (el) => {
    if (!confirm(`Remover ${el.dataset.nome} da casa?`)) return;
    try {
      const r = await post("api/casa/remover", { usuario_id: el.dataset.id });
      CH.sessao.membros = r.membros.map((m) => ({ id: m.id, nome: m.nome, cor: m.cor, papel: m.papel }));
      folhaConta();
    } catch (e) { CH.ui.aviso(CH.esc(e.message), "erro"); }
  });
  CH.bus.on("submit", async (e) => {
    if (!e.target.dataset || e.target.dataset.form !== "senha") return;
    const f = e.target;
    try {
      await post("api/auth/senha", { atual: f.atual.value, nova: f.nova.value });
      CH.ui.fecharFolha();
      CH.ui.aviso("Senha trocada. As outras sessões foram encerradas.", "ok");
    } catch (err) { CH.ui.aviso(CH.esc(err.message), "erro"); }
  });
  CH.bus.on("sessao-expirada", () => { location.replace(location.pathname); });
  // who is in the household may have changed since the app opened: refresh on the "Você" page
  async function atualizarSessao() {
    if (!CH.sessao) return;
    try {
      const r = await fetch("api/auth/eu", { headers: { Accept: "application/json" } });
      if (!r.ok) return;
      const eu = await r.json();
      if (!eu.autenticado) return;
      const antes = JSON.stringify(CH.sessao);
      CH.sessao = { ...CH.sessao, usuario: eu.usuario, casa: eu.casa, papel: eu.papel, casas: eu.casas, membros: eu.membros };
      if (JSON.stringify(CH.sessao) !== antes && CH.ui.tela === "perfil") CH.ui.render();
    } catch (e) { /* offline: keep what we have */ }
  }
  CH.bus.on("rota", (tela) => { if (tela === "perfil") atualizarSessao(); });

  CH.conta = { telaLogin, cabecalho, avatar, folhaConta, sair, atualizarSessao };
})();
