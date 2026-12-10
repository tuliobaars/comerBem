"""Health-authority profiles: configure goals and badges from official publications.

A profile (JSON in ``comerbem/data/perfis_saude/``) transcribes values from publications of
a health authority (WHO, ANVISA, Ministério da Saúde...). Every value must cite one of the
profile's publications, and a profile is only applied after a person has checked each value
against the source (``verificar``), unless explicitly overridden.

Value kinds per nutrient (``metas_diarias``; whole day, per person):
* ``min`` / ``max``                      absolute, in the nutrient's unit (g, mg, kcal)
* ``min_pct_energia`` / ``max_pct_energia`` share of energy (needs ``energia_referencia_kcal``)
* ``min_g_por_kg`` / ``max_g_por_kg``      per kg of body weight (needs ``--peso``)
Badges (``selos_100g``): ``{"sodio": {"alto_em": 600, "ref": ...}}`` -> "Alto em sódio" when a
dish has >= that amount per 100 g (the ANVISA front-of-pack style).

Applying converts whole-day values to the app's goals for the *planned* meals with
``fracao`` (default 0.6 ~ lunch + dinner) — an explicit, adjustable assumption.
"""

from __future__ import annotations

import copy
import datetime as dt
import json
import pathlib
from dataclasses import dataclass, field
from typing import Any

from comerbem.meals import DATA_DIR
from comerbem.models import NUTRIENT_UNITS, NUTRIENTS

PERFIS_DIR = DATA_DIR / "perfis_saude"
TEMPLATE = "_modelo.json"
KCAL_POR_G = {"proteina": 4.0, "carbo": 4.0, "acucar": 4.0, "gordura": 9.0, "gordura_sat": 9.0}
DEFAULT_FRACAO = 0.6
_BOUND_KEYS = ("min", "max", "min_pct_energia", "max_pct_energia", "min_g_por_kg", "max_g_por_kg")


@dataclass
class ProfileReport:
    erros: list[str] = field(default_factory=list)
    avisos: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.erros


def profile_path(profile_id: str, folder: pathlib.Path | None = None) -> pathlib.Path:
    folder = folder or PERFIS_DIR
    candidate = pathlib.Path(profile_id)
    if candidate.suffix == ".json" and candidate.is_file():
        return candidate
    return folder / f"{profile_id}.json"


def list_profiles(folder: pathlib.Path | None = None) -> list[dict[str, Any]]:
    folder = folder or PERFIS_DIR
    out = []
    for path in sorted(folder.glob("*.json")):
        if path.name == TEMPLATE:
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        out.append({"id": data.get("id"), "nome": data.get("nome"), "autoridade": data.get("autoridade"),
                    "verificado": bool(data.get("verificado")), "metas": len(data.get("metas_diarias") or {}),
                    "selos": len(data.get("selos_100g") or {}), "arquivo": str(path)})
    return out


def load_profile(profile_id: str, folder: pathlib.Path | None = None) -> dict[str, Any]:
    path = profile_path(profile_id, folder)
    if not path.is_file():
        raise KeyError(f"perfil não encontrado: {profile_id} ({path})")
    return json.loads(path.read_text(encoding="utf-8"))


