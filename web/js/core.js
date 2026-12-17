// core.js: pure offline domain logic (dates, barcodes, units, FEFO planner, 3-way merge, pack/unit pricing).
// Zero DOM, zero network. Exact parity with comerbem/*.py.
"use strict";
(function (raiz) {
  const DIA_MS = 86400000;
  const iso = (d) => d.toISOString().slice(0, 10);
  const dataUTC = (a, m, d) => {
    const x = new Date(Date.UTC(a, m - 1, d));
    return (x.getUTCFullYear() === a && x.getUTCMonth() === m - 1 && x.getUTCDate() === d) ? x : null;
  };
  const ultimoDiaMes = (a, m) => (m >= 1 && m <= 12 ? new Date(Date.UTC(a, m, 0)) : null);
  const diasEntre = (de, ate) => Math.round((ate - de) / DIA_MS);
  const parseISO = (s) => { const [a, m, d] = String(s).slice(0, 10).split("-").map(Number); return dataUTC(a, m, d); };
  const somarDias = (s, n) => iso(new Date(parseISO(s).getTime() + n * DIA_MS));

  // ---------- 1. text ----------
  const semAcentos = (s) => String(s).normalize("NFD").replace(/[\u0300-\u036f]/g, "");
  const normalizarTermo = (s) => semAcentos(s).toLowerCase().replace(/[^a-z0-9]+/g, " ").trim();
  // for matching: without Portuguese particles (receipts write "MOLHO TOMATE" for "molho de tomate")
  const semParticulas = (s) => (" " + s + " ").replace(/ (de|da|do|das|dos|d|com|em|e|a|o|para) /g, " ").replace(/ (de|da|do|das|dos|d|com|em|e|a|o|para) /g, " ").replace(/ +/g, " ").trim();

  function normalizarOcr(txt) {
    let s = semAcentos(String(txt).replace(/[\uff0c]/g, ",").replace(/[\uff0e]/g, ".").replace(/[\uff1a]/g, ":").replace(/[\uff0f]/g, "/")).toUpperCase();
    s = s.replace(/\bVAL\s*[JIL1|/\\]?\s*LOTE/g, "VAL/LOTE");            // "VALJLOTE" (dot-matrix label, leite)
    s = s.replace(/(\d)\s*['´`\\|]\s*(?=\d)/g, "$1/");                 // 19/01'2027 (cut-stroke label, panceta)
    s = s.replace(/(?<=\d)O(?=\d)/g, "0").replace(/(?<=\d)[IL](?=\d)/g, "1");
    return s;
  }

  // ---------- 2. dates on labels ----------
  const ANCORAS = [
    ["validade",   /\b(VALIDADE|VALID|VAL|V[BRE8]L|VAI|VENCIMENTO|VENC|V(?=\s*[:.]\s*\d)|CONSUMIR\s+(PREFERENCIALMENTE\s+)?(ATE|ANTES)|BEST\s+BEFORE|EXP(IRY|IRA)?|SCAD(ENZA)?|DA\s+CONSUMARSI)\b/g],
    ["fabricacao", /\b(FABRICACAO|FABRICADO|FABR|FAB|PRODUCAO|PROD|EMBALADO(\s+EM)?|EMB|F(?=\s*:))\b/g],
    ["pesagem",    /\bPESAG\w*/g],
    ["lote",       /\b(LOTE|LOT|L(?=\s*:))\b/g],
  ];
  const MESES = { JAN: 1, FEV: 2, FEB: 2, MAR: 3, ABR: 4, APR: 4, MAI: 5, MAY: 5, JUN: 6, JUL: 7,
                  AGO: 8, AUG: 8, SET: 9, SEP: 9, OUT: 10, OCT: 10, NOV: 11, DEZ: 12, DEC: 12 };
  const MES_RE = Object.keys(MESES).join("|");
  const ano4 = (a) => (a.length === 2 ? 2000 + +a : +a);
  const PADROES = [ // order = priority when matches overlap
    { formato: "AAAA-MM-DD", re: /(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)/g, f: (m) => dataUTC(+m[1], +m[2], +m[3]) },
    { formato: "DD/MM/AAAA", re: /(?<!\d)(\d{1,2})[\/.\- ]{1,2}(\d{1,2})[\/.\- ]{1,2}(\d{4})(?!\d)/g,
      f: (m) => dataUTC(+m[3], +m[2], +m[1]) },
    { formato: "DD/MM/AA", re: /(?<!\d)(\d{1,2})[\/.\-](\d{1,2})[\/.\-](\d{2})(?!\d)/g,
      f: (m) => dataUTC(2000 + +m[3], +m[2], +m[1]) },
    { formato: "DD MMM AAAA", re: new RegExp(`(?<![A-Z\\d])(\\d{1,2})[\\/.\\- ]{0,2}(${MES_RE})[A-Z]*\\.?[\\/.\\- ]{0,2}(\\d{4}|\\d{2})(?!\\d)`, "g"),
      f: (m) => dataUTC(ano4(m[3]), MESES[m[2]], +m[1]) },
    { formato: "MMM/AAAA", re: new RegExp(`(?<![A-Z\\d])(${MES_RE})[A-Z]*\\.?[\\/.\\- ]{0,2}(\\d{4}|\\d{2})(?!\\d)`, "g"),
      f: (m) => ultimoDiaMes(ano4(m[2]), MESES[m[1]]), fimDoMes: true },
    { formato: "MM/AAAA", re: /(?<![\d\/.\-])(\d{1,2})[\/.\-](\d{4})(?![\d\/.\-])/g,
      f: (m) => ultimoDiaMes(+m[2], +m[1]), fimDoMes: true },
    { formato: "DDMMAAAA", re: /(?<![\d\/.\-])(?<!\d:)(\d{2})(\d{2})(20\d{2})(?![\d\/.\-:])/g,       // "29062027"
      f: (m) => dataUTC(+m[3], +m[2], +m[1]), compacto: true },
    { formato: "DDMMAA", re: /(?<![\d\/.\-])(?<!\d:)(\d{2})(\d{2})(\d{2})(?=\d{2}:\d{2})/g,           // "19032701:05"
      f: (m) => dataUTC(2000 + +m[3], +m[2], +m[1]), compacto: true },
    { formato: "DDMMAA", re: /(?<![\d\/.\-])(?<!\d:)(\d{2})(\d{2})(\d{2})(?![\d\/.\-:])/g,
      f: (m) => dataUTC(2000 + +m[3], +m[2], +m[1]), compacto: true },
    { formato: "MMAAAA", re: /(?<![\d\/.\-])(?<!\d:)(0[1-9]|1[0-2])(20\d{2})(?![\d\/.\-:])/g,         // "032027", anchored only
      f: (m) => ultimoDiaMes(+m[2], +m[1]), fimDoMes: true, compacto: true, soAncorado: true },
  ];

  function ancoraPara(linhas, i, col) {
    let melhor = null;
    for (const [tipo, re] of ANCORAS) {
      re.lastIndex = 0; let m;
      while ((m = re.exec(linhas[i])) !== null) {
        const fim = m.index + m[0].length;
        if (fim <= col && col - fim <= 25 && (!melhor || fim > melhor.fim)) melhor = { tipo, fim };
      }
    }
    if (melhor) return melhor.tipo;
    if (i > 0) {   // previous line acting as a header (e.g. "VAL./LOTE:")
      let primeira = null;
      for (const [tipo, re] of ANCORAS) {
        re.lastIndex = 0; const m = re.exec(linhas[i - 1]);
        if (m && (!primeira || m.index < primeira.idx)) primeira = { tipo, idx: m.index };
      }
      if (primeira) return primeira.tipo;
    }
    return null;
  }

  function extrairDatas(texto, hojeISO) {
    const hoje = parseISO(hojeISO);
    const linhas = normalizarOcr(texto).split(/\r?\n|\s\|\s/);
    const cand = [];
    linhas.forEach((linha, i) => {
      const ocupado = [];
      for (const p of PADROES) {
        p.re.lastIndex = 0; let m;
        while ((m = p.re.exec(linha)) !== null) {
          const ini = m.index, fim = ini + m[0].length;
          if (ocupado.some(([a, b]) => ini < b && fim > a)) continue;
          const d = p.f(m);
          if (!d) continue;
          const ancora = ancoraPara(linhas, i, ini);
          if (p.soAncorado && ancora !== "validade") continue;
          ocupado.push([ini, fim]);
          if (ancora === "lote") continue;
          cand.push({ data: iso(d), formato: p.formato, trecho: m[0].trim(), linha: i,
                      tipo: ancora || "desconhecido", compacto: !!p.compacto, fimDoMes: !!p.fimDoMes,
                      dias: diasEntre(hoje, d) });
        }
      }
    });
    const ok = cand.filter((c) => (c.tipo === "validade" || c.tipo === "desconhecido")
      ? c.dias >= -365 && c.dias <= 5 * 365 : c.dias <= 1 && c.dias >= -5 * 365);
    const semAncora = ok.filter((c) => c.tipo === "desconhecido");
    if (semAncora.length >= 2 && !ok.some((c) => c.tipo === "validade")) {
      semAncora.sort((a, b) => a.dias - b.dias);
      Object.assign(semAncora[semAncora.length - 1], { tipo: "validade", semAncora: true });
      if (semAncora[0].dias <= 1) semAncora[0].tipo = "fabricacao";
    } else if (semAncora.length === 1 && !ok.some((c) => c.tipo === "validade") && semAncora[0].dias >= 0) {
      Object.assign(semAncora[0], { tipo: "validade", semAncora: true });
    }
    for (const c of ok) {
      let conf = 0.5;
      if (c.tipo === "validade" && !c.semAncora) conf += 0.3;
      if (c.semAncora) conf -= 0.1;
      if (/AAAA/.test(c.formato)) conf += 0.1;
      if (c.compacto) conf -= 0.15;
      if (c.fimDoMes) conf -= 0.05;
      c.confianca = Math.round(Math.max(0, Math.min(1, conf)) * 100) / 100;
    }
    const vals = ok.filter((c) => c.tipo === "validade").sort((a, b) => b.confianca - a.confianca);
    const pega = (t) => (ok.find((c) => c.tipo === t) || {}).data || null;
    return { validade: vals.length ? vals[0].data : null, confianca: vals.length ? vals[0].confianca : 0,
             trecho: vals.length ? vals[0].trecho : null,
             fabricacao: pega("fabricacao"), pesagem: pega("pesagem"), candidatos: ok };
  }

  // Combines the readings of several OCR variants. Each reading may carry `peso` (fidelity:
  // 1 = full-resolution crop without filters, .7 = reduced overview, .6 = dot-matrix filter).
  // The winner has the largest sum of conf x peso. Agreement raises confidence. A strong rival
  // (weighted max >= 80 % of the winner's) caps it at .6, so the UI asks the user to confirm and
  // offers the rival dates as chips.
  function votarDatas(leituras) {
    const votos = new Map();
    for (const l of leituras) {
      if (!l || !l.validade) continue;
      const p = l.peso == null ? 1 : l.peso;
      const v = votos.get(l.validade) || { data: l.validade, n: 0, nFiel: 0, soma: 0, maxP: 0, max: 0, trecho: l.trecho };
      v.n += 1; if (p >= 1) v.nFiel += 1;
      v.soma += l.confianca * p; v.maxP = Math.max(v.maxP, l.confianca * p); v.max = Math.max(v.max, l.confianca);
      votos.set(l.validade, v);
    }
    const lista = [...votos.values()].sort((a, b) => b.soma - a.soma || b.maxP - a.maxP);
    const pega = (k) => { for (const l of leituras) if (l && l[k]) return l[k]; return null; };
    if (!lista.length) return { validade: null, confianca: 0, votos: 0, fieis: 0, alternativas: [],
                                fabricacao: pega("fabricacao"), pesagem: pega("pesagem") };
    const a = lista[0];
    let conf = Math.min(1, a.max + 0.05 * (a.n - 1));
    const rival = lista.slice(1).find((x) => x.maxP >= 0.8 * a.maxP);
    if (rival) conf = Math.min(conf, 0.6);
    return { validade: a.data, confianca: Math.round(conf * 100) / 100, votos: a.n, fieis: a.nFiel, trecho: a.trecho,
             alternativas: lista.slice(1, 3).map((x) => x.data), conflito: !!rival,
             fabricacao: pega("fabricacao"), pesagem: pega("pesagem") };
  }

  // ---------- 3. barcodes, scale labels, NFC-e ----------
  function eanValido(codigo) {
    const s = String(codigo).replace(/\D/g, "");
    if (![8, 12, 13, 14].includes(s.length)) return false;
    const d = s.split("").map(Number), dv = d.pop();
    const soma = d.reverse().reduce((acc, x, i) => acc + x * (i % 2 === 0 ? 3 : 1), 0);
    return (10 - (soma % 10)) % 10 === dv;
  }
  // Scale EAN-13 (prefix 2): 2 | PLU(5) | value(6) | DV, configurable per store.
  function parseEtiquetaBalanca(codigo, layout = { plu: [1, 6], valor: [6, 12], valorTipo: "preco" }) {
    const s = String(codigo).replace(/\D/g, "");
    if (s.length !== 13 || s[0] !== "2" || !eanValido(s)) return null;
    const v = parseInt(s.slice(layout.valor[0], layout.valor[1]), 10);
    return { plu: s.slice(layout.plu[0], layout.plu[1]),
             precoTotal: layout.valorTipo === "preco" ? v / 100 : null,
             pesoKg: layout.valorTipo === "peso" ? v / 1000 : null };
  }
  // NFC-e access key: cUF(2) AAMM(4) CNPJ(14) mod(2) serie(3) nNF(9) tpEmis(1) cNF(8) DV(1); DV = mod 11.
  const UF_IBGE = { 42: "SC", 41: "PR", 43: "RS", 35: "SP", 33: "RJ", 31: "MG", 53: "DF" };
  function chaveNfce(entrada) {
    const m = String(entrada).match(/(?<!\d)(\d{44})(?!\d)/) || String(entrada).replace(/\D/g, "").match(/^(\d{44})$/);
    if (!m) return null;
    const c = m[1];
    let soma = 0, peso = 2;
    for (let i = 42; i >= 0; i--) { soma += +c[i] * peso; peso = peso === 9 ? 2 : peso + 1; }
    const resto = soma % 11, dv = resto < 2 ? 0 : 11 - resto;
    return { chave: c, valida: dv === +c[43], uf: UF_IBGE[+c.slice(0, 2)] || c.slice(0, 2),
             aamm: c.slice(2, 6), cnpj: c.slice(6, 20), modelo: c.slice(20, 22), serie: c.slice(22, 25),
             numero: String(+c.slice(25, 34)), nfce: c.slice(20, 22) === "65" };
  }

  // Supermarket scale label read by OCR: net weight, price per kg, total, with a consistency check.
  function lerBalancaTexto(texto) {
    const linhas = normalizarOcr(texto).split(/\r?\n/);
    const num = (x) => (x == null ? null : parseFloat(String(x).replace(/\./g, "").replace(",", ".")));
    let pesoKg = null, precoKg = null, total = null;
    linhas.forEach((l, i) => {
      if (!/TARA/.test(l)) { const m = l.match(/(\d{1,3}[,.]\d{3})\s*K/); if (m && pesoKg == null) pesoKg = num(m[1]); }
      const pk = l.match(/R\S?\s*\/\s*KG\W{0,3}(\d{1,4}[,.]\d{2})(?!\d)/); if (pk) precoKg = num(pk[1]);
      if (/TOTAL/.test(l)) {
        const t = (l + " " + (linhas[i + 1] || "")).match(/TOTAL[^\d]*(\d{1,5}[,.]\d{2})(?!\d)/);
        if (t) total = parseFloat(t[1].replace(",", "."));
      }
    });
    const consistente = pesoKg && precoKg && total ? Math.abs(pesoKg * precoKg - total) / total < 0.01 : null;
    return { pesoKg, precoKg, total, consistente };
  }
  // EAN/GTIN digits read by OCR (with spaces), accepted only with a valid check digit
  function gtinsDoTexto(texto) {
    const out = new Set();
    for (const m of String(texto).matchAll(/(?<!\d)(\d[\d ]{6,17}\d)(?!\d)/g)) {
      const d = m[1].replace(/ /g, "");
      if ([8, 12, 13, 14].includes(d.length) && eanValido(d)) out.add(d);
    }
    return [...out];
  }

  // ---------- 4. units ----------
  function converterParaBase(qtd, unidade, ingrediente, unidades, conversoes) {
    const chave = `${ingrediente.id}|${unidade}`;
    if (chave in conversoes) return qtd * conversoes[chave];
    const u = unidades[unidade], base = unidades[ingrediente.unidade_base];
    if (!u) throw new Error(`unidade desconhecida: ${unidade}`);
    if (u.tipo === "qualitativa") return 0;
    if (u.tipo === base.tipo) return (qtd * u.fator) / base.fator;
    throw new Error(`sem conversão de ${unidade} para ${ingrediente.unidade_base} (${ingrediente.id})`);
  }

  // ---------- 5. effective expiry and urgency ----------
  function validadeEfetiva(lote, ingrediente) {
    ingrediente = ingrediente || {};
    let v = lote.validade ? parseISO(lote.validade) : null;
    if (!v && lote.data_compra && ingrediente.validade_padrao_dias != null)
      v = parseISO(somarDias(lote.data_compra, ingrediente.validade_padrao_dias));
    if (lote.aberto_em && ingrediente.aberto_dias != null) {
      const a = new Date(parseISO(lote.aberto_em).getTime() + ingrediente.aberto_dias * DIA_MS);
      if (!v || a < v) v = a;
    }
    return v ? iso(v) : null;
  }
  const urgencia = (dias) => (dias < 0 ? 0 : 1 / (1 + dias));
  const faixaValidade = (dias) => (dias == null ? "sem" : dias < 0 ? "vencido" : dias <= 3 ? "urgente" : dias <= 7 ? "atencao" : "ok");

  // ---------- 6. greedy FEFO planner ----------
  function planejarGuloso(lotes, receitas, slots, opts = {}) {
    const W = opts.pesoUrgencia ?? 5, coberturaMin = opts.coberturaMin ?? 0.5, janela = opts.semRepetir ?? 2;
    const estoque = lotes.map((l) => ({ ...l }));
    const plano = [], compras = {};
    slots.forEach((slot, si) => {
      const dSlot = parseISO(slot.data);
      let melhor = null;
      for (const r of receitas) {
        if (plano.slice(Math.max(0, si - janela)).some((p) => p.receita === r.id)) continue;
        let cobertura = 0, urg = 0; const uso = [];
        for (const ing of r.ingredientes) {
          let falta = ing.qtd;
          const disp = estoque.filter((l) => l.ingrediente === ing.id && l.qtd > 0 &&
                                         l.validade_efetiva && parseISO(l.validade_efetiva) >= dSlot)
                              .sort((a, b) => a.validade_efetiva.localeCompare(b.validade_efetiva));
          for (const l of disp) {
            if (falta <= 0) break;
            const q = Math.min(falta, l.qtd); falta -= q;
            uso.push({ lote: l.id, q });
            urg += (q / ing.qtd) * urgencia(diasEntre(dSlot, parseISO(l.validade_efetiva)));
          }
          cobertura += (ing.qtd - falta) / ing.qtd;
        }
        cobertura /= r.ingredientes.length;
        const score = cobertura + W * urg;
        if (cobertura >= coberturaMin && (!melhor || score > melhor.score + 1e-9)) melhor = { r, score, uso, cobertura };
      }
      if (!melhor) { plano.push({ slot: slot.id, receita: null }); return; }
      for (const u of melhor.uso) estoque.find((l) => l.id === u.lote).qtd -= u.q;
      for (const ing of melhor.r.ingredientes) {
        const usado = melhor.uso.filter((u) => estoque.find((l) => l.id === u.lote).ingrediente === ing.id)
                                .reduce((a, u) => a + u.q, 0);
        if (ing.qtd - usado > 1e-9) compras[ing.id] = (compras[ing.id] || 0) + (ing.qtd - usado);
      }
      plano.push({ slot: slot.id, receita: melhor.r.id, score: Math.round(melhor.score * 1000) / 1000,
                   cobertura: Math.round(melhor.cobertura * 100) / 100, uso: melhor.uso });
    });
    return { plano, compras, sobras: estoque.filter((l) => l.qtd > 0) };
  }

  // ---------- 7. three-way sync ----------
  // FNV-1a 32-bit over UTF-8 (identical in R: core_sync.R::fnv1a). Not cryptographic: it only
  // detects "this row changed since the last sync".
  function fnv1a(str) {
    const bytes = new TextEncoder().encode(str);
    let h = 0x811c9dc5;
    for (const b of bytes) { h ^= b; h = Math.imul(h, 0x01000193) >>> 0; }
    return h.toString(16).padStart(8, "0");
  }
  const canonico = (linha, campos) => campos.map((c) => (linha[c] == null ? "" : String(linha[c]))).join("\u001f");
  function mesclar3vias(local, remoto, base, campos) {
    const hl = new Map(local.map((l) => [l.id, fnv1a(canonico(l, campos))]));
    const hr = new Map(remoto.map((l) => [l.id, fnv1a(canonico(l, campos))]));
    const hb = new Map((base || []).map((b) => [b.id, b.hash]));
    const ids = [...new Set([...hb.keys(), ...hl.keys(), ...hr.keys()])];
    const acoes = { nada: [], push: [], pull: [], conflito_remoto: [], excluir_local: [], esquecer: [] };
    for (const id of ids) {
      const b = hb.get(id), l = hl.get(id), r = hr.get(id);
      let a;
      if (b === undefined) a = l !== undefined && r === undefined ? "push" : l === undefined && r !== undefined ? "pull" : l === r ? "nada" : "conflito_remoto";
      else if (l !== undefined && r !== undefined) a = l === b && r === b ? "nada" : l !== b && r === b ? "push" : l === b && r !== b ? "pull" : l === r ? "nada" : "conflito_remoto";
      else if (l !== undefined) a = l === b ? "excluir_local" : "push";
      else if (r !== undefined) a = "pull";
      else a = "esquecer";
      acoes[a].push(id);
    }
    return acoes;
  }

  // ---------- 8. catalog matching ----------
  function distancia(a, b, max = 2) {          // Levenshtein with a cutoff (short OCR words)
    if (Math.abs(a.length - b.length) > max) return max + 1;
    let ant = Array.from({ length: b.length + 1 }, (_, j) => j);
    for (let i = 1; i <= a.length; i++) {
      const cur = [i]; let minLinha = i;
      for (let j = 1; j <= b.length; j++) {
        cur[j] = Math.min(ant[j] + 1, cur[j - 1] + 1, ant[j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1));
        if (cur[j] < minLinha) minLinha = cur[j];
      }
      if (minLinha > max) return max + 1;
      ant = cur;
    }
    return ant[b.length];
  }
  function casarIngrediente(texto, sinonimos) {   // sinonimos: [{termo (normalized), id}]
    const t = " " + semParticulas(normalizarTermo(texto)) + " ";
    if (!t.trim()) return [];
    const res = new Map();
    const add = (id, escore, via) => { if (!res.has(id) || res.get(id).escore < escore) res.set(id, { id, escore, via }); };
    const palavras = t.trim().split(" "), junto = t.replace(/ /g, "");
    for (const s0 of sinonimos) {
      const s = { id: s0.id, termo: s0.semP || (s0.semP = semParticulas(s0.termo)) };
      if (!s.termo) continue;
      if (t.trim() === s.termo) add(s.id, 0.95, "sinonimo");
      else if (t.includes(" " + s.termo + " ")) add(s.id, 0.9 * Math.pow(s.termo.length / t.trim().length, 0.25), "contem");
      else if (s.termo.length >= 7 && junto.includes(s.termo.replace(/ /g, ""))) add(s.id, 0.8, "sem-espacos");   // "GNOCCHIDI PATATE"
      else if (!s.termo.includes(" ") && s.termo.length >= 5) {       // one wrong letter (OCR: "FANCETA")
        if (palavras.some((w) => w.length >= 5 && distancia(w, s.termo, 1) <= 1)) add(s.id, 0.75, "aproximado");
      }
    }
    return [...res.values()].sort((a, b) => b.escore - a.escore).slice(0, 5);
  }


  // ---------- 9. pack-size parsing & unit price normalization ----------
  const UNIT_ALIASES = {
    g: "g", gr: "g", grs: "g", grama: "g", gramas: "g", ge: "g",
    kg: "kg", kilo: "kg", kilos: "kg", quilo: "kg", quilos: "kg",
    ml: "ml", mls: "ml", mililitro: "ml", mililitros: "ml",
    l: "l", lt: "l", lts: "l", litro: "l", litros: "l",
    un: "un", und: "un", unid: "un", unidade: "un", unidades: "un",
    dz: "dz", duzia: "dz", duzias: "dz",
  };
  const BASE_FACTORS = {
    g: ["g", 1], kg: ["g", 1000], ml: ["ml", 1], l: ["ml", 1000], un: ["un", 1], dz: ["un", 12],
  };
  const DISPLAY_SCALE = { g: ["kg", 1000], ml: ["L", 1000], un: ["un", 1] };

  function parsePackSize(text) {
    if (!text) return null;
    const m = String(text).trim().match(
      /(?:(\d+)\s*[x\u00d7]\s*)?(\d+(?:[.,]\d+)?)\s*(kg|kilos?|quilos?|g|grs?|gramas?|ge|ml|mls?|mililitros?|l|lts?|litros?|dz|d[u\u00fa]zias?|unid(?:ades?)?|und|un)\b/i
    );
    if (!m) return null;
    const mult = m[1] ? parseInt(m[1], 10) : 1;
    const qty = parseFloat(m[2].replace(",", "."));
    const uKey = UNIT_ALIASES[semAcentos(m[3]).toLowerCase()];
    if (!uKey || !BASE_FACTORS[uKey] || !qty || qty <= 0) return null;
    const [baseUnit, factor] = BASE_FACTORS[uKey];
    return {
      multiplier: mult,
      unitQuantity: qty,
      unit: uKey,
      baseQuantity: Math.round(mult * qty * factor * 1e6) / 1e6,
      baseUnit,
      rawText: m[0].trim(),
    };
  }

  function normalizeUnitPrice(price, quantity, unit) {
    const uKey = UNIT_ALIASES[semAcentos(String(unit || "")).toLowerCase()];
    if (!uKey || !BASE_FACTORS[uKey] || quantity <= 0 || price < 0) return null;
    const [baseUnit, factor] = BASE_FACTORS[uKey];
    const baseQty = quantity * factor;
    const [displayUnit, scale] = DISPLAY_SCALE[baseUnit];
    const perBase = price / baseQty;
    return {
      totalPrice: Math.round(price * 100) / 100,
      baseQuantity: Math.round(baseQty * 1e6) / 1e6,
      baseUnit,
      pricePerBaseUnit: Math.round(perBase * 1e6) / 1e6,
      displayUnit,
      pricePerDisplayUnit: Math.round(perBase * scale * 100) / 100,
    };
  }

  // ---------- 9. nutrition goals & dish badges (exact parity with comerbem/meals.py) ----------
  // Goals: per person, per day, for the planned meals. {nutriente: {min, max, planejar}}.
  // Share of a meal = goal / meals per day. Badges: + proteina_alta / fibra_alta (>= 1.25 x share
  // of the minimum), + carbo_qualidade (carbs >= 15 g and carbs:fiber <= 10:1), - <n>_alto (above
  // the share of any maximum).
  const NUTRIENTES = ["kcal", "proteina", "carbo", "gordura", "fibra", "acucar", "gordura_sat", "sodio", "colesterol"];
  const UNIDADES_NUTRIENTES = { kcal: "kcal", proteina: "g", carbo: "g", gordura: "g", fibra: "g",
    acucar: "g", gordura_sat: "g", sodio: "mg", colesterol: "mg" };
  const PRESETS_METAS = {
    equilibrado: { kcal: { min: 1100, max: 1600, planejar: true }, proteina: { min: 60, planejar: true },
      carbo: { min: 130, max: 220 }, gordura: { max: 60 }, fibra: { min: 18 }, acucar: { max: 25 },
      gordura_sat: { max: 15 }, sodio: { max: 1500 }, colesterol: { max: 300 } },
    mais_proteina: { kcal: { min: 1150, max: 1700, planejar: true }, proteina: { min: 90, planejar: true },
      carbo: { min: 100, max: 200 }, gordura: { max: 65 }, fibra: { min: 18 }, acucar: { max: 20 },
      gordura_sat: { max: 15 }, sodio: { max: 1500 }, colesterol: { max: 300 } },
    leve: { kcal: { min: 900, max: 1300, planejar: true }, proteina: { min: 55, planejar: true },
      carbo: { min: 90, max: 170 }, gordura: { max: 45 }, fibra: { min: 18 }, acucar: { max: 20 },
      gordura_sat: { max: 12 }, sodio: { max: 1200 }, colesterol: { max: 250 } },
  };
  const PRESET_PADRAO = "equilibrado";
  const ACOMPANHAMENTOS_PADRAO = ["arroz_branco", "feijao_carioca"];
  const FATOR_SELO_BOM = 1.25, CARBO_BOM_MIN_G = 15, CARBO_BOM_RAZAO_MAX = 10;
  const arred1 = (x) => Math.floor(x * 10 + 0.5) / 10;   // == Python _round_js

  // Per-serving nutrition (unrounded). Lines carry .base (base-unit quantity) and .opcional.
  function nutricaoReceita(receita, ingPorId) {
    const t = Object.fromEntries(NUTRIENTES.map((n) => [n, 0]));
    for (const l of receita.ingredientes || []) {
      if (l.opcional) continue;
      const g = ingPorId(l.ingrediente_id);
      if (!g) continue;
      const div = g.unidade_base === "un" ? 1 : 100;
      for (const n of NUTRIENTES) t[n] += (l.base || 0) * (+g[n + "_100"] || 0) / div;
    }
    for (const n of NUTRIENTES) t[n] = t[n] / receita.porcoes;
    return t;
  }
  const componentesRefeicao = (receita, acomp = ACOMPANHAMENTOS_PADRAO) =>
    receita.tipo === "mistura" ? [receita.id, ...acomp.filter((a) => a !== receita.id)] : [receita.id];
  function nutricaoRefeicao(componentes, receitaPorId, ingPorId) {
    const t = Object.fromEntries(NUTRIENTES.map((n) => [n, 0]));
    for (const id of componentes) {
      const r = receitaPorId(id);
      if (!r) continue;
      const p = nutricaoReceita(r, ingPorId);
      for (const n of NUTRIENTES) t[n] += p[n];
    }
    for (const n of NUTRIENTES) t[n] = arred1(t[n]);
    return t;
  }
  // Approximate weight (g) of one person's meal: ingredient .g_por_base comes from the catalog
  // (comerbem/meals.py: cooked yield of dry staples, un -> peso_un_g or 50 g).
  const gPorBase = (g) => (g.g_por_base != null ? +g.g_por_base : g.unidade_base === "un" ? (+g.peso_un_g || 50) : 1);
  function pesoReceita(receita, ingPorId) {
    let t = 0;
    for (const l of receita.ingredientes || []) {
      if (l.opcional) continue;
      const g = ingPorId(l.ingrediente_id);
      if (g) t += (l.base || 0) * gPorBase(g);
    }
    return t / receita.porcoes;
  }
  function pesoRefeicao(componentes, receitaPorId, ingPorId) {
    let t = 0;
    for (const id of componentes) {
      const r = receitaPorId(id);
      if (r) t += pesoReceita(r, ingPorId);
    }
    return arred1(t);
  }
  function validarMetas(metas) {
    const fonte = metas == null ? PRESETS_METAS[PRESET_PADRAO] : metas;
    const out = {}, erros = [];
    for (const [n, spec] of Object.entries(fonte || {})) {
      if (!NUTRIENTES.includes(n)) { erros.push(`nutriente desconhecido: ${n}`); continue; }
      if (!spec) continue;
      const num = (v) => (v === "" || v == null ? null : +v);
      const lo = num(spec.min), hi = num(spec.max);
      if ((lo != null && (isNaN(lo) || lo < 0)) || (hi != null && (isNaN(hi) || hi < 0))) { erros.push(`${n}: valor inválido`); continue; }
      if (lo != null && hi != null && lo > hi) { erros.push(`${n}: mínimo maior que o máximo`); continue; }
      if (lo == null && hi == null) continue;
      out[n] = { min: lo, max: hi, planejar: !!spec.planejar };
    }
    return { ok: !erros.length, erros, metas: out };
  }
  // limites100g {nutriente: valor} (e.g. a health profile's "alto em") + pesoG -> "<n>_alto_em".
  function selosNutricionais(nut, metas, refeicoesPorDia = 2, limites100g = null, pesoG = null) {
    const M = validarMetas(metas).metas, porDia = Math.max(1, Math.floor(refeicoesPorDia) || 1), selos = [];
    for (const [n, codigo] of [["proteina", "proteina_alta"], ["fibra", "fibra_alta"]]) {
      const lo = M[n] && M[n].min;
      if (lo) {
        const parte = lo / porDia;
        if (nut[n] >= FATOR_SELO_BOM * parte) selos.push({ codigo, tipo: "bom", nutriente: n, valor: nut[n], referencia: arred1(parte) });
      }
    }
    if (nut.carbo >= CARBO_BOM_MIN_G && nut.fibra > 0 && nut.carbo / nut.fibra <= CARBO_BOM_RAZAO_MAX)
      selos.push({ codigo: "carbo_qualidade", tipo: "bom", nutriente: "carbo", valor: nut.carbo, referencia: arred1(nut.carbo / nut.fibra) });
    for (const n of NUTRIENTES) {
      const hi = M[n] ? M[n].max : null;
      if (hi == null) continue;
      const parte = hi / porDia;
      if (nut[n] > parte) selos.push({ codigo: `${n}_alto`, tipo: "ruim", nutriente: n, valor: nut[n], referencia: arred1(parte) });
    }
    if (limites100g && pesoG > 0) {
      for (const n of NUTRIENTES) {
        const lim = limites100g[n];
        if (lim == null || +lim <= 0) continue;
        const por100 = nut[n] * 100 / pesoG;
        if (por100 >= +lim) selos.push({ codigo: `${n}_alto_em`, tipo: "ruim", nutriente: n, valor: arred1(por100), referencia: +lim });
      }
    }
    return selos;
  }
  function metasParaRestricoes(metas) {
    const out = {};
    for (const [n, m] of Object.entries(validarMetas(metas).metas)) {
      if (!m.planejar) continue;
      if (m.min != null) out[`${n}_dia_min`] = m.min;
      if (m.max != null) out[`${n}_dia_max`] = m.max;
    }
    return out;
  }
  // Weekly progress of planned meals vs goals x days. refeicoes: [{data, status, nutricao}] (per person).
  function progressoMetas(refeicoes, metas, dias) {
    const M = validarMetas(metas).metas;
    const validas = refeicoes.filter((r) => r.nutricao && r.status !== "pulado");
    const nDias = dias || new Set(validas.map((r) => r.data)).size || 7;
    return NUTRIENTES.filter((n) => M[n]).map((n) => {
      const planejado = arred1(validas.reduce((s, r) => s + r.nutricao[n], 0));
      const feito = arred1(validas.filter((r) => r.status === "feito").reduce((s, r) => s + r.nutricao[n], 0));
      const min = M[n].min == null ? null : M[n].min * nDias, max = M[n].max == null ? null : M[n].max * nDias;
      const estado = min != null && planejado < min ? "abaixo" : max != null && planejado > max ? "acima" : "ok";
      return { nutriente: n, planejado, feito, min, max, dias: nDias, estado, unidade: UNIDADES_NUTRIENTES[n] };
    });
  }

  // ---------- 10. gamification (exact parity with comerbem/conquistas.py) ----------
  // XP from the append-only movement log: +2 per item registered (max 10/day), +5 per item used
  // before its effective expiry, +15 per meal cooked (distinct refeicao_id). Daily goal (default 20 XP),
  // streaks, levels and achievements. Dates are Brazil dates (UTC-3).
  const XP_ENTRADA = 2, LIMITE_ENTRADA_DIA = 10, XP_A_TEMPO = 5, XP_REFEICAO = 15, META_DIARIA_PADRAO = 20;
  const DIAS_ATIVIDADE = 126, DIAS_GRAFICO = 14, XP_MAX = 1000;
  const XP_PADRAO = { refeicao: XP_REFEICAO, a_tempo: XP_A_TEMPO, entrada: XP_ENTRADA, limite_entrada_dia: LIMITE_ENTRADA_DIA };
  function intEntre(v, lo, hi, padrao) {   // == Python _int_between
    let n;
    if (typeof v === "number") n = Math.trunc(v);
    else if (typeof v === "string" && /^\s*[+-]?\d+\s*$/.test(v)) n = parseInt(v, 10);
    else return padrao;
    return !Number.isFinite(n) || n < lo || n > hi ? padrao : n;
  }
  // Editable rules (config "gamificacao"); see comerbem/conquistas.py::regras.
  function regrasXp(config, usuario = null) {
    const cfg = config || {};
    const g = cfg.gamificacao && typeof cfg.gamificacao === "object" && !Array.isArray(cfg.gamificacao) ? cfg.gamificacao : {};
    const base = intEntre("meta_diaria" in g ? g.meta_diaria : cfg.meta_xp_diaria, 1, XP_MAX, META_DIARIA_PADRAO);
    const pessoa = usuario ? cfg[`gamificacao:${usuario}`] : null;
    const meta = pessoa && typeof pessoa === "object" && !Array.isArray(pessoa) ? intEntre(pessoa.meta_diaria, 1, XP_MAX, base) : base;
    const xpCfg = g.xp && typeof g.xp === "object" && !Array.isArray(g.xp) ? g.xp : {};
    const xp = {};
    for (const [k, v] of Object.entries(XP_PADRAO)) xp[k] = intEntre(xpCfg[k], 0, XP_MAX, v);
    return { meta_diaria: meta, meta_casa: base, xp };
  }
  const NIVEIS = [[0, "Aprendiz"], [100, "Mão na massa"], [300, "Guarda da despensa"], [700, "Mestre do aproveitamento"],
    [1500, "Chef sem desperdício"], [3000, "Lenda da cozinha"]];
  const CONQUISTAS = [
    ["primeiros_passos", "Primeiros passos", "Registre o primeiro item no estoque", "flag", "entradas", 1],
    ["despensa_em_dia", "Despensa em dia", "Registre 25 itens no estoque", "package", "entradas", 25],
    ["mao_na_massa", "Mão na massa", "Cozinhe a primeira refeição", "utensils", "refeicoes", 1],
    ["chef_em_casa", "Chef em casa", "Cozinhe 10 refeições", "chef-hat", "refeicoes", 10],
    ["cozinha_cheia", "Cozinha cheia", "Cozinhe 50 refeições", "cooking-pot", "refeicoes", 50],
    ["salvou_a_tempo", "Salvou a tempo", "Use 10 itens dentro da validade", "clock", "a_tempo", 10],
    ["guarda_da_validade", "Guarda da validade", "Use 50 itens dentro da validade", "shield-check", "a_tempo", 50],
    ["economia_50", "R$ 50 salvos", "Use a tempo itens que somam R$ 50", "piggy-bank", "valor_salvo", 50],
    ["meta_10", "Meta batida 10 vezes", "Alcance a meta do dia em 10 dias", "target", "dias_na_meta", 10],
    ["embalou", "Embalou", "3 dias seguidos na meta", "flame", "sequencia", 3],
    ["semana_de_fogo", "Semana de fogo", "7 dias seguidos na meta", "calendar-check", "sequencia", 7],
    ["imparavel", "Imparável", "30 dias seguidos na meta", "zap", "sequencia", 30],
    ["sem_desperdicio", "Semana sem desperdício", "7 dias com 5 usos ou mais e nada jogado fora", "leaf", "semana_limpa", 1],
    ["mil_xp", "Mil XP", "Junte 1.000 XP", "gem", "xp", 1000],
    ["em_familia", "Cozinha em família", "Divida a casa com mais alguém", "users", "membros", 2],
  ];
  function diaBR(t) {
    if (!t) return null;
    const s = String(t);
    if (s.length <= 10 || !/(Z|z|[+-]\d\d:?\d\d)$/.test(s)) return s.slice(0, 10);
    return new Date(Date.parse(s) - 3 * 3600e3).toISOString().slice(0, 10);
  }
  const opDe = (id) => (id.includes(":") ? id.slice(0, id.lastIndexOf(":")) : id);
  // Python's round(x, nd): correctly rounded from the exact binary value, exact ties to even.
  // Exact ties at nd decimals are exactly the odd multiples of 1 / 2^(nd+1) (e.g. 0.125 for nd = 2).
  function pyRound(x, nd) {
    const p = 2 ** (nd + 1);
    if (Number.isInteger(x * p) && !Number.isInteger((x * p) / 2)) {
      const m = 10 ** nd, k = Math.floor(x * m);
      return (k % 2 === 0 ? k : k + 1) / m;
    }
    return Number(x.toFixed(nd)) + 0;
  }
  const arred2 = (x) => pyRound(x, 2);
  const arred3 = (x) => pyRound(x, 3);
  function eventosXp(estado, usuario = null, autoria = null) {
    const autor = new Map((autoria || []).map((a) => [a.op_id, a.usuario_id]));
    const out = [], refeicoes = new Map();
    for (const m of estado.movimentos || []) {
      if (usuario != null && autor.get(opDe(String(m.id || ""))) !== usuario) continue;
      const dia = diaBR(m.criado_em);
      if (dia == null) continue;
      if (m.tipo === "entrada") out.push({ tipo: "entrada", dia, valor: 0 });
      else if (m.tipo === "consumo") {
        out.push({ tipo: m.a_tempo ? "a_tempo" : "consumo", dia, valor: +(m.valor_estimado || 0) });
        if (m.refeicao_id) {
          const k = String(m.refeicao_id);
          if (!refeicoes.has(k)) { refeicoes.set(k, out.length); out.push({ tipo: "refeicao", dia, valor: 0 }); }
          else if (dia < out[refeicoes.get(k)].dia) out[refeicoes.get(k)].dia = dia;
        }
      } else if (m.tipo === "descarte") out.push({ tipo: "descarte", dia, valor: 0 });
    }
    return out;
  }
  function nivelDe(xp) {
    let idx = 0;
    NIVEIS.forEach(([lim], k) => { if (xp >= lim) idx = k; });
    const [lo, nome] = NIVEIS[idx], prox = NIVEIS[idx + 1] || null;
    return { indice: idx + 1, nome, xp_min: lo, proximo: prox ? prox[1] : null, xp_proximo: prox ? prox[0] : null,
      progresso: prox ? arred3((xp - lo) / (prox[0] - lo)) : 1 };
  }
  function progresso(estado, hoje, { usuario = null, autoria = null, membros = 1, metaDiaria = null } = {}) {
    const R = regrasXp(estado.config, usuario), X = R.xp;
    const meta = Math.trunc(metaDiaria || R.meta_diaria);
    const evs = eventosXp(estado, usuario, autoria);
    const xpDia = {}, entradas = {};
    for (const e of evs) {
      if (e.tipo === "entrada") entradas[e.dia] = (entradas[e.dia] || 0) + 1;
      else if (e.tipo === "a_tempo") xpDia[e.dia] = (xpDia[e.dia] || 0) + X.a_tempo;
      else if (e.tipo === "refeicao") xpDia[e.dia] = (xpDia[e.dia] || 0) + X.refeicao;
    }
    for (const [d, n] of Object.entries(entradas)) xpDia[d] = (xpDia[d] || 0) + Math.min(n * X.entrada, X.limite_entrada_dia);
    const xpDe = (d) => xpDia[d] || 0;
    const total = Object.values(xpDia).reduce((a, b) => a + b, 0);
    const naMeta = Object.keys(xpDia).filter((d) => xpDia[d] >= meta && d <= hoje).sort(), setMeta = new Set(naMeta);
    const inicio = setMeta.has(hoje) ? hoje : somarDias(hoje, -1);
    let seq = 0;
    while (setMeta.has(somarDias(inicio, -seq))) seq++;
    let melhor = 0, run = 0, ant = null;
    const seqAlcancada = new Map();
    for (const d of naMeta) {
      run = ant != null && somarDias(ant, 1) === d ? run + 1 : 1;
      ant = d; melhor = Math.max(melhor, run);
      if (!seqAlcancada.has(run)) seqAlcancada.set(run, d);
    }
    const dow = (parseISO(hoje).getUTCDay() + 6) % 7, segunda = somarDias(hoje, -dow);
    const semana = [0, 1, 2, 3, 4, 5, 6].map((k) => { const d = somarDias(segunda, k); return { dia: d, xp: xpDe(d), meta: xpDe(d) >= meta, hoje: d === hoje }; });
    const serie = (n) => Array.from({ length: n }, (_, i) => { const d = somarDias(hoje, -(n - 1 - i)); return { dia: d, xp: xpDe(d) }; });

    const st = { entradas: 0, refeicoes: 0, a_tempo: 0, consumos: 0, descartes: 0, valor_salvo: 0 };
    const alcancado = new Map(), alvos = {};
    for (const c of CONQUISTAS) (alvos[c[4]] = alvos[c[4]] || []).push(c[5]);
    const chave = (m, a) => m + "|" + a;
    const marcar = (m, a, d) => { if (!alcancado.has(chave(m, a))) alcancado.set(chave(m, a), d); };
    const ordem = evs.map((_, k) => k).sort((a, b) => (evs[a].dia < evs[b].dia ? -1 : evs[a].dia > evs[b].dia ? 1 : a - b));
    for (const k of ordem) {
      const e = evs[k];
      if (e.tipo === "entrada") st.entradas++;
      else if (e.tipo === "refeicao") st.refeicoes++;
      else if (e.tipo === "a_tempo") { st.a_tempo++; st.consumos++; st.valor_salvo = arred2(st.valor_salvo + e.valor); }
      else if (e.tipo === "consumo") st.consumos++;
      else if (e.tipo === "descarte") st.descartes++;
      for (const m of ["entradas", "refeicoes", "a_tempo", "valor_salvo"]) for (const a of alvos[m] || []) if (st[m] >= a) marcar(m, a, e.dia);
    }
    let acum = 0, diasNaMeta = 0;
    for (const d of Object.keys(xpDia).sort()) {
      acum += xpDia[d];
      for (const a of alvos.xp || []) if (acum >= a) marcar("xp", a, d);
      if (xpDia[d] >= meta && d <= hoje) {
        diasNaMeta++;
        for (const a of alvos.dias_na_meta || []) if (diasNaMeta >= a) marcar("dias_na_meta", a, d);
      }
    }
    for (const a of alvos.sequencia || []) {
      for (const [len, d] of [...seqAlcancada.entries()].sort((x, y) => x[0] - y[0])) if (len >= a) { marcar("sequencia", a, d); break; }
    }
    let limpo = null;
    if (evs.length) {
      const usos = {}, desc = {};
      for (const e of evs) {
        if (e.tipo === "a_tempo" || e.tipo === "consumo") usos[e.dia] = (usos[e.dia] || 0) + 1;
        else if (e.tipo === "descarte") desc[e.dia] = (desc[e.dia] || 0) + 1;
      }
      const primeiro = evs.reduce((m, e) => (e.dia < m ? e.dia : m), evs[0].dia);
      for (let d = somarDias(primeiro, 6); d <= hoje; d = somarDias(d, 1)) {
        const jan = [0, 1, 2, 3, 4, 5, 6].map((j) => somarDias(d, -j));
        if (jan.reduce((s, w) => s + (usos[w] || 0), 0) >= 5 && !jan.some((w) => desc[w])) { limpo = d; break; }
      }
    }
    if (limpo) alcancado.set(chave("semana_limpa", 1), limpo);
    const valores = { ...st, xp: total, sequencia: melhor, dias_na_meta: diasNaMeta, semana_limpa: limpo ? 1 : 0, membros: Math.trunc(membros) };
    const conquistas = CONQUISTAS.map(([id, nome, descricao, icone, m, alvo]) => {
      const ganha = valores[m] >= alvo;
      return { id, nome, descricao, icone, ganha, dia: ganha ? (alcancado.get(chave(m, alvo)) || null) : null,
        progresso: Math.min(valores[m], alvo), alvo };
    });
    const baixas = st.consumos + st.descartes;
    return { xp: total, meta_diaria: meta, regras: { meta_casa: R.meta_casa, xp: R.xp }, xp_hoje: xpDe(hoje), meta_hoje: xpDe(hoje) >= meta, sequencia: seq,
      melhor_sequencia: melhor, dias_na_meta: diasNaMeta, nivel: nivelDe(total), semana, dias: serie(DIAS_GRAFICO),
      atividade: serie(DIAS_ATIVIDADE), estatisticas: { ...st, aproveitamento: baixas ? arred3(st.a_tempo / baixas) : null },
      conquistas, ganhas: conquistas.filter((c) => c.ganha).length };
  }

  // ---------- 11. split a basket across stores (exact parity with comerbem/stores.py::split_basket) ----------
  // itens: [{ingrediente_id, quantidade (base unit)}]; ofertas: [{loja, ingrediente_id, produto, embalagem,
  // quantidade, unidade, preco}] (list order breaks price ties, like the offer ids in Python);
  // aux: {ing(id) -> {nome, unidade_base, categoria_id}, categoria(id) -> {ordem, secao_mercado}, paraBase(q, un, id)}.
  function normalizarOferta(o, aux) {
    const pack = parsePackSize(o.embalagem);
    const [q, u] = pack && pack.unit === o.unidade ? [pack.baseQuantity, pack.baseUnit] : [+o.quantidade, o.unidade];
    let base;
    try { base = aux.paraBase(q, u, o.ingrediente_id); } catch (e) { return null; }
    if (!(base > 0)) return null;
    const unidadeBase = aux.ing(o.ingrediente_id).unidade_base;
    const porBase = +o.preco / base;
    const [exib, escala] = DISPLAY_SCALE[unidadeBase] || ["un", 1];
    return { baseQuantity: pyRound(base, 6), pricePerBaseUnit: pyRound(porBase, 6),
      displayUnit: exib, pricePerDisplayUnit: arred2(porBase * escala) };
  }
  function dividirCesta(itens, ofertas, aux, maxLojas = 2, custoViagem = 0) {
    maxLojas = Math.trunc(maxLojas);
    if (!(maxLojas >= 1)) throw new Error("max_lojas deve ser >= 1");
    if (custoViagem == null || +custoViagem < 0) throw new Error("custo de viagem não pode ser negativo");
    const viagem = arred2(+custoViagem);
    const porLojaIng = new Map();
    ofertas.forEach((o, k) => {
      const key = o.loja + "|" + o.ingrediente_id;
      if (!porLojaIng.has(key)) porLojaIng.set(key, []);
      porLojaIng.get(key).push({ o, k });
    });
    const lojas = [...new Set(ofertas.map((o) => o.loja))].sort();
    const juntos = new Map();
    for (const it of itens) if (+it.quantidade > 0) juntos.set(it.ingrediente_id, (juntos.get(it.ingrediente_id) || 0) + +it.quantidade);
    const ids = [...juntos.keys()];
    const cot = {};
    for (const loja of lojas) {
      cot[loja] = {};
      for (const id of ids) {
        const cands = porLojaIng.get(loja + "|" + id);
        if (!cands) continue;
        let melhor = null;
        for (const { o, k } of cands) {
          const n = normalizarOferta(o, aux);
          if (!n) continue;
          const packs = Math.max(1, Math.ceil(juntos.get(id) / n.baseQuantity));
          const custo = arred2(packs * o.preco);
          const cand = { o, k, n, packs, custo };
          if (!melhor || custo < melhor.custo || (custo === melhor.custo && (n.pricePerBaseUnit < melhor.n.pricePerBaseUnit
            || (n.pricePerBaseUnit === melhor.n.pricePerBaseUnit && k < melhor.k)))) melhor = cand;
        }
        if (melhor) {
          const g = aux.ing(id);
          cot[loja][id] = { ingrediente_id: id, ingrediente_nome: g.nome, requested_base_qty: pyRound(juntos.get(id), 4),
            base_unit: g.unidade_base, offer: melhor.o, packs_needed: melhor.packs, pack_cost: melhor.custo,
            proportional_cost: arred2(juntos.get(id) * melhor.n.pricePerBaseUnit),
            price_per_display_unit: melhor.n.pricePerDisplayUnit, display_unit: melhor.n.displayUnit };
        }
      }
    }
    const avaliar = (sub) => {
      const escolha = {}, faltando = [];
      let custo = 0;
      for (const id of ids) {
        let best = null;
        for (const loja of sub) {
          const q = cot[loja][id];
          if (q && (best == null || q.pack_cost < cot[best][id].pack_cost - 1e-9)) best = loja;
        }
        if (best == null) faltando.push(id);
        else { escolha[id] = best; custo += cot[best][id].pack_cost; }
      }
      const usadas = [...new Set(Object.values(escolha))].sort();
      return { chave: [faltando.length, arred2(custo + viagem * usadas.length), usadas.length, usadas], escolha, faltando };
    };
    const menor = (a, b) => {   // lexicographic tuple comparison (like Python)
      for (let i = 0; i < 3; i++) if (a[i] !== b[i]) return a[i] < b[i];
      const x = a[3].join("\u0000"), y = b[3].join("\u0000");
      return x < y;
    };
    const combinacoes = (arr, k, ini = 0, acc = [], out = []) => {
      if (acc.length === k) { out.push([...acc]); return out; }
      for (let i = ini; i < arr.length; i++) { acc.push(arr[i]); combinacoes(arr, k, i + 1, acc, out); acc.pop(); }
      return out;
    };
    let melhor = null, avaliadas = 0;
    for (let k = 1; k <= Math.min(maxLojas, lojas.length); k++) {
      for (const sub of combinacoes(lojas, k)) {
        avaliadas++;
        const r = avaliar(sub);
        if (!melhor || menor(r.chave, melhor.chave)) melhor = r;
      }
    }
    let unica = null, lojaUnica = null;
    for (const loja of lojas) {
      const r = avaliar([loja]);
      if (!unica || menor(r.chave, unica.chave)) { unica = r; lojaUnica = loja; }
    }
    melhor = melhor || { escolha: {}, faltando: [...ids] };
    const listas = [...new Set(Object.values(melhor.escolha))].sort().map((loja) => {
      const linhas = ids.filter((id) => melhor.escolha[id] === loja).map((id) => cot[loja][id]);
      const ordemSec = (id) => { const c = aux.categoria(aux.ing(id).categoria_id); return [c && c.ordem != null ? +c.ordem : 99, c ? c.secao_mercado || "Outros" : "Outros"]; };
      const ord = [...linhas].sort((a, b) => ordemSec(a.ingrediente_id)[0] - ordemSec(b.ingrediente_id)[0]
        || (a.ingrediente_nome < b.ingrediente_nome ? -1 : a.ingrediente_nome > b.ingrediente_nome ? 1 : 0));
      const secoes = new Map();
      for (const l of ord) {
        const [o, nome] = ordemSec(l.ingrediente_id);
        if (!secoes.has(nome)) secoes.set(nome, { o, itens: [] });
        secoes.get(nome).itens.push(l);
      }
      const subtotal = arred2(linhas.reduce((s, l) => s + l.pack_cost, 0));
      return { loja, subtotal, custo_viagem: viagem, total: arred2(subtotal + viagem), n_itens: linhas.length,
        secoes: [...secoes.entries()].sort((a, b) => a[1].o - b[1].o || (a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : 0))
          .map(([secao, v]) => ({ secao, itens: v.itens })) };
    }).sort((a, b) => b.subtotal - a.subtotal || (a.loja < b.loja ? -1 : a.loja > b.loja ? 1 : 0));
    const totalItens = arred2(listas.reduce((s, l) => s + l.subtotal, 0));
    const viagens = arred2(viagem * listas.length), total = arred2(totalItens + viagens);
    const totalUnica = unica && unica.chave[0] < ids.length ? unica.chave[1] : null;
    const comparavel = unica && unica.chave[0] === melhor.faltando.length;
    return { max_stores: maxLojas, trip_cost_brl: viagem, lojas: listas, total_itens: totalItens, custo_viagens: viagens, total,
      itens_pedidos: ids.length, itens_cobertos: ids.length - melhor.faltando.length, itens_faltando: melhor.faltando,
      melhor_loja_unica: totalUnica != null ? lojaUnica : null, total_loja_unica: totalUnica,
      faltando_loja_unica: unica ? unica.faltando : [], economia_vs_loja_unica: comparavel && totalUnica != null ? arred2(totalUnica - total) : null,
      combinacoes_avaliadas: avaliadas };
  }

  const API = { NUTRIENTES, UNIDADES_NUTRIENTES, PRESETS_METAS, PRESET_PADRAO, ACOMPANHAMENTOS_PADRAO,
    nutricaoReceita, componentesRefeicao, nutricaoRefeicao, pesoReceita, pesoRefeicao, validarMetas, selosNutricionais, metasParaRestricoes, progressoMetas,
    normalizarOcr, extrairDatas, votarDatas, eanValido, parseEtiquetaBalanca, chaveNfce, lerBalancaTexto, gtinsDoTexto, distancia,
    converterParaBase, validadeEfetiva, urgencia, faixaValidade, planejarGuloso, fnv1a, mesclar3vias,
    casarIngrediente, normalizarTermo, semParticulas, semAcentos, parseISO, somarDias, diasEntre, iso, parsePackSize, normalizeUnitPrice,
    progresso, eventosXp, diaBR, NIVEIS, CONQUISTAS, META_DIARIA_PADRAO, XP_PADRAO, XP_MAX, regrasXp, dividirCesta, pyRound };
  if (typeof module !== "undefined" && module.exports) module.exports = API;
  else raiz.ComerBemCore = API;
})(typeof globalThis !== "undefined" ? globalThis : this);
