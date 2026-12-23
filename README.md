# polymer-tool-streamlit

論文 PDF をドロップするだけで、**Claude / GPT / Gemini** を使って [Starrydata](https://starrydata2.org) 向けの構造化 JSON を抽出する Streamlit アプリです。構造式画像の SMILES 変換・重複チェック・DB 登録 (GitHub Issue Form) まで 1 画面で完結します。

---

## 動作イメージ

```
PDF ドロップ
  ↓
① LLM (Claude / GPT / Gemini) で JSON 抽出
  ↓
② MolScribe で構造式画像 → SMILES 変換
  ↓
③ RDKit でサニティチェック (MW・SMILES 妥当性)
  ↓
④ polymer_db/ で既存化合物の重複チェック
  ↓
⑤ GitHub Issue Form から DB 登録 (PR を自動生成)
```

---

## 対応 LLM

サイドバーから選択します。

| プロバイダー | 認証 | 課金 |
|---|---|---|
| **Claude Code CLI** | `claude login` 済みのサブスク | サブスク込み (追加課金なし) |
| Anthropic API (Claude) | `ANTHROPIC_API_KEY` | 従量課金 |
| OpenAI API (GPT) | `OPENAI_API_KEY` | 従量課金 |
| Google Gemini API | `GEMINI_API_KEY` | 従量課金 (無料枠あり) |

API キーはセッション中のみ保持され、ディスクには保存されません。

---

## セットアップ

### 1. リポジトリをクローン

```bash
git clone https://github.com/starrydata/polymer-tool-streamlit.git
cd polymer-tool-streamlit
```

### 2. Python 仮想環境を作成してパッケージをインストール

Python 3.11 以上が必要です。

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

### 3. secrets.toml を設定 (HuggingFace Token)

MolScribe (構造式 → SMILES) は HuggingFace ZeroGPU で動作します。匿名アクセスは 1 日約 180 秒の制限があるため、無料アカウントの token を設定することを推奨します (約 8 倍に拡張)。

```bash
cp .streamlit/secrets.toml.example .streamlit/secrets.toml
```

`.streamlit/secrets.toml` を開いて `HF_TOKEN` に token を貼り付けます。

> **token の取得**: https://huggingface.co/settings/tokens → "New token" → Role: read

> **注意**: `secrets.toml` は `.gitignore` 対象です。コミットしないでください。

### 4. 起動

```bash
.venv/bin/streamlit run app.py --server.port 8501
```

ブラウザで http://localhost:8501 を開きます。停止は `Ctrl+C`。

---

## Claude Code CLI を使う場合の追加手順

Claude Code CLI 経路は、API キー不要でサブスク枠内で使えます。

```bash
# macOS (Homebrew)
brew install --cask claude-code

# サブスクアカウントでログイン
claude login
```

その他のインストール方法は https://claude.ai/code を参照してください。

---

## ファイル構成

| ファイル/ディレクトリ | 役割 |
|---|---|
| `app.py` | Streamlit アプリ本体 |
| `providers.py` | LLM プロバイダー呼び出し層 |
| `polymer_db.py` | DB 読み書き・検索ユーティリティ |
| `polymer_db/` | 公開 DB ミラー (重複チェック用) |
| `instructions/CLAUDE_PROJECT_INSTRUCTIONS.md` | LLM への抽出指示 (system prompt の本体) |
| `requirements.txt` | 依存パッケージ |
| `.streamlit/secrets.toml.example` | secrets テンプレート |

---

## 社内 DB (private_db) の設定

社外秘データを別ディレクトリに保存したい場合、サイドバーの **「🔧 社内 DB の保存先設定」** から絶対パスを指定できます。設定は `local_config.json` に保存されます (gitignore 対象)。

環境変数での指定も可能です:

```bash
export POLYMER_PRIVATE_DB_DIR=/path/to/your/private_db
```

優先順: 環境変数 > `local_config.json` > デフォルト (`./private_db/`)

---

## polymer_db/ の更新

`polymer_db/` は `starrydata/starrydata-polymertool` からスナップショットで同期します。

```bash
cd /path/to/starrydata-polymertool
git fetch origin main
git archive origin/main polymer_db | tar -xC /path/to/polymer-tool-streamlit/
cd /path/to/polymer-tool-streamlit
git add polymer_db/
git commit -m "sync polymer_db from starrydata-polymertool"
```

---

## よくある問題

**「claude CLI が見つかりません」**
Claude Code CLI 経路を選択した場合のみ。他プロバイダーなら無視して OK。
`brew install --cask claude-code && claude login` でインストール。

**「API キーエラー / 401」**
サイドバーに入力したキーが無効または quota 切れ。各プロバイダーのコンソールで確認してください。

**「localhost:8501 にアクセスできない」**
Streamlit プロセスが起動していません。ターミナルで `streamlit run app.py` を実行してください。

**「MolScribe が応答しない」**
HuggingFace Space は 24 時間未使用でスリープします。https://huggingface.co/spaces/atsumi220/molscribe をブラウザで開いてウォームアップしてください (2〜3 分)。

---

## ライセンス

[MIT License](./LICENSE)
