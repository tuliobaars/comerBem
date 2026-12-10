// transporte.js: LocalTransport (standalone offline HTML) and HttpTransport (local Python server).
// Zero external network requests: HttpTransport talks strictly to same-origin /api/* endpoints.
"use strict";
CH.transporte = (() => {
  const CHAVE = (sufixo) => `comerbem:v3:${CH.instancia || "local"}:${sufixo}`;
  const CHAVE_ANTIGA = (sufixo) => `comerhoje:v3:${CH.instancia || "local"}:${sufixo}`;   // pre-rename
  const ler = (k, padrao) => {
    try {
      let v = localStorage.getItem(CHAVE(k));
      if (v == null) {   // migrate data saved before the rename to comerBem (old key is kept)
        v = localStorage.getItem(CHAVE_ANTIGA(k));
        if (v != null) localStorage.setItem(CHAVE(k), v);
      }
      return v == null ? padrao : JSON.parse(v);
    } catch (e) {
      return padrao;
    }
  };
  const gravar = (k, v) => {
    try {
      localStorage.setItem(CHAVE(k), JSON.stringify(v));
    } catch (e) {
      console.warn("localStorage indisponível:", e);
    }
  };

  function local(estadoInicial = null) {
    return {
      nome: "navegador",
      capacidades: { servidor: false, offline: true, sync: "local" },
      async iniciar() {
        const salvo = ler("estado", null);
        CH.loja.set(salvo || estadoInicial || CH.loja.vazio());
        return CH.loja.get();
      },
      async op(op, args) {
        return this.opComId({ id: CH.uuid(), op, args, t: CH.agora() });
      },
      // operation with its own id (e.g. receipt imports: deterministic ids, idempotent on the server)
      async opComId(m) {
        CH.loja.aplicar(m);
        gravar("estado", CH.loja.get());
        return m;
      },
      async consulta(nome) {
        throw new Error(`Consulta "${nome}" disponível apenas no servidor local Python.`);
      },
      status: () => ({ online: true, pendentes: 0, fonte: "Navegador (offline)" }),
    };
  }

  function servidor(estadoInicial = null, { offline = false } = {}) {
    let online = !offline;
    let fila = ler("fila", []);
    const caps = { servidor: true, offline: true, sync: "local" };

    async function postJson(url, body) {
      const resp = await fetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      if (resp.status === 401) {   // multi-user server: session expired or logged out elsewhere
        CH.bus.emit("sessao-expirada");
        throw new Error("sessão expirada: entre de novo");
      }
      const data = await resp.json();
      if (!resp.ok || data.ok === false) {
        throw new Error(data.erro || `Erro HTTP ${resp.status}`);
      }
      return data;
    }

    async function drenar() {
      for (const m of [...fila]) {
        try {
          const r = await postJson("api/op", m);
          fila = fila.filter((x) => x.id !== m.id);
          gravar("fila", fila);
          if (r.estado) {
            CH.loja.set(r.estado);
            gravar("estado", r.estado);
          }
          online = true;
        } catch (e) {
          online = false;
          CH.bus.emit("conexao", false);
          return false;
        }
      }
      CH.bus.emit("pendentes", fila.length);
      return true;
    }

    // retry the queue when the network comes back (and every 20 s while something is pending)
    const tentar = () => { if (fila.length) drenar().then(() => CH.bus.emit("conexao", online)); };
    if (typeof window !== "undefined" && window.addEventListener) window.addEventListener("online", tentar);
    if (typeof setInterval === "function") setInterval(tentar, 20000);

    return {
      nome: "servidor",
      capacidades: caps,
      async iniciar() {
        if (estadoInicial) {
          CH.loja.set(estadoInicial);
          gravar("estado", estadoInicial);
        } else {
          CH.loja.set(ler("estado", CH.loja.vazio()));
        }
        if (fila.length) await drenar();
        return CH.loja.get();
      },
      async op(op, args) {
        return this.opComId({ id: CH.uuid(), op, args, t: CH.agora() });
      },
      async opComId(m) {
        CH.loja.aplicar(m);
        gravar("estado", CH.loja.get());
        fila.push(m);
        gravar("fila", fila);
        CH.bus.emit("pendentes", fila.length);
        await drenar();
        return m;
      },
      sincronizar: () => drenar(),
      async consulta(op, args = {}) {
        const r = await postJson("api/dispatch", { id: CH.uuid(), tipo: "consulta", op, args });
        return r.resultado;
      },
      async carregarExemploServidor() {
        const r = await postJson("api/fixtures/load", { hoje: CH.hoje() });
        if (r.estado) {
          CH.loja.set(r.estado);
          gravar("estado", r.estado);
        }
        return r;
      },
      status: () => ({ online, pendentes: fila.length, fonte: "SQLite local" }),
    };
  }

  // forget this instance's cached state (logout on a shared phone); pending operations are kept
  function limpar() {
    try {
      localStorage.removeItem(CHAVE("estado"));
      if (!ler("fila", []).length) localStorage.removeItem(CHAVE("fila"));
    } catch (e) { /* private mode */ }
  }

  return { local, servidor, ler, gravar, limpar };
})();