def validate_profile(profile: dict[str, Any], for_apply: bool = False) -> ProfileReport:
    """Structure, citations and value checks. ``for_apply`` also rejects pending (null) values."""
    rep = ProfileReport()
    for key in ("id", "nome", "autoridade"):
        if not str(profile.get(key) or "").strip():
            rep.erros.append(f"campo obrigatório vazio: {key}")
    pubs = profile.get("publicacoes") or []
    if not pubs:
        rep.erros.append("cite pelo menos uma publicação em 'publicacoes'")
    refs = set()
    for k, pub in enumerate(pubs):
        for key in ("ref", "titulo", "orgao", "ano"):
            if not pub.get(key):
                rep.erros.append(f"publicacoes[{k}]: campo '{key}' vazio")
        if not (pub.get("url") or pub.get("doi") or pub.get("isbn")):
            rep.avisos.append(f"publicacoes[{k}] ({pub.get('ref')}): sem url/doi/isbn conferido")
        if pub.get("ref"):
            refs.add(pub["ref"])
    energia = profile.get("energia_referencia_kcal") or {}
    if energia and energia.get("valor") is not None and float(energia["valor"]) <= 0:
        rep.erros.append("energia_referencia_kcal.valor deve ser > 0")

    metas = profile.get("metas_diarias") or {}
    for nutrient, spec in metas.items():
        where = f"metas_diarias.{nutrient}"
        if nutrient not in NUTRIENTS:
            rep.erros.append(f"{where}: nutriente desconhecido (use {', '.join(NUTRIENTS)})")
            continue
        if not isinstance(spec, dict):
            rep.erros.append(f"{where}: use um objeto com min/max/...")
            continue
        unknown = set(spec) - set(_BOUND_KEYS) - {"ref", "nota", "usar_no_plano", "unidade"}
        if unknown:
            rep.erros.append(f"{where}: campos desconhecidos {sorted(unknown)}")
        present = {k: spec[k] for k in _BOUND_KEYS if k in spec}
        if not present:
            rep.erros.append(f"{where}: informe min, max, *_pct_energia ou *_g_por_kg")
        for key, value in present.items():
            if value is None:
                (rep.erros if for_apply else rep.avisos).append(f"{where}.{key}: valor pendente (null)")
            elif not isinstance(value, (int, float)) or value < 0:
                rep.erros.append(f"{where}.{key}: valor inválido {value!r}")
        if any(k.endswith("pct_energia") for k in present) and nutrient not in KCAL_POR_G:
            rep.erros.append(f"{where}: % da energia só vale para {', '.join(KCAL_POR_G)}")
        if any(k.endswith("pct_energia") for k in present) and not energia.get("valor"):
            if "valor" in energia and energia["valor"] is None:  # declared but still pending
                (rep.erros if for_apply else rep.avisos).append(f"{where}: energia_referencia_kcal.valor pendente (null)")
            else:
                rep.erros.append(f"{where}: % da energia exige energia_referencia_kcal.valor")
        if any(k.endswith("g_por_kg") for k in present) and nutrient != "proteina":
            rep.erros.append(f"{where}: g/kg só está previsto para proteína")
        if spec.get("ref") not in refs:
            rep.erros.append(f"{where}: 'ref' deve citar uma publicação do perfil ({', '.join(sorted(refs)) or 'nenhuma'})")
        if spec.get("unidade") and spec["unidade"] != NUTRIENT_UNITS[nutrient]:
            rep.erros.append(f"{where}: unidade do app é {NUTRIENT_UNITS[nutrient]} (recebido {spec['unidade']})")

    for nutrient, spec in (profile.get("selos_100g") or {}).items():
        where = f"selos_100g.{nutrient}"
        if nutrient not in NUTRIENTS:
            rep.erros.append(f"{where}: nutriente desconhecido")
            continue
        value = (spec or {}).get("alto_em")
        if value is None:
            (rep.erros if for_apply else rep.avisos).append(f"{where}.alto_em: valor pendente (null)")
        elif not isinstance(value, (int, float)) or value <= 0:
            rep.erros.append(f"{where}.alto_em: valor inválido {value!r}")
        if (spec or {}).get("ref") not in refs:
            rep.erros.append(f"{where}: 'ref' deve citar uma publicação do perfil")
    if not metas and not profile.get("selos_100g"):
        rep.erros.append("o perfil não define metas_diarias nem selos_100g")
    if profile.get("verificado") and not (profile.get("verificado_por") and profile.get("verificado_em")):
        rep.erros.append("verificado=true exige verificado_por e verificado_em")
    return rep


def profile_to_goals(
    profile: dict[str, Any],
    fracao: float = DEFAULT_FRACAO,
    peso_kg: float | None = None,
) -> tuple[dict[str, dict[str, Any]], dict[str, float], list[str]]:
    """Whole-day profile values -> (app goals for the planned meals, badge limits per 100 g, notes)."""
    if not 0 < fracao <= 1:
        raise ValueError("fracao deve estar entre 0 e 1 (parte do dia coberta pelas refeições planejadas)")
    rep = validate_profile(profile, for_apply=True)
    if not rep.ok:
        raise ValueError("perfil inválido: " + "; ".join(rep.erros))
    energia = float((profile.get("energia_referencia_kcal") or {}).get("valor") or 0)
    goals: dict[str, dict[str, Any]] = {}
    notes: list[str] = [f"Metas do dia inteiro x {fracao:g} (parte do dia nas refeições planejadas)."]
    for nutrient, spec in (profile.get("metas_diarias") or {}).items():
        bounds: dict[str, float | None] = {"min": None, "max": None}
        for side in ("min", "max"):
            if spec.get(side) is not None:
                bounds[side] = float(spec[side])
            elif spec.get(f"{side}_pct_energia") is not None:
                bounds[side] = float(spec[f"{side}_pct_energia"]) / 100 * energia / KCAL_POR_G[nutrient]
                notes.append(f"{nutrient}: {spec[f'{side}_pct_energia']:g}% de {energia:g} kcal = {bounds[side]:.1f} g/dia")
            elif spec.get(f"{side}_g_por_kg") is not None:
                if not peso_kg:
                    raise ValueError(f"{nutrient} usa g/kg: informe o peso (--peso)")
                bounds[side] = float(spec[f"{side}_g_por_kg"]) * float(peso_kg)
                notes.append(f"{nutrient}: {spec[f'{side}_g_por_kg']:g} g/kg x {peso_kg:g} kg = {bounds[side]:.1f} g/dia")
        goals[nutrient] = {
            "min": None if bounds["min"] is None else round(bounds["min"] * fracao, 1),
            "max": None if bounds["max"] is None else round(bounds["max"] * fracao, 1),
            "planejar": bool(spec.get("usar_no_plano")),
        }
    limits = {n: float(spec["alto_em"]) for n, spec in (profile.get("selos_100g") or {}).items()}
    return goals, limits, notes


