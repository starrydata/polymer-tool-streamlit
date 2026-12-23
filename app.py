from __future__ import annotations

import json
import os
import re
import tempfile
import time
import urllib.parse
from pathlib import Path
from typing import Any

import streamlit as st

import polymer_db
from providers import PROVIDERS, claude_cli_available


@st.cache_data(show_spinner=False)
def load_polymer_db_cached() -> list[dict[str, Any]]:
    return polymer_db.load_entries()


def check_db_hit(name: str = "", smiles: str = "") -> dict[str, Any] | None:
    entries = load_polymer_db_cached()
    hit = polymer_db.find_by_smiles(polymer_db.canonicalize(smiles), entries)
    if hit:
        return hit
    return polymer_db.find_by_name(name, entries) if name else None

EFFORT_LEVELS = ("low", "medium", "high")

INSTRUCTIONS_PATH = Path(
    os.getenv(
        "POLYMER_INSTRUCTIONS_PATH",
        Path(__file__).parent / "instructions" / "CLAUDE_PROJECT_INSTRUCTIONS.md",
    )
).expanduser()
MOLSCRIBE_SPACE = "atsumi220/molscribe"
GH_ISSUE_BASE = "https://github.com/starrydata/starrydata-polymertool/issues/new"
RUN_LOG_PATH = Path(__file__).parent / "runs.jsonl"
OUTPUTS_DIR = Path(__file__).parent / "outputs"

st.set_page_config(
    page_title="Polymer PDF Curator",
    page_icon=":material/science:",
    layout="wide",
)

st.title("Polymer PDF → Starrydata JSON")
st.caption(
    "論文 PDF をドロップすると選択した LLM (Claude Code / Anthropic / OpenAI / Gemini) "
    "が抽出し、低信頼度の構造式は MolScribe Space で自動精密化します。"
)


POLYMER_DB_DIR = Path(__file__).parent / "polymer_db"


@st.cache_data(show_spinner=False)
def _load_polymer_db_text(db_mtime: float) -> tuple[str, int]:
    monomers: dict[str, Any] = {}
    polymers: dict[str, Any] = {}
    count = 0
    for cat_dir in (POLYMER_DB_DIR / "monomers", POLYMER_DB_DIR / "polymers"):
        if not cat_dir.exists():
            continue
        bucket = monomers if cat_dir.name == "monomers" else polymers
        for jf in sorted(cat_dir.glob("*.json")):
            data = json.loads(jf.read_text(encoding="utf-8"))
            if isinstance(data, list):
                bucket[jf.stem] = data
                count += len(data)
    db_json = json.dumps(
        {"monomers": monomers, "polymers": polymers},
        ensure_ascii=False,
        indent=2,
    )
    return db_json, count


@st.cache_data(show_spinner=False)
def _read_instructions(mtime: float, db_mtime: float) -> tuple[str, int, int]:
    base = INSTRUCTIONS_PATH.read_text(encoding="utf-8")
    db_json, db_count = _load_polymer_db_text(db_mtime)
    full = (
        base
        + "\n\n"
        + "=====================================================================\n"
        + "# Project knowledge: polymer_db (既知ポリマー・モノマー辞書)\n\n"
        + "以下は `starrydata-polymertool` に登録済みの既知エントリです。\n"
        + "- 新規抽出時はまずここを参照し、`key` / `displayName` / `aliases` と照合してください。\n"
        + "- 既出エントリにマッチする化合物は、辞書の `key` と SMILES/BigSMILES をそのまま使ってください。\n"
        + "- `monomers.*` は重合可能な低分子化合物、`polymers.*` は繰り返し構造単位 (element) です。\n\n"
        + "```json\n"
        + db_json
        + "\n```\n"
    )
    return full, db_count, len(full)


def _db_latest_mtime() -> float:
    if not POLYMER_DB_DIR.exists():
        return 0.0
    try:
        return max(f.stat().st_mtime for f in POLYMER_DB_DIR.rglob("*.json"))
    except ValueError:
        return 0.0


def load_instructions() -> tuple[str, int, int]:
    if not INSTRUCTIONS_PATH.exists():
        raise FileNotFoundError(f"Instructions が見つかりません: {INSTRUCTIONS_PATH}")
    return _read_instructions(INSTRUCTIONS_PATH.stat().st_mtime, _db_latest_mtime())


@st.cache_resource(show_spinner="MolScribe Space に接続中...")
def get_molscribe_client():
    from gradio_client import Client

    hf_token = None
    try:
        hf_token = st.secrets.get("HF_TOKEN")
    except (FileNotFoundError, KeyError):
        pass
    if hf_token:
        return Client(MOLSCRIBE_SPACE, token=hf_token)
    return Client(MOLSCRIBE_SPACE)


def render_page_png(pdf_path: Path, page_number: int, out_dir: Path, dpi: int = 220) -> Path:
    import pymupdf

    doc = pymupdf.open(pdf_path)
    try:
        page = doc.load_page(page_number - 1)
        pix = page.get_pixmap(dpi=dpi)
        out_path = out_dir / f"{pdf_path.stem}_p{page_number}.png"
        pix.save(out_path)
        return out_path
    finally:
        doc.close()


def call_molscribe(client, image_path: Path) -> str | None:
    from gradio_client import handle_file

    result = client.predict(handle_file(str(image_path)), api_name="/predict")
    # MolScribe Space returns (smiles, molfile, confidence)
    if isinstance(result, (list, tuple)) and result:
        smi = str(result[0] or "").strip()
        return smi or None
    if isinstance(result, str):
        return result.strip() or None
    return None


