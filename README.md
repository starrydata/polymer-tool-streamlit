# polymer-tool-local-v2

論文 PDF をドロップして **Claude / GPT / Gemini のいずれか**で Starrydata 向け
JSON を抽出し、構造式画像は MolScribe Space で SMILES 化し、GitHub Issue Form
で DB 登録まで 1 ページで完結させる Streamlit アプリ。

## 対応 LLM プロバイダー

サイドバーから選択します。API キーを使うプロバイダーは、入力したキーがそのセッションのみ保持されます (ディスク保存なし)。

| プロバイダー | 認証 | 課金 |
|---|---|---|
| **Claude Code CLI (要ローカルログイン)** | ローカルで `claude /login` 済みのサブスク | サブスク込み (追加課金なし) |
| Anthropic API (Claude) | `ANTHROPIC_API_KEY` ([取得](https://console.anthropic.com/settings/keys)) | 従量課金 |
| OpenAI API (GPT) | `OPENAI_API_KEY` ([取得](https://platform.openai.com/api-keys)) | 従量課金 |
| Google Gemini API | `GEMINI_API_KEY` ([取得](https://aistudio.google.com/apikey)) | 従量課金 (無料枠あり) |

## 使用技術と役割分担

LLM だけでなく、複数の外部ツール・サービス・ライブラリを組み合わせています。

| 役割 | 使用ツール | 種別 | 使う場面 |
|---|---|---|---|
| **PDF → JSON 抽出** | Claude Code CLI / Anthropic / OpenAI / Gemini のいずれか | LLM | メインフロー ステップ ①、サイドバーで選択 |
| **構造式画像 → SMILES** | [MolScribe](https://huggingface.co/spaces/atsumi220/molscribe) (HuggingFace Space、ニューラル OSR) | 外部 API | ①低信頼度 figure の自動精密化、②サイドバーの画像ドロップ/貼り付け、③論文内埋込画像ごとの手動 OCR |
| **SMILES の妥当性検証・正準化・物性計算** | RDKit (ローカル Python、`rdkit`) | ライブラリ | サイドバー OSR の正準化、本抽出のサニティチェック (parse 可能性・既知 MW 一致) |
| **SMILES → 化合物名・CID・synonyms** | PubChem REST API (NCBI、無料・鍵不要) | 外部 API | サイドバー OSR 後の化合物名候補提示 |
| **既知化合物の重複チェック** | ローカル `polymer_db/` ミラー (`starrydata-polymertool` より同期) | ローカルデータ | 全登録ボタン箇所 (サイドバー / figures / samples / polymer)、SMILES は RDKit 正準化後に照合、name は key/displayName/alias と比較 |
| **PDF 埋め込み画像の抽出・PDF ページ描画** | PyMuPDF (`pymupdf`) | ライブラリ | ③論文内の構造式候補を全自動抽出、MolScribe 入力用の PNG 化 |
| **UI フレームワーク** | Streamlit | ライブラリ | 全画面 |
| **クリップボード画像の貼り付け** | `streamlit-paste-button` | ライブラリ | サイドバーの貼り付け入力 |
| **HF Space へのリモート呼び出し** | `gradio_client` | ライブラリ | MolScribe Space への `predict` 呼び出し |
| **DB 登録 (ポリマー/モノマー)** | `starrydata/starrydata-polymertool` の GitHub Issue Form | 外部サービス | 本アプリは直 push せず、プリフィル URL を新規タブで開くだけ (Actions が PR 自動生成) |

### 連携の流れ

```
                  ┌──────── Claude/GPT/Gemini (LLM) ─────── PDF → JSON
                  │
[PDF] ─► app.py ─┼─► PyMuPDF ──────────────────────────── 埋込画像抽出
                  │
                  ├─► MolScribe (HF Space) ───── 画像 → SMILES (生出力)
                  │                                    │
                  │                                    ▼
                  ├─► RDKit ───────── SMILES の parse/正準化/MW 計算
                  │                                    │
                  │        ┌───────────────────────────┤
                  │        ▼                           ▼
                  ├─► polymer_db/ ロカル照合 ◄── PubChem (化合物名検索)
                  │        │
                  │        ▼
                  └─► 既出 → バッジ表示 / 未登録 → GitHub Issue Form URL 生成
                                                │
                                                ▼
                        starrydata-polymertool (Actions が PR 自動化)
```

## 起動

```bash
cd ~/Documents/polymer-tool-local-v2
.venv/bin/streamlit run app.py --server.port 8501
```

ブラウザが自動で開かない場合は http://localhost:8501

停止: `kill $(pgrep -f "streamlit run app.py")`

## 構成

| ファイル/ディレクトリ | 役割 |
|---|---|
| `app.py` | 単一ページ Streamlit |
| `providers.py` | LLM プロバイダー (Claude CLI / Anthropic / OpenAI / Gemini) の呼び出し層 |
| `polymer_db/` | **starrydata-polymertool の DB ミラー** (monomers/ 12 ファイル + polymers/ 5 ファイル + sentinels.json)。重複登録チェック・alias 検索の参照用 |
| `requirements.txt` | 依存一覧 |
| `.venv/` | 隔離インストール済み Python 環境 |
| `.streamlit/secrets.toml` | HF_TOKEN 等の秘密情報 (gitignore 対象) |
| `.streamlit/secrets.toml.example` | テンプレ |
| `outputs/` | 抽出完了時に自動保存される JSON (gitignore 対象) |
| `runs.jsonl` | 実行ログ (タイミング・usage) (gitignore 対象) |
| `CHANGELOG.md` | 変更履歴 |

Instructions は同梱されており、`instructions/CLAUDE_PROJECT_INSTRUCTIONS.md`
を参照します (cache_data で mtime 自動反映)。別ロケーションを使いたい場合は
環境変数 `POLYMER_INSTRUCTIONS_PATH` で上書き可能。

## MolScribe の quota 拡張 (HF_TOKEN 設定)

MolScribe Space (`atsumi220/molscribe`) は Hugging Face ZeroGPU で動いており、
**匿名アクセスは 1 日 ~180 秒** に制限されます。超過すると画面に次のエラーが
出ます:

> MolScribe Space の ZeroGPU 無料 quota を使い切りました。

**HF 無料アカウントの token を設定すると約 8 倍 (1 日 ~1500 秒) に拡張**されます。

### 手順

1. ブラウザで https://huggingface.co/settings/tokens
   - 未登録なら Sign Up (無料)
2. **New token** → Name 任意、**Role: read** → **Create**
3. 表示された `hf_xxxxxxxxx…` をコピー (この画面でしか見えません)
4. ターミナルで secrets.toml を作成:
   ```bash
   cp ~/Documents/polymer-tool-local-v2/.streamlit/secrets.toml.example \
      ~/Documents/polymer-tool-local-v2/.streamlit/secrets.toml
   ```
5. エディタで開いて貼り付け:
   ```bash
   open -a TextEdit ~/Documents/polymer-tool-local-v2/.streamlit/secrets.toml
   ```
   `HF_TOKEN = "hf_xxxxxxxxxxxxxxxxxxxxxxxxxx"` の右辺を自分の token に置換 → 保存
6. Streamlit を再起動 (secrets は起動時読み込みのため):
   ```bash
   kill $(pgrep -f "streamlit run app.py") 2>/dev/null
   cd ~/Documents/polymer-tool-local-v2
   .venv/bin/streamlit run app.py --server.port 8501
   ```

### セキュリティ注意

- `secrets.toml` は `.gitignore` 対象 (コミットされません)
- token をチャット/Slack/メール/スクリーンショットに**絶対に貼らない**
- 流出した場合は HF の token ページで即 Revoke

### quota が不十分な場合

- HF Pro (月 $9) にアップグレードでさらに増量
- または MolScribe をローカル実行 (`pip install molscribe`、要約 500MB DL、
  CPU 10-30 秒/枚、完全無制限) — 必要になったら実装

## モデル選択 (サイドバー)

プロバイダーごとに選択可能なモデルが変わります。下表は Claude Code CLI / Anthropic API の実測値 (他プロバイダーは参考値)。

| モデル | 速度 | output 上限 | 本タスクでの推奨 |
|---|---|---|---|
| **Opus 4.7** (デフォルト) | 遅い (185-520s) | 制限なし | **◎ 推奨** |
| Sonnet 4.6 | 速い | 32k token | ✗ 本タスクで途中切れ発生 |
| Haiku 4.5 | 最速 | 32k token | ✗ 同上 |
| GPT-5 / Gemini 3 Pro | 未検証 | — | 要検証 |

### effort (思考量)

| effort | Claude CLI | API 呼び出し時 |
|---|---|---|
| low | ~185s、情報量 -50% | thinking 無効 / reasoning_effort=low |
| **medium** (デフォルト) | ~290s、情報量維持 | thinking 8k / reasoning_effort=medium |
| high | ~400s | thinking 24k / reasoning_effort=high |

※ reasoning_effort は OpenAI の o1/o3/gpt-5 系のみ適用。thinking は Anthropic Claude 4 系と Gemini 2.5+/3 系のみ。

## 動作フロー

```
PDF ドロップ
  ↓
① 選択プロバイダー (Claude CLI / Anthropic / OpenAI / Gemini) で JSON 抽出
  ↓
② MolScribe で figures の low/medium confidence を自動精密化
  ↓
③ PyMuPDF で論文内の埋め込み画像を自動抽出 (構造式候補)
  ↓
④ サニティチェック (8 項目バッジ表示)
  ↓
⑤ ダウンロード + 自動で outputs/ に保存
  ↓
⑥ 各 sample / monomer / figure から GitHub Issue Form (add-polymer.yml) を開く
```

## データ抽出の仕組み (ステップ ① の詳細)

このアプリは **Anthropic API を直接叩いているわけではありません**。選択したプロバイダーに応じて、以下のいずれかの経路で PDF → JSON 変換を行います。

### 共通の入力

- **PDF**: Streamlit で受け取り、OS の一時ディレクトリ (`/tmp/polymer_v2_<ランダム>/`) に保存
- **Instructions**: 同梱の `instructions/CLAUDE_PROJECT_INSTRUCTIONS.md` を system prompt として渡す (Starrydata の JSON スキーマ、用語、抽出ルールを記載、環境変数 `POLYMER_INSTRUCTIONS_PATH` で差し替え可)
- **User プロンプト**: 「Instructions に従って JSON ブロックで返答し、続けて MolScribe 確認推奨リストを書け」

### プロバイダー別の呼び出し方

| プロバイダー | 実装 (`providers.py`) | PDF 受け渡し | 認証 |
|---|---|---|---|
| **Claude Code CLI** | `subprocess.Popen(["claude", "-p", ...])` で CLI を別プロセス起動 | `--add-dir` で一時ディレクトリをアクセス許可、プロンプトにパス記述、Claude の **Read ツール**で読ませる | `~/.claude/` の OAuth トークン (サブスク) |
| **Anthropic API** | `anthropic` SDK の `messages.stream` | PDF を base64 エンコードして `document` ブロックに同梱 | `ANTHROPIC_API_KEY` |
| **OpenAI API** | `openai` SDK の `chat.completions.create(stream=True)` | PDF を base64 エンコードして `file` content に同梱 | `OPENAI_API_KEY` |
| **Google Gemini API** | `google-genai` SDK の `generate_content_stream` | PDF bytes を `Part.from_bytes(mime_type="application/pdf")` で inline 送信 | `GEMINI_API_KEY` |

### Claude Code CLI 経路の内部動作

サブスクで使える唯一の経路。実際に組み立てられるコマンドは以下:

```bash
claude -p "次の PDF を抽出して... PDF パス: /tmp/polymer_v2_xxx/paper.pdf" \
  --system-prompt "<Instructions の中身>" \
  --output-format json \
  --model claude-opus-4-7 \
  --effort medium \
  --tools Read \
  --permission-mode bypassPermissions \
  --add-dir /tmp/polymer_v2_xxx
```

- `-p` = headless モード (対話なしで 1 回実行して終了)
- `--tools Read` で読み取りツールだけ許可 (ネット・書き込みは不可)
- 認証情報は `~/.claude/` (macOS は Keychain) に保存された OAuth トークンを使う → **Pro/Max/Team サブスク枠を消費、API 課金なし**
- VS Code の Claude Code 拡張と**同じ認証を共有**するので、VS Code 側でログイン済みならターミナルの `claude` もログイン済み

```
[Streamlit UI] PDF ドロップ
      │
      ▼
[app.py] → /tmp/... に PDF 保存
      │
      ▼
[subprocess.Popen] → claude CLI を別プロセスで起動
      │
      ▼
[claude CLI] ~/.claude/ の認証で claude.ai に接続
      │     (あなたのサブスク枠を消費)
      ▼
[claude.ai モデル] Read ツールで PDF を読み、JSON を生成
      │
      ▼
[claude CLI] stdout に JSON テキスト出力
      │
      ▼
[app.py] JSON ブロックをパース → Streamlit に表示
```

### API 経路の内部動作

API キー方式 (Anthropic / OpenAI / Gemini) は、サイドバーに貼ったキーで SDK が直接各社エンドポイントに **HTTPS POST + streaming** します。PDF は base64 inline で 1 リクエストに同梱されるため、別途ファイルアップロード API は使いません。キーは `st.session_state` にのみ保持 (ディスク保存なし)、タブを閉じると消滅します。

```
[Streamlit UI] PDF ドロップ
      │
      ▼
[app.py] → PDF bytes を base64 エンコード
      │
      ▼
[anthropic/openai/google-genai SDK]
   HTTPS POST → api.anthropic.com / api.openai.com / generativelanguage.googleapis.com
   ヘッダ: Authorization: Bearer <session の API キー>
   ボディ: Instructions + PDF (base64) + user prompt
      │
      ▼
[各社モデル] JSON テキストをストリーミング応答
      │
      ▼
[app.py] 受信しながらタイマー表示、完了後にパース
```

## GitHub DB 登録

v2 は **直 push しません**。`https://github.com/starrydata/starrydata-polymertool`
の Issue Form (`add-polymer.yml`) を**クエリ文字列でプリフィル**して新規タブで
開くだけです。ユーザーが内容を確認して送信すると、Actions が自動で PR を作成
します (PAT 不要)。

## polymer_db/ ミラーの再同期

`polymer_db/` は `starrydata/starrydata-polymertool` の `main` ブランチからスナップショットでコピーしています。登録先リポジトリ側に新しい monomer/polymer が増えたら以下で更新してください:

```bash
# 1. starrydata-polymertool のローカル clone が必要 (初回のみ)
#   git clone https://github.com/starrydata/starrydata-polymertool ~/Documents/starrydata-polymertool
# 2. 最新 main を取得
cd ~/Documents/starrydata-polymertool
git fetch origin main   # (fork の場合は `git fetch upstream main` に置き換え)

# 3. polymer_db/ だけを取り出して Streamlit リポジトリに上書き
git archive origin/main polymer_db | tar -xC ~/Documents/polymer-tool-local-v2/

# 4. 差分を確認してコミット
cd ~/Documents/polymer-tool-local-v2
git status
git add polymer_db/
git commit -m "sync polymer_db from starrydata-polymertool@<短い hash>"
git push
```

## よくある問題

### 「claude CLI が見つかりません」
Claude Code CLI プロバイダーを選択した場合のみ。他プロバイダーなら無視して OK。
```bash
brew install --cask claude-code
claude login  # サブスクアカウントでログイン
```

### API キーのエラー / 401
サイドバーで入力したキーが無効または quota 切れ。各プロバイダーのコンソールで確認:
- Anthropic: https://console.anthropic.com/settings/keys
- OpenAI: https://platform.openai.com/api-keys
- Google: https://aistudio.google.com/apikey

### 「このサイトにアクセスできません (localhost:8501)」
Streamlit プロセスが起動していません。
```bash
cd ~/Documents/polymer-tool-local-v2
.venv/bin/streamlit run app.py --server.port 8501
```

### サイドバーで日本語が切れる
Streamlit のサイドバー幅がデフォルト 240px なので、右端をドラッグして広げる。

### 「MolScribe Space が応答しない」
HF Space は 24h 未使用でスリープ → 初回起動に 2-3 分。
URL (https://huggingface.co/spaces/atsumi220/molscribe) をブラウザで開いて
ウォームアップできます。

## 関連ドキュメント

- `CHANGELOG.md` — 変更履歴
- `instructions/CLAUDE_PROJECT_INSTRUCTIONS.md` — LLM への指示 (同梱、system prompt の本体)
- `LICENSE` — MIT License

## ライセンス

本ソフトウェアは [MIT License](./LICENSE) で配布されています。
