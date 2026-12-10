// ajustes.js: offline settings (Lumen | Neue, theme, Neue appearance controls, household, JSON import/export).
"use strict";
(() => {
  const I = (n, c) => CH.icone(n, c);
  CH.telas.ajustes = {
    titulo: "Ajustes",
    render() {
      const ap = CH.ap;
      const cfg = CH.loja.get().config;
      const caps = CH.tr.capacidades;
      return `<header class="ch-tela-topo"><div><p class="ch-sobrancelha">comerBem</p><h1 class="ch-titulo">Ajustes</h1></div></header>
      <div class="ch-grade ch-grade--ajustes">
        <article class="ch-cartao"><header class="ch-cartao-topo"><h2 class="ch-sobrancelha">Aparência</h2></header>
          <div class="ch-campo"><span class="ch-rotulo">Estilo (Taiga design system): experimente os dois</span>
            ${CH.ui.seg("framework", [["lumen", "Lumen"], ["neue", "Neue"]], ap.framework, "Estilo")}
            <span class="ch-ajuda">${ap.framework === "lumen" ? "Lumen: cinematográfico, vidro e luz ambiente." : "Neue: denso e calmo, números em fonte mono, atalhos de teclado."}</span></div>
          <div class="ch-campo"><span class="ch-rotulo">Tema</span>${CH.ui.seg("tema", [["claro", "Claro"], ["escuro", "Escuro"], ["auto", "Automático"]], ap.tema, "Tema")}</div>
          <div class="ch-campo"><span class="ch-rotulo">Efeitos</span>${CH.ui.seg("efeitos", [["auto", "Auto"], ["completo", "Completos"], ["leve", "Leves"]], ap.efeitos || "auto", "Efeitos")}
            <span class="ch-ajuda">Leves: sem desfoque, luz ambiente e animações (mais rápido no celular). Agora: ${CH.ap.efeitosEfetivos(ap.efeitos || "auto") === "leve" ? "leves" : "completos"}.</span></div>
          ${ap.framework === "lumen"
            ? `<div class="ch-campo"><span class="ch-rotulo">Luz ambiente</span>${CH.ui.seg("ambiente", [["on", "Ligada"], ["off", "Desligada"]], ap.ambiente, "Luz ambiente")}</div>`
            : `<div class="ch-campo"><span class="ch-rotulo">Tamanho do texto</span>${CH.ui.seg("texto", [["s", "P"], ["m", "M"], ["l", "G"], ["xl", "GG"]], ap.texto, "Tamanho do texto")}</div>
               <div class="ch-campo"><span class="ch-rotulo">Densidade</span>${CH.ui.seg("densidade", [["compact", "Compacta"], ["comfortable", "Confortável"], ["roomy", "Ampla"]], ap.densidade, "Densidade")}</div>
               <div class="ch-campo"><span class="ch-rotulo">Contraste</span>${CH.ui.seg("contraste", [["standard", "Padrão"], ["high", "Alto"]], ap.contraste, "Contraste")}</div>
               <div class="ch-campo"><span class="ch-rotulo">Fundo</span>${CH.ui.seg("fundo", [["dots", "Pontos"], ["plain", "Liso"]], ap.fundo, "Fundo")}</div>`}
        </article>

        <article class="ch-cartao"><header class="ch-cartao-topo"><h2 class="ch-sobrancelha">Casa</h2></header>
          <div class="ch-campo"><span class="ch-rotulo">Pessoas por refeição</span>${CH.ui.seg("pessoas", [["1", "1"], ["2", "2"], ["3", "3"], ["4", "4"], ["5", "5+"]], String(cfg.pessoas || 2), "Pessoas")}</div>
          <div class="ch-campo"><span class="ch-rotulo">Planejar</span>${CH.ui.seg("refeicoes", [["almoco,jantar", "Almoço + jantar"], ["jantar", "Só jantar"], ["cafe,almoco,jantar", "As três"]], (cfg.refeicoes || ["almoco", "jantar"]).join(","), "Refeições")}</div>
        </article>

        <article class="ch-cartao"><header class="ch-cartao-topo"><h2 class="ch-sobrancelha">Privacidade e modo offline</h2></header>
          <ul class="ch-lista ch-lista--simples">
            <li><span>${I("shield-check")} Operação 100% local (zero chamadas externas)</span><span>${CH.ui.chip("ok", "ativo")}</span></li>
            <li><span>${I("store")} Mercados sintéticos offline</span><span>${CH.ui.chip("ok", "4 lojas")}</span></li>
            <li><span>${I("package")} Armazenamento</span><span>${CH.ui.chip("acento", caps.servidor ? "SQLite local" : "Navegador")}</span></li>
          </ul>
        </article>

        <article class="ch-cartao"><header class="ch-cartao-topo"><h2 class="ch-sobrancelha">Dados</h2></header>
          <div class="ch-grade-botoes">
            <button class="ch-botao" data-acao="exemplo" type="button">${I("sparkles")} Carregar exemplo</button>
            <button class="ch-botao" data-acao="exportar" type="button">${I("download")} Exportar (JSON)</button>
            <label class="ch-botao">${I("upload")} Importar<input type="file" accept="application/json" data-importar hidden></label>
            <button class="ch-botao ch-botao--perigo" data-acao="apagar" type="button">${I("trash-2")} Apagar tudo</button>
          </div>
        </article>
      </div>`;
    },
  };

  CH.bus.on("seg", ({ nome, valor }) => {
    if (["framework", "tema", "ambiente", "texto", "densidade", "contraste", "fundo", "efeitos"].includes(nome)) {
      CH.ap.definir(nome, valor);
      CH.ui.render();
      return;
    }
    if (nome === "pessoas") CH.tr.op("config.salvar", { chave: "pessoas", valor: +valor });
    if (nome === "refeicoes") CH.tr.op("config.salvar", { chave: "refeicoes", valor: valor.split(",") });
  });

  CH.ui.registrar("exportar", () => {
    const blob = new Blob([JSON.stringify(CH.loja.get(), null, 1)], { type: "application/json" });
    const a = Object.assign(document.createElement("a"), {
      href: URL.createObjectURL(blob),
      download: `comerbem-${CH.hoje()}.json`,
    });
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  });

  CH.bus.on("change", async (e) => {
    if (!e.target.hasAttribute || !e.target.hasAttribute("data-importar") || !e.target.files[0]) return;
    try {
      const E = JSON.parse(await e.target.files[0].text());
      const src = E.estado || E;
      for (const l of src.lotes || []) await CH.tr.op("lote.salvar", { lote: l });
      for (const c of src.compras || []) await CH.tr.op("compras.salvar", { item: c });
      CH.ui.aviso(`${(src.lotes || []).length} itens importados.`, "ok");
    } catch (err) {
      CH.ui.aviso("Arquivo inválido: " + err.message, "erro");
    }
  });

  CH.ui.registrar("apagar", () => {
    CH.ui.folha(
      "Apagar tudo?",
      `<p>Isto apaga estoque, compras, plano e histórico ${CH.modo === "server" ? "no SQLite local" : "deste navegador"}. Os ajustes de aparência ficam.</p>
      <button class="ch-botao ch-botao--perigo ch-botao--bloco" data-acao="apagar-sim" type="button">Apagar tudo</button>`
    );
  });
  CH.ui.registrar("apagar-sim", () => {
    CH.tr.op("tudo.apagar", {});
    CH.ui.fecharFolha();
    CH.ui.aviso("Tudo apagado.", "ok");
  });
})();
