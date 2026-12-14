# デプロイ手順書（汎用版）

本ドキュメントは Docker Compose + リバースプロキシ環境（Apache2 等）へ `dai2-seiriken` をデプロイするための標準手順です。

## 1. リポジトリの取得と環境設定

```bash
git clone https://github.com/zyuuuukak1n/dai2-seiriken.git
cd dai2-seiriken
cp .env.example .env
```

コンテナ内は非rootユーザー（UID `1000` / GID `1000`）で実行されるため、SQLite永続化ディレクトリを作成し適切な権限を設定します。

```bash
mkdir -p data
sudo chown -R 1000:1000 data
chmod 755 data
```

## 2. VAPID鍵の生成と `.env` 編集

Web Push通知を有効にする場合、VAPID鍵ペアを生成します（ローカルまたは一時コンテナで実行可能）。

```bash
docker compose run --rm --entrypoint python dai2-seiriken scripts/generate_vapid.py
```

出力された `VAPID_PUBLIC_KEY`、`VAPID_PRIVATE_KEY`、`VAPID_SUBJECT` を `vi .env` で設定してください。

## 3. コンテナのビルドと起動

```bash
docker compose up -d --build
docker compose ps
docker compose logs -f --tail=50
```

## 4. リバースプロキシ設定（Apache2 サブパス公開の例）

```apache
ProxyPreserveHost On
RedirectMatch 301 ^/dai2-seiriken$ /dai2-seiriken/
ProxyPass /dai2-seiriken/ http://127.0.0.1:8017/
ProxyPassReverse /dai2-seiriken/ http://127.0.0.1:8017/
```

設定後、`sudo apache2ctl configtest && sudo systemctl reload apache2` を実行します。

## 5. ヘルスチェック

```bash
curl -s http://127.0.0.1:8017/healthz
curl -s http://127.0.0.1:8017/api/status
```
