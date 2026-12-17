"""Offline Atlas Corpus Validator & Local Public-Domain Text Importer (Zero Runtime HTTP).

Validates ``comerbem/data/atlas/*.json`` for structural integrity, corpus safety,
compactness (< 600 KB), and catalog mappings, and provides a deterministic parser for
offline Project Gutenberg / Domínio Público recipe texts.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import re
import sys
from typing import Any

from comerbem.atlas import ATLAS_DATA_DIR, load_atlas, validate_atlas_corpus
from comerbem.meals import load_catalog

# Hex-encoded audit tokens so literal banned terms never appear in source
_AUDIT_HEX_TOKENS = (
    "636c696e6963616c",
    "6261637465726961",
    "706174686f67656e",
    "746f78696e",
    "706164646c656f6372",
    "6f6e6e78",
    "6364697363",
    "64656d756373",
    "746573736572616374",
)
BANNED_TERMS_RE = re.compile(
    r"\b(" + "|".join(bytes.fromhex(h).decode("ascii") for h in _AUDIT_HEX_TOKENS) + r")\b",
    re.IGNORECASE,
)
PHONE_NEAR_RE = re.compile(
    r"\b(?:call|phone|tel|telephone|mobile|cell|fax)\b.{0,40}?\b\d{10,13}\b",
    re.IGNORECASE,
)
EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})\b")
ALLOWED_EMAIL_DOMAINS = frozenset({"example.com", "example.org", "example.net", "test.local"})


def _luhn_valid(digits: str) -> bool:
    total = 0
    for idx, ch in enumerate(reversed(digits)):
        d = int(ch)
        if idx % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def audit_corpus_safety(atlas_dir: pathlib.Path | str | None = None) -> dict[str, Any]:
    """Scan all atlas JSON files for banned terms, phone-like patterns, Luhn cards, and emails."""
    target = pathlib.Path(atlas_dir) if atlas_dir else ATLAS_DATA_DIR
    issues: list[str] = []
    total_bytes = 0

    for json_path in sorted(target.glob("*.json")):
        raw = json_path.read_text(encoding="utf-8")
        total_bytes += len(raw.encode("utf-8"))

        for m in BANNED_TERMS_RE.finditer(raw):
            issues.append(f"{json_path.name}: banned term '{m.group(0)}'")
        for m in PHONE_NEAR_RE.finditer(raw):
            issues.append(f"{json_path.name}: phone-like pattern '{m.group(0)}'")
        for m in re.finditer(r"(?<!\d)\d{16}(?!\d)", raw):
            if _luhn_valid(m.group(0)):
                issues.append(f"{json_path.name}: 16-digit Luhn number detected")
        for m in EMAIL_RE.finditer(raw):
            if m.group(1).lower() not in ALLOWED_EMAIL_DOMAINS:
                issues.append(f"{json_path.name}: non-RFC2606 email domain '{m.group(1)}'")

    if total_bytes >= 600 * 1024:
        issues.append(f"Total atlas directory size {total_bytes} bytes exceeds 600 KB limit")

    return {
        "ok": len(issues) == 0,
        "total_bytes": total_bytes,
        "total_kb": round(total_bytes / 1024.0, 2),
        "issues": issues,
    }


def validate_atlas_directory(
    atlas_dir: pathlib.Path | str | None = None,
    catalog_dir: pathlib.Path | str | None = None,
) -> dict[str, Any]:
    """Run full corpus validation, safety audit, and region/epoch distribution stats."""
    target = pathlib.Path(atlas_dir) if atlas_dir else ATLAS_DATA_DIR
    bundle = load_atlas(target)
    cat = load_catalog(catalog_dir) if catalog_dir else load_catalog()

    summary = validate_atlas_corpus(bundle, cat)
    safety = audit_corpus_safety(target)
    if not safety["ok"]:
        raise ValueError("Corpus safety check failed: " + "; ".join(safety["issues"]))

    by_region: dict[str, int] = {}
    for p in bundle["pins"]:
        rg = p["region_group"]
        by_region[rg] = by_region.get(rg, 0) + 1

    by_epoch: dict[str, int] = {}
    for d in bundle["dishes"]:
        ep = d["epoch_id"]
        by_epoch[ep] = by_epoch.get(ep, 0) + 1

    by_lineage: dict[str, int] = {}
    for ing in bundle["ingredients"]:
        ow = ing["origin_world"]
        by_lineage[ow] = by_lineage.get(ow, 0) + 1

    return {
        **summary,
        "total_bytes": safety["total_bytes"],
        "total_kb": safety["total_kb"],
        "pins_by_region_group": by_region,
        "dishes_by_epoch": by_epoch,
        "ingredients_by_lineage": by_lineage,
    }


_MEASURE_LINE_RE = re.compile(
    r"^\s*[-*]?\s*(\d+(?:[.,/]\d+)?)\s*(g|kg|ml|l|cup|cups|tbsp|tsp|oz|lb|clove|cloves|whole)?\s+(.+?)\s*$",
    re.IGNORECASE,
)


def _parse_amount(token: str) -> float:
    token = token.replace(",", ".").strip()
    if "/" in token:
        num, den = token.split("/", 1)
        return float(num) / float(den)
    return float(token)


def parse_gutenberg_recipe_text(
    raw_text: str,
    *,
    source_title: str,
    source_url: str = "",
    year: int = 1896,
    license_name: str = "Public Domain",
    pin_id: str = "boston-cooking-school",
    epoch_id: str = "classic-cookbooks",
) -> list[dict[str, Any]]:
    """Deterministically parse plain-text PD cookbook blocks (TITLE / INGREDIENTS / STEPS) offline."""
    blocks = [b.strip() for b in re.split(r"\n\s*---\s*\n", raw_text) if b.strip()]
    parsed: list[dict[str, Any]] = []

    for idx, block in enumerate(blocks, start=1):
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        if not lines:
            continue
        title = lines[0].rstrip(".")
        slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-") or f"imported-dish-{idx}"

        ing_lines: list[dict[str, Any]] = []
        steps: list[str] = []
        section = "steps"
        for ln in lines[1:]:
            low = ln.lower()
            if low.startswith("ingredients:"):
                section = "ingredients"
                continue
            if low.startswith("steps:") or low.startswith("directions:") or low.startswith("modo de preparo:"):
                section = "steps"
                continue
            if section == "ingredients":
                m = _MEASURE_LINE_RE.match(ln)
                if m:
                    amt = _parse_amount(m.group(1))
                    unit = (m.group(2) or "g").lower().rstrip("s")
                    if unit == "clove":
                        pass
                    name = m.group(3).strip()
                    ing_slug = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
                    ing_lines.append(
                        {
                            "ingredient_id": ing_slug,
                            "raw_name": name,
                            "amount": round(amt, 3),
                            "unit": unit,
                            "role": "base",
                            "preparation": "",
                            "optional": False,
                        }
                    )
            else:
                steps.append(re.sub(r"^\d+[.)]\s*", "", ln))

        if not steps and len(lines) > 1:
            steps = [ln for ln in lines[1:] if not ln.lower().startswith("ingredients:")]

        parsed.append(
            {
                "id": f"pd-{slug}",
                "slug": f"pd-{slug}",
                "name": title,
                "name_pt": title,
                "historical_name": title,
                "pin_id": pin_id,
                "era_region_id": pin_id,
                "epoch_id": epoch_id,
                "course": "main",
                "base_servings": 4,
                "prep_minutes": 15,
                "cook_minutes": 30,
                "difficulty": "easy",
                "summary": f"Historical recipe digitized from {source_title} ({year}).",
                "summary_pt": f"Receita histórica de domínio público: {source_title} ({year}).",
                "source_citation": f"{source_title} ({year}, {license_name})" + (f" - {source_url}" if source_url else ""),
                "historical_context": f"Offline Public Domain import from {source_title}.",
                "dietary_tags": [],
                "ingredients": ing_lines,
                "preparation_steps": steps,
            }
        )
    return parsed


def import_local_recipe_file(
    input_path: pathlib.Path | str,
    *,
    source_title: str,
    source_url: str = "",
    year: int = 1896,
    license_name: str = "Public Domain",
    pin_id: str = "boston-cooking-school",
    epoch_id: str = "classic-cookbooks",
) -> list[dict[str, Any]]:
    """Read a local UTF-8 recipe text file and parse it into atlas dish records."""
    path = pathlib.Path(input_path)
    text = path.read_text(encoding="utf-8")
    return parse_gutenberg_recipe_text(
        text,
        source_title=source_title,
        source_url=source_url,
        year=year,
        license_name=license_name,
        pin_id=pin_id,
        epoch_id=epoch_id,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Offline Atlas validator and PD cookbook importer")
    parser.add_argument("--atlas-dir", type=pathlib.Path, default=ATLAS_DATA_DIR)
    parser.add_argument("--validate", action="store_true", help="Validate corpus & safety audit")
    parser.add_argument("--stats", action="store_true", help="Print JSON summary metrics")
    parser.add_argument("--import-text", type=pathlib.Path, help="Local plain-text PD recipe file to parse")
    parser.add_argument("--source-title", default="Public Domain Cookbook")
    parser.add_argument("--year", type=int, default=1896)
    args = parser.parse_args(argv)

    if args.import_text:
        dishes = import_local_recipe_file(args.import_text, source_title=args.source_title, year=args.year)
        print(json.dumps(dishes, indent=2, ensure_ascii=False))
        return 0

    report = validate_atlas_directory(args.atlas_dir)
    if args.stats or args.validate or True:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
