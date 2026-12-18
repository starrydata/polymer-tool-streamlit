# polymer-tool-local-v2 CHANGELOG

Claude Code (サブスク、API 課金なし) + MolScribe Space + GitHub Issue Form による
論文 PDF → Starrydata JSON 抽出・DB 登録ツール。

日時は JST (Asia/Tokyo)。

## 2026-12-03

### v0.18 — RDKit によるサニティチェック強化 + PubChem 名候補
- rdkit 2026.9.3 を依存に追加 (Python 3.14 対応 wheel 配布あり、24.7 MB)
- サニティチェックに RDKit ベースの項目 3 つ追加 (計 11 項目):
  - 9. 全 monomer SMILES が RDKit で parse 可能
  - 10. 全 element SMILES が BigSMILES として parse 可能 (`[<]`/`[>]` → `*` 置換)
  - 11. 既知モノマー MW が RDKit 計算値と一致 (m-tolidine, 3,4-ODA, 4,4-ODA, TAHQ, ODPA)
- PubChem REST API 連携 (無料・認証不要) をサイドバー画像変換に追加:
  - SMILES → CID / IUPAC名 / 分子式 / 慣用名 (synonyms 12 件まで)
  - 候補 selectbox で化合物名を選択 (例: m-Tolidine、2,2'-Dimethylbenzidine)
  - キャッシュ 1 時間、同じ SMILES は瞬時
- 動機:
  - RDKit で壊れた SMILES / MW 不整合を機械的に検出 (文字列処理では無理)
  - PubChem 候補で化合物名の手動タイプを削減、表記揺れを防ぐ

### v0.17 — サニティチェックバッジ UI を追加
- 抽出完了後、`run_sanity_checks()` が 8 項目を自動チェックし、画面上
  バッジで ✓/✗ 表示 (NG が 1 つでもあれば expander を自動展開)
- チェック項目:
  1. 全 sample に reactivity セクション
  2. 全 sample に synthesis.overview
  3. 3,4-ODA SMILES に誤表記 (`Nc1ccc(Oc2ccccc2N)cc1`) が含まれない
  4. ODPA 置換位置 4,4' (3,3' 退行検出)
  5. ODPA 系 element MW ≈ 474.43 (±5 許容)
  6. copolymer molarRatio 合計 ≈ 1.0 (±0.01)
  7. amount_g 数値化率 (≥ 20% を合格、現率表示)
  8. figures 件数 (≥ 5 を合格、現数表示)
- 動機: v0.16 実測で確認した通り Claude の実行揺れで figures 件数や環番号
  整理が変動するので、品質を目視で素早く判断できる UI が必要
- オフラインテスト確認:
  - Projects / v0.13+14 → 8/8 合格
  - v0.16 → 7/8 (figures 件数 4 で NG)

### v0.16 — v0.15 を取り消し (副作用で 4,4-ODA/TAHQ 環番号が悪化したため)
- 問題: v0.15 で項目 10 に追加した「`[<]` と `[>]` は main chain に配置」が
  Claude の書き方全体を変質させ:
  - 期待効果 (3,4-ODA/ODPA の `[>]` を末尾に戻す) → **効かず**
  - 副作用: 4,4-ODA/TAHQ element の環番号 `3` 使用回数が **0 回 → 4 回に悪化**
    (v0.13+14 では Projects 同等の 0 回だった)
  - prop_chars も 2603 → 2119 に減少
- 対処: v0.15 で追加した 1 行を削除、タイトルも「の数」に戻す → **v0.14 相当**
- 文字数: 15,360 → 15,253 (v0.14 と同値)
- 残課題: 3,4-ODA/ODPA の `[>]` 分岐内配置は化学構造的には正しいため、
  BigSMILES 連結器側で対応することに決定 (Instructions での制御は限界)
- 教訓: Instructions の追加指示は Claude が全体バランスを取るので、
  1 箇所を強化すると別の箇所が崩れる副作用に注意