def refine_with_molscribe(
    extracted: dict[str, Any], pdf_path: Path, work_dir: Path
) -> tuple[dict[str, Any], list[str]]:
    targets = [
        f
        for f in extracted.get("figures", [])
        if f.get("confidence") in ("low", "medium") and f.get("page")
    ]
    log: list[str] = []
    if not targets:
        log.append("対象なし (全て high)")
        return extracted, log

    try:
        client = get_molscribe_client()
    except Exception as e:  # noqa: BLE001
        log.append(f"接続失敗: {e}")
        return extracted, log

    for fig in targets:
        label = fig.get("label", "?")
        try:
            img = render_page_png(pdf_path, int(fig["page"]), work_dir)
            smi = call_molscribe(client, img)
            if smi:
                fig["smiles_molscribe"] = smi
                fig["note"] = (
                    (fig.get("note") or "") + " | MolScribe 自動抽出"
                ).strip(" |")
                log.append(f"{label}: {smi[:60]}...")
            else:
                log.append(f"{label}: 応答が空")
        except Exception as e:  # noqa: BLE001
            log.append(f"{label}: エラー {e}")
    return extracted, log


def append_run_log(entry: dict[str, Any]) -> None:
    """runs.jsonl に 1 行追記。失敗しても UI は止めない。"""
    try:
        with RUN_LOG_PATH.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception:  # noqa: BLE001
        pass


def load_latest_claude_usage() -> dict[str, int] | None:
    """`~/.claude/projects/.../*.jsonl` の最新セッションから usage を読む。"""
    proj_dir = (
        Path.home()
        / ".claude"
        / "projects"
        / "-Users-atsumitanaka-Documents-polymer-tool-local-v2"
    )
    if not proj_dir.exists():
        return None
    jsonls = sorted(
        proj_dir.glob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True
    )
    if not jsonls:
        return None
    usage = {
        "input": 0,
        "cache_read": 0,
        "cache_create": 0,
        "output": 0,
    }
    for line in jsonls[0].read_text(errors="ignore").splitlines():
        try:
            d = json.loads(line)
        except Exception:  # noqa: BLE001
            continue
        u = (d.get("message") or {}).get("usage") or {}
        usage["input"] += u.get("input_tokens", 0)
        usage["cache_read"] += u.get("cache_read_input_tokens", 0)
        usage["cache_create"] += u.get("cache_creation_input_tokens", 0)
        usage["output"] += u.get("output_tokens", 0)
    return usage if usage["output"] else None


def confidence_badge(conf: str) -> None:
    color = {"high": "green", "medium": "orange", "low": "red"}.get(conf, "gray")
    st.badge(conf or "—", color=color)


@st.cache_data(ttl=3600, show_spinner=False)
def pubchem_lookup(smiles: str) -> dict[str, Any]:
    """SMILES から PubChem の CID / IUPAC名 / 分子式 / synonyms を取得。"""
    import json as _json
    import urllib.parse
    import urllib.request

    if not smiles:
        return {}
    try:
        enc = urllib.parse.quote(smiles, safe="")
        prop_url = (
            "https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/smiles/"
            f"{enc}/property/IUPACName,MolecularFormula,MolecularWeight/JSON"
        )
        req = urllib.request.Request(prop_url, headers={"User-Agent": "polymer-tool-v2"})
        with urllib.request.urlopen(req, timeout=10) as r:
            data = _json.loads(r.read())
        props = (data.get("PropertyTable", {}).get("Properties") or [{}])[0]
        cid = props.get("CID")
        out = {
            "cid": cid,
            "iupac": props.get("IUPACName", ""),
            "formula": props.get("MolecularFormula", ""),
            "mw": props.get("MolecularWeight", ""),
            "synonyms": [],
        }
        if cid:
            syn_url = (
                f"https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/cid/{cid}/synonyms/JSON"
            )
            try:
                req2 = urllib.request.Request(syn_url, headers={"User-Agent": "polymer-tool-v2"})
                with urllib.request.urlopen(req2, timeout=10) as r:
                    syn_data = _json.loads(r.read())
                syns = (
                    (syn_data.get("InformationList", {}).get("Information") or [{}])[0]
                    .get("Synonym", [])
                )
                out["synonyms"] = syns[:12]
            except Exception:  # noqa: BLE001
                pass
        return out
    except Exception as e:  # noqa: BLE001
        return {"error": str(e)[:120]}


