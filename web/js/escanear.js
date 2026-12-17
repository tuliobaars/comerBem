// escanear.js: classical offline label, scale-tag & barcode scanner screen (CH.telas.escanear).
// Supports Lumen & Neue styles, file upload + synthetic sample buttons, EXIF privacy badge,
// interactive drag-to-mark ROI rectangle on <canvas>, classical-CV step trace, one-click
// "Salvar no Estoque" (lote.salvar), and live "Cozinhar com este lote (Moderno + Atlas)" cards.
// Strict CSP: zero inline event attributes, zero inline scripts, zero external URLs.
"use strict";
(() => {
  const I = (n, c) => CH.icone(n, c);
  const MODOS = [
    ["rotulo", "Rótulo"],
    ["balanca", "Balança"],
    ["exemplo", "Exemplo sintético"],
  ];

  let S = novo("rotulo");
  let amostrasServidor = null;

  function novo(modo) {
    return {
      modo,
      fase: "inicio",
      foto: null,
      roi: null,
      passos: [],
      cvPassos: [],
      leitura: null,
      produto: {},
      balanca: null,
      texto: "",
      receitas: [],
      atlas: [],
    };
  }

  const redesenhar = () => {
    if (CH.ui.tela === "escanear") CH.ui.render();
  };

  function passo(id, texto, estado = "andando") {
    const p = S.passos.find((x) => x.id === id);
    if (p) Object.assign(p, { texto, estado });
    else S.passos.push({ id, texto, estado });
    redesenhar();
  }

  function resumoPrivacidade(meta) {
    if (!meta) return "Processamento 100% no aparelho: nenhum metadado enviado.";
    const itens = [
      meta.gps && "localização (GPS)",
      meta.aparelho && "modelo do aparelho",
      meta.data && "data e hora",
    ].filter(Boolean);
    if (itens.length) return `EXIF detectado e removido (${itens.join(", ")}) antes da leitura.`;
    return meta.exif
      ? "Cabeçalho EXIF limpo localmente (sem GPS ou aparelho)."
      : "Imagem sem metadados EXIF sensíveis; leitura 100% local.";
  }

  function receitasLocaisParaIngrediente(ingId) {
    if (!ingId || !CH.dados || !CH.dados.D || !CH.dados.D.receitas) return [];
    const target = CH.dados.ing(ingId).planejar_como || ingId;
    const out = [];
    for (const r of CH.dados.D.receitas) {
      const tem = (r.ingredientes || []).some((l) => {
        const g = CH.dados.ing(l.ingrediente_id);
        return l.ingrediente_id === ingId || (g && g.planejar_como === target);
      });
      if (tem) {
        out.push({
          receita_id: r.id,
          nome: r.nome,
          tipo: r.tipo,
          servings: r.porcoes,
          coverage: 1.0,
        });
      }
      if (out.length >= 4) break;
    }
    return out;
  }

  async function executarLeitura(fonte, roi = null) {
    S.fase = "lendo";
    S.passos = [];
    const m = fonte.meta || {};
    const removidos = [m.gps && "GPS", m.aparelho && "aparelho", m.data && "data/hora"].filter(Boolean);
    passo(
      "privacidade",
      removidos.length
        ? `EXIF removido localmente: ${removidos.join(", ")}`
        : "Privacidade garantida: cópia limpa sem metadados",
      "ok"
    );
    passo("visao", roi ? "Lendo região marcada (ROI)…" : "Executando leitura clássica (barras + datas)…");

    try {
      const res = await CH.foto.escanear(fonte, {
        modo: S.modo === "balanca" ? "balanca" : "rotulo",
        hoje: CH.hoje(),
        roi,
        progresso: (msg) => passo("visao", msg),
      });

      S.leitura = {
        validade: res.validade || null,
        fabricacao: res.fabricacao || null,
        pesagem: res.pesagem || null,
        confianca: res.confianca || 0,
        conflito: !!res.conflito,
        trecho: res.trecho || null,
        alternativas: res.alternativas || [],
      };
      S.texto = res.texto || "";
      S.cvPassos = res.passos || [];
      S.balanca = res.balanca || null;
      S.produto = {};

      if (res.gtin) {
        S.produto.gtin = res.gtin;
        const bal = res.balanca || CH.core.parseEtiquetaBalanca(res.gtin);
        if (bal) {
          S.balanca = { ...(S.balanca || {}), ...bal };
          if (bal.preco_total != null) S.produto.preco_total = bal.preco_total;
          if (bal.peso_kg != null) S.produto.quantidade = Math.round(bal.peso_kg * 1000);
          passo("barras", `Etiqueta de balança ${res.gtin}${bal.preco_total != null ? ` · ${CH.fmt.brl(bal.preco_total)}` : ""}`, "ok");
        } else {
          passo("barras", `Código de barras ${res.gtin}`, "ok");
        }
      } else {
        passo("barras", "Nenhum código EAN/UPC detectado (seguindo pelo texto)", "pulado");
      }

      if (res.balanca) {
        if (res.balanca.total != null && S.produto.preco_total == null) S.produto.preco_total = res.balanca.total;
        if (res.balanca.peso_kg != null && S.produto.quantidade == null) S.produto.quantidade = Math.round(res.balanca.peso_kg * 1000);
      }

      if (res.produto_sugerido && res.produto_sugerido.ingrediente_id) {
        S.produto.ingrediente_id = res.produto_sugerido.ingrediente_id;
        S.produto.descricao = res.produto_sugerido.descricao || res.produto_sugerido.nome;
        S.produto.via = res.produto_sugerido.via || "rótulo";
      }

      if (res.validade) {
        passo(
          "visao",
          `Validade ${CH.fmt.data(res.validade)} (${Math.round((res.confianca || 0) * 100)}% confiança)`,
          (res.confianca || 0) >= 0.8 && !res.conflito ? "ok" : "aviso"
        );
      } else {
        passo("visao", "Data não confirmada automaticamente: marque a área no canvas ou digite", "aviso");
      }

      S.receitas = (res.receitas_sugeridas && res.receitas_sugeridas.length)
        ? res.receitas_sugeridas
        : receitasLocaisParaIngrediente(S.produto.ingrediente_id);
      S.atlas = res.atlas_sugestoes || [];
      S.fase = "confirmar";
      redesenhar();
    } catch (err) {
      console.error(err);
      S.fase = "confirmar";
      passo("erro", "Falha na leitura: " + ((err && err.message) || err), "falhou");
    }
  }

  async function aoEscolherArquivo(arquivo) {
    if (!arquivo) return;
    S = { ...novo(S.modo), fase: "lendo" };
    redesenhar();
    try {
      const f = await CH.foto.abrir(arquivo);
      S.foto = { ...f, url: URL.createObjectURL(arquivo) };
      await executarLeitura(f, null);
    } catch (e) {
      console.error(e);
      S.fase = "confirmar";
      passo("erro", "Não foi possível abrir a imagem.", "falhou");
    }
  }

  async function carregarAmostraSintetica(sampleId) {
    S = { ...novo(S.modo), fase: "lendo" };
    redesenhar();
    const caps = (CH.tr && CH.tr.capacidades) || {};
    if (caps.servidor && caps.visao_classica) {
      try {
        const resp = await fetch(`api/vision/samples?id=${encodeURIComponent(sampleId)}`);
        if (resp.ok) {
          const data = await resp.json();
          const amostra = data.sample || data;
          if (amostra && amostra.base64) {
            const bytes = Uint8Array.from(atob(amostra.base64), (c) => c.charCodeAt(0));
            const blob = new Blob([bytes], { type: amostra.mime || "image/png" });
            const f = await CH.foto.abrir(blob);
            S.foto = { ...f, url: URL.createObjectURL(blob), nome: sampleId + "." + (amostra.formato || "png") };
            await executarLeitura(f, null);
            return;
          }
        }
      } catch (e) { /* fallback offline */ }
    }
    const ex = CH.foto.exemplosOffline().find((x) => x.id === sampleId) || CH.foto.exemplosOffline()[0];
    const f = await CH.foto.gerarExemploCanvas(ex);
    S.foto = f;
    await executarLeitura(f, null);
  }

  async function garantirListaAmostras() {
    if (amostrasServidor !== null) return;
    const caps = (CH.tr && CH.tr.capacidades) || {};
    if (caps.servidor && caps.visao_classica) {
      try {
        const r = await fetch("api/vision/samples");
        if (r.ok) {
          const data = await r.json();
          amostrasServidor = data.samples || [];
          redesenhar();
          return;
        }
      } catch (e) { /* ignore */ }
    }
    amostrasServidor = CH.foto.exemplosOffline();
    redesenhar();
  }

  // ---------- Canvas preview + drag-to-mark ROI ----------
  function desenharCanvas() {
    const canvas = CH.$("#ch-scan-canvas");
    if (!canvas || !S.foto || !S.foto.img) return;
    const img = S.foto.img;
    const maxW = 640;
    const scale = Math.min(1, maxW / (img.width || 1));
    canvas.width = Math.max(1, Math.round((img.width || 1) * scale));
    canvas.height = Math.max(1, Math.round((img.height || 1) * scale));
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    ctx.drawImage(img, 0, 0, canvas.width, canvas.height);

    if (S.roi) {
      const rx = S.roi.x * canvas.width;
      const ry = S.roi.y * canvas.height;
      const rw = S.roi.w * canvas.width;
      const rh = S.roi.h * canvas.height;
      ctx.save();
      ctx.fillStyle = "rgba(16, 185, 129, 0.16)";
      ctx.fillRect(rx, ry, rw, rh);
      ctx.strokeStyle = "#059669";
      ctx.lineWidth = 2.5;
      ctx.strokeRect(rx, ry, rw, rh);
      ctx.restore();
    }
  }

  function ligarCanvasRoi() {
    const canvas = CH.$("#ch-scan-canvas");
    if (!canvas || canvas.dataset.roiLigado) return;
    canvas.dataset.roiLigado = "1";
    let inicio = null;
    const ponto = (e) => {
      const rect = canvas.getBoundingClientRect();
      return {
        x: Math.min(1, Math.max(0, (e.clientX - rect.left) / Math.max(1, rect.width))),
        y: Math.min(1, Math.max(0, (e.clientY - rect.top) / Math.max(1, rect.height))),
      };
    };
    canvas.addEventListener("pointerdown", (e) => {
      inicio = ponto(e);
      if (canvas.setPointerCapture) {
        try { canvas.setPointerCapture(e.pointerId); } catch (err) { /* ignore */ }
      }
    });
    canvas.addEventListener("pointermove", (e) => {
      if (!inicio) return;
      const p = ponto(e);
      S.roi = {
        x: Math.min(inicio.x, p.x),
        y: Math.min(inicio.y, p.y),
        w: Math.max(0.03, Math.abs(p.x - inicio.x)),
        h: Math.max(0.03, Math.abs(p.y - inicio.y)),
      };
      desenharCanvas();
    });
    canvas.addEventListener("pointerup", () => {
      if (!inicio) return;
      inicio = null;
      desenharCanvas();
      const btn = CH.$("[data-acao='ler-roi']");
      if (btn) btn.disabled = !S.roi;
    });
  }

  // ---------- Rendering ----------
  function renderPassos() {
    const lista = S.passos
      .map((p) => {
        const ic = { ok: "circle-check", falhou: "circle-x", pulado: "circle-minus", aviso: "circle-alert", andando: "loader" }[p.estado] || "circle";
        return `<li class="ch-passo ch-passo--${p.estado}">${I(ic, p.estado === "andando" ? "ch-gira" : "")}<span>${CH.esc(p.texto)}</span></li>`;
      })
      .join("");
    const detalhes = S.cvPassos.length
      ? `<details class="ch-scan-trace"><summary>Rastreio clássico (${S.cvPassos.length} passos)</summary>
          <ul class="ch-lista ch-lista--simples">${S.cvPassos
            .map(
              (c) =>
                `<li><span class="ch-mono">${CH.esc(c.etapa || "")}</span><span class="ch-suave">${
                  c.validade
                    ? `${CH.fmt.data(c.validade)} (${Math.round((c.confianca || 0) * 100)}%)`
                    : c.codigos && c.codigos.length
                    ? `GTIN ${CH.esc(c.codigos.join(", "))}`
                    : `${c.linhas || 0} linhas`
                }</span></li>`
            )
            .join("")}</ul></details>`
      : "";
    return `<ol class="ch-passos" aria-live="polite">${lista}</ol>${detalhes}`;
  }

  function renderReceitas(ingId) {
    const recs = S.receitas && S.receitas.length ? S.receitas : receitasLocaisParaIngrediente(ingId);
    const atlas = S.atlas || [];
    if (!recs.length && !atlas.length) return "";
    return `<section class="ch-cartao ch-scan-receitas">
      <header class="ch-cartao-topo"><h2 class="ch-sobrancelha">${I("utensils")} Cozinhar com este lote (Moderno + Atlas)</h2></header>
      ${recs.length
        ? `<h3 class="ch-sobrancelha">Receitas modernas</h3><div class="ch-scan-cards">${recs
            .map(
              (r) => `<article class="ch-scan-rcard">
                <b>${CH.esc(r.nome)}</b>
                <small class="ch-suave">${r.servings || 2} porções${r.cost_per_serving != null ? ` · ${CH.fmt.brl(r.cost_per_serving)}/porção` : ""}${r.coverage != null ? ` · ${Math.round(r.coverage * 100)}% cobertura` : ""}</small>
                <a class="ch-link" href="#/plano">Ver no plano ${I("chevron-right")}</a>
              </article>`
            )
            .join("")}</div>`
        : ""}
      ${atlas.length
        ? `<h3 class="ch-sobrancelha">Atlas histórico (culina-atlas)</h3><div class="ch-scan-cards">${atlas
            .map(
              (a) => `<article class="ch-scan-rcard">
                <b>${CH.esc(a.name || a.nome || a.dish_id || "")}</b>
                <small class="ch-suave">${CH.esc(a.epoch_name || a.epoch_id || "")}${a.pin_name ? ` · ${CH.esc(a.pin_name)}` : ""}</small>
                <a class="ch-link" href="#/atlas">Explorar no Atlas ${I("chevron-right")}</a>
              </article>`
            )
            .join("")}</div>`
        : ""}
    </section>`;
  }

  function renderFormulario() {
    const p = S.produto;
    const r = S.leitura || {};
    const g = p.ingrediente_id ? CH.dados.ing(p.ingrediente_id) : null;
    const conf = r.confianca || 0;
    const faixa = !r.validade ? "sem" : conf >= 0.8 && !r.conflito ? "ok" : "urgente";
    const unidade = p.unidade && g && CH.dados.unidadesPara(g.id).includes(p.unidade) ? p.unidade : g ? g.unidade_base : "g";
    const alternativas = (r.alternativas || []).filter(Boolean);

    return `<div class="ch-scan-grade">
      ${S.foto ? `<section class="ch-cartao ch-scan-visao">
        <header class="ch-cartao-topo"><h2 class="ch-sobrancelha">Imagem &amp; Região (ROI)</h2>
          <span class="ch-chip ch-chip--ok">${I("shield-check")} Sem EXIF/GPS</span></header>
        <div class="ch-scan-canvas-wrap"><canvas id="ch-scan-canvas" class="ch-scan-canvas" aria-label="Prévia da etiqueta: arraste para marcar a data"></canvas></div>
        <p class="ch-ajuda">Arraste um retângulo sobre a validade para refazer a leitura só naquela região.</p>
        <div class="ch-botoes">
          <button class="ch-botao ch-botao--pequeno" data-acao="ler-roi" type="button" ${S.roi ? "" : "disabled"}>${I("scan-line")} Ler área marcada</button>
          <button class="ch-botao ch-botao--pequeno ch-botao--fantasma" data-acao="limpar-roi" type="button" ${S.roi ? "" : "disabled"}>Limpar marcação</button>
        </div>
      </section>` : ""}

      <form class="ch-cartao ch-form ch-confirmar" data-form="scan">
        <header class="ch-cartao-topo"><h2 class="ch-sobrancelha">Conferir lote</h2>
          ${p.gtin ? `<span class="ch-chip ch-chip--sem ch-mono">${CH.esc(p.gtin)}</span>` : ""}</header>
        <label class="ch-campo ch-autocompletar">
          <span class="ch-rotulo">Produto ${p.via ? `<small class="ch-suave">· via ${CH.esc(p.via)}</small>` : ""}</span>
          <input class="ch-entrada" name="item" value="${CH.esc(g ? g.nome : "")}" placeholder="ex.: molho de tomate, panceta…" autocomplete="off" ${g ? "" : "autofocus"}>
          <input type="hidden" name="ingrediente_id" value="${CH.esc(p.ingrediente_id || "")}">
          <div class="ch-sugestoes" role="listbox" hidden></div>
        </label>
        <div class="ch-linha">
          <label class="ch-campo"><span class="ch-rotulo">Quantidade</span>
            <input class="ch-entrada" name="quantidade" inputmode="decimal" value="${p.quantidade != null ? CH.esc(CH.fmt.enxuto(p.quantidade)) : "500"}"></label>
          <label class="ch-campo"><span class="ch-rotulo">Unidade</span>
            <select class="ch-entrada" name="unidade">${(g ? CH.dados.unidadesPara(g.id) : ["g", "kg", "ml", "l", "un"]).map((u) => `<option ${u === unidade ? "selected" : ""}>${u}</option>`).join("")}</select></label>
        </div>
        <label class="ch-campo">
          <span class="ch-rotulo">Validade ${r.validade ? CH.ui.chip(faixa, conf >= 0.8 && !r.conflito ? "lida no rótulo" : "confira") : ""}</span>
          <input class="ch-entrada ch-entrada--data" name="validade" type="date" value="${r.validade || ""}" ${r.validade ? "" : "autofocus"}>
          ${r.trecho ? `<span class="ch-ajuda">trecho: <span class="ch-mono">${CH.esc(r.trecho)}</span></span>` : ""}
          ${alternativas.length ? `<span class="ch-ajuda">Alternativas: ${alternativas.map((d) => `<button class="ch-chip ch-chip--acento" type="button" data-acao="usar-data" data-data="${d}">${CH.fmt.data(d)}</button>`).join(" ")}</span>` : ""}
          ${r.fabricacao ? `<span class="ch-ajuda">fabricação: ${CH.fmt.data(r.fabricacao)}</span>` : ""}
        </label>
        <div class="ch-campo"><span class="ch-rotulo">Local</span>
          ${CH.ui.seg("scan-local", [["geladeira", "Geladeira"], ["freezer", "Freezer"], ["despensa", "Despensa"], ["fruteira", "Fruteira"]], p.local || (g && g.armazenamento) || "geladeira", "Local")}
          <input type="hidden" name="local" value="${p.local || (g && g.armazenamento) || "geladeira"}">
        </div>
        <div class="ch-linha">
          <label class="ch-campo"><span class="ch-rotulo">Preço (R$)</span>
            <input class="ch-entrada" name="preco" inputmode="decimal" value="${p.preco_total != null ? CH.fmt.num(p.preco_total, 2) : ""}"></label>
          <label class="ch-check ch-check--campo"><input type="checkbox" name="aberto"><span>Já está aberto</span></label>
        </div>
        <div class="ch-botoes">
          <button class="ch-botao ch-botao--primario ch-botao--grande" type="submit">${I("check")} Salvar no Estoque</button>
          <button class="ch-botao ch-botao--fantasma" data-acao="scan-cancelar" type="button">Descartar</button>
        </div>
      </form>
    </div>
    ${renderReceitas(p.ingrediente_id)}`;
  }

  function renderExemplos() {
    const lista = amostrasServidor || CH.foto.exemplosOffline();
    return `<div class="ch-scan-exemplos">
      <p class="ch-suave">Teste a leitura clássica sem sair do dispositivo com etiquetas sintéticas (balança, pontilhado, rotação):</p>
      <div class="ch-botoes">${lista
        .slice(0, 8)
        .map(
          (a) =>
            `<button class="ch-botao ch-botao--pequeno" data-acao="amostra-scan" data-sample="${CH.esc(a.id)}" type="button">${I("scan-line")} ${CH.esc(a.titulo || a.id)}</button>`
        )
        .join("")}</div>
    </div>`;
  }

  CH.telas.escanear = {
    titulo: "Escanear",
    render() {
      const lumen = CH.ap.framework === "lumen";
      const captura = `<div class="ch-captura${S.fase !== "inicio" ? " ch-captura--compacta" : ""}">
        <label class="ch-botao ch-botao--primario ch-botao--grande">${I("camera")} ${S.fase === "inicio" ? "Tirar foto" : "Outra foto"}<input type="file" accept="image/*" capture="environment" data-foto hidden></label>
        <label class="ch-botao ch-botao--fantasma ch-botao--grande">${I("image")} Galeria<input type="file" accept="image/*" data-foto hidden></label>
      </div>`;

      const privBadge = `<p class="ch-nota ch-scan-privacidade">${I("shield-check")} <span>${CH.esc(resumoPrivacidade(S.foto && S.foto.meta))}</span></p>`;

      let corpo = "";
      if (S.fase === "inicio") {
        const ajuda = {
          rotulo: "Fotografe a embalagem com a validade visível. Limpeza EXIF + leitura clássica offline.",
          balanca: "Fotografe a etiqueta térmica da balança (código EAN-13 prefixo 2, peso, total e validade).",
          exemplo: "Selecione um rótulo ou etiqueta sintética para validar o leitor 100% offline.",
        }[S.modo];
        corpo = `<p class="ch-lede ch-lede--pequena">${ajuda}</p>${S.modo === "exemplo" ? renderExemplos() : captura}${privBadge}`;
      } else {
        corpo = `${renderPassos()}${S.fase === "lendo" ? "" : renderFormulario()}${S.fase === "lendo" ? "" : captura}`;
      }

      const topo = lumen && S.fase === "inicio"
        ? `<section class="ch-hero ch-hero--pequeno"><p class="ch-sobrancelha">Visão clássica offline</p><h1 class="ch-display ch-display--m">Escaneie, <span class="ch-grad">confira, salve.</span></h1></section>`
        : `<header class="ch-tela-topo"><div><p class="ch-sobrancelha">Escanear</p><h1 class="ch-titulo">${{ rotulo: "Validade do rótulo", balanca: "Etiqueta de balança", exemplo: "Exemplos sintéticos" }[S.modo]}</h1></div></header>`;

      return `${topo}${CH.ui.seg("scan-modo", MODOS, S.modo, "Modo de leitura")}<div class="ch-cartao ch-cartao--scan">${corpo}</div>`;
    },
    depois() {
      if (S.modo === "exemplo" && amostrasServidor === null) garantirListaAmostras();
      if (S.fase === "confirmar" && S.foto) {
        desenharCanvas();
        ligarCanvasRoi();
      }
    },
  };

  // ---------- Events ----------
  CH.bus.on("change", (e) => {
    if (e.target && e.target.hasAttribute && e.target.hasAttribute("data-foto") && e.target.files && e.target.files[0]) {
      aoEscolherArquivo(e.target.files[0]);
    }
  });

  CH.bus.on("seg", ({ nome, valor, el }) => {
    if (nome === "scan-modo") {
      S = novo(valor);
      redesenhar();
    } else if (nome === "scan-local") {
      const f = el.closest("form");
      if (f) {
        f.local.value = valor;
        CH.$$("[data-nome='scan-local']", f).forEach((b) => b.setAttribute("aria-checked", b.dataset.valor === valor));
        S.produto.local = valor;
      }
    }
  });

  CH.ui.registrar("amostra-scan", (el) => carregarAmostraSintetica(el.dataset.sample));
  CH.ui.registrar("scan-cancelar", () => { S = novo(S.modo); redesenhar(); });
  CH.ui.registrar("usar-data", (el) => {
    const f = el.closest("form");
    if (f && f.validade) f.validade.value = el.dataset.data;
  });
  CH.ui.registrar("ler-roi", () => {
    if (S.foto && S.roi) executarLeitura(S.foto, S.roi);
  });
  CH.ui.registrar("limpar-roi", () => {
    S.roi = null;
    desenharCanvas();
    const btn = CH.$("[data-acao='ler-roi']");
    if (btn) btn.disabled = true;
  });

  CH.bus.on("submit", (e) => {
    const f = e.target;
    if (!f || !f.dataset || f.dataset.form !== "scan") return;
    let ingId = f.ingrediente_id.value;
    if (!ingId && f.item.value) {
      const m = CH.dados.casar(f.item.value);
      if (m[0] && m[0].escore >= 0.6) ingId = m[0].id;
    }
    if (!ingId) return CH.ui.aviso("Escolha o produto na lista.", "erro");

    const q = CH.parseNum(f.quantidade.value) || 1;
    let base;
    try {
      base = CH.dados.paraBase(q, f.unidade.value, ingId);
    } catch (err) {
      return CH.ui.aviso(err.message, "erro");
    }

    const lote = {
      id: CH.uuid(),
      ingrediente_id: ingId,
      descricao: S.produto.descricao || CH.dados.nomeIng(ingId),
      quantidade: base,
      local: f.local.value,
      validade: f.validade.value || null,
      validade_origem: f.validade.value ? (S.leitura && S.leitura.validade === f.validade.value ? "rotulo" : "usuario") : "estimada",
      data_compra: CH.hoje(),
      aberto_em: f.aberto && f.aberto.checked ? CH.hoje() : null,
      preco_total: CH.parseNum(f.preco.value),
      gtin: S.produto.gtin || null,
      origem: S.modo === "balanca" ? "scan_balanca" : "scan_rotulo",
    };

    CH.tr.op("lote.salvar", { lote });
    if (S.produto.gtin) {
      CH.tr.op("produto.salvar", {
        gtin: S.produto.gtin,
        ingrediente_id: ingId,
        descricao: lote.descricao,
        qtd_embalagem: base,
      });
    }
    CH.ui.aviso(
      `${CH.esc(CH.dados.nomeIng(ingId))} salvo${lote.validade ? `: vale até ${CH.fmt.data(lote.validade)}` : ""}.`,
      "ok"
    );
    S = novo(S.modo);
    redesenhar();
  });
})();
