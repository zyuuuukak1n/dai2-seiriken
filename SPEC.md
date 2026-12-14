# 仕様書（SPEC.md）

本ドキュメントは `dai2-seiriken`（だいにぐるーぷ先行上映会 整理券モニター・非公式）の技術仕様および変更履歴を記録する。

## アーキテクチャ概要

- **バックエンド**: Python 3.12 + FastAPI + SQLite（WAL）+ `httpx` + `pywebpush`
- **フロントエンド**: バニラ JS / CSS / HTML（ビルド不要、相対パス構成、PWA 対応、`ASSET_VERSION = "22"`）
- **タイムスケジュール基準**: `static/schedule.json` を `Asia/Tokyo` 基準で評価し、稼働時間帯内でのみ公式フラグ（`guidanceEnded` / `salesEnded` / `distributionEnded`）を表示する（スケジュール優先ルール）。

---

## Fix21 変更点（堅牢化 第1弾）

### 1. 取得先URLの自動追従（discovery）と多重化
- 環境変数 `DISCOVERY_PAGE_URL`（デフォルト: `https://dai2group.jp/pages/seiriken`、空文字で無効化）から公式ページ HTML を取得し、`data-public-state-url` 属性値（有効な `https://` URL）を抽出する（`app/poller.py` `extract_public_state_url()`）。
- **再実行タイミング**:
  1. ポーラー起動時
  2. 前回 discovery から 6 時間経過後（`DISCOVERY_INTERVAL_SECONDS = 21600`）
  3. 取得が 3 回連続失敗した時（`DISCOVERY_FAILURE_RETRY_INTERVAL = 3`）
- 抽出された URL が現在の取得先と異なる場合は自動的に切り替え、`discovered_state_url` として SQLite `meta` テーブルに永続化し、`INFO` ログに記録する。
- **取得順序とフォールバック**:
  - 通常時: `discovery URL` → `STATE_URL` → `STATE_FALLBACK_URL`（重複排除）。
  - discovery 失敗時: `STATE_URL` → `STATE_FALLBACK_URL` → 直近の既知 discovery URL（`self.discovery_url`）。
  - `HTTP 403` を受信した場合は同一セッション内のフォールバックをスキップし、指数バックオフ（最大 5 分 = 300 秒）を尊重する。ETag（`If-None-Match`）は従来どおり URL 単位で管理・送信する。

### 2. データ陳腐化時の安全停止
- 最終正常取得（公式取得成功または `/api/admin/state` 手動更新）から **10 分（600 秒）** を超えて新しいデータが無い場合（`StatePoller.is_no_fresh_data()`）:
  - `GET /api/status` および `GET /api/state` のレスポンスに `stale_reason: "no_fresh_data"` を含める（既存の `stale` フラグおよび `staleReason` と併用）。
  - `GET /api/status` の `kinds.<kind>.estimate` は `status: "stale"`, `reasonText: "情報が古い可能性があります"`, `ratePerMin: null`, `rateLowPerMin: null`, `rateHighPerMin: null` を返し、数値推定を出さない。
  - フロントエンド（`static/app.js`）は推定待ち時間表示を「情報が古い可能性があります」に切り替え、進行速度バッジを `進行速度: --` にする。
  - 節目通知・Android 置換通知（Web Push）の新規送信を停止する（`PushNotifier.process_kind_update()` 内の `is_no_fresh_data` チェック）。なお `salesEnded` / `guidanceEnded` による終了通知・失効処理は従来どおり維持する。
- 新しい正常データ（公式または手動）を受信すると自動的に通常表示・通常通知へ復帰する。

### 3. 障害ステータスの可視化（運営向け）
- `GET /api/health` を追加（認証不要、トークン等の秘密情報は含めない）:
  ```json
  {
    "ok": true,
    "last_success_at": "2026-12-13T06:00:00.000Z",
    "consecutive_failures": 0,
    "current_source_url": "https://...",
    "discovery_url": "https://..."
  }
  ```
  - `ok` は DB 疎通が正常・`consecutive_failures < 3`・10 分超の陳腐化（`no_fresh_data`）でない場合に `true`。
- 取得失敗が 3 回連続（`consecutive_failures >= 3`）に達した場合、サーバーログに `ERROR` レベルで出力する。

### 4. 手動入力UI（`/admin`）
- 静的ページ `static/admin.html` / `static/admin.js` を追加し、`GET /admin`（および `/admin/`, `/admin.html`, `/admin.js`）で配信する。
- `ADMIN_TOKEN` 未設定時は `POST /api/admin/state` と同様に `/admin` 関連ルートも `404 Not Found` を返す。
- 一般向けページ（`static/index.html`, `static/app.js`）からは `/admin` へのリンクを張らない。
- `X-Admin-Token` はページ内メモリ変数のみに保持し、`localStorage` / `sessionStorage` / Cookie には一切保存しない。
- 初期表示時および再取得時に `GET /api/state` から現在の状態（`round`、および `goods` / `lottery` の `calledUpTo`, `distributionEnded`, `guidanceEnded`, `salesEnded`）を取得してフォームに反映し、送信時に `POST /api/admin/state` へ送信する。

### 5. 上映後の運用パターン（`上映後物販`）
- `static/schedule.json` への `afterScreeningNoTicket` 追加等のデータ移行は行わず、`static/schedule-helper.js` 側で時間帯名が「上映後物販」を含むスロット（`isPostScreeningSlot()`）を整理券なし運用として扱う。
- **表示ルール**:
  - 稼働中の「上映後物販」時間帯では、公式の `guidanceEnded` / `distributionEnded` フラグに関わらず「整理券なしで利用可」／「整理券なしで入れます」系の案内を優先表示する（`isAfterScreeningNoTicket = true`, `isFreeEntry = true`）。
  - ただし公式が `salesEnded: true` の場合は「販売終了」を最優先する。
  - 既存のタイスケ優先ルール（非稼働時間帯・開始前・会員先行中・本日終了・非開催日・全公演終了では公式フラグを抑止）は維持する。
