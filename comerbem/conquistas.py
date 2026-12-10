"""Gamification: XP, daily goal, streaks, levels and achievements (exact parity with web/js/core.js).

Everything is derived from the stock movement log, which is append-only, so the history of
points never changes after the fact (only "Apagar tudo" resets it):

* +2 XP per item registered in stock (``entrada``), at most 10 XP a day;
* +5 XP per item used before its effective expiry (``consumo`` with ``a_tempo``);
* +15 XP per meal cooked (distinct ``refeicao_id`` among the ``consumo`` movements).

Discards give nothing (they are still counted, to show waste honestly). A day "reaches the
goal" with ``meta_diaria`` XP (default 20, e.g. one cooked meal + one item used in time).
The streak counts consecutive days on goal up to today (or up to yesterday while today is
still open). Dates are Brazil dates (UTC-3, no daylight saving since 2019).

In a multi-user household (``comerbem.contas``) each operation records who applied it
(table ``autoria``); ``usuario`` filters the events to that person, ``usuario=None`` gives
the household total.
"""

from __future__ import annotations

import datetime as dt
import re
from typing import Any

XP_ENTRADA = 2
LIMITE_ENTRADA_DIA = 10
XP_A_TEMPO = 5
XP_REFEICAO = 15
META_DIARIA_PADRAO = 20
XP_PADRAO = {"refeicao": XP_REFEICAO, "a_tempo": XP_A_TEMPO, "entrada": XP_ENTRADA, "limite_entrada_dia": LIMITE_ENTRADA_DIA}
XP_MAX = 1000  # upper bound for any editable value


