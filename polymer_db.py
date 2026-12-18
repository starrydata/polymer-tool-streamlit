from __future__ import annotations

import json
from pathlib import Path
from typing import Any

DB_DIR = Path(__file__).parent / "polymer_db"


def canonicalize(smiles: str) -> str | None:
    if not smiles:
        return None
    try:
        from rdkit import Chem
    except ImportError:
        return None
    try:
        s = smiles.replace("[<]", "*").replace("[>]", "*").replace("[$]", "*")
        mol = Chem.MolFromSmiles(s)
        if mol is None:
            return None
        return Chem.MolToSmiles(mol)
    except Exception:
        return None


def load_entries() -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for cat_dir in sorted(DB_DIR.glob("*")):
        if not cat_dir.is_dir():
            continue
        for jf in sorted(cat_dir.glob("*.json")):
            try:
                data = json.loads(jf.read_text(encoding="utf-8"))
            except Exception:
                continue
            if not isinstance(data, list):
                continue
            for entry in data:
                entry["_source"] = f"{cat_dir.name}/{jf.name}"
                entries.append(entry)
    return entries


def find_by_smiles(
    canonical: str | None, entries: list[dict[str, Any]]
) -> dict[str, Any] | None:
    if not canonical:
        return None
    for e in entries:
        for elt in e.get("elements", []):
            if canonicalize(elt.get("smiles", "")) == canonical:
                return e
    return None


def find_by_name(
    name: str, entries: list[dict[str, Any]]
) -> dict[str, Any] | None:
    if not name:
        return None
    key = name.lower().strip()
    for e in entries:
        label = e.get("label", "")
        label_key = label.split("|")[0] if "|" in label else label
        candidates = [
            e.get("key", ""),
            e.get("displayName", ""),
            label_key,
            *e.get("aliases", []),
        ]
        if any(c and c.lower().strip() == key for c in candidates):
            return e
    return None


def hit_summary(entry: dict[str, Any]) -> str:
    key = entry.get("key", "?")
    name = entry.get("displayName") or entry.get("label", "")
    src = entry.get("_source", "")
    return f"**{key}** ({name}) — `{src}`"
