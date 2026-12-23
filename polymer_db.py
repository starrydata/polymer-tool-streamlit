from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any

SHARED_DB_DIR = Path(__file__).parent / "polymer_db"
LOCAL_CONFIG_PATH = Path(__file__).parent / "local_config.json"
DEFAULT_PRIVATE_DB_DIR = Path(__file__).parent / "private_db"


def _load_local_config() -> dict[str, Any]:
    if not LOCAL_CONFIG_PATH.exists():
        return {}
    try:
        return json.loads(LOCAL_CONFIG_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_local_config(cfg: dict[str, Any]) -> None:
    LOCAL_CONFIG_PATH.write_text(
        json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def resolve_private_db_dir() -> Path:
    """社内 DB 保存先を決定する。優先順:
    1. 環境変数 POLYMER_PRIVATE_DB_DIR
    2. local_config.json の "private_db_dir"
    3. デフォルト <app_dir>/private_db/
    """
    env = os.getenv("POLYMER_PRIVATE_DB_DIR")
    if env:
        return Path(env).expanduser()
    cfg = _load_local_config()
    configured = cfg.get("private_db_dir")
    if configured:
        return Path(configured).expanduser()
    return DEFAULT_PRIVATE_DB_DIR


def set_private_db_dir(path: str) -> Path:
    """社内 DB 保存先を local_config.json に永続化する。"""
    resolved = Path(path).expanduser()
    if not resolved.is_absolute():
        raise ValueError("絶対パスで指定してください")
    cfg = _load_local_config()
    cfg["private_db_dir"] = str(resolved)
    _save_local_config(cfg)
    return resolved


def private_db_source() -> str:
    """現在の社内 DB 保存先が どこ由来か を返す (UI 表示用)。"""
    if os.getenv("POLYMER_PRIVATE_DB_DIR"):
        return "環境変数"
    cfg = _load_local_config()
    if cfg.get("private_db_dir"):
        return "local_config.json"
    return "デフォルト"


# 後方互換: module import 時の静的参照を残す (UI 設定後は関数版を使うこと)
PRIVATE_DB_DIR = resolve_private_db_dir()

DB_DIR = SHARED_DB_DIR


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
    for root, visibility in (
        (SHARED_DB_DIR, "shared"),
        (resolve_private_db_dir(), "private"),
    ):
        if not root.exists():
            continue
        for cat_dir in sorted(root.glob("*")):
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
                    entry["_visibility"] = visibility
                    entries.append(entry)
    return entries


def save_private_entry(category: str, entry: dict[str, Any]) -> Path:
    """社内 DB (private_db/) に JSON で書き込む。同 key があれば上書き。"""
    key = entry.get("key") or entry.get("sampleName") or entry.get("displayName")
    if not key:
        raise ValueError("entry に key/sampleName/displayName が無く保存できません")
    safe_key = "".join(c if c.isalnum() or c in "-_." else "_" for c in str(key))
    target_dir = resolve_private_db_dir() / category
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / f"{safe_key}.json"
    existing: list[dict[str, Any]] = []
    if target.exists():
        try:
            prev = json.loads(target.read_text(encoding="utf-8"))
            if isinstance(prev, list):
                existing = [e for e in prev if e.get("key") != key]
        except Exception:
            existing = []
    entry = {**entry, "_private_saved_at": datetime.now().isoformat(timespec="seconds")}
    existing.append(entry)
    target.write_text(
        json.dumps(existing, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return target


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
    badge = "🔒 社内" if entry.get("_visibility") == "private" else "🌐 共有"
    return f"{badge} **{key}** ({name}) — `{src}`"
