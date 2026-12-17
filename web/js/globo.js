// globo.js: Pure HTML5 2D Canvas rotatable orthographic globe with Radio-Garden tuning reticle.
// Zero WebGL/GPU, zero external network requests, keyboard + mouse + touch friendly.
"use strict";
CH.globo = (() => {
  const DEG = Math.PI / 180;
  const RAD = 180 / Math.PI;

  const PRESETS = {
    brasil: { lat: -15.5, lon: -48.0, zoom: 1.45, rotulo: "Brasil" },
    latam: { lat: -10.0, lon: -68.0, zoom: 1.2, rotulo: "América Latina" },
    africa300k: { lat: 6.0, lon: 18.0, zoom: 1.15, rotulo: "África 300k AEC" },
    mundo: { lat: 10.0, lon: -15.0, zoom: 1.0, rotulo: "Mundo" },
  };

  function haversineKm(lat1, lon1, lat2, lon2) {
    const R = 6371.0;
    const p1 = lat1 * DEG;
    const p2 = lat2 * DEG;
    const dp = (lat2 - lat1) * DEG;
    const dl = (lon2 - lon1) * DEG;
    const a = Math.sin(dp / 2) ** 2 + Math.cos(p1) * Math.cos(p2) * Math.sin(dl / 2) ** 2;
    return 2 * R * Math.asin(Math.min(1, Math.sqrt(a)));
  }

  function clampLat(lat) {
    return Math.max(-85, Math.min(85, lat));
  }

  function wrapLon(lon) {
    let x = ((lon + 180) % 360 + 360) % 360 - 180;
    return x;
  }

  function project(lat, lon, centerLat, centerLon, cx, cy, radius) {
    const phi = lat * DEG;
    const lam = lon * DEG;
    const phi0 = centerLat * DEG;
    const lam0 = centerLon * DEG;
    const dlam = lam - lam0;
    const sinPhi = Math.sin(phi);
    const cosPhi = Math.cos(phi);
    const sinPhi0 = Math.sin(phi0);
    const cosPhi0 = Math.cos(phi0);
    const cosDlam = Math.cos(dlam);

    const cosC = sinPhi0 * sinPhi + cosPhi0 * cosPhi * cosDlam;
    const x = cx + radius * cosPhi * Math.sin(dlam);
    const y = cy - radius * (cosPhi0 * sinPhi - sinPhi0 * cosPhi * cosDlam);
    return { x, y, cosC, visible: cosC >= 0 };
  }

  function montar(canvas, opts = {}) {
    if (!canvas || !canvas.getContext) return null;
    const ctx = canvas.getContext("2d");
    const estado = {
      lat: opts.lat ?? -15.5,
      lon: opts.lon ?? -48.0,
      zoom: opts.zoom ?? 1.25,
      targetLat: null,
      targetLon: null,
      targetZoom: null,
      coastlines: opts.coastlines || { rings: [] },
      pins: opts.pins || [],
      allPins: opts.allPins || opts.pins || [],
      rescuePinIds: new Set(opts.rescuePinIds || []),
      selectedPinId: opts.selectedPinId || null,
      tunedPinId: null,
      dragging: false,
      movedPx: 0,
      lastX: 0,
      lastY: 0,
      velLat: 0,
      velLon: 0,
      pulsePhase: 0,
      rafId: 0,
      destroyed: false,
      screenPins: [],
    };

    const onTune = typeof opts.onTune === "function" ? opts.onTune : null;
    const onSelect = typeof opts.onSelect === "function" ? opts.onSelect : null;

    function colors() {
      const dark =
        document.documentElement.dataset.theme === "dark" ||
        (CH.raiz && CH.raiz.dataset.theme === "dark");
      return dark
        ? {
            oceanTop: "#0f2438",
            oceanBot: "#081421",
            rim: "rgba(96, 165, 250, 0.28)",
            graticule: "rgba(148, 163, 184, 0.14)",
            equator: "rgba(56, 189, 248, 0.28)",
            landFill: "#1f3a33",
            landStroke: "rgba(167, 243, 208, 0.35)",
            dimPin: "rgba(148, 163, 184, 0.35)",
            reticle: "#fbbf24",
            labelBg: "rgba(15, 23, 42, 0.86)",
            labelFg: "#f8fafc",
          }
        : {
            oceanTop: "#d9ecf5",
            oceanBot: "#b3d4e6",
            rim: "rgba(15, 118, 110, 0.24)",
            graticule: "rgba(15, 23, 42, 0.08)",
            equator: "rgba(15, 118, 110, 0.24)",
            landFill: "#e6dec8",
            landStroke: "#7f7256",
            dimPin: "rgba(100, 116, 139, 0.32)",
            reticle: "#b45309",
            labelBg: "rgba(255, 255, 255, 0.92)",
            labelFg: "#1e293b",
          };
    }

    function resize() {
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const rect = canvas.getBoundingClientRect();
      const w = Math.max(260, Math.round(rect.width || 420));
      const h = Math.max(260, Math.round(rect.height || 420));
      if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
        canvas.width = Math.round(w * dpr);
        canvas.height = Math.round(h * dpr);
      }
      return { w, h, dpr };
    }

    function drawRing(ring, cx, cy, r, cLat, cLon) {
      if (!ring || ring.length < 2) return;
      let started = false;
      let prevVis = false;
      for (let i = 0; i < ring.length; i++) {
        const pt = ring[i];
        const p = project(pt[1], pt[0], cLat, cLon, cx, cy, r);
        if (p.visible) {
          if (!started || !prevVis) {
            // Clamp jump from horizon onto path
            ctx.moveTo(p.x, p.y);
            started = true;
          } else {
            ctx.lineTo(p.x, p.y);
          }
          prevVis = true;
        } else {
          // Project clipped point onto rim so landmass fill stays clean along horizon
          const dx = p.x - cx;
          const dy = p.y - cy;
          const mag = Math.hypot(dx, dy) || 1;
          const rx = cx + (dx / mag) * r;
          const ry = cy + (dy / mag) * r;
          if (!started) {
            ctx.moveTo(rx, ry);
            started = true;
          } else {
            ctx.lineTo(rx, ry);
          }
          prevVis = false;
        }
      }
      ctx.closePath();
    }

    function drawGraticule(cx, cy, r, cLat, cLon, pal) {
      ctx.save();
      ctx.lineWidth = 0.8;
      // Parallels
      for (let lat = -60; lat <= 60; lat += 30) {
        ctx.strokeStyle = lat === 0 ? pal.equator : pal.graticule;
        ctx.beginPath();
        let pen = false;
        for (let lon = -180; lon <= 180; lon += 6) {
          const p = project(lat, lon, cLat, cLon, cx, cy, r);
          if (p.visible) {
            if (!pen) { ctx.moveTo(p.x, p.y); pen = true; }
            else ctx.lineTo(p.x, p.y);
          } else {
            pen = false;
          }
        }
        ctx.stroke();
      }
      // Meridians
      ctx.strokeStyle = pal.graticule;
      for (let lon = -180; lon < 180; lon += 30) {
        ctx.beginPath();
        let pen = false;
        for (let lat = -84; lat <= 84; lat += 6) {
          const p = project(lat, lon, cLat, cLon, cx, cy, r);
          if (p.visible) {
            if (!pen) { ctx.moveTo(p.x, p.y); pen = true; }
            else ctx.lineTo(p.x, p.y);
          } else {
            pen = false;
          }
        }
        ctx.stroke();
      }
      ctx.restore();
    }

    function findNearestToCenter() {
      const list = estado.pins.length ? estado.pins : estado.allPins;
      if (!list.length) return null;
      let best = null;
      let bestKm = Infinity;
      for (const pin of list) {
        const km = haversineKm(estado.lat, estado.lon, +pin.lat, +pin.lon);
        if (km < bestKm) {
          bestKm = km;
          best = pin;
        }
      }
      return best ? { pin: best, distanceKm: bestKm } : null;
    }

    function notifyTuning(force = false) {
      const hit = findNearestToCenter();
      if (!hit) return;
      if (force || hit.pin.id !== estado.tunedPinId) {
        estado.tunedPinId = hit.pin.id;
        if (onTune) onTune(hit.pin, Math.round(hit.distanceKm));
      }
    }

    function draw() {
      if (estado.destroyed) return;
      const { w, h, dpr } = resize();
      const pal = colors();
      ctx.save();
      ctx.scale(dpr, dpr);
      ctx.clearRect(0, 0, w, h);

      const cx = w / 2;
      const cy = h / 2;
      const r = Math.min(w, h) * 0.43 * estado.zoom;

      // Sphere clip + ocean gradient
      ctx.save();
      ctx.beginPath();
      ctx.arc(cx, cy, r, 0, Math.PI * 2);
      ctx.clip();

      const grad = ctx.createRadialGradient(cx - r * 0.28, cy - r * 0.28, r * 0.1, cx, cy, r);
      grad.addColorStop(0, pal.oceanTop);
      grad.addColorStop(1, pal.oceanBot);
      ctx.fillStyle = grad;
      ctx.fillRect(cx - r, cy - r, r * 2, r * 2);

      drawGraticule(cx, cy, r, estado.lat, estado.lon, pal);

      // Coastline polygons
      const rings = (estado.coastlines && estado.coastlines.rings) || [];
      ctx.fillStyle = pal.landFill;
      ctx.strokeStyle = pal.landStroke;
      ctx.lineWidth = 0.9;
      for (let i = 0; i < rings.length; i++) {
        ctx.beginPath();
        drawRing(rings[i], cx, cy, r, estado.lat, estado.lon);
        ctx.fill();
        ctx.stroke();
      }

      // Dimmed inactive-epoch pins (subtle historical context)
      const activeIds = new Set(estado.pins.map((p) => p.id));
      for (const pin of estado.allPins) {
        if (activeIds.has(pin.id)) continue;
        const p = project(+pin.lat, +pin.lon, estado.lat, estado.lon, cx, cy, r);
        if (!p.visible) continue;
        ctx.fillStyle = pal.dimPin;
        ctx.beginPath();
        ctx.arc(p.x, p.y, 2.5, 0, Math.PI * 2);
        ctx.fill();
      }

      // Active glowing pins + pantry rescue halos
      estado.screenPins = [];
      const pulse = 0.5 + 0.5 * Math.sin(estado.pulsePhase);
      for (const pin of estado.pins) {
        const p = project(+pin.lat, +pin.lon, estado.lat, estado.lon, cx, cy, r);
        if (!p.visible) continue;
        const isSel = pin.id === (estado.selectedPinId || estado.tunedPinId);
        const isRescue = estado.rescuePinIds.has(pin.id);
        const color = pin.accent_color || "#0f766e";

        if (isRescue) {
          ctx.strokeStyle = `rgba(16, 185, 129, ${0.42 + 0.35 * pulse})`;
          ctx.lineWidth = 2;
          ctx.beginPath();
          ctx.arc(p.x, p.y, 9 + 4 * pulse, 0, Math.PI * 2);
          ctx.stroke();
        }
        if (isSel) {
          ctx.strokeStyle = pal.reticle;
          ctx.lineWidth = 2;
          ctx.beginPath();
          ctx.arc(p.x, p.y, 10, 0, Math.PI * 2);
          ctx.stroke();
        }

        ctx.fillStyle = color;
        ctx.beginPath();
        ctx.arc(p.x, p.y, isSel ? 6.2 : 4.6, 0, Math.PI * 2);
        ctx.fill();
        ctx.strokeStyle = "#ffffff";
        ctx.lineWidth = 1.4;
        ctx.stroke();

        estado.screenPins.push({ pin, x: p.x, y: p.y });
      }
      ctx.restore();

      // Atmospheric sphere outline
      ctx.strokeStyle = pal.rim;
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.arc(cx, cy, r, 0, Math.PI * 2);
      ctx.stroke();

      // Central Radio-Garden tuning reticle
      ctx.save();
      ctx.strokeStyle = pal.reticle;
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      ctx.arc(cx, cy, 14, 0, Math.PI * 2);
      ctx.moveTo(cx - 22, cy);
      ctx.lineTo(cx - 8, cy);
      ctx.moveTo(cx + 8, cy);
      ctx.lineTo(cx + 22, cy);
      ctx.moveTo(cx, cy - 22);
      ctx.lineTo(cx, cy - 8);
      ctx.moveTo(cx, cy + 8);
      ctx.lineTo(cx, cy + 22);
      ctx.stroke();
      ctx.restore();

      // Label for tuned / selected pin
      const tuned = estado.pins.find((p) => p.id === (estado.selectedPinId || estado.tunedPinId));
      if (tuned) {
        const sp = estado.screenPins.find((s) => s.pin.id === tuned.id);
        if (sp) {
          const txt = tuned.name.split("(")[0].trim().slice(0, 32);
          ctx.font = "600 11px system-ui, -apple-system, sans-serif";
          const tw = ctx.measureText(txt).width;
          const lx = Math.max(8, Math.min(w - tw - 18, sp.x + 11));
          const ly = Math.max(18, Math.min(h - 12, sp.y - 10));
          ctx.fillStyle = pal.labelBg;
          ctx.beginPath();
          ctx.roundRect ? ctx.roundRect(lx - 5, ly - 12, tw + 10, 18, 5) : ctx.rect(lx - 5, ly - 12, tw + 10, 18);
          ctx.fill();
          ctx.fillStyle = pal.labelFg;
          ctx.fillText(txt, lx, ly + 1);
        }
      }

      ctx.restore();
    }

    function tick() {
      if (estado.destroyed) return;
      estado.pulsePhase += 0.05;
      let changed = false;

      if (estado.targetLat != null && estado.targetLon != null) {
        const dLat = estado.targetLat - estado.lat;
        let dLon = wrapLon(estado.targetLon - estado.lon);
        const dZoom = (estado.targetZoom ?? estado.zoom) - estado.zoom;
        if (Math.abs(dLat) < 0.08 && Math.abs(dLon) < 0.08 && Math.abs(dZoom) < 0.005) {
          estado.lat = estado.targetLat;
          estado.lon = estado.targetLon;
          if (estado.targetZoom != null) estado.zoom = estado.targetZoom;
          estado.targetLat = estado.targetLon = estado.targetZoom = null;
          notifyTuning(true);
        } else {
          estado.lat = clampLat(estado.lat + dLat * 0.18);
          estado.lon = wrapLon(estado.lon + dLon * 0.18);
          estado.zoom += dZoom * 0.18;
          changed = true;
        }
      } else if (!estado.dragging && (Math.abs(estado.velLat) > 0.02 || Math.abs(estado.velLon) > 0.02)) {
        estado.lat = clampLat(estado.lat + estado.velLat);
        estado.lon = wrapLon(estado.lon + estado.velLon);
        estado.velLat *= 0.90;
        estado.velLon *= 0.90;
        changed = true;
      }

      if (changed) notifyTuning(false);
      draw();
      estado.rafId = requestAnimationFrame(tick);
    }

    // Pointer / drag / click interactions
    function pointerDown(e) {
      const pt = e.touches ? e.touches[0] : e;
      estado.dragging = true;
      estado.movedPx = 0;
      estado.lastX = pt.clientX;
      estado.lastY = pt.clientY;
      estado.targetLat = estado.targetLon = estado.targetZoom = null;
      estado.velLat = estado.velLon = 0;
    }

    function pointerMove(e) {
      if (!estado.dragging) return;
      const pt = e.touches ? e.touches[0] : e;
      const dx = pt.clientX - estado.lastX;
      const dy = pt.clientY - estado.lastY;
      estado.movedPx += Math.hypot(dx, dy);
      const sens = 0.35 / Math.max(0.7, estado.zoom);
      estado.velLon = -dx * sens;
      estado.velLat = dy * sens;
      estado.lon = wrapLon(estado.lon + estado.velLon);
      estado.lat = clampLat(estado.lat + estado.velLat);
      estado.lastX = pt.clientX;
      estado.lastY = pt.clientY;
      notifyTuning(false);
    }

    function pointerUp(e) {
      if (!estado.dragging) return;
      estado.dragging = false;
      if (estado.movedPx < 6) {
        const pt = e.changedTouches ? e.changedTouches[0] : e;
        const rect = canvas.getBoundingClientRect();
        const x = pt.clientX - rect.left;
        const y = pt.clientY - rect.top;
        let hitPin = null;
        let minDist = 18;
        for (const sp of estado.screenPins) {
          const d = Math.hypot(sp.x - x, sp.y - y);
          if (d < minDist) {
            minDist = d;
            hitPin = sp.pin;
          }
        }
        if (hitPin) {
          irPara(+hitPin.lat, +hitPin.lon, estado.zoom);
          estado.selectedPinId = hitPin.id;
          estado.tunedPinId = hitPin.id;
          if (onSelect) onSelect(hitPin, 0);
          else if (onTune) onTune(hitPin, 0);
        }
      }
    }

    function keyDown(e) {
      const step = 7 / Math.max(0.7, estado.zoom);
      if (e.key === "ArrowLeft") { e.preventDefault(); estado.lon = wrapLon(estado.lon - step); notifyTuning(false); }
      else if (e.key === "ArrowRight") { e.preventDefault(); estado.lon = wrapLon(estado.lon + step); notifyTuning(false); }
      else if (e.key === "ArrowUp") { e.preventDefault(); estado.lat = clampLat(estado.lat + step); notifyTuning(false); }
      else if (e.key === "ArrowDown") { e.preventDefault(); estado.lat = clampLat(estado.lat - step); notifyTuning(false); }
      else if (e.key === "+" || e.key === "=") { e.preventDefault(); estado.zoom = Math.min(2.4, estado.zoom + 0.15); }
      else if (e.key === "-") { e.preventDefault(); estado.zoom = Math.max(0.8, estado.zoom - 0.15); }
    }

    function wheelZoom(e) {
      e.preventDefault();
      const delta = e.deltaY > 0 ? -0.1 : 0.1;
      estado.zoom = Math.max(0.8, Math.min(2.4, estado.zoom + delta));
    }

    canvas.addEventListener("mousedown", pointerDown);
    window.addEventListener("mousemove", pointerMove);
    window.addEventListener("mouseup", pointerUp);
    canvas.addEventListener("touchstart", pointerDown, { passive: true });
    window.addEventListener("touchmove", pointerMove, { passive: true });
    window.addEventListener("touchend", pointerUp, { passive: true });
    canvas.addEventListener("keydown", keyDown);
    canvas.addEventListener("wheel", wheelZoom, { passive: false });

    function irPara(lat, lon, zoom = null) {
      estado.targetLat = clampLat(lat);
      estado.targetLon = wrapLon(lon);
      if (zoom != null) estado.targetZoom = Math.max(0.8, Math.min(2.4, zoom));
    }

    function irParaPreset(chave) {
      const p = PRESETS[chave];
      if (p) irPara(p.lat, p.lon, p.zoom);
    }

    function definirDados({ coastlines, pins, allPins, rescuePinIds, selectedPinId }) {
      if (coastlines) estado.coastlines = coastlines;
      if (pins) estado.pins = pins;
      if (allPins) estado.allPins = allPins;
      if (rescuePinIds) estado.rescuePinIds = new Set(rescuePinIds);
      if (selectedPinId !== undefined) estado.selectedPinId = selectedPinId;
      notifyTuning(true);
    }

    function destruir() {
      estado.destroyed = true;
      if (estado.rafId) cancelAnimationFrame(estado.rafId);
      canvas.removeEventListener("mousedown", pointerDown);
      window.removeEventListener("mousemove", pointerMove);
      window.removeEventListener("mouseup", pointerUp);
      canvas.removeEventListener("touchstart", pointerDown);
      window.removeEventListener("touchmove", pointerMove);
      window.removeEventListener("touchend", pointerUp);
      canvas.removeEventListener("keydown", keyDown);
      canvas.removeEventListener("wheel", wheelZoom);
    }

    draw();
    estado.rafId = requestAnimationFrame(tick);

    return {
      irPara,
      irParaPreset,
      definirDados,
      definirZoom: (z) => { estado.zoom = Math.max(0.8, Math.min(2.4, z)); },
      obterCentro: () => ({ lat: Math.round(estado.lat * 100) / 100, lon: Math.round(estado.lon * 100) / 100, zoom: estado.zoom }),
      destruir,
    };
  }

  return { montar, haversineKm, project, PRESETS };
})();