def _int_between(value: Any, lo: int, hi: int, default: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return default if isinstance(value, bool) or n < lo or n > hi else n


def regras(config: dict[str, Any] | None, usuario: str | None = None) -> dict[str, Any]:
    """Editable rules (config key ``gamificacao``), validated, with defaults.

    ``{"meta_diaria": 20, "xp": {"refeicao": 15, "a_tempo": 5, "entrada": 2, "limite_entrada_dia": 10}}``
    holds the household rules; a person's own daily goal lives in ``gamificacao:<user id>``
    (``{"meta_diaria": 30}``; a separate key, so two people editing at once never overwrite each
    other). The legacy key ``meta_xp_diaria`` is still read.
    """
    cfg = config or {}
    g = cfg.get("gamificacao") if isinstance(cfg.get("gamificacao"), dict) else {}
    base = _int_between(g.get("meta_diaria", cfg.get("meta_xp_diaria")), 1, XP_MAX, META_DIARIA_PADRAO)
    pessoa = cfg.get(f"gamificacao:{usuario}") if usuario else None
    meta = _int_between(pessoa.get("meta_diaria"), 1, XP_MAX, base) if isinstance(pessoa, dict) else base
    xp_cfg = g.get("xp") if isinstance(g.get("xp"), dict) else {}
    xp = {k: _int_between(xp_cfg.get(k), 0, XP_MAX, v) for k, v in XP_PADRAO.items()}
    return {"meta_diaria": meta, "meta_casa": base, "xp": xp}
DIAS_ATIVIDADE = 126  # 18 weeks for the activity heatmap
DIAS_GRAFICO = 14

NIVEIS: list[tuple[int, str]] = [
    (0, "Aprendiz"),
    (100, "Mão na massa"),
    (300, "Guarda da despensa"),
    (700, "Mestre do aproveitamento"),
    (1500, "Chef sem desperdício"),
    (3000, "Lenda da cozinha"),
]

# (id, name, description, icon, metric, target)
CONQUISTAS: list[tuple[str, str, str, str, str, float]] = [
    ("primeiros_passos", "Primeiros passos", "Registre o primeiro item no estoque", "flag", "entradas", 1),
    ("despensa_em_dia", "Despensa em dia", "Registre 25 itens no estoque", "package", "entradas", 25),
    ("mao_na_massa", "Mão na massa", "Cozinhe a primeira refeição", "utensils", "refeicoes", 1),
    ("chef_em_casa", "Chef em casa", "Cozinhe 10 refeições", "chef-hat", "refeicoes", 10),
    ("cozinha_cheia", "Cozinha cheia", "Cozinhe 50 refeições", "cooking-pot", "refeicoes", 50),
    ("salvou_a_tempo", "Salvou a tempo", "Use 10 itens dentro da validade", "clock", "a_tempo", 10),
    ("guarda_da_validade", "Guarda da validade", "Use 50 itens dentro da validade", "shield-check", "a_tempo", 50),
    ("economia_50", "R$ 50 salvos", "Use a tempo itens que somam R$ 50", "piggy-bank", "valor_salvo", 50),
    ("meta_10", "Meta batida 10 vezes", "Alcance a meta do dia em 10 dias", "target", "dias_na_meta", 10),
    ("embalou", "Embalou", "3 dias seguidos na meta", "flame", "sequencia", 3),
    ("semana_de_fogo", "Semana de fogo", "7 dias seguidos na meta", "calendar-check", "sequencia", 7),
    ("imparavel", "Imparável", "30 dias seguidos na meta", "zap", "sequencia", 30),
    ("sem_desperdicio", "Semana sem desperdício", "7 dias com 5 usos ou mais e nada jogado fora", "leaf", "semana_limpa", 1),
    ("mil_xp", "Mil XP", "Junte 1.000 XP", "gem", "xp", 1000),
    ("em_familia", "Cozinha em família", "Divida a casa com mais alguém", "users", "membros", 2),
]

_TZ_RE = re.compile(r"(Z|z|[+-]\d\d:?\d\d)$")


def dia_br(stamp: str | None) -> str | None:
    """Brazil date (UTC-3) of an ISO timestamp; date-only / naive strings keep their date."""
    if not stamp:
        return None
    text = str(stamp)
    if len(text) <= 10 or not _TZ_RE.search(text):
        return text[:10]
    moment = dt.datetime.fromisoformat(text.replace("Z", "+00:00").replace("z", "+00:00"))
    return (moment.astimezone(dt.timezone.utc) - dt.timedelta(hours=3)).date().isoformat()


def _add(day: str, n: int) -> str:
    return (dt.date.fromisoformat(day) + dt.timedelta(days=n)).isoformat()


def _round2(x: float) -> float:
    return round(x + 0.0, 2)


def _op_of(mov_id: str) -> str:
    return mov_id.rsplit(":", 1)[0] if ":" in mov_id else mov_id


def eventos(estado: dict[str, Any], usuario: str | None = None, autoria: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Scoring events from the movement log, in log order: entrada | a_tempo | consumo | descarte | refeicao."""
    autor = {a["op_id"]: a["usuario_id"] for a in (autoria or [])}
    out: list[dict[str, Any]] = []
    refeicoes: dict[str, int] = {}
    for mov in estado.get("movimentos") or []:
        if usuario is not None and autor.get(_op_of(str(mov.get("id") or ""))) != usuario:
            continue
        dia = dia_br(mov.get("criado_em"))
        if dia is None:
            continue
        tipo = mov.get("tipo")
        if tipo == "entrada":
            out.append({"tipo": "entrada", "dia": dia, "valor": 0.0})
        elif tipo == "consumo":
            valor = float(mov.get("valor_estimado") or 0.0)
            out.append({"tipo": "a_tempo" if mov.get("a_tempo") else "consumo", "dia": dia, "valor": valor})
            rid = mov.get("refeicao_id")
            if rid:
                key = str(rid)
                if key not in refeicoes:
                    refeicoes[key] = len(out)
                    out.append({"tipo": "refeicao", "dia": dia, "valor": 0.0})
                else:
                    k = refeicoes[key]
                    if dia < out[k]["dia"]:
                        out[k]["dia"] = dia
        elif tipo == "descarte":
            out.append({"tipo": "descarte", "dia": dia, "valor": 0.0})
    return out


def _xp_by_day(evs: list[dict[str, Any]], xp_regras: dict[str, int] | None = None) -> dict[str, int]:
    r = xp_regras or XP_PADRAO
    entradas: dict[str, int] = {}
    xp: dict[str, int] = {}
    for ev in evs:
        d = ev["dia"]
        if ev["tipo"] == "entrada":
            entradas[d] = entradas.get(d, 0) + 1
        elif ev["tipo"] == "a_tempo":
            xp[d] = xp.get(d, 0) + r["a_tempo"]
        elif ev["tipo"] == "refeicao":
            xp[d] = xp.get(d, 0) + r["refeicao"]
    for d, n in entradas.items():
        xp[d] = xp.get(d, 0) + min(n * r["entrada"], r["limite_entrada_dia"])
    return xp


def _level(xp: int) -> dict[str, Any]:
    idx = 0
    for k, (limit, _) in enumerate(NIVEIS):
        if xp >= limit:
            idx = k
    lo, nome = NIVEIS[idx]
    nxt = NIVEIS[idx + 1] if idx + 1 < len(NIVEIS) else None
    return {
        "indice": idx + 1,
        "nome": nome,
        "xp_min": lo,
        "proximo": nxt[1] if nxt else None,
        "xp_proximo": nxt[0] if nxt else None,
        "progresso": 1.0 if nxt is None else round((xp - lo) / (nxt[0] - lo), 3),
    }


def progresso(
    estado: dict[str, Any],
    hoje: str,
    usuario: str | None = None,
    autoria: list[dict[str, Any]] | None = None,
    membros: int = 1,
    meta_diaria: int | None = None,
) -> dict[str, Any]:
    """XP, level, daily goal, streaks, activity and achievements for a person (or the household)."""
    R = regras(estado.get("config"), usuario)
    meta = int(meta_diaria or R["meta_diaria"])
    evs = eventos(estado, usuario, autoria)
    xp_dia = _xp_by_day(evs, R["xp"])
    total = sum(xp_dia.values())

    # streaks
    on_goal = sorted(d for d, v in xp_dia.items() if v >= meta and d <= hoje)
    on_set = set(on_goal)
    start = hoje if hoje in on_set else _add(hoje, -1)
    seq = 0
    while _add(start, -seq) in on_set:
        seq += 1
    best, run, prev = 0, 0, None
    streak_reached: dict[int, str] = {}  # streak length -> first day it was reached
    for d in on_goal:
        run = run + 1 if prev is not None and _add(prev, 1) == d else 1
        prev = d
        best = max(best, run)
        streak_reached.setdefault(run, d)

    # calendar pieces
    weekday = dt.date.fromisoformat(hoje).weekday()  # Monday = 0
    monday = _add(hoje, -weekday)
    semana = [{"dia": _add(monday, k), "xp": xp_dia.get(_add(monday, k), 0),
               "meta": xp_dia.get(_add(monday, k), 0) >= meta, "hoje": _add(monday, k) == hoje} for k in range(7)]
    dias = [{"dia": _add(hoje, -k), "xp": xp_dia.get(_add(hoje, -k), 0)} for k in range(DIAS_GRAFICO - 1, -1, -1)]
    atividade = [{"dia": _add(hoje, -k), "xp": xp_dia.get(_add(hoje, -k), 0)} for k in range(DIAS_ATIVIDADE - 1, -1, -1)]

    # statistics and cumulative metrics (with the day each threshold was crossed)
    stats = {"entradas": 0, "refeicoes": 0, "a_tempo": 0, "consumos": 0, "descartes": 0, "valor_salvo": 0.0}
    reached: dict[tuple[str, float], str] = {}
    ordered = sorted(range(len(evs)), key=lambda k: (evs[k]["dia"], k))
    targets: dict[str, list[float]] = {}
    for _, _, _, _, metric, target in CONQUISTAS:
        targets.setdefault(metric, []).append(target)
    for k in ordered:
        ev = evs[k]
        t = ev["tipo"]
        if t == "entrada":
            stats["entradas"] += 1
        elif t == "refeicao":
            stats["refeicoes"] += 1
        elif t == "a_tempo":
            stats["a_tempo"] += 1
            stats["consumos"] += 1
            stats["valor_salvo"] = _round2(stats["valor_salvo"] + ev["valor"])
        elif t == "consumo":
            stats["consumos"] += 1
        elif t == "descarte":
            stats["descartes"] += 1
        for metric in ("entradas", "refeicoes", "a_tempo", "valor_salvo"):
            for target in targets.get(metric, []):
                if stats[metric] >= target:
                    reached.setdefault((metric, target), ev["dia"])
    running = 0
    days_on_goal = 0
    for d in sorted(xp_dia):
        running += xp_dia[d]
        for target in targets.get("xp", []):
            if running >= target:
                reached.setdefault(("xp", target), d)
        if xp_dia[d] >= meta and d <= hoje:
            days_on_goal += 1
            for target in targets.get("dias_na_meta", []):
                if days_on_goal >= target:
                    reached.setdefault(("dias_na_meta", target), d)
    for target in targets.get("sequencia", []):
        for length, d in sorted(streak_reached.items()):
            if length >= target:
                reached.setdefault(("sequencia", target), d)
                break

    # a clean week: 7 consecutive days with >= 5 uses and no discard
    clean_day = None
    if evs:
        uses: dict[str, int] = {}
        discards: dict[str, int] = {}
        for ev in evs:
            if ev["tipo"] in ("a_tempo", "consumo"):
                uses[ev["dia"]] = uses.get(ev["dia"], 0) + 1
            elif ev["tipo"] == "descarte":
                discards[ev["dia"]] = discards.get(ev["dia"], 0) + 1
        first = min(ev["dia"] for ev in evs)
        d = _add(first, 6)
        while d <= hoje:
            window = [_add(d, -j) for j in range(7)]
            if sum(uses.get(w, 0) for w in window) >= 5 and not any(discards.get(w) for w in window):
                clean_day = d
                break
            d = _add(d, 1)
    if clean_day:
        reached[("semana_limpa", 1)] = clean_day

    values = {**stats, "xp": total, "sequencia": best, "dias_na_meta": days_on_goal,
              "semana_limpa": 1 if clean_day else 0, "membros": int(membros)}
    conquistas = []
    for cid, nome, desc, icone, metric, target in CONQUISTAS:
        got = values[metric] >= target
        conquistas.append({
            "id": cid, "nome": nome, "descricao": desc, "icone": icone, "ganha": got,
            "dia": reached.get((metric, target)) if got else None,
            "progresso": min(values[metric], target), "alvo": target,
        })

    baixas = stats["consumos"] + stats["descartes"]
    return {
        "xp": total,
        "meta_diaria": meta,
        "regras": {"meta_casa": R["meta_casa"], "xp": R["xp"]},
        "xp_hoje": xp_dia.get(hoje, 0),
        "meta_hoje": xp_dia.get(hoje, 0) >= meta,
        "sequencia": seq,
        "melhor_sequencia": best,
        "dias_na_meta": days_on_goal,
        "nivel": _level(total),
        "semana": semana,
        "dias": dias,
        "atividade": atividade,
        "estatisticas": {
            **stats,
            "aproveitamento": round(stats["a_tempo"] / baixas, 3) if baixas else None,
        },
        "conquistas": conquistas,
        "ganhas": sum(1 for c in conquistas if c["ganha"]),
    }


def household_progress(store: Any, hoje: str, membros: list[dict[str, Any]] | None = None,
                       usuario: str | None = None) -> dict[str, Any]:
    """Progress for the API: the person (``eu``), the household and a member ranking."""
    estado = store.activity_state()
    autoria = store.authorship() if membros else None
    n = len(membros or []) or 1
    if not membros:
        return {"eu": progresso(estado, hoje, membros=n), "casa": None, "membros": []}
    ranking = []
    for m in membros:
        p = progresso(estado, hoje, usuario=m["id"], autoria=autoria, membros=n)
        ranking.append({
            "id": m["id"], "nome": m["nome"], "cor": m.get("cor"), "papel": m.get("papel"),
            "xp": p["xp"], "xp_semana": sum(d["xp"] for d in p["semana"]), "sequencia": p["sequencia"],
            "nivel": p["nivel"]["nome"], "refeicoes": p["estatisticas"]["refeicoes"],
            "a_tempo": p["estatisticas"]["a_tempo"], "ganhas": p["ganhas"], "eu": m["id"] == usuario,
        })
    ranking.sort(key=lambda r: (-r["xp_semana"], -r["xp"], r["nome"]))
    eu = progresso(estado, hoje, usuario=usuario, autoria=autoria, membros=n) if usuario else None
    return {"eu": eu, "casa": progresso(estado, hoje, membros=n), "membros": ranking}
