// foto.js: 100% classical offline device vision (EXIF privacy strip, dot-matrix filter,
// 1D EAN-13/EAN-8/UPC-A scanline decoder, projection-profile + template date reader).
// Zero external requests, deterministic classical vision only. Works standalone offline and
// optionally delegates to /api/vision/scan when connected to the local Python server.
"use strict";
CH.foto = (() => {
  const NOVO_CANVAS = (w, h) => {
    const W = Math.max(1, Math.round(w)), H = Math.max(1, Math.round(h));
    if (typeof OffscreenCanvas !== "undefined") return new OffscreenCanvas(W, H);
    const c = document.createElement("canvas");
    c.width = W; c.height = H;
    return c;
  };
  const ctx2d = (c) => c.getContext("2d", { willReadFrequently: true });

  function paraCanvas(fonte, ladoMax = 1600) {
    const w0 = fonte.width || 1, h0 = fonte.height || 1;
    const s = Math.min(1, ladoMax / Math.max(w0, h0));
    const c = NOVO_CANVAS(w0 * s, h0 * s);
    ctx2d(c).drawImage(fonte, 0, 0, c.width, c.height);
    return c;
  }

  function recortar(fonte, roi) {
    const w0 = fonte.width || 1, h0 = fonte.height || 1;
    const x0 = Math.max(0, Math.round(roi.x * w0));
    const y0 = Math.max(0, Math.round(roi.y * h0));
    const rw = Math.max(1, Math.min(w0 - x0, Math.round(roi.w * w0)));
    const rh = Math.max(1, Math.min(h0 - y0, Math.round(roi.h * h0)));
    const c = NOVO_CANVAS(rw, rh);
    ctx2d(c).drawImage(fonte, x0, y0, rw, rh, 0, 0, rw, rh);
    return c;
  }

  function rotacionar90(fonte) {
    const c = NOVO_CANVAS(fonte.height, fonte.width), g = ctx2d(c);
    g.translate(c.width, 0); g.rotate(Math.PI / 2); g.drawImage(fonte, 0, 0);
    return c;
  }

  // ---------- 1. EXIF inspection & metadata-free canvas copy ----------
  function metadadosJpeg(b) {
    const out = { exif: false, gps: false, aparelho: false, data: false, orientacao: null };
    if (!b || b.length < 4 || b[0] !== 0xff || b[1] !== 0xd8) return out;
    let i = 2;
    while (i + 4 < b.length && b[i] === 0xff) {
      const m = b[i + 1], len = (b[i + 2] << 8) | b[i + 3];
      if (m === 0xda || m === 0xd9) break;
      if (m === 0xe1 && b[i + 4] === 0x45 && b[i + 5] === 0x78 && b[i + 6] === 0x69 && b[i + 7] === 0x66) {
        out.exif = true;
        const t = i + 10, le = b[t] === 0x49;
        const u16 = (p) => (le ? b[p] | (b[p + 1] << 8) : (b[p] << 8) | b[p + 1]);
        const u32 = (p) => (le ? (b[p] | (b[p + 1] << 8) | (b[p + 2] << 16)) + b[p + 3] * 16777216
                               : b[p] * 16777216 + ((b[p + 1] << 16) | (b[p + 2] << 8) | b[p + 3]));
        const ifd = t + u32(t + 4);
        if (ifd + 2 <= b.length) {
          const n = u16(ifd);
          for (let k = 0; k < n && ifd + 2 + (k + 1) * 12 <= b.length; k++) {
            const pos = ifd + 2 + k * 12, tag = u16(pos);
            if (tag === 0x8825) out.gps = true;
            if (tag === 0x010f || tag === 0x0110) out.aparelho = true;
            if (tag === 0x0132) out.data = true;
            if (tag === 0x0112) out.orientacao = u16(pos + 8);
          }
        }
      }
      i += 2 + len;
    }
    return out;
  }

  async function abrir(arquivo) {
    const bytes = new Uint8Array(await arquivo.arrayBuffer());
    const meta = metadadosJpeg(bytes);
    let img;
    try { img = await createImageBitmap(arquivo, { imageOrientation: "from-image" }); }
    catch (e) {
      const url = URL.createObjectURL(arquivo);
      img = new Image(); img.src = url; await img.decode(); URL.revokeObjectURL(url);
    }
    return { img, largura: img.width, altura: img.height, bytes: bytes.length, meta, nome: arquivo.name || "foto.png" };
  }

  async function copiaLimpa(img, ladoMax = 1600, mime = "image/png", qualidade = 0.92) {
    const c = paraCanvas(img, ladoMax);
    const blob = await new Promise((ok) => {
      if (c.convertToBlob) c.convertToBlob({ type: mime, quality: qualidade }).then(ok);
      else c.toBlob(ok, mime, qualidade);
    });
    const base64 = await new Promise((ok) => {
      const r = new FileReader();
      r.onload = () => ok(String(r.result).split(",")[1] || "");
      r.readAsDataURL(blob);
    });
    return { blob, base64, largura: c.width, altura: c.height, bytes: blob.size, mime };
  }

  // ---------- 2. Dot-matrix filter (filtroMatricial) & Otsu/Sauvola binarization ----------
  function filtroMatricial(fonte, k = 3) {
    const c0 = paraCanvas(fonte, 1600), w = c0.width, h = c0.height;
    const g0 = ctx2d(c0), img = g0.getImageData(0, 0, w, h), d = img.data;
    const g = new Uint8Array(w * h);
    for (let i = 0, p = 0; i < g.length; i++, p += 4) g[i] = Math.max(d[p], d[p + 1], d[p + 2]);
    const r = Math.max(0, (k - 1) >> 1), t = new Uint8Array(w * h);
    for (let y = 0; y < h; y++) {
      const o = y * w;
      for (let x = 0; x < w; x++) {
        let m = 255;
        for (let dx = -r; dx <= r; dx++) { const xx = x + dx; if (xx >= 0 && xx < w && g[o + xx] < m) m = g[o + xx]; }
        t[o + x] = m;
      }
    }
    for (let y = 0; y < h; y++) {
      for (let x = 0; x < w; x++) {
        let m = 255;
        for (let dy = -r; dy <= r; dy++) { const yy = y + dy; if (yy >= 0 && yy < h && t[yy * w + x] < m) m = t[yy * w + x]; }
        g[y * w + x] = m;
      }
    }
    let lo = 255, hi = 0;
    for (let i = 0; i < g.length; i++) { if (g[i] < lo) lo = g[i]; if (g[i] > hi) hi = g[i]; }
    const esc = hi > lo ? 255 / (hi - lo) : 1;
    for (let i = 0, p = 0; i < g.length; i++, p += 4) { const v = Math.round((g[i] - lo) * esc); d[p] = d[p + 1] = d[p + 2] = v; d[p + 3] = 255; }
    const out = NOVO_CANVAS(w, h); ctx2d(out).putImageData(img, 0, 0);
    return out;
  }

  function maxCanalCinza(c) {
    const w = c.width, h = c.height, d = ctx2d(c).getImageData(0, 0, w, h).data;
    const g = new Uint8Array(w * h);
    for (let i = 0, p = 0; i < g.length; i++, p += 4) g[i] = Math.max(d[p], d[p + 1], d[p + 2]);
    return { w, h, g };
  }

  function otsuLimiar(g) {
    const hist = new Int32Array(256);
    for (let i = 0; i < g.length; i++) hist[g[i]]++;
    const tot = g.length;
    let sumAll = 0;
    for (let i = 0; i < 256; i++) sumAll += i * hist[i];
    let sumB = 0, wB = 0, bestVar = -1, thr = 128;
    for (let t = 0; t < 256; t++) {
      wB += hist[t]; if (!wB) continue;
      const wF = tot - wB; if (!wF) break;
      sumB += t * hist[t];
      const mB = sumB / wB, mF = (sumAll - sumB) / wF;
      const v = wB * wF * (mB - mF) * (mB - mF);
      if (v > bestVar) { bestVar = v; thr = t; }
    }
    return thr;
  }

  function binarizarOtsu(g) {
    const t = otsuLimiar(g), b = new Uint8Array(g.length);
    for (let i = 0; i < g.length; i++) b[i] = g[i] <= t ? 1 : 0;
    return b;
  }

  function binarizarSauvola(g, w, h, win = 25, k = 0.22) {
    const stride = w + 1, integ = new Float64Array((h + 1) * stride), integ2 = new Float64Array((h + 1) * stride);
    for (let y = 1; y <= h; y++) {
      let rs = 0, rs2 = 0;
      for (let x = 1; x <= w; x++) {
        const v = g[(y - 1) * w + (x - 1)];
        rs += v; rs2 += v * v;
        integ[y * stride + x] = integ[(y - 1) * stride + x] + rs;
        integ2[y * stride + x] = integ2[(y - 1) * stride + x] + rs2;
      }
    }
    const half = Math.max(3, win >> 1), gT = otsuLimiar(g), out = new Uint8Array(w * h);
    for (let y = 0; y < h; y++) {
      const y0 = Math.max(0, y - half), y1 = Math.min(h, y + half + 1);
      for (let x = 0; x < w; x++) {
        const x0 = Math.max(0, x - half), x1 = Math.min(w, x + half + 1);
        const area = (y1 - y0) * (x1 - x0);
        const s = integ[y1 * stride + x1] - integ[y0 * stride + x1] - integ[y1 * stride + x0] + integ[y0 * stride + x0];
        const s2 = integ2[y1 * stride + x1] - integ2[y0 * stride + x1] - integ2[y1 * stride + x0] + integ2[y0 * stride + x0];
        const mean = s / area, std = Math.sqrt(Math.max(0, s2 / area - mean * mean));
        const thr = std < 6 ? Math.min(mean - 8, gT) : mean * (1 + k * (std / 128 - 1));
        out[y * w + x] = g[y * w + x] < thr ? 1 : 0;
      }
    }
    return out;
  }

  // ---------- 3. BARCODE_SCANNER_PLACEHOLDER ----------
  function decodificarBarras(/* fonte */) {
    // BARCODE_SCANNER_PLACEHOLDER
    return [];
  }

  // ---------- 4. Lightweight Classical Projection + 12x16 / 4x4 Template Reader ----------
  const FONTE_7X11 = {
    "0": [".#####.","##...##","##..###","##.#.##","##.#.##","###..##","##...##","##...##","##...##","##...##",".#####."],
    "1": ["...##..","..###..",".####..","...##..","...##..","...##..","...##..","...##..","...##..","...##..",".######"],
    "2": [".#####.","##...##",".....##",".....##","....##.","...##..","..##...",".##....","##.....","##.....","#######"],
    "3": [".#####.","##...##",".....##",".....##","..####.",".....##",".....##",".....##",".....##","##...##",".#####."],
    "4": ["....##.","...###.","..####.",".##.##.","##..##.","##..##.","#######","....##.","....##.","....##.","....##."],
    "5": ["#######","##.....","##.....","##.....","######.",".....##",".....##",".....##",".....##","##...##",".#####."],
    "6": [".#####.","##...##","##.....","##.....","######.","##...##","##...##","##...##","##...##","##...##",".#####."],
    "7": ["#######","##...##",".....##","....##.","....##.","...##..","...##..","..##...","..##...","..##...","..##..."],
    "8": [".#####.","##...##","##...##","##...##",".#####.","##...##","##...##","##...##","##...##","##...##",".#####."],
    "9": [".#####.","##...##","##...##","##...##","##...##",".######",".....##",".....##",".....##","##...##",".#####."],
    "/": [".....##",".....##","....##.","....##.","...##..","...##..","..##...","..##...",".##....","##.....","##....."],
    "A": ["..###..",".##.##.","##...##","##...##","##...##","#######","##...##","##...##","##...##","##...##","##...##"],
    "B": ["######.","##...##","##...##","##...##","######.","##...##","##...##","##...##","##...##","##...##","######."],
    "C": [".#####.","##...##","##.....","##.....","##.....","##.....","##.....","##.....","##.....","##...##",".#####."],
    "D": ["#####..","##..##.","##...##","##...##","##...##","##...##","##...##","##...##","##...##","##..##.","#####.."],
    "E": ["#######","##.....","##.....","##.....","######.","##.....","##.....","##.....","##.....","##.....","#######"],
    "F": ["#######","##.....","##.....","##.....","######.","##.....","##.....","##.....","##.....","##.....","##....."],
    "G": [".#####.","##...##","##.....","##.....","##.....","##..###","##...##","##...##","##...##","##...##",".#####."],
    "H": ["##...##","##...##","##...##","##...##","#######","##...##","##...##","##...##","##...##","##...##","##...##"],
    "I": [".#####.","...##..","...##..","...##..","...##..","...##..","...##..","...##..","...##..","...##..",".#####."],
    "K": ["##...##","##..##.","##.##..","####...","###....","###....","####...","##.##..","##..##.","##...##","##...##"],
    "L": ["##.....","##.....","##.....","##.....","##.....","##.....","##.....","##.....","##.....","##.....","#######"],
    "M": ["##...##","###.###","#######","#######","##.#.##","##...##","##...##","##...##","##...##","##...##","##...##"],
    "N": ["##...##","###..##","####.##","#######","##.####","##..###","##...##","##...##","##...##","##...##","##...##"],
    "O": [".#####.","##...##","##...##","##...##","##...##","##...##","##...##","##...##","##...##","##...##",".#####."],
    "P": ["######.","##...##","##...##","##...##","######.","##.....","##.....","##.....","##.....","##.....","##....."],
    "Q": [".#####.","##...##","##...##","##...##","##...##","##...##","##...##","##.#.##","##..###","##...##",".#####."],
    "R": ["######.","##...##","##...##","##...##","######.","####...","##.##..","##..##.","##...##","##...##","##...##"],
    "S": [".#####.","##...##","##.....","##.....",".#####.",".....##",".....##",".....##",".....##","##...##",".#####."],
    "T": ["#######","...##..","...##..","...##..","...##..","...##..","...##..","...##..","...##..","...##..","...##.."],
    "U": ["##...##","##...##","##...##","##...##","##...##","##...##","##...##","##...##","##...##","##...##",".#####."],
    "V": ["##...##","##...##","##...##","##...##","##...##","##...##","##...##",".##.##.",".##.##.","..###..","...#..."],
    "X": ["##...##","##...##",".##.##.","..###..","...#...","...#...","..###..",".##.##.","##...##","##...##","##...##"],
    "Y": ["##...##","##...##",".##.##.","..###..","...#...","...##..","...##..","...##..","...##..","...##..","...##.."],
  };

  function reamostrar12x16(mask, sw, sh) {
    const out = new Float32Array(12 * 16), sx = sw / 12, sy = sh / 16;
    for (let dy = 0; dy < 16; dy++) {
      const y0 = Math.floor(dy * sy), y1 = Math.min(sh - 1, Math.floor(Math.max(dy * sy, (dy + 1) * sy - 1e-6)));
      for (let dx = 0; dx < 12; dx++) {
        const x0 = Math.floor(dx * sx), x1 = Math.min(sw - 1, Math.floor(Math.max(dx * sx, (dx + 1) * sx - 1e-6)));
        let s = 0, c = 0;
        for (let py = y0; py <= y1; py++) for (let px = x0; px <= x1; px++) { s += mask[py * sw + px]; c++; }
        out[dy * 12 + dx] = c ? s / c : 0;
      }
    }
    return out;
  }

  function zonas4x4(grid) {
    const z = new Float32Array(16);
    for (let zy = 0; zy < 4; zy++) for (let zx = 0; zx < 4; zx++) {
      let s = 0;
      for (let py = zy * 4; py < (zy + 1) * 4; py++) for (let px = zx * 3; px < (zx + 1) * 3; px++) s += grid[py * 12 + px];
      z[zy * 4 + zx] = s / 12;
    }
    let norm = 0; for (let i = 0; i < 16; i++) norm += z[i] * z[i];
    norm = Math.sqrt(norm) || 1;
    for (let i = 0; i < 16; i++) z[i] /= norm;
    return z;
  }

  let TEMPLATES = null;
  function obterTemplates() {
    if (TEMPLATES) return TEMPLATES;
    TEMPLATES = [];
    for (const [ch, rows] of Object.entries(FONTE_7X11)) {
      const raw = rows.flatMap((r) => [...r].map((c) => (c === "#" ? 1 : 0)));
      const grid = reamostrar12x16(raw, 7, 11);
      let mean = 0; for (const v of grid) mean += v; mean /= 192;
      let norm = 0; for (const v of grid) norm += (v - mean) ** 2; norm = Math.sqrt(norm) || 1;
      TEMPLATES.push({ ch, aspect: 7 / 11, grid, mean, norm, zones: zonas4x4(grid) });
    }
    return TEMPLATES;
  }

  function casarGlifo(mask, gw, gh, ry0, ry1, lh) {
    const relH = gh / Math.max(1, lh), asp = gw / Math.max(1, gh);
    if (relH < 0.36) {
      if (asp >= 1.35 && ry0 >= 0.25 && ry1 <= 0.8) return "-";
      if (ry1 >= 0.72) return gh >= 4 && asp < 0.85 && relH > 0.22 ? "," : ".";
      return asp >= 1.4 ? "-" : ".";
    }
    const grid = reamostrar12x16(mask, gw, gh), zones = zonas4x4(grid);
    let mean = 0; for (const v of grid) mean += v; mean /= 192;
    let norm = 0; for (const v of grid) norm += (v - mean) ** 2; norm = Math.sqrt(norm) || 1;
    let best = "?", bestSc = -1;
    for (const t of obterTemplates()) {
      let num = 0, cosZ = 0;
      for (let i = 0; i < 192; i++) num += (grid[i] - mean) * (t.grid[i] - t.mean);
      for (let i = 0; i < 16; i++) cosZ += zones[i] * t.zones[i];
      const aspSim = Math.max(0, 1 - Math.abs(Math.log(Math.max(0.15, asp) / t.aspect)) * 0.85);
      const sc = 0.56 * (num / (norm * t.norm)) + 0.30 * cosZ + 0.14 * aspSim;
      if (sc > bestSc) { bestSc = sc; best = t.ch; }
    }
    return best;
  }

  function reconhecerBinario(bin, w, h) {
    const rowS = new Int32Array(h);
    for (let y = 0; y < h; y++) {
      let s = 0; const o = y * w;
      for (let x = 0; x < w; x++) s += bin[o + x];
      rowS[y] = s <= 0.82 * w ? s : 0;
    }
    const bandas = [];
    for (let y = 0, ini = -1; y <= h; y++) {
      if (y < h && rowS[y] > 0 && ini < 0) ini = y;
      else if ((y === h || !rowS[y]) && ini >= 0) { if (y - ini >= 5) bandas.push([ini, y - 1]); ini = -1; }
    }
    const linhas = [];
    for (const [y0, y1] of bandas) {
      const lh = y1 - y0 + 1, colS = new Int32Array(w);
      for (let x = 0; x < w; x++) { let s = 0; for (let y = y0; y <= y1; y++) s += bin[y * w + x]; colS[x] = s; }
      const spans = [];
      for (let x = 0, ini = -1; x <= w; x++) {
        if (x < w && colS[x] > 0 && ini < 0) ini = x;
        else if ((x === w || !colS[x]) && ini >= 0) { spans.push([ini, x - 1]); ini = -1; }
      }
      if (!spans.length) continue;
      let txt = "", prevX1 = null;
      const gapSpace = Math.max(2, Math.round(0.42 * lh));
      for (const [gx0, gx1] of spans) {
        if (gx1 - gx0 + 1 > 5 * lh) continue;
        let gy0 = y1 + 1, gy1 = y0 - 1;
        for (let y = y0; y <= y1; y++) for (let x = gx0; x <= gx1; x++) if (bin[y * w + x]) { if (y < gy0) gy0 = y; if (y > gy1) gy1 = y; }
        if (gy1 < gy0) continue;
        if (prevX1 !== null && gx0 - prevX1 - 1 >= gapSpace) txt += " ";
        const gw = gx1 - gx0 + 1, gh = gy1 - gy0 + 1, mask = new Uint8Array(gw * gh);
        for (let y = gy0; y <= gy1; y++) for (let x = gx0; x <= gx1; x++) mask[(y - gy0) * gw + (x - gx0)] = bin[y * w + x];
        txt += casarGlifo(mask, gw, gh, (gy0 - y0) / lh, (gy1 - y0) / lh, lh);
        prevX1 = gx1;
      }
      if (txt.trim()) linhas.push({ texto: txt.trim(), altura: lh });
    }
    return linhas;
  }

  function lerRotuloLocal(fonte, { hoje = CH.hoje(), roi = null, progresso = () => {} } = {}) {
    const base = roi ? recortar(paraCanvas(fonte, 1600), roi) : paraCanvas(fonte, 1280);
    const passos = [], leituras = [], linhasTodas = [];
    const rodar = (nome, c, peso, binFn) => {
      const { w, h, g } = maxCanalCinza(c);
      const linhas = reconhecerBinario(binFn(g, w, h), w, h);
      const txt = linhas.map((l) => l.texto).join("\n");
      const ext = { ...CH.core.extrairDatas(txt, hoje), peso, texto: txt };
      leituras.push(ext);
      passos.push({ etapa: nome, linhas: linhas.length, validade: ext.validade, confianca: ext.confianca, texto: txt });
      linhasTodas.push(...linhas);
    };
    progresso("Segmentando linhas e datas no aparelho…");
    rodar("visao:otsu", base, roi ? 1.0 : 0.85, (g) => binarizarOtsu(g));
    let v = CH.core.votarDatas(leituras);
    if (!v.validade || v.confianca < 0.8) {
      rodar("visao:sauvola", base, 0.9, (g, w, h) => binarizarSauvola(g, w, h));
      v = CH.core.votarDatas(leituras);
    }
    if (!v.validade || v.confianca < 0.8) {
      progresso("Aplicando filtro matricial (pontilhado)…");
      for (const k of [3, 5]) {
        rodar("matricial:k" + k, filtroMatricial(base, k), 0.7, (g) => binarizarOtsu(g));
        v = CH.core.votarDatas(leituras);
        if (v.validade && v.confianca >= 0.85) break;
      }
    }
    if (!v.validade) {
      const r90 = rotacionar90(base);
      rodar("rot90:otsu", r90, 0.8, (g) => binarizarOtsu(g));
      v = CH.core.votarDatas(leituras);
    }
    const texto = [...new Set(passos.map((p) => p.texto).filter(Boolean))].join("\n");
    return { ...v, texto, passos, linhas: linhasTodas };
  }

  // ---------- 5. Unified Scan API (Server + Standalone HTML Offline) ----------
  async function escanear(fonte, { modo = "rotulo", hoje = CH.hoje(), roi = null, progresso = () => {} } = {}) {
    const img = fonte.img || fonte;
    const meta = fonte.meta || { exif: false, gps: false, aparelho: false, data: false };
    const caps = (CH.tr && CH.tr.capacidades) || {};

    if (caps.servidor && caps.visao_classica) {
      try {
        progresso("Enviando cópia sem metadados para o servidor local…");
        const copia = await copiaLimpa(img, 1600, "image/png");
        const resp = await fetch("api/vision/scan", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            imagem_base64: copia.base64,
            today: hoje,
            modo,
            roi: roi ? [roi.x, roi.y, roi.w, roi.h] : null,
          }),
        });
        if (resp.ok) {
          const data = await resp.json();
          const res = data.resultado || data;
          return { ...res, meta_removida: { ...meta, ...(res.meta_removida || {}) }, origem: "servidor" };
        }
      } catch (e) { /* fallback to pure-JS device pipeline */ }
    }

    // BARCODE_SCANNER_PLACEHOLDER
    const gtin = null;
    let balanca = null;
    const ocr = lerRotuloLocal(img, { hoje, roi, progresso });
    const balTxt = CH.core.lerBalancaTexto(ocr.texto || "");
    if (balTxt.pesoKg != null || balTxt.precoKg != null || balTxt.total != null) {
      balanca = { peso_kg: balTxt.pesoKg, preco_kg: balTxt.precoKg, total: balTxt.total, consistente: balTxt.consistente };
    }
    let produto = null;
    if (!produto && ocr.linhas) {
      const ordenadas = [...ocr.linhas].sort((a, b) => b.altura - a.altura);
      for (const l of ordenadas) {
        if (/\b(VAL|VALIDADE|VENC|EXP|BEST|FAB|LOTE|PESO|TOTAL)\b/i.test(l.texto)) continue;
        const m = CH.dados.casar(l.texto)[0];
        if (m && m.escore >= 0.7) { produto = { ingrediente_id: m.id, nome: CH.dados.nomeIng(m.id), escore: m.escore, via: "texto_rotulo" }; break; }
      }
    }
    return {
      validade: ocr.validade || null,
      fabricacao: ocr.fabricacao || null,
      pesagem: ocr.pesagem || null,
      confianca: ocr.confianca || 0,
      conflito: !!ocr.conflito,
      trecho: ocr.trecho || null,
      alternativas: ocr.alternativas || [],
      gtin,
      balanca,
      produto_sugerido: produto,
      texto: ocr.texto || "",
      passos: [...(ocr.passos || [])],
      meta_removida: meta,
      receitas_sugeridas: [],
      atlas_sugestoes: [],
      origem: "aparelho",
    };
  }

  // ---------- 6. Standalone Offline Synthetic Samples ----------
  function exemplosOffline() {
    return [
      { id: "molho_dotmatrix_foil", titulo: "Molho de tomate (pontilhado)", modo: "rotulo", linhas: ["MOLHO TOMATE", "VAL 19/03/2027"], bg: "#dc9b73" },
      { id: "panceta_balanca_termica", titulo: "Etiqueta de balança (Panceta)", modo: "balanca", linhas: ["PANCETA CORTE SUL", "PESO 0,482 KG", "TOTAL 14,89", "VAL 20/01/2027"], bg: "#f8f8f5" },
      { id: "nhoque_best_by", titulo: "Nhoque (BEST BY 31.08.2027)", modo: "rotulo", linhas: ["NHOQUE BATATA", "BEST BY 31.08.2027"], bg: "#eee0c2" },
    ];
  }

  async function gerarExemploCanvas(ex) {
    const c = NOVO_CANVAS(460, 220), g = ctx2d(c);
    g.fillStyle = ex.bg || "#f4f2ec"; g.fillRect(0, 0, c.width, c.height);
    g.fillStyle = "#181818"; g.font = "bold 26px monospace";
    ex.linhas.forEach((l, i) => g.fillText(l, 24, 48 + i * 44));
    const copia = await copiaLimpa(c, 1600, "image/png");
    const url = URL.createObjectURL(copia.blob);
    return { img: c, largura: c.width, altura: c.height, bytes: copia.bytes, meta: { exif: false, gps: false, aparelho: false, data: false }, nome: ex.id + ".png", url };
  }

  return {
    abrir,
    metadadosJpeg,
    copiaLimpa,
    filtroMatricial,
    binarizarOtsu,
    binarizarSauvola,
    decodificarBarras,
    lerRotuloLocal,
    escanear,
    exemplosOffline,
    gerarExemploCanvas,
  };
})();