def mark_verified(profile_id: str, by: str, folder: pathlib.Path | None = None, date: str | None = None) -> dict[str, Any]:
    """Record that `by` checked every value against the cited publications."""
    if not by.strip():
        raise ValueError("informe quem conferiu (--por)")
    path = profile_path(profile_id, folder)
    profile = load_profile(profile_id, folder)
    rep = validate_profile(profile, for_apply=True)
    missing_links = [a for a in rep.avisos if "sem url" in a]
    if not rep.ok or missing_links:
        raise ValueError("não é possível marcar como verificado: " + "; ".join(rep.erros + missing_links))
    profile.update({"verificado": True, "verificado_por": by.strip(), "verificado_em": date or dt.date.today().isoformat()})
    path.write_text(json.dumps(profile, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return profile


def new_profile(profile_id: str, nome: str, autoridade: str, folder: pathlib.Path | None = None) -> pathlib.Path:
    """Create ``<id>.json`` from the template (values left pending for a person to fill in)."""
    folder = folder or PERFIS_DIR
    target = folder / f"{profile_id}.json"
    if target.exists():
        raise ValueError(f"perfil já existe: {target}")
    template = json.loads((PERFIS_DIR / TEMPLATE).read_text(encoding="utf-8"))
    data = copy.deepcopy(template)
    data.update({"id": profile_id, "nome": nome, "autoridade": autoridade, "verificado": False,
                 "verificado_por": None, "verificado_em": None})
    folder.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return target


def apply_operations(
    profile: dict[str, Any],
    fracao: float = DEFAULT_FRACAO,
    peso_kg: float | None = None,
    permitir_nao_verificado: bool = False,
    agora: str | None = None,
    metas_atuais: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """``config.salvar`` operations that install the profile's goals and badge limits.

    Nutrients the profile does not cover keep the user's current goals (``metas_atuais``);
    for covered nutrients the profile's bounds replace the current ones, but an existing
    ``planejar`` flag is preserved.
    """
    if not profile.get("verificado") and not permitir_nao_verificado:
        raise ValueError(
            f"o perfil {profile.get('id')} ainda não foi conferido com as publicações "
            "(use 'saude verificar' após conferir, ou --permitir-nao-verificado para testar)"
        )
    goals, limits, _ = profile_to_goals(profile, fracao=fracao, peso_kg=peso_kg)
    if metas_atuais is None:  # nothing saved yet: the app is using the default preset
        from comerbem.meals import DEFAULT_GOAL_PRESET, GOAL_PRESETS

        metas_atuais = GOAL_PRESETS[DEFAULT_GOAL_PRESET]
    merged = {k: dict(v) for k, v in metas_atuais.items() if isinstance(v, dict)}
    for nutrient, spec in goals.items():
        keep_plan = bool(merged.get(nutrient, {}).get("planejar"))
        merged[nutrient] = {**spec, "planejar": spec["planejar"] or keep_plan}
    goals = merged
    t = agora or dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    stamp = f"{profile['id']}:{fracao:g}:{peso_kg or 0:g}:{t}"
    meta = {"id": profile["id"], "nome": profile["nome"], "autoridade": profile["autoridade"],
            "verificado": bool(profile.get("verificado")), "fracao": fracao,
            "publicacoes": [{k: p.get(k) for k in ("titulo", "orgao", "ano", "url")} for p in profile["publicacoes"]]}
    return [
        {"id": f"saude:{stamp}:metas", "op": "config.salvar", "t": t, "args": {"chave": "metas", "valor": goals}},
        {"id": f"saude:{stamp}:selos", "op": "config.salvar", "t": t, "args": {"chave": "selos_100g", "valor": limits}},
        {"id": f"saude:{stamp}:perfil", "op": "config.salvar", "t": t, "args": {"chave": "perfil_saude", "valor": meta}},
    ]