### v0.15 — 接続点 `[<]`/`[>]` の配置ルール追加 (再退行の完治)
- 問題: v0.13+14 で 3,4-ODA/ODPA element の `[>]` が分岐 `( )` 内に再配置
  されていた (化学構造は正しいが BigSMILES 連結器が末端認識しない可能性)
- 修正: 項目 10 に「`[<]` と `[>]` は main chain (分岐 `( )` の外側) に
  配置する」を 1 行追加
- 影響: `=====` 以下 15,253 → 15,360 字 (+107 字、上限まで余裕 736 字)
- 期待効果: 3,4-ODA/ODPA element が Projects 相当の末尾 `[>]` 配置に戻る

### v0.14 — Instructions 圧縮 (claude.ai 文字数上限対応)
- 問題: v0.13 時点で `=====` 以下が 16,244 文字、claude.ai の Project
  instructions 上限 (推定 16,096 字) を 148 文字オーバー
- 圧縮内容 (情報量は維持):
  - 項目 7 (amount_g) の既知モノマー MW リストを 1 行にまとめる
  - 項目 9〜12 (SMILES 構築ルール) の冗長な例示を圧縮
  - 二重説明・冗長な接続詞を削除
- 結果: 16,244 → **15,253 字 (-991 字)**、上限から約 840 字の余裕
- 動機: claude.ai Projects に貼り直せなくなっていたため

### v0.13 — ODPA 退行の修正 (項目 9 の副作用を潰す)
- 問題: v0.12 の項目 9「c1...末尾c1 禁止」を Claude が過剰解釈し、
  ODPA モノマー SMILES が **4,4'-位 → 3,3'-位 に退行**
  (`c2ccc(X)cc21` → `c2cc(X)ccc21`、実測で確認)
- 修正内容 (`CLAUDE_PROJECT_INSTRUCTIONS.md`):
  - サニティチェック項目 1 の ODPA に**誤パターンの正誤対比を明示追加**
    (`c2ccc(X)cc21` = 4 位 vs `c2cc(X)ccc21` = 3 位)
  - 項目 9 の文言を緩和: 「c1...末尾c1 禁止」を削除、「連結時に衝突しなければ
    同じ番号を使い回しても可」に差し替え、「置換位置の正確性が最優先」の
    但し書きを追加
- 期待効果:
  - ODPA 置換位置が 4,4' に戻る
  - element SMILES の BigSMILES 書式整合性 (項目 9/10 の本来の効果) は維持
- 動機: v0.12 で項目 9/10 が BigSMILES 書式整合性に効果あり (`[>]` 末端位置、
  環番号重複解消) だったが、過激な文言がモノマー SMILES の退行を招いた

### v0.12 — 外部 SMILES プロンプトのルールを取り込み (サニティチェック拡張)
- 他のデータ収集者が使っていた「画像→多量体 SMILES 生成プロンプト」を参考に、
  SMILES 構築ルール 4 項目を `CLAUDE_PROJECT_INSTRUCTIONS.md` のサニティチェック
  に追加 (項目 9〜12):
  - **9. 環番号ローカル閉鎖**: 1 element 内で開いた環番号は必ず閉じる、連結時の
    衝突を避けるため「c1 で始まり末尾で c1 を閉じる」書き方禁止、`%10`/`%11` で 2 桁上限
  - **10. 接続点 `[<]`/`[>]`/`[$]`/`*` の数**: 直鎖=2、末端=1、分岐=3+ (理由明記)、
    共重合体 elements 間の Head/Tail 整合
  - **11. 左右対称コアの両端原子一致**: TAHQ/ODPA のような中央コアは両端が同種
    原子で終わること (片端が O、他端が C のような非対称だと連結破綻)
  - **12. 2 量体連結の妥当性チェック**: element を 2 回連結して O-O / N-N / 5 価 C
    等の無理な結合が出ないか内部検算
- 動機: 既存サニティチェック (置換位置/MW/原子数) は物質同定寄りで、
  BigSMILES として連結された時の作図整合性チェックが欠けていた。
  TAHQ のような対称コアでの非対称書きミスを防ぐ。
- v2 への反映: 即時 (app.py が `--system-prompt` で毎回 Instructions を注入するため)
- Claude.ai Projects 側は手動で Project instructions を貼り直す必要あり