def run_sanity_checks(extracted: dict[str, Any]) -> list[dict[str, Any]]:
    """抽出結果の品質チェックを実行し、結果を dict のリストで返す。"""
    samples = extracted.get("samples", [])
    figures = extracted.get("figures", [])
    checks: list[dict[str, Any]] = []

    def add(label: str, ok: bool, detail: str = "") -> None:
        checks.append({"label": label, "ok": ok, "detail": detail})

    # 1. 全 sample に reactivity セクション
    react_count = sum(1 for s in samples if s.get("reactivity"))
    add(
        "reactivity セクション",
        react_count == len(samples) and len(samples) > 0,
        f"{react_count}/{len(samples)}",
    )

    # 2. 全 sample に synthesis.overview
    overview_count = sum(
        1 for s in samples if (s.get("synthesis") or {}).get("overview")
    )
    add(
        "synthesis.overview",
        overview_count == len(samples) and len(samples) > 0,
        f"{overview_count}/{len(samples)}",
    )

    # 3. 3,4-ODA SMILES が誤パターンでない (Nc1ccc(Oc2ccccc2N)cc1 = 2-aminophenol型)
    bad_34_oda = False
    for s in samples:
        for c in s.get("components", []):
            for m in c.get("monomers", []):
                if "3,4-ODA" in m.get("name", "") or "3,4'-ODA" in m.get("name", ""):
                    if "Nc1ccc(Oc2ccccc2N)cc1" in m.get("smiles", ""):
                        bad_34_oda = True
    add(
        "3,4-ODA SMILES",
        not bad_34_oda,
        "誤表記 (o-aminophenol型) なし" if not bad_34_oda else "誤表記検出",
    )

    # 4. ODPA 置換位置 (4,4'-位 = c2ccc(X)cc21、3,3'-位 = c2cc(X)ccc21 は NG)
    odpa_bad = False
    odpa_found = False
    for s in samples:
        for c in s.get("components", []):
            for m in c.get("monomers", []):
                if "ODPA" in m.get("name", ""):
                    smi = m.get("smiles", "")
                    if smi:
                        odpa_found = True
                        if "c2cc(Oc" in smi and "ccc21" in smi and "c2ccc(" not in smi:
                            odpa_bad = True
    if odpa_found:
        add(
            "ODPA 置換位置 4,4'",
            not odpa_bad,
            "4,4' 位 正" if not odpa_bad else "3,3' 位に退行",
        )

    # 5. ODPA 系 element MW ≈ 474.43
    odpa_mw_bad = []
    for s in samples:
        for c in s.get("components", []):
            for e in c.get("elements", []):
                nm = e.get("name", "")
                if "ODPA" in nm and "TAHQ" not in nm:
                    mw = e.get("mw")
                    try:
                        mw_val = float(mw) if mw else 0
                        if abs(mw_val - 474.43) > 5:
                            odpa_mw_bad.append(f"{nm}={mw}")
                    except (ValueError, TypeError):
                        odpa_mw_bad.append(f"{nm}={mw} (parse err)")
    add(
        "ODPA 系 element MW ≈ 474.43",
        len(odpa_mw_bad) == 0,
        "全て正" if not odpa_mw_bad else "; ".join(odpa_mw_bad),
    )

    # 6. molarRatio 合計の検算 (共重合体)
    copo_bad = []
    for s in samples:
        if s.get("compositionClass") != "Copolymer":
            continue
        for c in s.get("components", []):
            total = 0.0
            for e in c.get("elements", []):
                try:
                    total += float(e.get("molarRatio") or 0)
                except (ValueError, TypeError):
                    pass
            if abs(total - 1.0) > 0.01:
                copo_bad.append(f"{s.get('sampleName')}={total:.2f}")
    add(
        "copolymer molarRatio 合計 ≈ 1.0",
        len(copo_bad) == 0,
        "全て正" if not copo_bad else "; ".join(copo_bad),
    )

    # 7. amount_g の g 換算率 (情報表示)
    amt_filled = amt_total = 0
    for s in samples:
        for step in (s.get("synthesis") or {}).get("steps", []):
            for c in step.get("compounds", []):
                amt_total += 1
                a = str(c.get("amount_g", ""))
                if a and a != "N/A" and (" g " in a or a.endswith(" g") or a.endswith("g")):
                    amt_filled += 1
    pct = (amt_filled / amt_total * 100) if amt_total else 0
    add(
        "amount_g 数値化率",
        pct >= 20,
        f"{amt_filled}/{amt_total} ({pct:.0f}%)",
    )

    # 8. figures 件数 (情報表示)
    add(
        "figures 件数",
        len(figures) >= 5,
        f"{len(figures)} 件",
    )

    # ---- RDKit ベースの検証 ----
    try:
        from rdkit import Chem
        from rdkit.Chem.Descriptors import MolWt
        from rdkit.Chem.rdMolDescriptors import CalcMolFormula

        def _parse(smi: str, big: bool = False):
            if not smi:
                return None
            if big:
                smi = smi.replace("[<]", "*").replace("[>]", "*").replace("[$]", "*")
            return Chem.MolFromSmiles(smi, sanitize=True)

        # 9. 全 monomer SMILES が RDKit で parse 可能
        bad_mono: list[str] = []
        for s in samples:
            for c in s.get("components", []):
                for m in c.get("monomers", []):
                    if m.get("smiles") and _parse(m["smiles"]) is None:
                        bad_mono.append(m.get("name", "?"))
        add(
            "monomer SMILES parse (RDKit)",
            not bad_mono,
            "全て parse 可能" if not bad_mono else f"失敗: {', '.join(bad_mono[:3])}",
        )

        # 10. 全 element SMILES が BigSMILES として parse 可能
        bad_ele: list[str] = []
        for s in samples:
            for c in s.get("components", []):
                for e in c.get("elements", []):
                    if e.get("smiles") and _parse(e["smiles"], big=True) is None:
                        bad_ele.append(e.get("name", "?"))
        add(
            "element BigSMILES parse (RDKit)",
            not bad_ele,
            "全て parse 可能" if not bad_ele else f"失敗: {', '.join(bad_ele[:3])}",
        )

        # 11. 既知モノマーの MW が RDKit 計算値と一致
        known_mw = {
            "m-tolidine": 212.29,
            "3,4-ODA": 200.24, "3,4'-ODA": 200.24,
            "4,4-ODA": 200.24, "4,4'-ODA": 200.24,
            "TAHQ": 458.33, "ODPA": 310.22,
        }
        mw_bad: list[str] = []
        for s in samples:
            for c in s.get("components", []):
                for m in c.get("monomers", []):
                    nm = m.get("name", "")
                    for key, expected in known_mw.items():
                        if key in nm:
                            mol = _parse(m.get("smiles", ""))
                            if mol is None:
                                continue
                            mw = round(MolWt(mol), 2)
                            if abs(mw - expected) > 0.5:
                                mw_bad.append(f"{nm[:20]}: {mw}≠{expected}")
                            break
        add(
            "既知モノマー MW (RDKit vs 期待値)",
            not mw_bad,
            "全て ±0.5 以内" if not mw_bad else "; ".join(mw_bad[:2]),
        )
    except ImportError:
        add("RDKit 検証", False, "rdkit 未インストール (pip install rdkit)")

    return checks


