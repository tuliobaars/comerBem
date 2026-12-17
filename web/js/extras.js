// extras.js: appearance manager (Lumen | Neue), command bar (Ctrl+K / "/"), shortcuts, and synthetic fixtures.
"use strict";
(() => {
  const I = (n, c) => CH.icone(n, c);

  const CHAVE_AP = "comerbem:aparencia";
  const CHAVE_AP_ANTIGA = "comerhoje:aparencia";   // before the rename to comerBem
  CH.ap = {
    framework: "lumen",
    tema: "auto",
    ambiente: "on",
    texto: "m",
    densidade: "comfortable",
    contraste: "standard",
    fundo: "dots",
    efeitos: "auto",   // auto | completo | leve (leve: no blur / ambient light / looping motion)
    carregar(padrao = {}) {
      let salvo = {};
      try {
        salvo = JSON.parse(localStorage.getItem(CHAVE_AP) || localStorage.getItem(CHAVE_AP_ANTIGA) || "{}");
      } catch (e) {
        salvo = {};
      }
      Object.assign(this, padrao, salvo);
      this.aplicar();
      if (window.matchMedia) {
        matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => this.aplicar());
      }
    },
    definir(k, v) {
      this[k] = v;
      this.aplicar();
      const { framework, tema, ambiente, texto, densidade, contraste, fundo, efeitos } = this;
      try {
        localStorage.setItem(
          CHAVE_AP,
          JSON.stringify({ framework, tema, ambiente, texto, densidade, contraste, fundo, efeitos })
        );
      } catch (e) {
        /* private mode */
      }
    },
    aplicar() {
      const r = CH.raiz;
      if (!r) return;
      const escuro =
        this.tema === "escuro" ||
        (this.tema === "auto" && window.matchMedia && matchMedia("(prefers-color-scheme: dark)").matches);
      Object.assign(r.dataset, {
        framework: this.framework,
        theme: escuro ? "dark" : "light",
        ambient: this.ambiente,
        chText: this.texto,
        chDensity: this.densidade,
        chContrast: this.contraste,
        chCanvas: this.fundo,
        chEfeitos: CH.ap.efeitosEfetivos(this.efeitos),
      });
      const meta = document.querySelector('meta[name="theme-color"]');
      if (meta) {
        meta.content = getComputedStyle(r).getPropertyValue("--ch-bg").trim() || (escuro ? "#000000" : "#fbfbfd");
      }
    },
  };

  // "auto" = light effects on phones/tablets (touch), slow CPUs, "reduce motion" or data saver
  CH.ap.efeitosEfetivos = (v) => {
    if (v === "completo" || v === "leve") return v;
    const mm = (q) => !!(window.matchMedia && matchMedia(q).matches);
    const fraco = (navigator.hardwareConcurrency || 8) <= 4 || (navigator.deviceMemory || 8) <= 4 || !!(navigator.connection && navigator.connection.saveData);
    return mm("(pointer: coarse)") || mm("(prefers-reduced-motion: reduce)") || fraco ? "leve" : "completo";
  };

  CH.ui.registrar("tema", () => {
    const escuro = CH.raiz.dataset.theme === "dark";
    CH.ap.definir("tema", escuro ? "claro" : "escuro");
  });

  function comandos() {
    return [
      ...CH.ui.TELAS.map((t) => ({ grupo: "Ir para", t: t.rotulo, icone: t.icone, fazer: () => (location.hash = "#/" + t.id) })),
      { grupo: "Ir para", t: "Progresso", icone: "trophy", fazer: () => (location.hash = "#/progresso") },
      { grupo: "Ir para", t: "Ajustes", icone: "settings", fazer: () => (location.hash = "#/ajustes") },
      { grupo: "Ações", t: "Escanear rótulo ou balança", icone: "scan-line", fazer: () => (location.hash = "#/escanear") },
      { grupo: "Ações", t: "Explorar Atlas culinário mundial", icone: "globe", fazer: () => (location.hash = "#/atlas") },
      { grupo: "Ações", t: "Colar cupom ou lista", icone: "clipboard-paste", fazer: () => { location.hash = "#/estoque"; CH.colarCupom.abrir(); } },
      { grupo: "Ações", t: "Adicionar item ao estoque", icone: "plus", fazer: () => CH.formLote() },
      { grupo: "Ações", t: "Comparar mercados", icone: "store", fazer: () => (location.hash = "#/precos") },
      {
        grupo: "Ações",
        t: "Gerar plano da semana",
        icone: "sparkles",
        fazer: () => {
          location.hash = "#/plano";
          const btn = CH.$("[data-acao='gerar-plano']");
          if (btn) btn.click();
        },
      },
      {
        grupo: "Ações",
        t: `Trocar para ${CH.ap.framework === "lumen" ? "Neue" : "Lumen"}`,
        icone: "palette",
        fazer: () => {
          CH.ap.definir("framework", CH.ap.framework === "lumen" ? "neue" : "lumen");
          CH.ui.render();
        },
      },
      { grupo: "Ações", t: "Alternar claro/escuro", icone: "sun-moon", fazer: () => CH.$("[data-acao='tema']").click() },
      ...CH.loja.lotesAtivos().map((l) => ({
        grupo: "Estoque",
        t: `${l.ing.nome} · ${CH.fmt.validade(l.dias)}`,
        icone: "package",
        fazer: () => CH.abrirLote(l.id),
      })),
    ];
  }

  function abrirCmd() {
    const f = CH.ui.folha(
      "Buscar ou agir",
      `<div class="ch-cmd"><label class="ch-busca">${I("search")}<input class="ch-entrada" id="ch-cmd-q" placeholder="Digite: estoque, mercados, plano, tema…" autocomplete="off" autofocus></label>
      <ul class="ch-cmd-lista" id="ch-cmd-lista" role="listbox"></ul><p class="ch-suave ch-legenda"><kbd>↑</kbd><kbd>↓</kbd> escolher · <kbd>Enter</kbd> abrir · <kbd>Esc</kbd> fechar · <kbd>?</kbd> atalhos</p></div>`,
      { largura: "cmd" }
    );
    const lista = CH.$("#ch-cmd-lista", f);
    const q = CH.$("#ch-cmd-q", f);
    let itens = [];
    let sel = 0;

    const desenhar = () => {
      const t = CH.core.normalizarTermo(q.value);
      const extra = t
        ? CH.dados.buscar(q.value, 3).map((g) => ({
            grupo: "Lista de compras",
            t: `Adicionar ${g.nome}`,
            icone: "shopping-cart",
            fazer: () =>
              CH.tr
                .op("compras.salvar", { item: { id: CH.uuid(), ingrediente_id: g.id, descricao: g.nome, origem: "manual" } })
                .then(() => CH.ui.aviso(`${CH.esc(g.nome)} na lista.`, "ok")),
          }))
        : [];
      itens = [...comandos().filter((c) => !t || CH.core.normalizarTermo(c.t).includes(t)), ...extra].slice(0, 12);
      sel = Math.min(sel, Math.max(0, itens.length - 1));
      let grupo = "";
      lista.innerHTML = itens
        .map((c, i) => {
          const cab = c.grupo !== grupo ? `<li class="ch-cmd-grupo" role="presentation">${(grupo = c.grupo)}</li>` : "";
          return cab + `<li role="option" aria-selected="${i === sel}" data-i="${i}">${I(c.icone)}<span>${CH.esc(c.t)}</span></li>`;
        })
        .join("");
    };
    const executar = (i) => {
      const c = itens[i];
      if (!c) return;
      CH.ui.fecharFolha();
      c.fazer();
    };
    q.addEventListener("input", () => {
      sel = 0;
      desenhar();
    });
    q.addEventListener("keydown", (e) => {
      if (e.key === "ArrowDown") {
        sel = Math.min(itens.length - 1, sel + 1);
        desenhar();
        e.preventDefault();
      }
      if (e.key === "ArrowUp") {
        sel = Math.max(0, sel - 1);
        desenhar();
        e.preventDefault();
      }
      if (e.key === "Enter") {
        executar(sel);
        e.preventDefault();
      }
    });
    lista.addEventListener("click", (e) => {
      const li = e.target.closest("[data-i]");
      if (li) executar(+li.dataset.i);
    });
    desenhar();
  }

  CH.ui.registrar("cmd", abrirCmd);
  const digitando = (e) => /INPUT|TEXTAREA|SELECT/.test(e.target.tagName) || e.target.isContentEditable;
  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
      e.preventDefault();
      abrirCmd();
      return;
    }
    if (digitando(e) || e.ctrlKey || e.metaKey || e.altKey || CH.$(".ch-veu")) return;
    const t = CH.ui.TELAS.find((x) => x.tecla === e.key);
    if (t) location.hash = "#/" + t.id;
    else if (e.key === "/") {
      e.preventDefault();
      abrirCmd();
    } else if (e.key === "n") CH.formLote();
    else if (e.key === "t") CH.$("[data-acao='tema']").click();
    else if (e.key === "?") {
      CH.ui.folha(
        "Atalhos",
        `<dl class="ch-detalhes ch-atalhos">${[
          ["Ctrl K  ou  /", "buscar ou agir"],
          ["1 … 9", "Início, Estoque, Plano, Compras, Mercados, Metas, Você, Escanear, Atlas"],
          ["n", "novo item"],
          ["t", "claro / escuro"],
          ["Esc", "fechar"],
        ]
          .map(([k, v]) => `<div><dt><kbd>${k}</kbd></dt><dd>${v}</dd></div>`)
          .join("")}</dl>`
      );
    }
  });

  // 100% synthetic example data (zero real brands or PII)
  CH.ui.registrar("exemplo", async () => {
    if (CH.tr && typeof CH.tr.carregarExemploServidor === "function") {
      try {
        await CH.tr.carregarExemploServidor();
        CH.ui.fecharFolha();
        CH.ui.aviso("Exemplo sintético carregado no SQLite local.", "ok");
        return;
      } catch (e) {
        /* fallback to client-side ops */
      }
    }
    const h = CH.hoje();
    const d = (n) => CH.core.somarDias(h, n);
    const L = [
      ["panceta", 482, "geladeira", d(69), null, 14.89, "Panceta Corte Sul temperada", "rotulo", "2065840014899"],
      ["nhoque", 500, "despensa", d(180), null, 12.5, "Nhoque Massa Exemplo", "rotulo"],
      ["molho_tomate", 240, "geladeira", d(120), d(-1), 3.9, "Molho de tomate Campo Bom", "rotulo"],
      ["leite_uht", 1000, "geladeira", d(95), d(-2), 5.4, "Leite UHT Vale Verde", "rotulo"],
      ["ovo", 6, "geladeira", d(9), null, 5.9, "Ovos brancos Feira Exemplo", "usuario"],
      ["peito_frango", 600, "geladeira", d(1), null, 13.74, "Filé de peito de frango", "rotulo"],
      ["alface", 300, "geladeira", null, null, 3.04, "Alface crespa", "estimada", null, d(-3)],
      ["batata", 1000, "despensa", null, null, 5.71, "Batata inglesa", "estimada", null, d(-5)],
      ["queijo_mucarela", 150, "geladeira", d(20), d(-2), 7.05, "Muçarela fatiada", "rotulo"],
      ["manteiga", 200, "geladeira", d(60), d(-10), 11.42, "Manteiga Laticínio Norte", "rotulo"],
      ["arroz_branco", 2000, "despensa", d(200), d(-15), 11.56, "Arroz tipo 1", "rotulo"],
      ["feijao_preto", 1000, "despensa", d(220), null, 7.74, "Feijão preto Atacado Sul", "rotulo"],
      ["tainha", 900, "geladeira", d(1), null, 23.15, "Tainha fresca Feira Exemplo", "usuario"],
      ["pinhao", 500, "geladeira", null, null, 7.91, "Pinhão selecionado", "estimada", null, d(-2)],
    ];
    for (const [ing, q, local, val, aberto, preco, desc, orig, gtin, compra] of L) {
      await CH.tr.op("lote.salvar", {
        lote: {
          id: CH.uuid(),
          ingrediente_id: ing,
          descricao: desc,
          quantidade: q,
          local,
          validade: val,
          validade_origem: orig,
          aberto_em: aberto,
          preco_total: preco,
          data_compra: compra || d(-3),
          gtin: gtin || null,
          origem: "exemplo",
        },
      });
    }
    const hist = [
      ["cenoura", 500, 3.1, "consumo"],
      ["tomate", 600, 4.9, "consumo"],
      ["iogurte_natural", 170, 3.6, "consumo"],
      ["rucula", 150, 4.2, "descarte"],
    ];
    for (const [ing, q, preco, tipo] of hist) {
      const id = CH.uuid();
      await CH.tr.op("lote.salvar", {
        lote: {
          id,
          ingrediente_id: ing,
          descricao: CH.dados.nomeIng(ing),
          quantidade: q,
          local: "geladeira",
          validade: d(2),
          validade_origem: "usuario",
          preco_total: preco,
          data_compra: d(-6),
          origem: "exemplo",
        },
      });
      await CH.tr.op("lote.baixar", {
        id,
        quantidade: q,
        tipo,
        motivo: tipo === "descarte" ? "estragou" : null,
        validade_efetiva: d(2),
      });
    }
    await CH.tr.op("compras.salvar", {
      item: { id: CH.uuid(), ingrediente_id: "queijo_parmesao", descricao: "Queijo parmesão", quantidade: 100, unidade: "g", origem: "plano" },
    });
    await CH.tr.op("compras.salvar", {
      item: { id: CH.uuid(), ingrediente_id: "cebola", descricao: "Cebola", quantidade: 500, unidade: "g", origem: "manual" },
    });
    CH.ui.fecharFolha();
    CH.ui.aviso("Exemplo sintético carregado.", "ok");
  });
})();