### v0.11 — デフォルトを Opus+medium に変更 (強化効果の確認)
- Instructions 強化後の Opus+medium で実測:
  - amount_g: **0/73 → 23/64 (復活、Projects 同率)**
  - figures: **7 → 9 (Projects 8 件を超えた)**
  - synthesis.steps: 36 → 27 (情報集約化)
  - bytes: 53,076 → 49,821 (やや軽量化)
  - サニティチェック (SMILES/MW/reactivity) は全部維持
- サイドバー「思考量」デフォルトを low → **medium** に変更
- 根拠: 強化後の medium が総合品質で最良バランス

### v0.10 — CLAUDE_PROJECT_INSTRUCTIONS.md 強化 (amount_g の退化を潰す)
- 問題: Opus+medium で `amount_g` の g 換算が全退行 (23/73 → 0/73)
- 原因: 元 Instructions の「換算値を書く」が曖昧で、effort=medium の厳密判定で
  「論文に明示されない値は書かない」と解釈されて落ちていた
- 修正内容 (`~/Documents/polymer-project-instructions/CLAUDE_PROJECT_INSTRUCTIONS.md`):
  - 「g 換算は mandatory」と明記
  - 「化学量論的に確定する事実であり推測ではない」と判断基準を固定
  - 既知モノマー MW (m-tolidine 212.29, 3,4-ODA 200.24, TAHQ 458.33, ODPA 310.22) を参考値として埋め込み
  - スケール変数 (6.5*(1-X)) の展開手順を明示 (X の値 → mmol → g の順に書く)
  - Few-shot を "N/A (Y mmol)" から "X.XXX g (Y mmol = 6.5*(1-X))" 形式に差し替え
  - TAHQ MW を 458.33 で統一 (旧 474.37 の誤り記述を削除)
- 動機: v2 の Opus+medium が「速度と品質のバランス最良」になる可能性があるため、
  退行要素を潰して medium をデフォルト候補に戻せるようにする

### v0.9 — 抽出 JSON の自動保存 (品質比較を楽にする)
- 完了ごとに `outputs/<pdf名>__<model>_<effort>_<YYYYMMDD_HHMMSS>.json` を自動保存
- `runs.jsonl` に `output_path` フィールドも記録
- 動機: 効率比較のたびに手動 DL するのが面倒、Opus+low 等の設定変更の品質影響を後から確認できるように

### v0.8 — Opus + effort=low をデフォルトに (Sonnet 失敗を受けて軌道修正)
- 実測で判明した事実:
  - Sonnet 4.6 / Haiku 4.5 は `max_output_tokens = 32,000` 上限あり
  - 本タスクは実測 output 57k–100k token → Sonnet/Haiku では**途中切れで JSON パース失敗**
  - ユーザー実測: Sonnet で 450s 超過して失敗
- **朗報**: `--effort low` 単独が非常によく効く
  - `runs.jsonl` (2026-12-03 12:10): Opus + effort=low で **185.4s** (従来 264–516s から半減以下、samples=9 完全取得)
- 変更内容:
  - デフォルトを Opus 4.7 + effort=low に戻す
  - モデル選択 UI のラベルで「Sonnet/Haiku は output 32k 上限で途中切れリスク」を明示
  - Sonnet/Haiku は選択肢として残置 (将来モデル更新時の検証用)

## 2026-12-02

### v0.7 — 速度優先モード試行 (Sonnet + effort=low) → v0.8 で軌道修正
- デフォルトを Sonnet 4.6 + effort=low に変更 (throughput 2 倍狙い)
- サイドバーに「推論設定」セクション追加 (モデル・effort セレクタ)
- `cache_key` にモデル・effort を含める → 設定変更時は自動再実行
- **結果**: Sonnet は本タスクで途中切れ、v0.8 で Opus に戻す
- 有効だった変更: UI セレクタ、cache_key 分離、`--effort low` フラグ自体