def extract_pdf_images(
    pdf_path: Path, out_dir: Path, min_side: int = 120, max_aspect: float = 5.0
) -> list[dict[str, Any]]:
    """PDF の埋め込み画像を全抽出し、構造式候補のみ返す。"""
    import pymupdf

    out_dir.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open(pdf_path)
    results: list[dict[str, Any]] = []
    seen_xrefs: set[int] = set()
    try:
        for page_num, page in enumerate(doc, start=1):
            for img_index, info in enumerate(page.get_images(full=True)):
                xref = info[0]
                if xref in seen_xrefs:
                    continue
                seen_xrefs.add(xref)
                base = doc.extract_image(xref)
                w, h = base.get("width", 0), base.get("height", 0)
                if min(w, h) < min_side:
                    continue
                if max(w, h) / max(1, min(w, h)) > max_aspect:
                    continue
                ext = base.get("ext", "png")
                out = out_dir / f"p{page_num}_img{img_index}.{ext}"
                out.write_bytes(base["image"])
                results.append(
                    {
                        "page": page_num,
                        "path": str(out),
                        "width": w,
                        "height": h,
                        "xref": xref,
                    }
                )
    finally:
        doc.close()
    return results


def _slug(text: str, limit: int = 24) -> str:
    base = re.sub(r"[^A-Za-z0-9_-]+", "-", (text or "").split("(")[0].strip())
    return base.strip("-")[:limit] or "entry"


def build_polymer_issue_url(sample: dict[str, Any]) -> str:
    comp = (sample.get("components") or [{}])[0]
    name = comp.get("name") or sample.get("sampleName", "")
    abbr = comp.get("abbreviation") or sample.get("sampleName", "") or _slug(name)
    cls = comp.get("homopolymerType") or sample.get("compositionClass") or "Homopolymer"
    elements = [
        {
            "name": e.get("name", ""),
            "smiles": e.get("smiles", ""),
            "polyGroup": e.get("polymerizableGroup", ""),
            "note": "",
        }
        for e in (comp.get("elements") or [])
    ]
    monomers = [
        {
            "name": m.get("name", ""),
            "smiles": m.get("smiles", ""),
            "role": m.get("role", ""),
        }
        for m in (comp.get("monomers") or [])
    ]
    params = {
        "template": "add-polymer.yml",
        "title": f"[polymer-db] add: {abbr}",
        "key": abbr,
        "label": f"{abbr}|{name}",
        "displayName": name,
        "defaultClass": "Copolymer" if cls == "Copolymer" else "Homopolymer",
        "aliases": "",
        "elements": json.dumps(elements, ensure_ascii=False, indent=2),
    }
    if monomers:
        params["monomers"] = json.dumps(monomers, ensure_ascii=False, indent=2)
    return GH_ISSUE_BASE + "?" + urllib.parse.urlencode(params)


def build_monomer_issue_url(name: str, smiles: str, role: str = "") -> str:
    key = _slug(name)
    note = f"化合物 ({role})" if role else "化合物"
    elements = [
        {"name": name, "smiles": smiles, "polyGroup": "", "note": note}
    ]
    params = {
        "template": "add-polymer.yml",
        "title": f"[polymer-db] add: {key}",
        "key": key,
        "label": f"{key}|{name}",
        "displayName": name,
        "defaultClass": "Homopolymer",
        "aliases": "",
        "elements": json.dumps(elements, ensure_ascii=False, indent=2),
    }
    return GH_ISSUE_BASE + "?" + urllib.parse.urlencode(params)


def render_register_button(
    *,
    label: str,
    issue_url: str,
    category: str,
    entry: dict[str, Any],
    key: str,
    icon: str = ":material/open_in_new:",
    width: str | None = "stretch",
) -> None:
    """登録先モードに応じて GitHub Issue リンク または 社内 DB 保存ボタンを出す。"""
    if st.session_state.get("reg_mode", "").startswith("🔒"):
        kwargs = {"icon": ":material/lock:", "key": key}
        if width is not None:
            kwargs["width"] = width
        if st.button(f"🔒 社内 DB に保存", **kwargs):
            try:
                path = polymer_db.save_private_entry(category, entry)
                try:
                    shown = path.relative_to(Path(__file__).parent)
                except ValueError:
                    shown = path
                st.success(
                    f"社内 DB に保存: `{shown}`",
                    icon=":material/check:",
                )
                st.cache_data.clear()
            except Exception as e:  # noqa: BLE001
                st.error(f"保存失敗: {e}")
    else:
        kwargs = {"icon": icon, "key": key}
        if width is not None:
            kwargs["width"] = width
        st.link_button(label, url=issue_url, **kwargs)


# ---------- Sidebar: image → SMILES ----------