- **注記文言**:
  - 物販・くじ共通注記: 「※上映後は整理券なしの通常整列です」
  - インチキくじ側は従来どおり「※上映後のインチキくじは、当日分が残っている場合のみ開催されます」も併記する。

---

## Fix22 変更点（堅牢化 第2弾）

### 1. 適応的ポーリングと HTTP 429 `Retry-After` 対応
- `static/schedule.json` を `Asia/Tokyo` 基準で参照し、状況に応じて取得間隔（`StatePoller.adaptive_interval_seconds()` / `next_delay_seconds()`）を動的に切り替える:
  - **稼働時間帯かつ直近 10 分以内に `calledUpTo` の変化あり**: **30 秒**（`ADAPTIVE_ACTIVE_CHANGING_SECONDS = 30`）
  - **稼働時間帯だが直近 10 分間に変化なし**: **60 秒**（`ADAPTIVE_ACTIVE_IDLE_SECONDS = 60`）
  - **非稼働時間帯（会員先行くじ・昼休み・終演後等）および開催日以外**: **300 秒**（`ADAPTIVE_OFF_HOURS_SECONDS = 300`）
- `HTTP 429 Too Many Requests` を受信した場合は同一セッション内のフォールバックをスキップし、`Retry-After` ヘッダー（秒数または HTTP-date、`parse_retry_after_seconds()`）を尊重して待機する（ヘッダーが無い／不正な場合は通常の指数バックオフ）。
- `HTTP 403` のフォールバックスキップ＋指数バックオフ（最大 5 分 = 300 秒）および 3 回連続失敗時の discovery 再実行タイミングは従来どおり維持する。

### 2. 応答形式の変更への耐性（寛容パーサ）
- `app/state_parser.py` の `parse_official_state()` / `parse_kind_state()` をデフォルトで寛容モード（`strict=False`）とし、手動入力 API（`POST /api/admin/state`）のみ従来どおり厳格検証（`strict=True`）を維持する。
  - 未知フィールド（トップレベル・`kinds` 内・各 `kind` 内）は無視する。
  - `calledUpTo` が数字文字列（例: `"140"`）で来た場合は非負整数へ変換する。
  - 欠落または `null` のフラグ（`distributionEnded` / `guidanceEnded` / `salesEnded`）は `false` として扱う。
  - `schemaVersion` や `updatedAt` 欠落時もフォールバックし、必須検証は **`round`（非負整数）** と **`kinds.goods` / `kinds.lottery` の存在（オブジェクト）** のみとする。
- 必須要件を満たさない応答を受信した際は、ポーラー（`StatePoller.poll_once()`）で当該応答を破棄して前回の有効データを維持し、`WARNING` ログ（`Discarding invalid state payload ...`）を記録する。

### 3. 推定精度の見直し（`scripts/evaluate_estimation.py`）
- `app/estimator.py` の `estimate_progress()` にブレンド重み引数（`recent_weight`, `overall_weight`）を追加し、バックテストスクリプト `scripts/evaluate_estimation.py` を追加した。
- 大阪（`round 9`）および福岡（`round 10` / `round 11`）の SQLite `history` テーブルを対象に、30 分超の休止区間を分割した上で各時点の予測待ち時間と実到達時間の絶対誤差（中央値・90 パーセンタイル）を算出し、以下 3 案を比較する:
  - 現行ブレンド: 直近 30 分線形回帰 70% ＋ 全体平均 30%（`70/30`）
  - 代替案 1: `50/50`
  - 代替案 2: 回帰のみ（`100/0`）
- **ローカル DB（`data/seiriken.db`）での評価結果**:
  - 実行コマンド: `.venv\Scripts\python.exe scripts/evaluate_estimation.py --db data/seiriken.db`
  - 結果: `raw history rows: 0`（対象ラウンド `9, 10, 11` の履歴データ点数が 0 件、`sufficient_data: False`）
  - 結論: **データ点が不足しているため（必要サンプル数 10 件以上に対して実績 0 件）、現行設定（直近 30 分線形回帰 70% ＋ 全体平均 30%）を維持する。** 本番 DB に履歴が蓄積された環境では同スクリプトを再実行することで実測ベースで最適重みを再評価できる。

### 4. 表示強調（Web Push 不達端末向け）
- `static/index.html` / `static/styles.css` / `static/app.js` を更新し、稼働中かつ番号入力済みの状態で残数に応じた視覚強調を追加した:
  - **あと 20 番以内（残り 6〜20 番）**: `.status-card.is-near-20` を付与し、残り番号表示を拡大して緑系（エメラルド）で強調表示する。
  - **あと 5 番以内（残り 1〜5 番）**: `.status-card.is-near-5` を付与し、さらに大きな文字・濃い緑系の強調表示とし、画面表示中は穏やかな点滅アニメーション（`@keyframes near-5-pulse`）を行う。`@media (prefers-reduced-motion: reduce)` 環境では点滅を無効化する。
  - **呼ばれた状態（`calledUpTo >= myNumber`）**: 既存のキャンバス内ジャンプ＋紙吹雪アニメーションを維持したまま、`#called-hero`（`min-height: min(62vh, 460px)`）をステータスカード内に表示し、整理券番号と「あなたの順番です！」を全画面に近い大きさで強調表示する。
