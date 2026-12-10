// Node harness for the vanilla web app (no browser available in CI).
// Loads web/js/*.js (index.html order) into a VM context with a minimal DOM stub, then runs
// one scenario and prints JSON. Usage:
//   node tests/web_harness.js parity  <input.json>   -> core.js nutrition/badge results
//   node tests/web_harness.js server  <base_url>     -> bootstrap, save goals, generate plan, render screens
//   node tests/web_harness.js core    <input.json>   -> core.js progresso / dividirCesta (Python twins)
"use strict";
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const WEB = path.resolve(__dirname, "..", "web");

function elementStub() {
  const el = {
    children: [], dataset: {}, style: { setProperty() {} }, innerHTML: "", textContent: "",
    classList: { add() {}, remove() {}, toggle() {}, contains: () => false },
    appendChild(c) { el.children.push(c); return c; }, remove() {}, setAttribute() {}, removeAttribute() {},
    addEventListener() {}, querySelector: () => null, querySelectorAll: () => [], focus() {}, click() {},
  };
  return el;
}

function makeContext() {
  const store = new Map();
  const documentStub = {
    readyState: "loading", title: "", currentScript: null, activeElement: null,
    documentElement: elementStub(),
    addEventListener() {}, querySelector: () => null, querySelectorAll: () => [],
    createElement: () => elementStub(),
  };
  const ctx = {
    console, setTimeout, clearTimeout, URL, TextEncoder, queueMicrotask, Blob: class {}, crypto: require("crypto").webcrypto,
    document: documentStub,
    localStorage: { getItem: (k) => (store.has(k) ? store.get(k) : null), setItem: (k, v) => store.set(k, String(v)), removeItem: (k) => store.delete(k) },
    location: { hash: "#/inicio" }, requestAnimationFrame: (f) => f(), scrollY: 0, scrollTo() {},
    matchMedia: () => ({ matches: false, addEventListener() {} }), addEventListener() {},
    fetch: globalThis.fetch,
  };
  ctx.window = ctx;
  ctx.globalThis = ctx;
  vm.createContext(ctx);
  const html = fs.readFileSync(path.join(WEB, "index.html"), "utf8");
  for (const m of html.matchAll(/<script src="\.\/js\/([^"]+)"><\/script>/g)) {
    vm.runInContext(fs.readFileSync(path.join(WEB, "js", m[1]), "utf8"), ctx, { filename: m[1] });
  }
  return { ctx, store };
}

async function scenarioParity(inputPath) {
  const { ctx } = makeContext();
  const input = JSON.parse(fs.readFileSync(inputPath, "utf8"));
  const C = ctx.CH.core;
  ctx.CH.dados.carregar(input.catalogo, []);
  const rec = (id) => ctx.CH.dados.receita(id), ing = (id) => ctx.CH.dados.idx.ing.get(id);
  const out = { presets: C.PRESETS_METAS, padrao: C.PRESET_PADRAO, casos: [] };
  for (const caso of input.casos) {
    const comps = C.componentesRefeicao(rec(caso.receita));
    const nut = C.nutricaoRefeicao(comps, rec, ing);
    const peso = C.pesoRefeicao(comps, rec, ing);
    out.casos.push({ receita: caso.receita, componentes: comps, nutricao: nut, peso,
      selos: C.selosNutricionais(nut, caso.metas, caso.refeicoes_por_dia, caso.limites_100g || null, peso).map((s) => s.codigo),
      restricoes: C.metasParaRestricoes(caso.metas) });
  }
  out.campos = ctx.CH.nutri.deCampos({ kcal_min: "1.100", kcal_max: "1600", proteina_min: "60,5", proteina_planejar: true,
    sodio_max: "1500", sodio_planejar: false, acucar_max: "" });
  out.validacao = [C.validarMetas({ kcal: { min: 2000, max: 1000 } }), C.validarMetas({ xyz: { min: 1 } }), C.validarMetas({ sodio: { max: -1 } })];
  return out;
}

