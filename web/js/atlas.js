// atlas.js: Deep-Time World Cuisine Atlas (300,000 BCE - 2026 CE) + Brazil/LatAm Pantry Rescue.
// Mirrors comerbem/atlas.py offline in browser & standalone HTML (zero external URLs, strict CSP).
"use strict";
(() => {
  const I = (n, c) => CH.icone(n, c);
  const HOP_FIDELITY_DECAY = 0.96;
  const REVERSE_FIDELITY_FACTOR = 0.96;
  const DIJKSTRA_HOP_PENALTY = 0.04;

  const VOLUME_TO_ML = {
    ml: 1.0, l: 1000.0, tsp: 4.92892159375, tbsp: 14.78676478125,
    fl_oz: 29.5735295625, cup: 236.5882365, pint: 473.176473,
  };
  const MASS_TO_G = { g: 1.0, kg: 1000.0, oz: 28.349523125, lb: 453.59237 };
  const COUNT_UNITS = new Set(["piece", "clove", "sprig", "leaf", "pod", "pinch", "bunch", "stalk", "sheet", "whole"]);
  const FRACTIONS = [
    [0.0, ""], [0.125, "1/8"], [0.25, "1/4"], [1 / 3, "1/3"],
    [0.5, "1/2"], [2 / 3, "2/3"], [0.75, "3/4"], [1.0, "1"],
  ];

  const ORIGEM_ROTULO = {
    new_world: "Novo Mundo",
    old_world: "Velho Mundo",
    cosmopolitan: "Cosmopolita",
    paleo_wild: "Paleo / Silvestre",
  };
  const REGIAO_ROTULO = {
    brazil: "Brasil",
    latin_america: "América Latina",
    africa: "África",
    europe: "Europa & Atlântico",
    asia: "Ásia",
    middle_east: "Oriente Médio",
  };

  // ---------- Atlas Store & Offline Engines ----------
  const DB = {
    carregado: false,
    carregando: false,
    erro: null,
    coastlines: { rings: [] },
    epochs: [],
    pins: [],
    dishes: [],
    ingredients: [],
    substitutions: [],
    idx: {
      epochs: new Map(),
      pins: new Map(),
      dishes: new Map(),
      ings: new Map(),
      dishesByPin: new Map(),
      adj: new Map(),
      cbToAtlas: new Map(),
    },
  };

  function indexar() {
    DB.idx.epochs.clear();
    DB.idx.pins.clear();
    DB.idx.dishes.clear();
    DB.idx.ings.clear();
    DB.idx.dishesByPin.clear();
    DB.idx.adj.clear();
    DB.idx.cbToAtlas.clear();

    for (const e of DB.epochs) DB.idx.epochs.set(e.id, e);
    for (const p of DB.pins) DB.idx.pins.set(p.id, p);
    for (const i of DB.ingredients) {
      DB.idx.ings.set(i.id, i);
      if (i.comerbem_id) {
        const arr = DB.idx.cbToAtlas.get(i.comerbem_id) || [];
        arr.push(i.id);
        DB.idx.cbToAtlas.set(i.comerbem_id, arr);
      }
    }
    for (const d of DB.dishes) {
      DB.idx.dishes.set(d.id, d);
      const list = DB.idx.dishesByPin.get(d.pin_id) || [];
      list.push(d);
      DB.idx.dishesByPin.set(d.pin_id, list);
    }
    for (const edge of DB.substitutions) {
      const s = edge.source_ingredient_id;
      const t = edge.target_ingredient_id;
      if (!DB.idx.ings.has(s) || !DB.idx.ings.has(t)) continue;
      if (!DB.idx.adj.has(s)) DB.idx.adj.set(s, []);
      DB.idx.adj.get(s).push({
        edge_id: edge.id,
        source_id: s,
        target_id: t,
        ratio: +edge.ratio,
        ratio_basis: edge.ratio_basis || "mass",
        fidelity_score: +edge.fidelity_score,
        flavor_notes: edge.flavor_notes || "",
        culinary_adjustments: edge.culinary_adjustments || "",
        reversed_edge: false,
      });
      if (edge.bidirectional && +edge.ratio > 0) {
        if (!DB.idx.adj.has(t)) DB.idx.adj.set(t, []);
        DB.idx.adj.get(t).push({
          edge_id: edge.id + ":rev",
          source_id: t,
          target_id: s,
          ratio: +(1 / +edge.ratio).toFixed(6),
          ratio_basis: edge.ratio_basis || "mass",
          fidelity_score: Math.max(0.1, +(+edge.fidelity_score * REVERSE_FIDELITY_FACTOR).toFixed(4)),
          flavor_notes: "Reverso: " + (edge.flavor_notes || ""),
          culinary_adjustments: edge.culinary_adjustments || "",
          reversed_edge: true,
        });
      }
    }
  }

  function carregar(payload) {
    if (!payload || !Array.isArray(payload.pins) || !payload.pins.length) return false;
    DB.coastlines = payload.coastlines || { rings: [] };
    DB.epochs = (payload.epochs || []).slice().sort((a, b) => a.order - b.order);
    DB.pins = payload.pins || [];
    DB.dishes = payload.dishes || [];
    DB.ingredients = payload.ingredients || [];
    DB.substitutions = payload.substitutions || [];
    indexar();
    DB.carregado = true;
    DB.erro = null;
    if (!UI.pinId && DB.pins.length) {
      const br = DB.pins.find((p) => p.region_group === "brazil" && (!UI.epochId || p.epoch_id === UI.epochId));
      UI.pinId = (br || DB.pins[0]).id;
    }
    return true;
  }

  function tentarEmbutido() {
    if (DB.carregado) return true;
    if (CH.dados && CH.dados.D && CH.dados.D.atlas && carregar(CH.dados.D.atlas)) return true;
    try {
      const el = document.getElementById((CH.raiz && CH.raiz.dataset && CH.raiz.dataset.payload) || "ch-dados");
      if (el && el.textContent.trim()) {
        const parsed = JSON.parse(el.textContent);
        const raw = parsed.atlas || (parsed.catalogo && parsed.catalogo.atlas);
        if (raw && carregar(raw)) return true;
      }
    } catch (e) { /* ignore */ }
    return false;
  }

  async function garantirDados() {
    if (tentarEmbutido()) return true;
    if (DB.carregando) return false;
    if (CH.modo !== "server") {
      DB.erro = "Dados do Atlas não encontrados no modo offline.";
      return false;
    }
    DB.carregando = true;
    try {
      const resp = await fetch("api/atlas/bootstrap", { headers: { Accept: "application/json" } });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const data = await resp.json();
      const raw = data.atlas || data;
      if (!carregar(raw)) throw new Error("Payload do Atlas inválido.");
      return true;
    } catch (e) {
      DB.erro = (e && e.message) || String(e);
      return false;
    } finally {
      DB.carregando = false;
    }
  }

  // ---------- Dietary + Multi-hop Substitutions ----------
  function matchesDietary(ing, req = [], excl = [], modernOnly = false) {
    if (!ing) return false;
    if (modernOnly && ing.is_historical) return false;
    const flags = new Set((ing.dietary_flags || []).map((f) => String(f).toLowerCase()));
    for (const r of req) if (!flags.has(String(r).toLowerCase())) return false;
    const allg = new Set((ing.allergens || []).map((a) => String(a).toLowerCase()));
    for (const a of excl) if (allg.has(String(a).toLowerCase())) return false;
    return true;
  }

  function buildSubPath(sourceId, arcs) {
    const src = DB.idx.ings.get(sourceId);
    const dstId = arcs[arcs.length - 1].target_id;
    const dst = DB.idx.ings.get(dstId);
    let compound = 1.0, rawFid = 1.0;
    const flavor = [], adj = [];
    const steps = arcs.map((a) => {
      compound *= a.ratio;
      rawFid *= a.fidelity_score;
      if (a.flavor_notes && !flavor.includes(a.flavor_notes)) flavor.push(a.flavor_notes);
      if (a.culinary_adjustments && !adj.includes(a.culinary_adjustments)) adj.push(a.culinary_adjustments);
      return {
        edge_id: a.edge_id,
        source_id: a.source_id,
        source_name: (DB.idx.ings.get(a.source_id) || {}).name || a.source_id,
        target_id: a.target_id,
        target_name: (DB.idx.ings.get(a.target_id) || {}).name || a.target_id,
        ratio: a.ratio,
        fidelity_score: a.fidelity_score,
      };
    });
    const hops = steps.length;
    const fid = Math.max(0.01, Math.min(1.0, rawFid * Math.pow(HOP_FIDELITY_DECAY, Math.max(0, hops - 1))));
    return {
      source_id: sourceId,
      source_name: src ? src.name : sourceId,
      target_id: dstId,
      target_name: dst ? dst.name : dstId,
      target_comerbem_id: dst ? dst.comerbem_id : null,
      steps,
      compound_ratio: +compound.toFixed(4),
      fidelity_score: +fid.toFixed(4),
      hops,
      combined_flavor_notes: flavor.join(" -> "),
      combined_adjustments: adj.join(" | "),
    };
  }

  function findSubstitutions(sourceId, opts = {}) {
    const req = opts.requiredDietary || [];
    const excl = opts.excludeAllergens || [];
    const modernOnly = !!opts.modernOnly;
    const maxHops = opts.maxHops || 4;
    const limit = opts.limit || 8;
    const mode = opts.mode || "dijkstra";
    if (!DB.idx.ings.has(sourceId) || maxHops < 1) return [];

    if (mode === "bfs") {
      const q = [{ id: sourceId, arcs: [] }];
      const depthMap = new Map([[sourceId, 0]]);
      const disc = new Map();
      while (q.length) {
        const cur = q.shift();
        if (cur.arcs.length >= maxHops) continue;
        const neigh = (DB.idx.adj.get(cur.id) || []).slice().sort((a, b) => b.fidelity_score - a.fidelity_score);
        for (const arc of neigh) {
          const nd = cur.arcs.length + 1;
          if (depthMap.has(arc.target_id) && depthMap.get(arc.target_id) < nd) continue;
          const nextArcs = cur.arcs.concat([arc]);
          if (!depthMap.has(arc.target_id)) { depthMap.set(arc.target_id, nd); q.push({ id: arc.target_id, arcs: nextArcs }); }
          const ing = DB.idx.ings.get(arc.target_id);
          if (matchesDietary(ing, req, excl, modernOnly)) {
            const cand = buildSubPath(sourceId, nextArcs);
            const prev = disc.get(arc.target_id);
            if (!prev || (cand.hops === prev.hops && cand.fidelity_score > prev.fidelity_score)) disc.set(arc.target_id, cand);
          }
        }
      }
      return [...disc.values()].sort((a, b) => a.hops - b.hops || b.fidelity_score - a.fidelity_score).slice(0, limit);
    }

    const pq = [{ cost: 0, hops: 0, id: sourceId, vis: new Set([sourceId]), arcs: [] }];
    const best = new Map([[sourceId, 0]]);
    const found = new Map();
    while (pq.length) {
      pq.sort((a, b) => a.cost - b.cost || a.hops - b.hops);
      const cur = pq.shift();
      if (cur.arcs.length && !found.has(cur.id)) {
        const ing = DB.idx.ings.get(cur.id);
        if (matchesDietary(ing, req, excl, modernOnly)) found.set(cur.id, buildSubPath(sourceId, cur.arcs));
      }
      if (cur.hops >= maxHops) continue;
      for (const arc of DB.idx.adj.get(cur.id) || []) {
        if (cur.vis.has(arc.target_id)) continue;
        const nCost = cur.cost - Math.log(Math.max(arc.fidelity_score, 0.01)) + DIJKSTRA_HOP_PENALTY;
        const prev = best.get(arc.target_id);
        if (prev !== undefined && nCost >= prev + 1e-9) continue;
        best.set(arc.target_id, nCost);
        const nVis = new Set(cur.vis);
        nVis.add(arc.target_id);
        pq.push({ cost: nCost, hops: cur.hops + 1, id: arc.target_id, vis: nVis, arcs: cur.arcs.concat([arc]) });
      }
    }
    return [...found.values()].sort((a, b) => b.fidelity_score - a.fidelity_score || a.hops - b.hops).slice(0, limit);
  }

  function generateRecipePlan(dish, opts = {}) {
    const req = opts.requiredDietary || [];
    const excl = opts.excludeAllergens || [];
    const preferModern = opts.preferModern !== false;
    const items = [];
    let subCount = 0, wFid = 0, totalW = 0;

    for (const line of dish.ingredients || []) {
      const ing = DB.idx.ings.get(line.ingredient_id);
      if (!ing) continue;
      const wt = line.optional ? 0.4 : 1.0;
      totalW += wt;
      const violates = !matchesDietary(ing, req, excl, false);
      const needsModern = preferModern && Boolean(ing.is_historical);
      if (!violates && !needsModern) {
        items.push({ original_id: ing.id, original_name: ing.name, status: "keep", chosen_path: null, amount: line.amount, unit: line.unit });
        wFid += wt;
        continue;
      }
      let paths = findSubstitutions(ing.id, { requiredDietary: req, excludeAllergens: excl, modernOnly: preferModern, maxHops: 4, limit: 3 });
      if (!paths.length && preferModern) {
        paths = findSubstitutions(ing.id, { requiredDietary: req, excludeAllergens: excl, modernOnly: false, maxHops: 4, limit: 3 });
      }
      if (paths.length) {
        subCount += 1;
        wFid += wt * paths[0].fidelity_score;
        items.push({
          original_id: ing.id,
          original_name: ing.name,
          status: "substituted",
          chosen_path: paths[0],
          amount: +(line.amount * paths[0].compound_ratio).toFixed(2),
          unit: line.unit,
        });
      } else {
        items.push({ original_id: ing.id, original_name: ing.name, status: "unresolved", chosen_path: null, amount: line.amount, unit: line.unit });
      }
    }
    return {
      dish_id: dish.id,
      overall_fidelity: totalW ? +(wFid / totalW).toFixed(4) : 1.0,
      substituted_count: subCount,
      items,
    };
  }

  // ---------- Metric / Imperial Scaler ----------
  function fmtFrac(v, eighths = true) {
    if (v <= 0) return "0";
    const w = Math.floor(v), r = v - w;
    const cands = eighths ? FRACTIONS : FRACTIONS.filter((p) => p[1] !== "1/8");
    let best = cands[0];
    for (const c of cands) if (Math.abs(c[0] - r) < Math.abs(best[0] - r)) best = c;
    if (best[0] >= 1) return String(w + 1);
    if (!best[1]) return w === 0 ? (eighths ? "1/8" : "1/4") : String(w);
    return w > 0 ? `${w} ${best[1]}` : best[1];
  }
  const fmtMetricMass = (g) => (g >= 1000 ? `${+(g / 1000).toFixed(2)} kg` : g >= 10 ? `${Math.round(g)} g` : `${+g.toFixed(1)} g`);
  const fmtMetricVol = (ml) => (ml >= 1000 ? `${+(ml / 1000).toFixed(2)} L` : ml >= 10 ? `${Math.round(ml)} ml` : `${+ml.toFixed(1)} ml`);
  function fmtImpVol(ml) {
    const tsp = ml / VOLUME_TO_ML.tsp;
    if (tsp < 3) return `${fmtFrac(tsp, true)} tsp`;
    const tbsp = ml / VOLUME_TO_ML.tbsp;
    if (tbsp < 4) return `${fmtFrac(tbsp, false)} tbsp`;
    const cups = ml / VOLUME_TO_ML.cup;
    if (cups < 4) { const l = fmtFrac(cups, false); return `${l} ${["1/4", "1/3", "1/2", "2/3", "3/4", "1"].includes(l) ? "cup" : "cups"}`; }
    const pts = ml / VOLUME_TO_ML.pint;
    const l = fmtFrac(pts, false);
    return `${l} ${l === "1" ? "pint" : "pints"}`;
  }
  function fmtImpMass(g) {
    const oz = g / MASS_TO_G.oz;
    if (oz >= 16) {
      let lb = Math.floor(oz / 16), rem = +(oz - lb * 16).toFixed(1);
      if (rem >= 15.95) { lb += 1; rem = 0; }
      return rem < 0.2 ? `${lb} lb` : `${lb} lb ${rem} oz`;
    }
    return oz >= 1 ? `${+(Math.round(oz * 4) / 4).toFixed(2)} oz` : `${+oz.toFixed(2)} oz`;
  }

  function scaleDish(dish, targetServings) {
    const base = +(dish.base_servings || 4);
    const eff = Math.max(1, +(targetServings || base));
    const mult = eff / base;
    let totalG = 0, totalMl = 0;
    const items = (dish.ingredients || []).map((line) => {
      const ing = DB.idx.ings.get(line.ingredient_id);
      const u = String(line.unit || "g").toLowerCase();
      const dim = u in MASS_TO_G ? "mass" : u in VOLUME_TO_ML ? "volume" : COUNT_UNITS.has(u) ? "count" : "unknown";
      const amt = +line.amount * mult;
      let g = null, ml = null;
      const dens = ing && ing.density_g_per_ml ? +ing.density_g_per_ml : null;
      const uwt = ing && ing.unit_weight_g ? +ing.unit_weight_g : null;
      if (dim === "mass") { g = amt * MASS_TO_G[u]; if (dens) ml = g / dens; }
      else if (dim === "volume") { ml = amt * VOLUME_TO_ML[u]; if (dens) g = ml * dens; }
      else if (dim === "count" && uwt) { g = amt * uwt; if (dens) ml = g / dens; }
      if (g != null) totalG += g;
      if (ml != null) totalMl += ml;

      let metric = `${+amt.toFixed(1)} ${u}`, imperial = metric;
      if (dim === "count") {
        const c = `${+(Math.round(amt * 2) / 2)} ${u}`;
        metric = g != null ? `${c} (~${fmtMetricMass(g)})` : c;
        imperial = g != null ? `${c} (~${fmtImpMass(g)})` : c;
      } else if (dim === "volume" && ml != null) {
        metric = fmtMetricVol(ml) + (g != null ? ` (${fmtMetricMass(g)})` : "");
        imperial = fmtImpVol(ml);
      } else if (dim === "mass" && g != null) {
        metric = fmtMetricMass(g);
        imperial = fmtImpMass(g);
      }
      return {
        ingredient_id: line.ingredient_id,
        ingredient_name: ing ? ing.name : line.ingredient_id,
        comerbem_id: ing ? ing.comerbem_id : null,
        origin_world: ing ? ing.origin_world : null,
        role: line.role || "base",
        preparation: line.preparation || "",
        scaled_amount: +amt.toFixed(2),
        scaled_unit: u,
        grams: g != null ? +g.toFixed(1) : null,
        metric_display: metric,
        imperial_display: imperial,
      };
    });
    return { dish_id: dish.id, target_servings: eff, multiplier: +mult.toFixed(3), ingredients: items, total_grams: Math.round(totalG), total_ml: Math.round(totalMl) };
  }

  // ---------- Expiring Pantry-to-Atlas Rescue Bridge ----------
  function urgencyScore(daysLeft) {
    if (daysLeft <= 0) return 1.0;
    if (daysLeft <= 3) return 0.9 - daysLeft * 0.1;
    if (daysLeft <= 7) return 0.55 - (daysLeft - 3) * 0.05;
    return Math.max(0.05, 0.3 / Math.max(1, daysLeft / 7));
  }

  function matchPantryToAtlas(lots, filters = {}, limit = 8) {
    const active = (lots || []).filter((l) => l && (!l.status || l.status === "ativo") && !l.excluido && (+l.quantidade || 0) > 0 && !(l.ing && l.ing.basico));
    if (!active.length) return [];

    const directByAtlas = new Map();
    const sortedLots = active.slice().sort((a, b) => (a.dias ?? 14) - (b.dias ?? 14));
    for (const lot of sortedLots) {
      const cbId = lot.ingrediente_id;
      const planId = (lot.ing && lot.ing.planejar_como) || cbId;
      const ids = new Set([...(DB.idx.cbToAtlas.get(cbId) || []), ...(DB.idx.cbToAtlas.get(planId) || [])]);
      for (const aid of ids) {
        if (!directByAtlas.has(aid)) directByAtlas.set(aid, lot);
      }
    }

    function bridgeFor(dishIngId) {
      if (directByAtlas.has(dishIngId)) {
        return { kind: "direct", hops: 0, fidelity: 1.0, lot: directByAtlas.get(dishIngId), via: (DB.idx.ings.get(dishIngId) || {}).name };
      }
      const q = [{ id: dishIngId, fid: 1.0, depth: 0 }];
      const seen = new Map([[dishIngId, 0]]);
      let best = null, bestSc = -1;
      while (q.length) {
        const cur = q.shift();
        if (cur.depth >= 2) continue;
        for (const arc of DB.idx.adj.get(cur.id) || []) {
          const nd = cur.depth + 1;
          const nfid = cur.fid * arc.fidelity_score * (nd > 1 ? HOP_FIDELITY_DECAY : 1.0);
          if (directByAtlas.has(arc.target_id)) {
            const lot = directByAtlas.get(arc.target_id);
            const urg = urgencyScore(lot.dias ?? 14);
            const sc = (urg + 0.3) * nfid * (nd === 1 ? 0.92 : 0.80);
            if (sc > bestSc) {
              bestSc = sc;
              best = { kind: "bridged", hops: nd, fidelity: +nfid.toFixed(3), lot, via: (DB.idx.ings.get(arc.target_id) || {}).name };
            }
          }
          if (!seen.has(arc.target_id) || seen.get(arc.target_id) > nd) {
            seen.set(arc.target_id, nd);
            q.push({ id: arc.target_id, fid: nfid, depth: nd });
          }
        }
      }
      return best;
    }

    const out = [];
    for (const dish of DB.dishes) {
      const pin = DB.idx.pins.get(dish.pin_id);
      if (!pin) continue;
      if (filters.epochId && dish.epoch_id !== filters.epochId) continue;
      if (filters.focusLatam && !["brazil", "latin_america"].includes(pin.region_group)) continue;
      if (filters.lineage && !(dish.ingredients || []).some((l) => (DB.idx.ings.get(l.ingredient_id) || {}).origin_world === filters.lineage)) continue;

      const lines = dish.ingredients || [];
      if (!lines.length) continue;
      const direct = [], bridged = [], rescued = new Set();
      let urgSum = 0, covWt = 0;

      for (const l of lines) {
        const hit = bridgeFor(l.ingredient_id);
        if (!hit) continue;
        const lot = hit.lot;
        const days = lot.dias ?? 14;
        const urg = urgencyScore(days);
        rescued.add(lot.id || lot.ingrediente_id);
        if (hit.kind === "direct") {
          covWt += 1.0;
          urgSum += urg;
          direct.push({ ing: (DB.idx.ings.get(l.ingredient_id) || {}).name, lot_nome: (lot.ing && lot.ing.nome) || lot.ingrediente_id, dias: days });
        } else {
          const hw = (hit.hops === 1 ? 0.92 : 0.80) * hit.fidelity;
          covWt += hw;
          urgSum += urg * hw;
          bridged.push({ ing: (DB.idx.ings.get(l.ingredient_id) || {}).name, via: hit.via, lot_nome: (lot.ing && lot.ing.nome) || lot.ingrediente_id, hops: hit.hops, fidelity: hit.fidelity, dias: days });
        }
      }
      if (!direct.length && !bridged.length) continue;
      const cov = covWt / lines.length;
      const score = +(cov * 1.5 + urgSum * 2.2 + 0.25 * rescued.size).toFixed(3);
      out.push({
        dish,
        pin,
        score,
        coverage: +cov.toFixed(2),
        rescue_count: rescued.size,
        direct_matches: direct,
        bridged_matches: bridged,
      });
    }
    return out.sort((a, b) => b.score - a.score || b.coverage - a.coverage).slice(0, limit);
  }

  function comparePins(pinAId, pinBId) {
    const a = DB.idx.pins.get(pinAId);
    const b = DB.idx.pins.get(pinBId);
    if (!a || !b) return null;
    const dist = Math.round(CH.globo.haversineKm(+a.lat, +a.lon, +b.lat, +b.lon));
    const midA = (+a.start_year + +a.end_year) / 2;
    const midB = (+b.start_year + +b.end_year) / 2;
    const countLin = (pid) => {
      const c = { new_world: 0, old_world: 0, cosmopolitan: 0, paleo_wild: 0 };
      const seen = new Set();
      for (const d of DB.idx.dishesByPin.get(pid) || []) {
        for (const l of d.ingredients || []) {
          if (seen.has(l.ingredient_id)) continue;
          seen.add(l.ingredient_id);
          const ing = DB.idx.ings.get(l.ingredient_id);
          if (ing) c[ing.origin_world] = (c[ing.origin_world] || 0) + 1;
        }
      }
      return c;
    };
    const staplesA = new Set(a.staple_crops || []);
    const sharedStaples = (b.staple_crops || []).filter((s) => staplesA.has(s));
    return { a, b, dist, yearGap: Math.round(Math.abs(midB - midA)), sharedStaples, linA: countLin(pinAId), linB: countLin(pinBId) };
  }

  // ---------- UI State ----------
  const UI = {
    epochId: "",          // "" = all epochs
    focusLatam: false,
    lineage: "",          // "" | new_world | old_world | cosmopolitan | paleo_wild
    pinId: null,
    dishId: null,
    tunedDistKm: 0,
    servings: 4,
    unitMode: "metric",   // metric | imperial | both
    adaptModern: true,
    dietary: "",          // "" | vegan | gluten-free | dairy-free
    compareA: "tupi-guarani-costa",
    compareB: "colonial-bahia-reconcavo",
    globoCtrl: null,
  };

  function pinsFiltrados() {
    return DB.pins.filter((p) => {
      if (UI.epochId && p.epoch_id !== UI.epochId) return false;
      if (UI.focusLatam && !["brazil", "latin_america"].includes(p.region_group)) return false;
      if (UI.lineage) {
        const dishes = DB.idx.dishesByPin.get(p.id) || [];
        const ok = dishes.some((d) => (d.ingredients || []).some((l) => (DB.idx.ings.get(l.ingredient_id) || {}).origin_world === UI.lineage));
        if (!ok) return false;
      }
      return true;
    });
  }

  function fmtAno(y) {
    return y < 0 ? `${CH.fmt.num(Math.abs(y))} AEC` : `${y} EC`;
  }

  function renderPrato(dish, lots) {
    const plan = UI.adaptModern || UI.dietary
      ? generateRecipePlan(dish, {
          preferModern: UI.adaptModern,
          requiredDietary: UI.dietary ? [UI.dietary] : [],
        })
      : null;
    const planMap = new Map(plan ? plan.items.map((it) => [it.original_id, it]) : []);
    const scaled = scaleDish(dish, UI.servings);
    const haveIds = new Set(lots.map((l) => l.ingrediente_id));
    const faltantes = scaled.ingredients.filter((it) => it.comerbem_id && !haveIds.has(it.comerbem_id));

    return `
      <article class="ch-cartao ch-atlas-prato" data-prato="${CH.esc(dish.id)}">
        <header class="ch-cartao-topo">
          <div>
            <p class="ch-sobrancelha">${CH.esc(dish.historical_name || dish.course)}</p>
            <h3 class="ch-receita-nome">${CH.esc(dish.name_pt || dish.name)}</h3>
          </div>
          ${plan ? `<span class="ch-chip ch-chip--ok">Fidelidade ${Math.round(plan.overall_fidelity * 100)}%</span>` : ""}
        </header>
        <p class="ch-suave">${CH.esc(dish.summary_pt || dish.summary)}</p>
        <p class="ch-atlas-fonte"><strong>Fonte:</strong> ${CH.esc(dish.source_citation || "")}</p>
        <div class="ch-atlas-controles-prato">
          <div class="ch-atlas-porcoes">
            <span class="ch-rotulo">Porções</span>
            <button class="ch-botao ch-botao--icone" data-acao="atlas-porcao" data-delta="-1" type="button" aria-label="Diminuir porções">−</button>
            <strong class="ch-num">${UI.servings}</strong>
            <button class="ch-botao ch-botao--icone" data-acao="atlas-porcao" data-delta="1" type="button" aria-label="Aumentar porções">+</button>
          </div>
          ${CH.ui.seg("atlas-unidade", [["metric", "Métrico"], ["imperial", "Imperial"], ["both", "Ambos"]], UI.unitMode, "Sistema de medidas")}
          <label class="ch-check"><input type="checkbox" data-atlas-adapt ${UI.adaptModern ? "checked" : ""}><span>Adaptar à despensa</span></label>
          <select class="ch-entrada ch-atlas-dieta" data-atlas-dieta aria-label="Filtro alimentar">
            <option value="" ${UI.dietary === "" ? "selected" : ""}>Sem filtro</option>
            <option value="vegan" ${UI.dietary === "vegan" ? "selected" : ""}>Vegano</option>
            <option value="gluten-free" ${UI.dietary === "gluten-free" ? "selected" : ""}>Sem glúten</option>
            <option value="dairy-free" ${UI.dietary === "dairy-free" ? "selected" : ""}>Sem laticínios</option>
          </select>
        </div>
        <div class="ch-atlas-tabela-wrap">
          <table class="ch-tabela ch-atlas-tabela">
            <thead><tr><th>Ingrediente</th><th>Origem</th>${UI.unitMode !== "imperial" ? "<th>Métrico</th>" : ""}${UI.unitMode !== "metric" ? "<th>Imperial</th>" : ""}<th>Ponte / Despensa</th></tr></thead>
            <tbody>
              ${scaled.ingredients.map((it) => {
                const pi = planMap.get(it.ingredient_id);
                const subPath = pi && pi.status === "substituted" ? pi.chosen_path : null;
                const tem = it.comerbem_id && haveIds.has(it.comerbem_id);
                const origLbl = ORIGEM_ROTULO[it.origin_world] || it.origin_world || "—";
                const bridgeHtml = subPath
                  ? `<span class="ch-chip ch-chip--atencao">→ ${CH.esc(subPath.target_name)} (${subPath.hops}× · ${Math.round(subPath.fidelity_score * 100)}%)</span>`
                  : tem
                  ? `<span class="ch-chip ch-chip--ok">No estoque</span>`
                  : it.comerbem_id
                  ? `<span class="ch-suave">Mapeado</span>`
                  : `<span class="ch-suave">Histórico</span>`;
                return `<tr>
                  <td><b>${CH.esc(it.ingredient_name)}</b>${it.preparation ? `<br><span class="ch-suave">${CH.esc(it.preparation)}</span>` : ""}</td>
                  <td><span class="ch-chip ch-atlas-origem ch-atlas-origem--${CH.esc(it.origin_world || "cosmopolitan")}">${CH.esc(origLbl)}</span></td>
                  ${UI.unitMode !== "imperial" ? `<td class="ch-num">${CH.esc(it.metric_display)}</td>` : ""}
                  ${UI.unitMode !== "metric" ? `<td class="ch-num">${CH.esc(it.imperial_display)}</td>` : ""}
                  <td>${bridgeHtml}</td>
                </tr>`;
              }).join("")}
            </tbody>
          </table>
        </div>
        <details class="ch-atlas-passos"><summary>Modo de preparo (${(dish.preparation_steps || []).length} passos) · Total ~${scaled.total_grams} g</summary>
          <ol>${(dish.preparation_steps || []).map((s) => `<li>${CH.esc(s)}</li>`).join("")}</ol>
        </details>
        <div class="ch-botoes">
          <button class="ch-botao ch-botao--primario" data-acao="atlas-compras" data-dish="${CH.esc(dish.id)}" type="button" ${faltantes.length ? "" : "disabled"}>
            ${I("shopping-cart")} Enviar faltantes para Compras (${faltantes.length})
          </button>
        </div>
      </article>`;
  }

  function renderComparacao() {
    const cmp = comparePins(UI.compareA, UI.compareB);
    const opts = (sel) => DB.pins.map((p) => `<option value="${CH.esc(p.id)}" ${p.id === sel ? "selected" : ""}>${CH.esc(p.name)} (${fmtAno(p.start_year)})</option>`).join("");
    return `
      <section class="ch-cartao ch-atlas-comparar">
        <header class="ch-cartao-topo">
          <div><p class="ch-sobrancelha">Linha do tempo comparada</p><h2 class="ch-titulo-secao">Comparação Lado a Lado de Eras & Regiões</h2></div>
          ${cmp ? `<span class="ch-chip">${CH.fmt.num(cmp.yearGap)} anos · ${CH.fmt.num(cmp.dist)} km</span>` : ""}
        </header>
        <div class="ch-atlas-cmp-selects">
          <label class="ch-campo"><span class="ch-rotulo">Ponto A</span><select class="ch-entrada" data-atlas-cmp="a">${opts(UI.compareA)}</select></label>
          <label class="ch-campo"><span class="ch-rotulo">Ponto B</span><select class="ch-entrada" data-atlas-cmp="b">${opts(UI.compareB)}</select></label>
        </div>
        ${cmp ? `
          <div class="ch-atlas-cmp-grid">
            <div class="ch-atlas-cmp-col">
              <h3>${CH.esc(cmp.a.name)}</h3>
              <p class="ch-suave">${fmtAno(cmp.a.start_year)} – ${fmtAno(cmp.a.end_year)} · ${CH.esc(REGIAO_ROTULO[cmp.a.region_group] || cmp.a.region)}</p>
              <p><strong>Cultivos-base:</strong> ${CH.esc((cmp.a.staple_crops || []).join(", "))}</p>
              <p><strong>Técnicas:</strong> ${CH.esc((cmp.a.key_techniques || []).join(", "))}</p>
              <p class="ch-atlas-lin-pills">Novo Mundo: <b>${cmp.linA.new_world}</b> · Velho Mundo: <b>${cmp.linA.old_world}</b> · Paleo: <b>${cmp.linA.paleo_wild}</b></p>
            </div>
            <div class="ch-atlas-cmp-col">
              <h3>${CH.esc(cmp.b.name)}</h3>
              <p class="ch-suave">${fmtAno(cmp.b.start_year)} – ${fmtAno(cmp.b.end_year)} · ${CH.esc(REGIAO_ROTULO[cmp.b.region_group] || cmp.b.region)}</p>
              <p><strong>Cultivos-base:</strong> ${CH.esc((cmp.b.staple_crops || []).join(", "))}</p>
              <p><strong>Técnicas:</strong> ${CH.esc((cmp.b.key_techniques || []).join(", "))}</p>
              <p class="ch-atlas-lin-pills">Novo Mundo: <b>${cmp.linB.new_world}</b> · Velho Mundo: <b>${cmp.linB.old_world}</b> · Paleo: <b>${cmp.linB.paleo_wild}</b></p>
            </div>
          </div>
          ${cmp.sharedStaples.length ? `<p class="ch-suave">Elo comum: ${CH.esc(cmp.sharedStaples.join(", "))}</p>` : ""}
        ` : ""}
      </section>`;
  }

  function renderPantryRescue(lots, rescues) {
    return `
      <section class="ch-cartao ch-atlas-resgate">
        <header class="ch-cartao-topo">
          <div><p class="ch-sobrancelha">FEFO + Grafo de Substituição (1–2 saltos)</p><h2 class="ch-titulo-secao">Cozinhar da Despensa no Tempo</h2></div>
          <span class="ch-chip ch-chip--ok">${lots.length} lotes ativos</span>
        </header>
        ${!lots.length ? `<p class="ch-suave">Adicione ingredientes ao Estoque para descobrir pratos históricos que evitam desperdício hoje.</p>`
          : !rescues.length ? `<p class="ch-suave">Nenhum lote ativo casou com os filtros atuais do Atlas. Limpe o filtro de época ou linhagem para ampliar a busca.</p>`
          : `<div class="ch-atlas-resgate-lista">
              ${rescues.map((r) => `
                <article class="ch-atlas-resgate-card">
                  <div class="ch-atlas-resgate-topo">
                    <strong>${CH.esc(r.dish.name_pt || r.dish.name)}</strong>
                    <span class="ch-chip ch-chip--urgente">Salva ${r.rescue_count} ${r.rescue_count === 1 ? "lote" : "lotes"}</span>
                  </div>
                  <p class="ch-suave">${CH.esc(r.pin.name)} · ${fmtAno(r.pin.start_year)} · Cobertura ${Math.round(r.coverage * 100)}%</p>
                  <p class="ch-atlas-resgate-match">
                    ${r.direct_matches.map((m) => `<span class="ch-chip ch-chip--ok">${CH.esc(m.lot_nome)} (${m.dias}d)</span>`).join(" ")}
                    ${r.bridged_matches.map((m) => `<span class="ch-chip ch-chip--atencao">${CH.esc(m.lot_nome)} → ${CH.esc(m.ing)} (${m.hops} salto)</span>`).join(" ")}
                  </p>
                  <button class="ch-botao ch-botao--fantasma" data-acao="atlas-ir-prato" data-pin="${CH.esc(r.pin.id)}" data-dish="${CH.esc(r.dish.id)}" type="button">${I("globe")} Abrir no globo</button>
                </article>`).join("")}
            </div>`}
      </section>`;
  }

  function renderInspetor(activePin, pinDishes, activeDish, lots) {
    return `
      ${activePin ? `
        <article class="ch-cartao ch-atlas-pin-card">
          <header class="ch-cartao-topo">
            <div>
              <p class="ch-sobrancelha">${fmtAno(activePin.start_year)} – ${fmtAno(activePin.end_year)} · ${CH.esc(REGIAO_ROTULO[activePin.region_group] || activePin.region)}</p>
              <h2 class="ch-titulo-secao">${CH.esc(activePin.name)}</h2>
            </div>
            <span class="ch-chip">${CH.esc(activePin.era_label || "")}</span>
          </header>
          <p>${CH.esc(activePin.summary)}</p>
          <p class="ch-suave"><strong>Cultivos:</strong> ${CH.esc((activePin.staple_crops || []).join(", "))}</p>
          <p class="ch-suave"><strong>Técnicas:</strong> ${CH.esc((activePin.key_techniques || []).join(", "))}</p>
          ${pinDishes.length > 1 ? `<div class="ch-atlas-abas-prato">${pinDishes.map((d) => `<button class="ch-botao ${activeDish && d.id === activeDish.id ? "ch-botao--primario" : "ch-botao--fantasma"}" data-acao="atlas-prato" data-dish="${CH.esc(d.id)}" type="button">${CH.esc(d.name_pt || d.name)}</button>`).join("")}</div>` : ""}
        </article>
      ` : ""}
      ${activeDish ? renderPrato(activeDish, lots) : `<div class="ch-cartao"><p class="ch-suave">Nenhum prato corresponde aos filtros atuais.</p></div>`}
    `;
  }

  function render() {
    if (!DB.carregado) {
      if (DB.erro) {
        return `<header class="ch-tela-topo"><div><p class="ch-sobrancelha">300.000 AEC – 2026 EC</p><h1 class="ch-titulo">Atlas Culinário</h1></div></header>
          <div class="ch-vazio">${I("triangle-alert", "ch-vazio-icone")}<h3>Atlas indisponível</h3><p>${CH.esc(DB.erro)}</p></div>`;
      }
      return `<header class="ch-tela-topo"><div><p class="ch-sobrancelha">300.000 AEC – 2026 EC</p><h1 class="ch-titulo">Atlas Culinário</h1></div></header>
        <div class="ch-vazio">${I("globe", "ch-vazio-icone")}<h3>Carregando Atlas Mundial de Culinária…</h3><p>Preparando linhas costeiras e 9 épocas históricas offline.</p></div>`;
    }

    const pins = pinsFiltrados();
    const activePin = pins.find((p) => p.id === UI.pinId) || pins[0] || DB.pins[0];
    if (activePin && UI.pinId !== activePin.id) UI.pinId = activePin.id;

    const pinDishes = activePin ? (DB.idx.dishesByPin.get(activePin.id) || []) : [];
    const activeDish = pinDishes.find((d) => d.id === UI.dishId) || pinDishes[0] || null;
    if (activeDish && UI.dishId !== activeDish.id) {
      UI.dishId = activeDish.id;
      UI.servings = +(activeDish.base_servings || 4);
    }

    const lots = CH.loja.lotesAtivos();
    const rescues = matchPantryToAtlas(lots, { epochId: UI.epochId || null, focusLatam: UI.focusLatam, lineage: UI.lineage || null }, 6);

    const epochBtns = [
      `<button class="ch-atlas-epoca${UI.epochId === "" ? " ch-ativo" : ""}" data-acao="atlas-epoca" data-epoca="" type="button"><b>Todas (9)</b><span>300k AEC–2026</span></button>`,
      ...DB.epochs.map((ep) => `<button class="ch-atlas-epoca${UI.epochId === ep.id ? " ch-ativo" : ""}" data-acao="atlas-epoca" data-epoca="${CH.esc(ep.id)}" type="button">
        <b>${CH.esc(ep.name_pt || ep.name)}</b><span>${fmtAno(ep.start_year)} – ${fmtAno(ep.end_year)}</span></button>`),
    ].join("");

    const linOpts = [["", "Todos"], ["new_world", "Novo Mundo"], ["old_world", "Velho Mundo"], ["cosmopolitan", "Cosmopolita"], ["paleo_wild", "Paleo / Silvestre"]];

    return `
      <header class="ch-tela-topo ch-atlas-topo">
        <div>
          <p class="ch-sobrancelha">300.000 AEC – 2026 EC · ${DB.pins.length} regiões · ${DB.dishes.length} pratos</p>
          <h1 class="ch-titulo">Atlas Culinário Mundial</h1>
        </div>
        <div class="ch-atlas-atalhos">
          <button class="ch-botao ch-botao--fantasma" data-acao="atlas-preset" data-preset="brasil" type="button">Brasil</button>
          <button class="ch-botao ch-botao--fantasma" data-acao="atlas-preset" data-preset="latam" type="button">América Latina</button>
          <button class="ch-botao ch-botao--fantasma" data-acao="atlas-preset" data-preset="africa300k" type="button">África 300k AEC</button>
          <button class="ch-botao ch-botao--fantasma" data-acao="atlas-preset" data-preset="mundo" type="button">Mundo</button>
          <button class="ch-botao ${UI.focusLatam ? "ch-botao--primario" : "ch-botao--fantasma"}" data-acao="atlas-latam" type="button">Foco Brasil & LatAm</button>
        </div>
      </header>

      <section class="ch-atlas-filtros">
        <div class="ch-atlas-epocas" role="tablist" aria-label="Linha do tempo em 9 épocas">${epochBtns}</div>
        <div class="ch-atlas-linhagens" role="group" aria-label="Intercâmbio Colombiano">
          <span class="ch-rotulo">Intercâmbio Colombiano:</span>
          ${linOpts.map(([val, lbl]) => `<button class="ch-chip ${UI.lineage === val ? "ch-chip--ok" : ""}" data-acao="atlas-linhagem" data-lin="${val}" type="button">${lbl}</button>`).join("")}
        </div>
      </section>

      <div class="ch-atlas-palco">
        <section class="ch-cartao ch-atlas-globo-card">
          <div class="ch-globo-wrap">
            <canvas id="ch-globo-canvas" class="ch-globo-canvas" tabindex="0" aria-label="Globo culinário interativo 3D ortográfico"></canvas>
            <div class="ch-globo-zoom">
              <button class="ch-botao ch-botao--icone" data-acao="atlas-zoom" data-delta="0.2" type="button" aria-label="Aproximar globo">+</button>
              <button class="ch-botao ch-botao--icone" data-acao="atlas-zoom" data-delta="-0.2" type="button" aria-label="Afastar globo">−</button>
            </div>
          </div>
          <p class="ch-globo-sintonizado" id="ch-globo-sintonizado">
            ${activePin ? `Sintonizado: <b>${CH.esc(activePin.name)}</b> · ${pins.length} pontos ativos` : "Arraste ou use setas para girar o globo"}
          </p>
          <div class="ch-atlas-pins-rapidos">
            ${pins.slice(0, 8).map((p) => `<button class="ch-chip ${activePin && p.id === activePin.id ? "ch-chip--ok" : ""}" data-acao="atlas-ir-pin" data-pin="${CH.esc(p.id)}" type="button">${CH.esc(p.name.split("(")[0].trim())}</button>`).join("")}
          </div>
        </section>

        <section class="ch-atlas-inspetor" id="ch-atlas-inspetor">
          ${renderInspetor(activePin, pinDishes, activeDish, lots)}
        </section>
      </div>

      ${renderPantryRescue(lots, rescues)}
      ${renderComparacao()}
    `;
  }

  function depois(raizEl) {
    if (!DB.carregado && !DB.carregando && !DB.erro) {
      garantirDados().then((ok) => { if (ok && CH.ui.tela === "atlas") CH.ui.render(); });
      return;
    }
    if (!DB.carregado) return;
    const canvas = CH.$("#ch-globo-canvas", raizEl);
    if (!canvas || !CH.globo) return;
    if (UI.globoCtrl) UI.globoCtrl.destruir();

    const pins = pinsFiltrados();
    const activePin = pins.find((p) => p.id === UI.pinId) || pins[0];
    const lots = CH.loja.lotesAtivos();
    const rescues = matchPantryToAtlas(lots, { epochId: UI.epochId || null, focusLatam: UI.focusLatam, lineage: UI.lineage || null }, 20);
    const rescuePinIds = rescues.map((r) => r.pin.id);

    UI.globoCtrl = CH.globo.montar(canvas, {
      lat: activePin ? +activePin.lat : -15.5,
      lon: activePin ? +activePin.lon : -48.0,
      zoom: 1.25,
      coastlines: DB.coastlines,
      pins,
      allPins: DB.pins,
      rescuePinIds,
      selectedPinId: activePin ? activePin.id : null,
      onTune(pin, distKm) {
        UI.tunedDistKm = distKm;
        const lbl = CH.$("#ch-globo-sintonizado");
        if (lbl) lbl.innerHTML = `Sintonizado: <b>${CH.esc(pin.name)}</b> · ${distKm} km do centro`;
        if (UI.pinId !== pin.id) {
          UI.pinId = pin.id;
          UI.dishId = null;
          const pinDishes = DB.idx.dishesByPin.get(pin.id) || [];
          const activeDish = pinDishes[0] || null;
          if (activeDish) {
            UI.dishId = activeDish.id;
            UI.servings = +(activeDish.base_servings || 4);
          }
          const insp = CH.$("#ch-atlas-inspetor");
          if (insp) insp.innerHTML = renderInspetor(pin, pinDishes, activeDish, CH.loja.lotesAtivos());
        }
      },
      onSelect(pin) {
        UI.pinId = pin.id;
        UI.dishId = null;
        CH.ui.render();
      },
    });
  }

  // ---------- Event Handlers ----------
  CH.ui.registrar("atlas-epoca", (el) => {
    UI.epochId = el.dataset.epoca || "";
    const pins = pinsFiltrados();
    if (pins.length && !pins.some((p) => p.id === UI.pinId)) {
      const br = pins.find((p) => p.region_group === "brazil" || p.region_group === "latin_america");
      UI.pinId = (br || pins[0]).id;
      UI.dishId = null;
    }
    CH.ui.render();
  });

  CH.ui.registrar("atlas-latam", () => {
    UI.focusLatam = !UI.focusLatam;
    const pins = pinsFiltrados();
    if (pins.length && !pins.some((p) => p.id === UI.pinId)) {
      UI.pinId = pins[0].id;
      UI.dishId = null;
    }
    CH.ui.render();
  });

  CH.ui.registrar("atlas-linhagem", (el) => {
    UI.lineage = el.dataset.lin || "";
    CH.ui.render();
  });

  CH.ui.registrar("atlas-preset", (el) => {
    const p = CH.globo && CH.globo.PRESETS[el.dataset.preset];
    if (!p) return;
    if (el.dataset.preset === "africa300k") UI.epochId = "paleo-early-sapiens";
    const pins = pinsFiltrados();
    let nearest = null, best = Infinity;
    for (const pin of pins) {
      const d = CH.globo.haversineKm(p.lat, p.lon, +pin.lat, +pin.lon);
      if (d < best) { best = d; nearest = pin; }
    }
    if (nearest) { UI.pinId = nearest.id; UI.dishId = null; }
    CH.ui.render();
    if (UI.globoCtrl) UI.globoCtrl.irParaPreset(el.dataset.preset);
  });

  CH.ui.registrar("atlas-zoom", (el) => {
    if (!UI.globoCtrl) return;
    const cur = UI.globoCtrl.obterCentro();
    UI.globoCtrl.definirZoom(cur.zoom + (+el.dataset.delta || 0));
  });

  CH.ui.registrar("atlas-ir-pin", (el) => {
    UI.pinId = el.dataset.pin;
    UI.dishId = null;
    CH.ui.render();
  });

  CH.ui.registrar("atlas-ir-prato", (el) => {
    UI.pinId = el.dataset.pin;
    UI.dishId = el.dataset.dish;
    const d = DB.idx.dishes.get(UI.dishId);
    if (d) UI.servings = +(d.base_servings || 4);
    CH.ui.render();
  });

  CH.ui.registrar("atlas-prato", (el) => {
    UI.dishId = el.dataset.dish;
    const d = DB.idx.dishes.get(UI.dishId);
    if (d) UI.servings = +(d.base_servings || 4);
    CH.ui.render();
  });

  CH.ui.registrar("atlas-porcao", (el) => {
    UI.servings = Math.max(1, Math.min(48, UI.servings + (+el.dataset.delta || 0)));
    CH.ui.render();
  });

  CH.ui.registrar("atlas-compras", (el) => {
    const dish = DB.idx.dishes.get(el.dataset.dish);
    if (!dish) return;
    const scaled = scaleDish(dish, UI.servings);
    const have = new Set(CH.loja.lotesAtivos().map((l) => l.ingrediente_id));
    const missing = scaled.ingredients.filter((it) => it.comerbem_id && !have.has(it.comerbem_id));
    let n = 0;
    for (const it of missing) {
      const catIng = CH.dados.ing(it.comerbem_id);
      const qty = catIng.unidade_base === "un" ? Math.max(1, Math.round(it.scaled_amount)) : Math.round(it.grams || it.scaled_amount || 100);
      CH.tr.op("compras.salvar", {
        item: {
          id: CH.uuid(),
          ingrediente_id: it.comerbem_id,
          descricao: catIng.nome || it.ingredient_name,
          quantidade: qty,
          unidade: catIng.unidade_base || "g",
          origem: "atlas",
        },
      });
      n += 1;
    }
    CH.ui.aviso(n ? `${n} ${n === 1 ? "item enviado" : "itens enviados"} para a lista de Compras.` : "Todos os itens mapeados já estão no estoque.", n ? "ok" : "info");
  });

  CH.bus.on("seg", ({ nome, valor }) => {
    if (nome === "atlas-unidade") { UI.unitMode = valor; CH.ui.render(); }
  });

  CH.bus.on("change", (e) => {
    const t = e.target;
    if (!t) return;
    if (t.hasAttribute && t.hasAttribute("data-atlas-adapt")) { UI.adaptModern = t.checked; CH.ui.render(); }
    else if (t.hasAttribute && t.hasAttribute("data-atlas-dieta")) { UI.dietary = t.value; CH.ui.render(); }
    else if (t.dataset && t.dataset.atlasCmp) {
      if (t.dataset.atlasCmp === "a") UI.compareA = t.value;
      else UI.compareB = t.value;
      CH.ui.render();
    }
  });

  CH.atlas = {
    carregar,
    garantirDados,
    pinsFiltrados,
    findSubstitutions,
    generateRecipePlan,
    scaleDish,
    matchPantryToAtlas,
    comparePins,
    DB,
    UI,
  };

  CH.telas = CH.telas || {};
  CH.telas.atlas = {
    titulo: "Atlas",
    render,
    depois,
  };
})();