with st.sidebar:
    st.header("登録先モード", divider="gray")
    reg_mode = st.radio(
        "新規エントリの登録先",
        options=("🌐 NIMS 共有 DB (公開)", "🔒 社内 DB (社外秘)"),
        index=0,
        key="reg_mode",
        help=(
            "🌐: GitHub Issue Form を開き、starrydata/starrydata-polymertool に "
            "公開登録 (Actions が PR 自動化)。\n"
            "🔒: ローカルの private_db/ に直接書き込み、GitHub には一切送信しない。"
        ),
    )
    is_private_mode = reg_mode.startswith("🔒")
    if is_private_mode:
        st.warning(
            "🔒 社内 DB モード: 登録データはローカルに保存され、GitHub に "
            "送信されません。LLM API への PDF 送信は従来通り発生します。",
            icon=":material/lock:",
        )

    # --- 社内 DB 保存先の設定 (企業側で導入後に設定可能) ---
    current_private = polymer_db.resolve_private_db_dir()
    current_source = polymer_db.private_db_source()
    with st.expander(
        f"🔧 社内 DB の保存先設定 ({current_source})",
        expanded=(current_source == "デフォルト" and is_private_mode),
    ):
        st.caption(
            "社内 DB (🔒) に保存した JSON ファイルの出力先ディレクトリを設定します。"
            "ネットワーク共有フォルダや OneDrive 等を指定すると複数端末で共有できます。"
        )
        st.text(f"現在の保存先:\n{current_private}")
        st.text(f"由来: {current_source}")
        if current_source == "環境変数":
            st.info(
                "環境変数 POLYMER_PRIVATE_DB_DIR が設定されているため、"
                "UI での変更は反映されません。.zshrc や起動スクリプトの "
                "export を外してください。",
                icon=":material/info:",
            )
        new_path = st.text_input(
            "保存先の絶対パス",
            value=str(current_private),
            key="private_db_dir_input",
            placeholder="例: /Users/user/Documents/polymer_private_db",
            help="絶対パスを入力。~ (ホームディレクトリ) も使えます。",
            disabled=(current_source == "環境変数"),
        )
        col_save, col_reset = st.columns([2, 1])
        with col_save:
            if st.button(
                "保存先を更新",
                icon=":material/save:",
                width="stretch",
                disabled=(current_source == "環境変数"),
            ):
                try:
                    resolved = polymer_db.set_private_db_dir(new_path.strip())
                    resolved.mkdir(parents=True, exist_ok=True)
                    st.success(
                        f"保存先を更新しました: `{resolved}`",
                        icon=":material/check:",
                    )
                    st.cache_data.clear()
                    st.rerun()
                except Exception as e:  # noqa: BLE001
                    st.error(f"保存先の更新に失敗: {e}", icon=":material/error:")
        with col_reset:
            if st.button(
                "デフォルトに戻す",
                width="stretch",
                disabled=(current_source == "環境変数"),
            ):
                try:
                    cfg = polymer_db._load_local_config()
                    cfg.pop("private_db_dir", None)
                    polymer_db._save_local_config(cfg)
                    st.cache_data.clear()
                    st.rerun()
                except Exception as e:  # noqa: BLE001
                    st.error(f"リセット失敗: {e}")

    st.header("推論設定", divider="gray")

    provider_names = list(PROVIDERS.keys())
    provider_name = st.selectbox(
        "LLM プロバイダー",
        options=provider_names,
        index=0,
        key="provider_select",
        help=(
            "Claude Code CLI: ローカルで `claude /login` 済みのサブスクを利用。"
            " その他は API キー課金。"
        ),
    )
    provider_cfg = PROVIDERS[provider_name]

    if provider_name.startswith("Claude Code CLI") and not claude_cli_available():
        st.warning(
            "`claude` コマンドが見つかりません。Claude Code CLI をインストールして "
            "`claude /login` してから選択してください。",
            icon=":material/warning:",
        )

    model_label = st.selectbox(
        "モデル",
        options=list(provider_cfg["models"].keys()),
        index=0,
        key=f"model_select_{provider_name}",
    )
    default_model = provider_cfg["models"][model_label]
    custom_model = st.text_input(
        "カスタムモデル ID (任意)",
        value="",
        key=f"custom_model_{provider_name}",
        placeholder=default_model,
        help=(
            "空欄なら上のドロップダウンの値を使用。"
            "各社のモデル名変更 (deprecation) に即応したい時だけ埋めてください。"
            " 例: gemini-3.8-flash / gpt-5.1 / claude-opus-4-8 など。"
        ),
    ).strip()
    chosen_model = custom_model or default_model
    chosen_effort = st.select_slider(
        "思考量 (effort)",
        options=EFFORT_LEVELS,
        value="medium",
        key="effort_select",
        help=(
            "Claude CLI は --effort に直接反映。"
            " Anthropic/Gemini は thinking budget、OpenAI は reasoning_effort "
            "(o1/o3/gpt-5 系のみ) に変換されます。"
        ),
    )

    api_key = ""
    if provider_cfg["needs_api_key"]:
        api_key = st.text_input(
            provider_cfg["key_label"],
            type="password",
            key=f"api_key_{provider_name}",
            help=f"[取得はこちら]({provider_cfg['key_link']}) — キーはこのセッションのみ保持されます。",
        )

    st.header("構造画像 → SMILES", divider="gray")
    st.caption("ファイルドロップまたはクリップボード貼り付けで MolScribe に送信 (無料)。")

    from io import BytesIO

    from PIL import Image
    from streamlit_paste_button import paste_image_button

    paste_result = paste_image_button(
        label="クリップボードから貼り付け",
        key="sidebar_paste",
        errors="ignore",
    )
    img_file = st.file_uploader(
        "または画像ファイル (PNG/JPG)",
        type=["png", "jpg", "jpeg"],
        key="sidebar_img",
    )

    src_image: Image.Image | None = None
    src_label = ""
    if paste_result and paste_result.image_data is not None:
        src_image = paste_result.image_data
        src_label = "クリップボード画像"
    elif img_file:
        src_image = Image.open(BytesIO(img_file.getvalue()))
        src_label = img_file.name

    if src_image is not None:
        st.image(src_image, caption=src_label, width="stretch")
        if st.button(
            "SMILES を生成",
            icon=":material/auto_fix:",
            width="stretch",
            key="sidebar_run",
        ):
            side_dir = Path(tempfile.mkdtemp(prefix="polymer_v2_img_"))
            img_path = side_dir / "clip.png"
            src_image.convert("RGB").save(img_path, format="PNG")
            with st.spinner("MolScribe 呼び出し中..."):
                try:
                    client = get_molscribe_client()
                    smi = call_molscribe(client, img_path)
                except Exception as e:  # noqa: BLE001
                    msg = str(e)
                    if "ZeroGPU quota" in msg or "exceeded" in msg.lower():
                        st.error(
                            "MolScribe Space の ZeroGPU 無料 quota を使い切りました。"
                            "`.streamlit/secrets.toml` に `HF_TOKEN=\"hf_...\"` を "
                            "設定して再起動すると約 8 倍に増えます (手順は README)。"
                        )
                    else:
                        st.error(f"失敗: {e}")
                    smi = None
            if smi:
                st.session_state["last_smiles"] = smi

    if last_smi := st.session_state.get("last_smiles"):
        st.divider()
        st.caption("最新 SMILES (MolScribe 生出力):")
        st.code(last_smi, language="text")

        canonical = polymer_db.canonicalize(last_smi)
        lookup_smi = canonical or last_smi
        if canonical and canonical != last_smi:
            st.caption("正準化 SMILES (RDKit):")
            st.code(canonical, language="text")
        elif canonical is None:
            st.caption(":material/warning: RDKit 正準化失敗 (SMILES が不正の可能性)")

        db_entries = load_polymer_db_cached()
        db_hit = polymer_db.find_by_smiles(canonical, db_entries)
        if db_hit:
            st.success(
                f":material/verified: DB 既出: {polymer_db.hit_summary(db_hit)}\n\n"
                "新規登録は不要です。既存の `key` をそのまま使ってください。",
                icon=":material/verified:",
            )

        with st.spinner("PubChem 検索中..."):
            pub = pubchem_lookup(lookup_smi)

        candidates: list[str] = []
        if pub.get("cid"):
            cid = pub["cid"]
            mf = pub.get("formula", "")
            mw = pub.get("mw", "")
            st.caption(
                f":material/search: PubChem CID [{cid}]"
                f"(https://pubchem.ncbi.nlm.nih.gov/compound/{cid})"
                f" · MF {mf} · MW {mw}"
            )
            if pub.get("iupac"):
                candidates.append(pub["iupac"])
            candidates.extend(pub.get("synonyms", []))
        elif pub.get("error"):
            st.caption(f":material/warning: PubChem 検索失敗: {pub['error']}")
        else:
            st.caption(":material/info: PubChem 該当なし (手動入力)")

        name_in = ""
        if candidates:
            picked = st.selectbox(
                "化合物名候補 (PubChem)",
                options=["(自分で入力)"] + candidates,
                key="sidebar_name_pick",
            )
            if picked != "(自分で入力)":
                name_in = picked
        if not name_in:
            name_in = st.text_input("化合物名", key="sidebar_name_manual")
        role_in = st.text_input("role (diamine 等、任意)", key="sidebar_role")

        if name_in and not db_hit:
            # name 側でもう一度 DB を照合 (PubChem 候補に BPA 等が含まれる場合)
            name_hit = polymer_db.find_by_name(name_in, db_entries)
            if name_hit:
                st.info(
                    f":material/info: 名前が DB の既存 entry と一致: "
                    f"{polymer_db.hit_summary(name_hit)}"
                )
                db_hit = name_hit

        if name_in and not db_hit:
            render_register_button(
                label="GitHub Issue Form を開く",
                issue_url=build_monomer_issue_url(name_in, lookup_smi, role_in),
                category="monomers",
                entry={
                    "key": name_in,
                    "displayName": name_in,
                    "role": role_in,
                    "elements": [{"smiles": lookup_smi}] if lookup_smi else [],
                },
                key="sidebar_register_btn",
            )