async function scenarioServer(base) {
  const { ctx, store } = makeContext();
  const CH = ctx.CH;
  ctx.fetch = (url, opts) => fetch(new URL(url, base + "/"), opts);   // relative api/* -> test server
  const avisos = [];
  const boot = await (await fetch(base + "/api/bootstrap")).json();
  CH.dados.carregar(boot.catalogo, boot.ofertas);
  CH.ap.framework = "lumen";
  CH.tr = CH.transporte.servidor(boot.estado);
  if (boot.capacidades && CH.tr.nome === "servidor") Object.assign(CH.tr.capacidades, boot.capacidades);
  await CH.tr.iniciar();
  CH.ui.aviso = (msg, tipo) => avisos.push({ msg, tipo });
  CH.ui.render = () => {};

  const render = (tela, framework) => { CH.ap.framework = framework || "lumen"; return CH.telas[tela].render(); };
  const out = { avisos, html: {} };
  out.html.metas_sem_metas = render("metas");
  out.html.inicio_sem_plano = render("inicio");

  // user saves goals (high protein preset, with sodium also used in planning)
  const metas = JSON.parse(JSON.stringify(CH.core.PRESETS_METAS.mais_proteina));
  await CH.tr.op("config.salvar", { chave: "metas", valor: metas });
  await CH.planejarSemana();
  out.plano = CH.loja.get().plano;
  out.config = CH.loja.get().config;
  out.html.plano = render("plano");
  out.html.inicio_lumen = render("inicio", "lumen");
  out.html.inicio_neue = render("inicio", "neue");
  out.html.metas = render("metas");
  CH.nutri.alternarTodos();
  out.html.metas_todos = render("metas");
  CH.nutri.alternarTodos();
  out.progresso = CH.nutri.progressoSemana();
  out.pendentes = CH.tr.status().pendentes;
  out.local_storage_keys = [...store.keys()];

  // a goal that the catalog cannot meet in a plan -> plan shows the unmet-goals banner
  await CH.tr.op("config.salvar", { chave: "metas", valor: { ...metas, sodio: { max: 900, planejar: true } } });
  await CH.planejarSemana();
  out.plano_inviavel = CH.loja.get().plano;
  out.html.plano_inviavel = render("plano");
  // shopping list split between markets through the server (comerbem/stores.py)
  for (const [id, q] of [["arroz_branco", 5000], ["feijao_carioca", 2000], ["tomate", 1000], ["banana_prata", 12]]) {
    await CH.tr.op("compras.salvar", { item: { id: "split-" + id, ingrediente_id: id, descricao: CH.dados.nomeIng(id), quantidade: q,
      unidade: CH.dados.ing(id).unidade_base, origem: "manual" } });
  }
  await CH.tr.op("compras.salvar", { item: { id: "split-livre", ingrediente_id: null, descricao: "presente da vó", quantidade: null, unidade: null, origem: "manual" } });
  out.html.compras_antes = render("compras");
  CH.compras.divisao.maxLojas = "2";
  await CH.compras.dividir();
  out.divisao = CH.compras.divisao.resultado;
  out.cesta_divisao = CH.compras.cestaDaLista();
  out.html.compras_divisao = render("compras");
  // cooking consumes a variant lot: "Patinho moído" counts as carne moída (planejar_como)
  await CH.tr.op("lote.salvar", { lote: { id: "lote-patinho", ingrediente_id: "patinho_moido", descricao: "Patinho moído", quantidade: 1000,
    local: "geladeira", validade: CH.hoje(), validade_origem: "rotulo", data_compra: CH.hoje(), origem: "manual" } });
  {
    let confirmar = null;
    const reg = CH.ui.registrar, folha = CH.ui.folha, $ = CH.$;
    CH.ui.registrar = (n, fn) => { if (n === "confirmar-cozinhar") confirmar = fn; else reg(n, fn); };
    CH.ui.folha = (titulo, html) => { out.html.cozinhar = html; };
    CH.$ = (sel) => (sel === "#ch-sobras" ? { value: "0" } : $(sel));
    try {
      CH.cozinhar("carne_moida_refogada_com_batata");
      confirmar();
    } finally {
      CH.ui.registrar = reg; CH.ui.folha = folha; CH.$ = $;
    }
    out.lote_patinho = CH.loja.get().lotes.find((l) => l.id === "lote-patinho");
  }
  // health-profile config (as written by `comerbem saude aplicar`): per-100 g badges + banner
  await CH.tr.op("config.salvar", { chave: "selos_100g", valor: { sodio: 300 } });
  await CH.tr.op("config.salvar", { chave: "perfil_saude", valor: { id: "teste", nome: "Perfil de teste", autoridade: "Autoridade X", verificado: false } });
  out.html.metas_perfil = render("metas");
  for (let i = 0; i < 100 && CH.tr.status().pendentes; i++) await new Promise((r) => setTimeout(r, 50));   // drain ops
  out.pendentes_final = CH.tr.status().pendentes;
  return out;
}