### v0.6 — 実行時間の自動ログ化
- 完了ごとに `runs.jsonl` に 1 行追記 (ts, pdf, model, elapsed, timings, usage)
- 本 CHANGELOG を新設、過去セッション 7 本を `runs.jsonl` にバックフィル
- 動機: 改善施策の効果を数値で追えるようにする (output token が時間を決めていると判明)

### v0.5 — タイマー表示
- `subprocess.Popen` + 0.5 秒ポーリングで Claude 実行中の経過秒を表示
- 各工程 (Claude / MolScribe / 画像抽出) + 合計の所要時間を st.status と本文に表示
- キャッシュ復帰時も時間バッジが残る (`st.session_state["timings"]`)
- 動機: 進捗が見えないと速度改善の判断材料がない

### v0.4 — Claude CLI 高速化オプション (初回には効かず)
- `--exclude-dynamic-system-prompt-sections` cross-session プロンプトキャッシュ強化
- `--disable-slash-commands` スキル解決ステップ省略
- `--setting-sources user` project/local 設定スキップ
- `--no-session-persistence` セッション保存 I/O 省略
- 期待効果: 2 回目以降のキャッシュヒット率改善
- 実測: 過去ログで既に cache_read 10 万 token/回ヒットしており、**初回短縮にはほぼ効かない**ことが判明
- 真因: output_tokens 57k–100k × Opus throughput ~200 tok/s = 264–516 秒

### v0.3 — MolScribe quota 対策 + HF token
- `handle_file()` でラップ (生パス渡しだと失敗する Space 仕様に対応)
- エンドポイントを `/predict` 固定、戻り値の空文字は認識不可として None 返却
- ZeroGPU 匿名 quota (180s/日) 超過時に HF_TOKEN 設定を促すエラーメッセージ
- `.streamlit/secrets.toml` で `HF_TOKEN` を読む経路を追加 (約 8 倍の quota)
- `.gitignore` 整備、`secrets.toml.example` をテンプレ配置
- 動機: 初回使用で quota を使い切り「取れない」症状が出たため

### v0.2 — 構造画像→SMILES の明示 UI + 貼り付け対応
- 左サイドバーに「構造画像 → SMILES」セクションを常駐
- `streamlit-paste-button` でクリップボード画像対応 (⌘+Shift+4 でスクショ → 貼付)
- PDF 埋め込み画像の自動抽出 (PyMuPDF、min 120px / 縦横比 ≤ 5)
- 抽出画像をメイン画面に 3 列グリッド表示、各画像に「SMILES 生成」ボタン
- SMILES 取得後、化合物名入力 → GitHub 登録ボタンの一連フロー
- 動機: 元々 figures の low/medium を裏で自動変換するだけで UI 不明瞭だった

### v0.1 — GitHub DB 登録ボタン
- 各 sample expander に「ポリマー登録」ボタン (`add-polymer.yml` プリフィル URL)
- 各 monomer に「個別登録」ボタン (化合物として note="化合物")
- figures (role=monomer) にも「このモノマーを GitHub 登録」ボタン
- URL パラメタ構成は既存 polymer-tool-local の `openIssueForm()` に準拠
- PAT 不要、Issue Form → GitHub Actions → 自動 PR の既存フローに乗る
- PDF のハッシュで session_state キャッシュ、rerun で Claude が再実行されない修正も同時

### v0.0 — 初版 PoC
- Streamlit 単一ページ (`app.py`)
- `claude -p` subprocess 呼び出し (Claude Code サブスク、API 課金なし)
- `CLAUDE_PROJECT_INSTRUCTIONS.md` を `--system-prompt` に注入
- 返答から ```json ブロック抽出、`figures[].confidence in (low, medium)` のみ
  PDF 該当ページを PNG 化して MolScribe Space に自動投入
- JSON プレビュー + ダウンロードボタン

## 既知の課題

- 初回速度 (約 4-8 分、Opus 4.7): output token 量に比例。Sonnet 4.6 検討余地あり
- trimer 構造の末端は論文に明記なければ medium confidence 留まり
- WS 移設 (`starryai.nims.go.jp`) 未着手: McAfee Web Gateway の挙動要確認
