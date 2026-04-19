# LLM Word Wolf

LLM プレイヤーだけでワードウルフを自動進行する Web アプリです。Frontend は React + Vite、Backend は FastAPI です。ゲーム進行、LLM プロンプト生成、応答検証、ログ保存は backend に集約しています。

現在のデフォルト LLM provider は OpenClaw のローカル OpenAI 互換 API です。Gemini は利用制限が厳しかったため、明示的に `LLM_PROVIDER=gemini` を指定した場合だけ使います。

## 起動

```bash
cp .env.example .env
docker compose up -d --build
```

| Service | URL |
| --- | --- |
| frontend | http://localhost:5174 |
| backend | http://localhost:8003 |
| OpenClaw gateway | http://127.0.0.1:18789 |

Docker Compose では backend を `network_mode: host` で起動します。これは OpenClaw Gateway が loopback で待ち受ける構成でも、backend コンテナから `127.0.0.1:18789` に接続できるようにするためです。

OpenClaw の gateway token は `.env` に直書きしません。Compose が `${HOME}/.openclaw/openclaw.json` を read-only mount し、backend が `gateway.auth.token` を読みます。

## 使い方

1. ブラウザで http://localhost:5174 を開く
2. `新規ゲーム`
3. `ゲーム開始`
4. `1ステップ進行` または `最後まで実行`

`最後まで実行` は一括実行ではなく、`/step` を一定間隔で繰り返します。画面は途中経過を更新しながら進みます。

## LLM Provider

### OpenClaw

`.env` の主な設定:

```env
LLM_PROVIDER=openclaw
OPENCLAW_CHAT_URL=http://127.0.0.1:18789/v1/chat/completions
OPENCLAW_CHAT_TOKEN=
OPENCLAW_CHAT_MODEL=openclaw
OPENCLAW_TIMEOUT_SECONDS=120
```

`OPENCLAW_CHAT_TOKEN` が空の場合、backend は `OPENCLAW_CONFIG_PATH` の JSON から token を読みます。Docker Compose では `/openclaw/openclaw.json` に read-only mount しています。

疎通確認:

```bash
curl 'http://localhost:8003/llm/status?verify=true'
```

`valid: false` で `internal error` が返る場合は、OpenClaw 側のモデル認証が切れている可能性があります。

```bash
openclaw models auth setup-token
# または
openclaw models auth login
```

### Gemini

Gemini を使う場合だけ `.env` を変更します。

```env
LLM_PROVIDER=gemini
GEMINI_API_KEY=
GEMINI_MODEL=gemini-2.5-flash-lite
GEMINI_MIN_INTERVAL_SECONDS=6
GEMINI_QUOTA_COOLDOWN_SECONDS=90
```

`GEMINI_API_KEY` には実際のキーを `.env` で設定します。`.env.example` や README には実キーを書きません。

Gemini で `429` または `RESOURCE_EXHAUSTED` が返った場合は、同じ turn で追加リトライせず fallback に切り替えます。