# ---------- UI ----------

st.subheader("1. PDF をドロップ")
uploaded = st.file_uploader(
    "論文 PDF",
    type="pdf",
    label_visibility="collapsed",
    accept_multiple_files=False,
)

if not uploaded:
    st.info("PDF をドロップすると自動で抽出が始まります。", icon=":material/upload_file:")
    st.stop()

import hashlib

if provider_cfg["needs_api_key"] and not api_key:
    st.warning(
        f"{provider_name} には API キーが必要です。サイドバーで入力してください。",
        icon=":material/key:",
    )
    st.stop()

pdf_bytes = uploaded.getvalue()
pdf_hash = hashlib.md5(pdf_bytes).hexdigest()
cache_key = f"pdf_cache_{pdf_hash}_{provider_name}_{chosen_model}_{chosen_effort}"

if cache_key not in st.session_state:
    work_dir = Path(tempfile.mkdtemp(prefix="polymer_v2_"))
    pdf_path = work_dir / uploaded.name
    pdf_path.write_bytes(pdf_bytes)

    total_start = time.monotonic()
    timings: dict[str, float] = {}

    with st.status(f"{provider_name} で抽出中", expanded=True) as status:
        st.write(":material/description: Instructions + polymer_db 読み込み")
        try:
            instructions, db_count, prompt_chars = load_instructions()
        except Exception as e:  # noqa: BLE001
            status.update(label="Instructions エラー", state="error")
            st.exception(e)
            st.stop()
        st.write(
            f"  · polymer_db 知識注入: **{db_count}** entries "
            f"(system prompt 全体: {prompt_chars:,} 文字)"
        )

        st.write(
            f":material/smart_toy: LLM 呼び出し "
            f"(`{chosen_model}` · effort={chosen_effort})"
        )
        llm_timer = st.empty()

        def _tick(elapsed: float) -> None:
            llm_timer.markdown(
                f":material/hourglass_top: 実行中 **{elapsed:,.0f} 秒**"
            )

        try:
            extracted, raw_text, claude_elapsed = provider_cfg["runner"](
                pdf_path,
                instructions,
                model=chosen_model,
                effort=chosen_effort,
                api_key=api_key or None,
                timer=_tick,
            )
        except Exception as e:  # noqa: BLE001
            status.update(label="LLM 実行失敗", state="error")
            st.exception(e)
            st.stop()
        timings["LLM"] = claude_elapsed
        llm_timer.markdown(
            f":material/check_circle: 抽出完了 **{claude_elapsed:,.1f} 秒**"
        )

        st.write(":material/auto_awesome: MolScribe で低信頼度構造を精密化")
        ms_start = time.monotonic()
        extracted, molscribe_log = refine_with_molscribe(extracted, pdf_path, work_dir)
        timings["MolScribe 自動"] = time.monotonic() - ms_start
        for line in molscribe_log:
            st.write(f"  · {line}")
        st.write(
            f":material/check_circle: MolScribe 完了 "
            f"**{timings['MolScribe 自動']:,.1f} 秒**"
        )

        st.write(":material/image_search: 論文内の埋め込み画像を抽出")
        img_start = time.monotonic()
        img_dir = work_dir / "images"
        try:
            pdf_images = extract_pdf_images(pdf_path, img_dir)
        except Exception as e:  # noqa: BLE001
            st.warning(f"画像抽出失敗: {e}")
            pdf_images = []
        timings["画像抽出"] = time.monotonic() - img_start
        st.write(
            f":material/check_circle: 画像抽出完了 "
            f"({len(pdf_images)} 枚, **{timings['画像抽出']:,.1f} 秒**)"
        )

        total_elapsed = time.monotonic() - total_start
        timings["合計"] = total_elapsed
        status.update(
            label=f"完了: 全工程 {total_elapsed:,.1f} 秒",
            state="complete",
        )

    from datetime import datetime, timezone, timedelta

    jst = timezone(timedelta(hours=9))
    now = datetime.now(jst)
    usage = (
        load_latest_claude_usage()
        if provider_name.startswith("Claude Code CLI")
        else None
    )

    OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
    short_model = re.sub(r"[^A-Za-z0-9._-]", "", chosen_model)
    stem = Path(uploaded.name).stem
    out_path = (
        OUTPUTS_DIR
        / f"{stem}__{short_model}_{chosen_effort}_{now.strftime('%Y%m%d_%H%M%S')}.json"
    )
    try:
        out_path.write_text(
            json.dumps(extracted, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        saved_path: str | None = str(out_path)
    except Exception:  # noqa: BLE001
        saved_path = None

    append_run_log(
        {
            "ts": now.isoformat(timespec="seconds"),
            "pdf": uploaded.name,
            "pdf_hash": pdf_hash,
            "pdf_bytes": len(pdf_bytes),
            "provider": provider_name,
            "model": chosen_model,
            "effort": chosen_effort,
            "timings": {k: round(v, 2) for k, v in timings.items()},
            "usage": usage,
            "samples": len(extracted.get("samples", [])),
            "figures": len(extracted.get("figures", [])),
            "pdf_images": len(pdf_images),
            "output_path": saved_path,
        }
    )

    st.session_state[cache_key] = {
        "extracted": extracted,
        "raw_text": raw_text,
        "molscribe_log": molscribe_log,
        "pdf_images": pdf_images,
        "work_dir": str(work_dir),
        "pdf_path": str(pdf_path),
        "timings": timings,
    }

cache = st.session_state[cache_key]
extracted = cache["extracted"]
raw_text = cache["raw_text"]
pdf_images = cache["pdf_images"]
work_dir = Path(cache["work_dir"])
pdf_path = Path(cache["pdf_path"])
timings = cache.get("timings", {})

info = extracted.get("paperInfo", {})
samples = extracted.get("samples", [])
figures = extracted.get("figures", [])

st.subheader("2. 抽出結果")
m1, m2, m3, m4 = st.columns(4)
with m1:
    st.metric("samples", len(samples))
with m2:
    st.metric("figures", len(figures))
with m3:
    st.metric("year", info.get("year") or "—")
with m4:
    low_count = sum(1 for f in figures if f.get("confidence") in ("low", "medium"))
    st.metric("要確認図", low_count)

st.markdown(f"**{info.get('title', '—')}**")
if info.get("doi"):
    st.caption(f"DOI: `{info['doi']}` · {info.get('journal', '')}")

if timings:
    parts = [f"{k} {v:,.1f}s" for k, v in timings.items()]
    st.caption(":material/schedule: " + "  ·  ".join(parts))

sanity = run_sanity_checks(extracted)
ok_count = sum(1 for c in sanity if c["ok"])
ng_count = len(sanity) - ok_count
with st.expander(
    f":material/verified: サニティチェック  ·  {ok_count}/{len(sanity)} 合格"
    + (f"  (NG {ng_count})" if ng_count else ""),
    expanded=ng_count > 0,
):
    for check in sanity:
        cols = st.columns([2, 5])
        with cols[0]:
            st.badge(
                "✓" if check["ok"] else "✗",
                color="green" if check["ok"] else "red",
            )
            st.caption(check["label"])
        with cols[1]:
            st.caption(check["detail"])

if pdf_images:
    st.markdown("#### 論文内の画像 (構造式候補)")
    st.caption(
        f"PDF から自動抽出した {len(pdf_images)} 枚の埋め込み画像。各画像を MolScribe に"
        "送って SMILES を取得し、そのまま GitHub 登録できます。"
    )
    n_cols = 3
    grid_cols = st.columns(n_cols)
    for i, img in enumerate(pdf_images):
        col = grid_cols[i % n_cols]
        with col, st.container(border=True):
            st.image(
                img["path"],
                caption=f"p.{img['page']} · {img['width']}×{img['height']}",
            )
            smi_key = f"pdfimg_smi_{i}"
            name_key = f"pdfimg_name_{i}"
            if st.button(
                "SMILES を生成",
                key=f"pdfimg_btn_{i}",
                icon=":material/auto_fix:",
                width="stretch",
            ):
                try:
                    client = get_molscribe_client()
                    smi = call_molscribe(client, Path(img["path"]))
                    st.session_state[smi_key] = smi or ""
                except Exception as e:  # noqa: BLE001
                    st.session_state[smi_key] = f"ERR: {e}"
            smi_val = st.session_state.get(smi_key, "")
            if smi_val.startswith("ERR:"):
                st.error(smi_val)
            elif smi_val:
                st.code(smi_val, language="text")
                name_in = st.text_input("化合物名", key=name_key)
                db_hit = check_db_hit(name_in, smi_val)
                if db_hit:
                    st.success(
                        f":material/verified: DB 既出: {polymer_db.hit_summary(db_hit)}",
                        icon=":material/verified:",
                    )
                elif name_in:
                    render_register_button(
                        label="GitHub 登録",
                        issue_url=build_monomer_issue_url(name_in, smi_val),
                        category="monomers",
                        entry={
                            "key": name_in,
                            "displayName": name_in,
                            "elements": [{"smiles": smi_val}],
                        },
                        key=f"pdfimg_reg_{i}",
                    )

if figures:
    st.markdown("#### figures (構造式)")
    for i, fig in enumerate(figures):
        with st.container(border=True):
            left, right = st.columns([2, 3], vertical_alignment="top")
            with left:
                st.markdown(f"**{fig.get('label', '')}** · {fig.get('name', '')}")
                st.caption(fig.get("caption", ""))
                confidence_badge(fig.get("confidence", ""))
                if fig.get("linkedSampleName"):
                    st.caption(f"linked: `{fig['linkedSampleName']}`")
                if fig.get("note"):
                    st.caption(f":material/sticky_note_2: {fig['note']}")
            with right:
                smi = fig.get("smiles_molscribe") or fig.get("smiles") or ""
                if fig.get("smiles"):
                    st.caption("SMILES")
                    st.code(fig["smiles"], language="text")
                if fig.get("bigsmiles"):
                    st.caption("BigSMILES")
                    st.code(fig["bigsmiles"], language="text")
                if fig.get("smiles_molscribe"):
                    st.caption(":material/auto_fix: MolScribe 再抽出 SMILES")
                    st.code(fig["smiles_molscribe"], language="text")
                if smi and fig.get("role") == "monomer" and fig.get("name"):
                    fig_hit = check_db_hit(fig.get("name", ""), smi)
                    if fig_hit:
                        st.caption(
                            f":material/verified: DB 既出: {polymer_db.hit_summary(fig_hit)}"
                        )
                    else:
                        render_register_button(
                            label="このモノマーを GitHub 登録",
                            issue_url=build_monomer_issue_url(fig["name"], smi),
                            category="monomers",
                            entry={
                                "key": fig["name"],
                                "displayName": fig["name"],
                                "elements": [{"smiles": smi}],
                                "source_figure": fig.get("label", ""),
                            },
                            key=f"fig_reg_{i}",
                            width=None,
                        )

if samples:
    st.markdown("#### samples")
    for i, s in enumerate(samples):
        with st.expander(
            f"{s.get('sampleName', '?')}  ·  "
            f"{s.get('compositionClass', '')}  ·  {s.get('polymerClass', '')}"
        ):
            comp = (s.get("components") or [{}])[0]
            poly_name = comp.get("name") or s.get("sampleName", "")
            poly_abbr = comp.get("abbreviation") or s.get("sampleName", "")
            poly_hit = check_db_hit(poly_abbr, "") or check_db_hit(poly_name, "")

            action_cols = st.columns([1, 1, 3])
            with action_cols[0]:
                if poly_hit:
                    st.caption(
                        f":material/verified: DB 既出: {polymer_db.hit_summary(poly_hit)}"
                    )
                else:
                    render_register_button(
                        label="ポリマー登録",
                        issue_url=build_polymer_issue_url(s),
                        category="polymers",
                        entry={
                            "key": s.get("sampleName", f"sample_{i}"),
                            "displayName": poly_name or poly_abbr,
                            "sampleName": s.get("sampleName"),
                            "compositionClass": s.get("compositionClass"),
                            "polymerClass": s.get("polymerClass"),
                            "components": s.get("components"),
                        },
                        key=f"sample_poly_reg_{i}",
                    )
            monos = comp.get("monomers") or []
            if monos:
                st.markdown("**monomers (個別登録)**")
                for j, m in enumerate(monos):
                    mcols = st.columns([3, 2, 1])
                    with mcols[0]:
                        st.caption(f"`{m.get('role','')}` {m.get('name','')}")
                    with mcols[1]:
                        if m.get("smiles"):
                            st.code(m["smiles"], language="text")
                    with mcols[2]:
                        if m.get("name") and m.get("smiles"):
                            mono_hit = check_db_hit(
                                m.get("name", ""), m.get("smiles", "")
                            )
                            if mono_hit:
                                st.caption(
                                    f":material/verified: DB 既出 "
                                    f"`{mono_hit.get('key', '?')}`"
                                )
                            else:
                                render_register_button(
                                    label="登録",
                                    issue_url=build_monomer_issue_url(
                                        m["name"], m["smiles"], m.get("role", "")
                                    ),
                                    category="monomers",
                                    entry={
                                        "key": m["name"],
                                        "displayName": m["name"],
                                        "role": m.get("role", ""),
                                        "elements": [{"smiles": m["smiles"]}],
                                    },
                                    key=f"mono_reg_{i}_{j}",
                                )
            st.markdown("**生 JSON**")
            st.json(s, expanded=False)

with st.expander("JSON 全文", expanded=False):
    st.json(extracted, expanded=False)

with st.expander("LLM 生レスポンス (デバッグ)", expanded=False):
    st.code(raw_text, language="markdown")

st.subheader("3. ダウンロード")
stem = Path(uploaded.name).stem
st.download_button(
    "JSON をダウンロード",
    data=json.dumps(extracted, ensure_ascii=False, indent=2),
    file_name=f"{stem}.json",
    mime="application/json",
    width="stretch",
    icon=":material/download:",
)