// Pure core.js functions with a Python twin: gamification (progresso) and the store split (dividirCesta).
async function scenarioCore(inputPath) {
  const { ctx } = makeContext();
  const input = JSON.parse(fs.readFileSync(inputPath, "utf8"));
  const C = ctx.CH.core;
  const out = { progresso: (input.progresso || []).map((c) => C.progresso(c.estado, c.hoje, c.opcoes || {})) };
  if (input.catalogo) {
    ctx.CH.dados.carregar(input.catalogo, input.ofertas || []);
    const D = ctx.CH.dados;
    const aux = { ing: (id) => D.ing(id), categoria: (id) => D.categoria(id), paraBase: (q, u, id) => D.paraBase(q, u, id) };
    out.dividir = (input.dividir || []).map((c) => {
      try { return C.dividirCesta(c.itens, D.ofertas(), aux, c.max_lojas, c.custo_viagem); } catch (e) { return { erro: e.message }; }
    });
  }
  return out;
}

// The JS reference on the v1 golden fixtures (the same files the Python tests check): dates, codes,
// FNV-1a / 3-way merge, the operations contract (CH.loja.aplicarOp) and the greedy FEFO planner.
async function scenarioGolden(dir) {
  const { ctx } = makeContext();
  const C = ctx.CH.core;
  const ler = (n) => JSON.parse(fs.readFileSync(path.join(dir, n), "utf8"));
  const D = ler("golden_datas.json"), K = ler("golden_codigos.json"), S = ler("golden_sync.json");
  const O = ler("golden_operacoes.json"), P = ler("golden_planner.json");
  const out = {};
  out.datas = D.casos.map((c) => { const r = C.extrairDatas(c.texto, D.hoje); return { id: c.id, validade: r.validade, fabricacao: r.fabricacao, pesagem: r.pesagem, confianca: r.confianca }; });
  out.votacao = D.votacao.map((c) => { const r = C.votarDatas(c.leituras); return { id: c.id, validade: r.validade, confianca: r.confianca, conflito: r.conflito }; });
  out.ean = K.ean.map((c) => C.eanValido(c.codigo));
  out.balanca = K.balanca.map((c) => C.parseEtiquetaBalanca(c.codigo));
  out.nfce = K.nfce.map((c) => C.chaveNfce(c.chave));
  out.balanca_texto = K.balanca_texto.map((c) => ({ ...C.lerBalancaTexto(c.texto), gtins: C.gtinsDoTexto(c.texto) }));
  out.fnv1a = S.vetores.map((v) => C.fnv1a(v.texto));
  out.sync = S.casos.map((c) => C.mesclar3vias(c.local, c.remoto, c.base, S.campos));
  const E = ctx.CH.loja.vazio();
  for (const op of O.ops) ctx.CH.loja.aplicarOp(E, op);
  out.ops = E;
  out.erros = [];
  for (const [args, base] of [[{ id: "nao-existe", quantidade: 1, tipo: "consumo" }, []], [{ id: "L1", quantidade: 1, tipo: "descarte" }, [O.ops[0]]]]) {
    const E2 = ctx.CH.loja.vazio();
    for (const op of base) ctx.CH.loja.aplicarOp(E2, op);
    try { ctx.CH.loja.aplicarOp(E2, { id: "x", op: "lote.baixar", t: "2026-11-10T01:15:00.000Z", args }); out.erros.push(null); }
    catch (e) { out.erros.push(e.message); }
  }
  const lotes = P.lotes.map((l) => ({ ...l, validade_efetiva: C.validadeEfetiva(l, P.ingredientes[l.ingrediente]) }));
  out.planner = { validade_efetiva: Object.fromEntries(lotes.map((l) => [l.id, l.validade_efetiva])),
    resultado: C.planejarGuloso(lotes, P.receitas, P.slots) };
  return out;
}

// Browser data saved under the pre-rename key (comerhoje:v3:...) must load and be copied forward.
async function scenarioMigration() {
  const { ctx, store } = makeContext();
  const estado = { ...ctx.CH.loja.vazio(), config: { pessoas: 3, metas: { proteina: { min: 70 } } } };
  store.set("comerhoje:v3:local:estado", JSON.stringify(estado));
  store.set("comerhoje:aparencia", JSON.stringify({ framework: "neue" }));
  ctx.CH.tr = ctx.CH.transporte.local();
  await ctx.CH.tr.iniciar();
  ctx.CH.ap.aplicar = () => {};
  ctx.CH.ap.carregar({});
  return { config: ctx.CH.loja.get().config, framework: ctx.CH.ap.framework,
    novo: store.get("comerbem:v3:local:estado") || null, antigo_mantido: store.has("comerhoje:v3:local:estado") };
}

(async () => {
  const [mode, arg] = process.argv.slice(2);
  const result = mode === "parity" ? await scenarioParity(arg) : mode === "migration" ? await scenarioMigration()
    : mode === "core" ? await scenarioCore(arg) : mode === "golden" ? await scenarioGolden(arg) : await scenarioServer(arg);
  process.stdout.write(JSON.stringify(result));
})().catch((e) => {
  console.error(e && e.stack ? e.stack : e);
  process.exit(1);
});