## API

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/health` | backend と LLM provider の状態 |
| `GET` | `/llm/status?verify=true` | LLM provider の疎通確認 |
| `POST` | `/games` | 新しいゲームを作成 |
| `POST` | `/games/{game_id}/start` | ゲーム開始 |
| `POST` | `/games/{game_id}/step` | 1ステップ進行 |
| `POST` | `/games/{game_id}/run` | `finished` まで backend 側で自動進行 |
| `GET` | `/games/{game_id}` | 公開用の現在状態 |
| `GET` | `/games/{game_id}/public-log` | 公開ログ |
| `GET` | `/games/{game_id}/replay` | 感想戦ログ。`private_note` を含む |

`GET /gemini/status` は互換用 alias として残しています。内部では `/llm/status` と同じ処理です。

## ゲーム仕様

- デフォルトは `PlayerA` から `PlayerD` までの 4 人
- 1 人がワードウルフ
- お題ペアは `backend/app/topics.py` に定義
- `discussion` は固定順で 10 ラウンド
- 各 discussion step では 1 プレイヤーが 1 回発言
- discussion 終了後に `voting`
- 各 voting step では 1 プレイヤーが自分以外へ投票
- 同票時は固定プレイヤー順で先に出るプレイヤーを追放対象にする
- 追放対象がワードウルフなら多数派の勝ち
- 追放対象がワードウルフでなければワードウルフの勝ち

## LLM 応答検証

discussion の期待 JSON:

```json
{
  "private_note": "短い内部メモ",
  "utterance": "公開発言"
}
```

voting の期待 JSON:

```json
{
  "private_note": "短い内部メモ",
  "vote_target": "PlayerC"
}
```

backend は以下を検証し、不正なら最大 3 回リトライします。

- JSON パース失敗
- 必須キー欠落
- 余計なキー
- 文字数超過
- discussion で `vote_target` がある
- voting で `utterance` がある
- 自己投票
- 存在しない投票先
- discussion 発言で自分のお題を直接含む

3 回失敗した場合や LLM provider がエラーを返した場合は fallback に切り替えます。

- discussion fallback: `私は普段の使い方で考えるタイプかな。`
- voting fallback: 自分以外からランダム投票

## ログ

- 公開ログ: 発言、投票完了、投票結果、勝敗、結果発表後の正体とお題
- 非公開ログ: `private_note`、検証失敗内容、リトライ回数、入力要約、使用モデル名、fallback 使用有無
- システムログ: 開始、結果集計、終了などの backend 内部イベント

ゲーム中の `GET /games/{game_id}` は、お題やワードウルフを返しません。感想戦用の `/replay` は `private_note` とお題を含みます。

## ディレクトリ

```text
backend/
  app/
    game.py      # ルール進行、検証、fallback
    llm.py       # LLMClient 抽象、OpenClawLLMClient、GeminiLLMClient
    main.py      # FastAPI routes
    store.py     # SQLite JSON store
    topics.py    # お題ペア
  tests/
frontend/
  src/
docs/
docker-compose.yml
README.md
```

## セキュリティ

公開前提で以下を守っています。

- `.env` は `.gitignore` 対象
- `query_to_codex.md` は作業指示ファイルなので `.gitignore` 対象
- OpenClaw token は `.env.example` や `docker-compose.yml` に直書きしない
- OpenClaw 設定ファイルは read-only mount
- `.env.example` には実 credential を置かない
- README にはユーザー固有の絶対パスを置かない

公開前の確認例:

```bash
rg -n --hidden --glob '!.env' --glob '!frontend/node_modules/**' --glob '!frontend/dist/**' \
  '/home/|[A]Iza|OPENCLAW_CHAT_TOKEN[=][^[:space:]]+|GEMINI_API_KEY[=][^[:space:]]+'
```

## 開発

Backend:

```bash
cd backend
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
set -a
source ../.env
set +a
export OPENCLAW_CONFIG_PATH="${HOME}/.openclaw/openclaw.json"
uvicorn app.main:app --reload --host 0.0.0.0 --port 8003
```

Frontend:

```bash
cd frontend
npm install
npm run dev
```

Test:

```bash
cd backend
python -m pytest

cd ../frontend
npm run build
```

## トラブルシュート

### `port is already allocated`

`.env` の `BACKEND_PORT` または `FRONTEND_PORT` を変更します。

```env
BACKEND_PORT=8010
BACKEND_PUBLIC_URL=http://localhost:8010
```

### `/llm/status?verify=true` が `Unauthorized`

OpenClaw token が読めていません。`OPENCLAW_CHAT_TOKEN` を設定するか、`OPENCLAW_CONFIG_HOST_PATH` が OpenClaw の設定ファイルを指しているか確認してください。

### `/llm/status?verify=true` が `internal error`

OpenClaw Gateway は動いていますが、モデル認証や provider 側で失敗しています。OpenClaw の再認証を行います。

```bash
openclaw models auth setup-token
```

### LLM が失敗してもゲームが進む

仕様です。LLM 応答が不正、API がエラー、または provider が未設定の場合も、fallback でゲームは最後まで進みます。

## 参考

OpenClaw 連携で得た知見は [docs/qiita-openclaw-local-llm.md](docs/qiita-openclaw-local-llm.md) に Qiita 記事向けの形でまとめています。
