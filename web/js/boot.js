// boot.js: starts comerBem in one of three ways.
//   1. standalone offline HTML: everything (catalog + example state) is embedded in the page;
//   2. server (single user or logged in): a small bootstrap (household state) + the catalog, which is
//      fetched once per version and kept by the service worker (sw.js) for offline use;
//   3. server unreachable: the last session and state saved on this device (read-only catalog from the
//      service-worker cache; changes are queued and sent when the server is back).
// All URLs are relative to the page, so the app also works mounted under a prefix (e.g. /comerbem/).
"use strict";
(() => {
  const CHAVE_ULTIMA = "comerbem:ultima-sessao";
  const lerUltima = () => { try { return JSON.parse(localStorage.getItem(CHAVE_ULTIMA) || "null"); } catch (e) { return null; } };
  const gravarUltima = (v) => { try { localStorage.setItem(CHAVE_ULTIMA, JSON.stringify(v)); } catch (e) { /* private mode */ } };
  CH.esquecerSessao = () => { try { localStorage.removeItem(CHAVE_ULTIMA); } catch (e) { /* ignore */ } };

  async function json(url) {
    const r = await fetch(url, { headers: { Accept: "application/json" } });
    let data = null;
    try { data = await r.json(); } catch (e) { /* empty */ }
    return { ok: r.ok, status: r.status, data };
  }
  function login(raiz, info) {
    CH.ap.carregar({});
    CH.conta.telaLogin(raiz, info);
    document.documentElement.classList.add("ch-host");
  }
  function semConexao(raiz) {
    CH.ap.carregar({});
    raiz.innerHTML = `<main class="ch-login" id="ch-principal"><div class="ch-vazio">${CH.icone("triangle-alert", "ch-vazio-icone")}
      <h3>Sem conexão com o servidor da casa</h3><p>Abra o app uma vez com conexão para ele funcionar offline neste aparelho.</p>
      <div class="ch-vazio-botoes"><button class="ch-botao ch-botao--primario" type="button" id="ch-recarregar">Tentar de novo</button></div></div></main>`;
    raiz.querySelector("#ch-recarregar").addEventListener("click", () => location.reload());
    document.documentElement.classList.add("ch-host");
  }

  async function carregarServidor(raiz) {
    const ultima = lerUltima();
    let offline = false;
    try {
      const eu = await json("api/auth/eu");
      if (eu.data && eu.data.multiusuario && !eu.data.autenticado) { login(raiz, eu.data); return null; }
      const boot = await json("api/bootstrap?compacto=1");
      if (boot.status === 401 && boot.data && boot.data.login) { login(raiz, boot.data); return null; }
      if (!boot.ok || !boot.data) throw new Error(`bootstrap HTTP ${boot.status}`);
      const payload = boot.data;
      const cat = await json(`api/catalogo?v=${encodeURIComponent(payload.catalogo_versao)}`);
      if (!cat.ok) throw new Error(`catálogo HTTP ${cat.status}`);
      payload.catalogo = cat.data.catalogo;
      payload.ofertas = cat.data.ofertas;
      gravarUltima({ versao: payload.catalogo_versao, sessao: payload.sessao || null, capacidades: payload.capacidades,
        aparencia: payload.aparencia, em: new Date().toISOString() });
      return payload;
    } catch (e) {
      offline = true;
      console.warn("Servidor indisponível:", e);
    }
    if (offline && ultima) {   // offline: last session + catalog from the service-worker cache
      try {
        const cat = await json(`api/catalogo?v=${encodeURIComponent(ultima.versao)}`);
        if (cat.ok) {
          CH.offline = true;
          return { ok: true, estado: null, sessao: ultima.sessao, capacidades: ultima.capacidades, aparencia: ultima.aparencia,
            catalogo: cat.data.catalogo, ofertas: cat.data.ofertas };
        }
      } catch (e) { /* no cached catalog */ }
      semConexao(raiz);
      return null;
    }
    return {};   // never reached the server on this device: browser-only mode (as before)
  }

  async function iniciar() {
    const raiz = document.querySelector(".ch[data-mode]");
    if (!raiz || raiz.dataset.iniciado) return;
    raiz.dataset.iniciado = "1";
    CH.raiz = raiz;
    CH.modo = raiz.dataset.mode || "server";
    CH.instancia = raiz.dataset.instancia || CH.modo;

    let payload = null;
    const payloadEl = document.getElementById(raiz.dataset.payload || "ch-dados");
    if (payloadEl && payloadEl.textContent.trim()) payload = JSON.parse(payloadEl.textContent);
    else if (CH.modo === "server") {
      payload = await carregarServidor(raiz);
      if (payload === null) return;   // login or "no connection" screen
    }
    payload = payload || {};
    if (payload.sessao) {   // per person + household cache keys: shared devices never mix data
      CH.sessao = payload.sessao;
      CH.instancia = `server:${payload.sessao.casa.id}:${payload.sessao.usuario.id}`;
    }
    CH.dados.carregar(payload.catalogo || {}, payload.ofertas || []);
    CH.ap.carregar(payload.aparencia || {});
    CH.tr = CH.modo === "server" && payload.ok
      ? CH.transporte.servidor(payload.estado || null, { offline: !!CH.offline })
      : CH.transporte.local(payload.estado_inicial || null);
    if (payload.capacidades && CH.tr.nome === "servidor") Object.assign(CH.tr.capacidades, payload.capacidades);   // e.g. otimizador
    CH.ui.montar(raiz);
    try {
      await CH.tr.iniciar();
    } catch (e) {
      console.error(e);
    }
    CH.ui.render();
    if (CH.progresso) CH.progresso.atualizar(false);
    document.documentElement.classList.add("ch-host");
    if (CH.offline) CH.ui.aviso("Sem conexão: mostrando os dados salvos neste aparelho. As mudanças serão enviadas quando o servidor voltar.", "info", 6000);
    registrarServiceWorker();
  }

  // Service worker: app shell + catalog offline, "add to home screen". Browsers only allow it on
  // HTTPS or on localhost (a phone on plain HTTP over the LAN gets the online app without it).
  function registrarServiceWorker() {
    if (CH.modo !== "server" || !("serviceWorker" in navigator) || !window.isSecureContext) return;
    navigator.serviceWorker.register("sw.js").catch((e) => console.warn("service worker:", e));
  }
  window.addEventListener("beforeinstallprompt", (e) => { e.preventDefault(); CH.instalar = e; CH.bus.emit("instalavel", true); });

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", iniciar);
  else iniciar();
})();
