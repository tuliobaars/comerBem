// tema-inicial.js: applies Lumen/Neue framework and light/dark theme before first paint.
"use strict";
(function () {
  var r = document.currentScript && document.currentScript.previousElementSibling;
  if (!r || !r.classList.contains("ch")) r = document.querySelector(".ch[data-mode]");
  if (!r) return;
  var a = {};
  try {
    a = JSON.parse(localStorage.getItem("comerbem:aparencia") || localStorage.getItem("comerhoje:aparencia") || "{}");
  } catch (e) {
    a = {};
  }
  var f = a.framework || r.getAttribute("data-framework") || "lumen";
  var t = a.tema || "auto";
  var d =
    t === "escuro" ||
    (t === "auto" && window.matchMedia && matchMedia("(prefers-color-scheme: dark)").matches);
  r.setAttribute("data-framework", f);
  r.setAttribute("data-theme", d ? "dark" : "light");
  if (a.ambiente) r.setAttribute("data-ambient", a.ambiente);
  if (a.texto) r.setAttribute("data-ch-text", a.texto);
  if (a.densidade) r.setAttribute("data-ch-density", a.densidade);
  if (a.contraste) r.setAttribute("data-ch-contrast", a.contraste);
  if (a.fundo) r.setAttribute("data-ch-canvas", a.fundo);
  var e = a.efeitos || "auto";
  if (e === "auto") {
    var mm = function (q) { return !!(window.matchMedia && matchMedia(q).matches); };
    e = mm("(pointer: coarse)") || mm("(prefers-reduced-motion: reduce)") || (navigator.hardwareConcurrency || 8) <= 4 ? "leve" : "completo";
  }
  r.setAttribute("data-ch-efeitos", e);
})();
