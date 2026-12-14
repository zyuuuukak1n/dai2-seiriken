# 先行上映会 整理券モニター（非公式ファンメイド）

だいにぐるーぷ先行上映会の整理券（**インチキくじ** / **グッズストア**）について、公式の呼び出し状況（`state.json`）をサーバー側で定期取得し、**「あと何番・あと約何分か」の推定表示**・**列イメージアニメーション**・**Web Push通知**を提供する非公式ファンメイドWebアプリ（PWA）です。

> **免責事項**
> - 本アプリは個人による**非公式ファンメイドツール**であり、だいにぐるーぷ公式とは一切関係ありません。
> - 待ち時間の推定は過去の進行速度に基づく目安であり、案内時刻を保証するものではありません。最新かつ正確な情報は必ず[公式整理券ページ](https://dai2group.jp/pages/seiriken)をご確認ください。

---

## 主な機能

- **公式データ取得 & 履歴蓄積（バックエンド）**
  - 60秒間隔 + ETag条件付きGET（`If-None-Match`）で公式 `state.json` をポーリング（第一取得先が403の場合はフォールバックを呼ばず指数バックオフ）
  - `ADMIN_TOKEN` 設定時は認証付き手動更新エンドポイント（`POST /api/admin/state`）で外部取得データの投入が可能（公式復旧時はより新しい `updatedAt` を自動で優先）
  - 取得失敗時は指数バックオフ（最大5分）し、直近の正常データを保持して `stale` 警告を表示（手動更新が新しい間は `stale` 警告を抑止）
  - 同一 `round` 内での `updatedAt` 巻き戻り破棄、`schemaVersion !== 1` / 型不整合の排除
  - `round` 増加時は新しい回次として履歴・購読をリセット扱い（誤通知防止）
- **進行速度 & 待ち時間幅の推定**
  - 直近30分の線形回帰（70%）と回次全体平均（30%）をブレンドし、速度ばらつきから「あと約○〜○分」の幅を算出
  - データ点3未満は「計測中」、10分以上進行が止まっている場合は「進行が止まっています」と表示
- **Web Push 通知（pywebpush / PWA）**
  - 節目（あと50番 / あと20番 / あと5番 / 呼ばれた）を購読ごとに1回ずつ通知
  - Android: 番号変化ごとに同一 `tag` + `silent: true` で静かに置換更新し、節目のみ `renotify: true` で音・バイブ通知
  - iOS / その他: 節目のみ通知（iPhone Safari未追加時は「ホーム画面に追加」ガイドを表示）
  - 通知ONの購読者向けに「テスト通知を送る」ボタン（`POST /api/test-push`、同一endpointは1分に1回のレート制限付き）を提供
  - 404/410 の失効購読は自動削除、`round` 変化や `salesEnded` / `guidanceEnded` で自動失効
- **フロントエンド（バニラJS / ビルド不要 / サブパス対応）**
  - `?k=lottery&n=176` の公式互換クエリパラメータと `localStorage` 永続化
  - Canvas 2D によるプログラム生成の列アニメーション（屋台風くじ / 店舗風物販・残り60人以下は1体=1人で全員表示、60人超は蛇行列で最大60体＋圧縮スケール明示・入店/袋持ち退店・呼出時ジャンプ＆紙吹雪・`prefers-reduced-motion` / タブ非表示停止対応）
  - 「あと○番！」入り共有カード PNG 保存・共有ボタン（アスペクト比維持レイアウト）
  - 直近2時間の呼び出し推移グラフ、対応環境でのアプリアイコンバッジ（`setAppBadge`）

---

## ディレクトリ構成

```text
dai2-seiriken/
├── app/
│   ├── config.py        # 環境変数読み込み
│   ├── state_parser.py  # 公式 state.json 検証・巻き戻り対策・回次遷移判定
│   ├── estimator.py     # 進行速度・待ち時間幅の純粋推定ロジック
│   ├── milestones.py    # 節目判定・通知文生成（Android/iOS分岐）
│   ├── db.py            # SQLite 永続化（状態・履歴・購読）
│   ├── notifier.py      # pywebpush 送信・410削除・終了時失効
│   ├── poller.py        # 60秒間隔 ETag ポーラー・指数バックオフ
│   └── main.py          # FastAPI アプリ・API・レート制限・静的配信
├── static/              # バニラJS/CSS/HTML・Canvasアニメ・SW・PWAマニフェスト・OGP画像
├── scripts/
│   └── generate_vapid.py
├── tests/               # pytest ユニット・API結合テスト
├── Dockerfile
├── compose.yaml
├── requirements.txt
└── .env.example
```

---

## 環境変数

`.env.example` をコピーして `.env` を作成してください（`.env` は `.gitignore` 済みです）。

| 変数名 | デフォルト値 | 説明 |
|---|---|---|
| `STATE_URL` | `https://seiriken-r4rtwwcpbq-an.a.run.app/public/seiriken/state` | 公式データ取得先URL（第一） |
| `STATE_FALLBACK_URL` | `https://storage.googleapis.com/dai2group-seiriken-public/state.json` | 公式データ取得先URL（フォールバック。空文字で無効化） |
| `POLL_INTERVAL_SEC` | `60` | ポーリング間隔（秒） |
| `DB_PATH` | `./data/seiriken.db`（Docker時は `/app/data/seiriken.db`） | SQLite ファイルパス |
| `ROOT_PATH` | `""` | リバースプロキシ配下でパスを剥がさない場合の ASGI `root_path` |
| `VAPID_PUBLIC_KEY` | （空） | Web Push 公開鍵（URL-safe Base64） |
| `VAPID_PRIVATE_KEY` | （空） | Web Push 秘密鍵（**リポジトリに絶対に含めないこと**） |
| `VAPID_SUBJECT` | `mailto:admin@example.com` | VAPID 連絡先 URI（**`mailto:` 形式必須**。`https://` 等は `pywebpush` で送信失敗するため警告ログを出して Push を無効化します） |
| `LOG_LEVEL` | `INFO` | ログレベル |
| `ADMIN_TOKEN` | （空） | 手動状態更新 API（`POST /api/admin/state`、`X-Admin-Token` ヘッダー）用認証トークン（未設定時は無効） |

### VAPID鍵の生成

```bash
python scripts/generate_vapid.py
```

出力された `VAPID_PUBLIC_KEY` / `VAPID_PRIVATE_KEY` / `VAPID_SUBJECT` を `.env` に設定してください。未設定でもモニター表示機能はすべて動作します（Push登録のみ無効表示になります）。

---

## ローカル起動・テスト

```bash
python3.12 -m venv .venv
# Linux/macOS: source .venv/bin/activate
# Windows PowerShell: .\.venv\Scripts\Activate.ps1

pip install -r requirements.txt
cp .env.example .env

# テスト実行
pytest -v

# ローカルサーバー起動
uvicorn app.main:app --host 127.0.0.1 --port 8017
```

起動後、以下で動作確認できます。

```bash
curl http://127.0.0.1:8017/healthz
curl http://127.0.0.1:8017/api/status
```

---

## Docker 起動・デプロイ概要

```bash
mkdir -p data
chmod 775 data
cp .env.example .env
# .env に VAPID鍵等を設定

docker compose up -d --build
```

コンテナは `127.0.0.1:8017:8000` で待ち受けます。サブパス公開（例: `https://example.com/dai2-seiriken/`）で Apache2 からリバースプロキシする場合は、以下のように設定してください（詳細は [DEPLOYMENT_GUIDE.md](./DEPLOYMENT_GUIDE.md) を参照）。

```apache
ProxyPreserveHost On
RedirectMatch 301 ^/dai2-seiriken$ /dai2-seiriken/
ProxyPass /dai2-seiriken/ http://127.0.0.1:8017/
ProxyPassReverse /dai2-seiriken/ http://127.0.0.1:8017/
```

---

## ライセンス

[MIT License](./LICENSE)
