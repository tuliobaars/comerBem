// dados.js: catalog (ingredients, macros, synonyms, units, conversions, recipes) and synthetic store offers.
"use strict";
CH.dados = (() => {
  const D = { ingredientes: [], categorias: [], unidades: [], conversoes: [], receitas: [], ofertas: [] };
  const idx = { ing: new Map(), cat: new Map(), uni: {}, conv: {}, sin: [], rec: new Map() };

  // Columnar payloads ({campos, linhas}) from /api/catalogo and the standalone HTML -> plain objects.
  const linhasParaObjetos = (t) => t.linhas.map((l) => {
    const o = {};
    t.campos.forEach((c, i) => { if (l[i] != null) o[c] = l[i]; });
    return o;
  });
  function expandir(payload, ofertas) {
    const cat = { ...payload };
    if (cat.ingredientes && !Array.isArray(cat.ingredientes)) cat.ingredientes = linhasParaObjetos(cat.ingredientes);
    let ofs = ofertas || payload.ofertas || [];
    if (!Array.isArray(ofs)) {
      const lojas = ofs.lojas;
      ofs = linhasParaObjetos(ofs).map((o) => ({ ...o, loja: lojas[o.loja] }));
    }
    return [cat, ofs];
  }

  function carregar(payloadBruto, ofertasBrutas = []) {
    const [payload, ofertas] = expandir(payloadBruto || {}, ofertasBrutas && (Array.isArray(ofertasBrutas) ? (ofertasBrutas.length ? ofertasBrutas : null) : ofertasBrutas));
    idx.ing.clear();
    idx.cat.clear();
    idx.rec.clear();
    idx.sin = [];
    cacheOfertas.clear();
    cacheLojas = null;
    Object.assign(D, payload, { ofertas });
    const nomes = new Map((D.ingredientes || []).map((g) => [g.id, g.nome]));
    for (const o of D.ofertas) if (!o.produto) o.produto = `${nomes.get(o.ingrediente_id) || o.ingrediente_id} (${o.loja})`;

    for (const c of D.categorias || []) idx.cat.set(c.id, c);
    for (const u of D.unidades || []) {
      idx.uni[u.codigo] = { ...u, tipo: u.tipo, fator: u.fator_base == null ? null : +u.fator_base };
    }
    for (const c of D.conversoes || []) idx.conv[`${c.ingrediente_id}|${c.unidade}`] = +c.qtd_base;

    for (const g of D.ingredientes || []) {
      g.validade_padrao_dias = +g.validade_padrao_dias;
      g.aberto_dias = g.aberto_dias === "" || g.aberto_dias == null ? null : +g.aberto_dias;
      g.basico = +g.basico === 1 || g.basico === true;
      g.planejar_como = g.planejar_como || g.id;   // variants count as their base item in recipes/plans
      g.kcal_100 = g.kcal_100 == null ? 0 : +g.kcal_100;
      g.proteina_100 = g.proteina_100 == null ? 0 : +g.proteina_100;
      g.carbo_100 = g.carbo_100 == null ? 0 : +g.carbo_100;
      g.gordura_100 = g.gordura_100 == null ? 0 : +g.gordura_100;
      g.fibra_100 = g.fibra_100 == null ? 0 : +g.fibra_100;
      for (const n of ["acucar", "gordura_sat", "sodio", "colesterol"]) g[n + "_100"] = g[n + "_100"] == null ? 0 : +g[n + "_100"];
      idx.ing.set(g.id, g);
      const termos = [g.nome, ...(g.sinonimos ? String(g.sinonimos).split(";") : [])]
        .map((t) => CH.core.normalizarTermo(t))
        .filter(Boolean);
      for (const t of new Set(termos)) idx.sin.push({ termo: t, id: g.id });
    }

    for (const r of D.receitas || []) {
      r.ingredientes = (r.ingredientes || []).map((l) => {
        const g = idx.ing.get(l.ingrediente_id);
        let base = 0;
        if (g) {
          try {
            base = CH.core.converterParaBase(
              +l.quantidade,
              l.unidade,
              { id: l.ingrediente_id, unidade_base: g.unidade_base },
              idx.uni,
              idx.conv
            );
          } catch (e) {
            base = 0;
          }
        }
        return { ...l, quantidade: +l.quantidade, base, opcional: +l.opcional === 1 || l.opcional === true };
      });
      idx.rec.set(r.id, r);
    }
  }

  const ing = (id) =>
    idx.ing.get(id) || {
      id,
      nome: id,
      unidade_base: "un",
      categoria_id: "basicos",
      validade_padrao_dias: 7,
      aberto_dias: null,
      kcal_100: 0,
      proteina_100: 0,
      carbo_100: 0,
      gordura_100: 0,
      fibra_100: 0,
    };
  const nomeIng = (id) => ing(id).nome;
  const categoria = (id) => idx.cat.get(id) || { nome: id, secao_mercado: "Outros", ordem: 99 };
  const receita = (id) => idx.rec.get(id);
  const ofertas = () => D.ofertas || [];
  // offers per ingredient (unit-price ranking, costing, split): built once per catalog load
  const cacheOfertas = new Map();
  const ofertasDe = (ingId) => {
    if (!cacheOfertas.size) for (const o of D.ofertas || []) (cacheOfertas.get(o.ingrediente_id) || cacheOfertas.set(o.ingrediente_id, []).get(o.ingrediente_id)).push(o);
    return cacheOfertas.get(ingId) || [];
  };
  let cacheLojas = null;
  const lojas = () => cacheLojas || (cacheLojas = [...new Set((D.ofertas || []).map((o) => o.loja))].sort());
  const ingredientesComOferta = () => { ofertasDe(""); return [...cacheOfertas.keys()]; };

  const buscar = (texto, n = 8) => {
    const t = CH.core.normalizarTermo(texto);
    if (!t) return [];
    const vistos = new Map();
    for (const s of idx.sin) {
      const p = s.termo.startsWith(t)
        ? 3
        : s.termo.split(" ").some((w) => w.startsWith(t))
        ? 2
        : s.termo.includes(t)
        ? 1
        : 0;
      if (p && (!vistos.has(s.id) || vistos.get(s.id) < p)) vistos.set(s.id, p);
    }
    return [...vistos.entries()]
      .sort((a, b) => b[1] - a[1] || ing(a[0]).nome.localeCompare(ing(b[0]).nome, "pt-BR"))
      .slice(0, n)
      .map(([id]) => ing(id));
  };

  const casar = (texto) => CH.core.casarIngrediente(texto, idx.sin);
  const paraBase = (qtd, unidade, ingId) =>
    CH.core.converterParaBase(qtd, unidade, { id: ingId, unidade_base: ing(ingId).unidade_base }, idx.uni, idx.conv);

  const unidadesPara = (ingId) => {
    const base = ing(ingId).unidade_base;
    const tipo = idx.uni[base] && idx.uni[base].tipo;
    return D.unidades.filter((u) => u.tipo === tipo || `${ingId}|${u.codigo}` in idx.conv).map((u) => u.codigo);
  };

  return { carregar, expandir, D, idx, ing, nomeIng, categoria, receita, ofertas, ofertasDe, lojas, ingredientesComOferta, buscar, casar, paraBase, unidadesPara };
})();
