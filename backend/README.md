# Backend

FastAPI の API と、S3 通知・定期実行のイベント処理。全 Lambda で 1 つの ZIP を共有し、handler だけを変える。Python 3.14 / x86_64、依存は [pyproject.toml](pyproject.toml) と [requirements.txt](requirements.txt)。

## 開発

`backend/` 内で:

```bash
make install # .venv を作って依存を入れる
make check   # Ruff と pytest
make export  # ../openapi/openapi.json を再生成（CI で差分なしを検査）
make package # build/backend.zip を生成し、全 handler の import を検査
```

ローカルサーバーはメモリ上の repository を使い、AWS には接続しない（再起動でデータは消え、再生 URL はダミー）。

```bash
export BACKEND_LOCAL_TOKEN="$(.venv/bin/python -c 'import secrets; print(secrets.token_urlsafe(32))')"
make dev
curl -H "Authorization: Bearer $BACKEND_LOCAL_TOKEN" http://127.0.0.1:8000/videos
```

AWS 上の環境変数は [.env.example](.env.example)（値は infra が設定）。

## 構成

```
entrypoints/   Lambda ごとに 1 ファイル。handler を公開
api/           HTTP 層（routes・認証）。API Lambda と OpenAPI 生成だけが使う
usecases/      業務ロジック（BackupService）とモデル
repositories/  DynamoDB・S3、Batch・SSM、Scrapbox、ローカル用 memory 実装
wiring/        repository を組み立てて BackupService を返す
```

依存は `entrypoints` → `api` / `wiring` → `usecases` → `repositories` の一方向。イベント系 handler は FastAPI を読み込まない。

| Lambda | handler | 起動 | 処理 |
|---|---|---|---|
| video | `entrypoints.video.handler` | HTTP API | 動画の登録・一覧・取得・更新・削除・再生 URL、YouTube の再生リストの取得 |
| backup | `entrypoints.backup.handler` | HTTP API | バックアップの照会・再投入・取り消し |
| s3_complete | `entrypoints.s3_complete.handler` | S3 通知 | 動画を `complete` にし、対応 platform ならコメントのバックアップを開始する |
| scrapbox_scan | `entrypoints.scrapbox_scan.handler` | 毎時 | Scrapbox の新しい動画 URL を登録 |
| retry | `entrypoints.retry.handler` | 手動 | 失敗ジョブを最大 100 件再投入 |
| comments | `entrypoints.comments.handler` | HTTP API | コメントバックアップの照会・開始、コメントの一覧 |
| youtube_comments | `entrypoints.youtube_comments.handler` | S3 通知（コメント用バケット `youtube/`） | 取得した YouTube コメントを DynamoDB へ取り込む |
| comments_backfill | `entrypoints.comments_backfill.handler` | 毎時（一時的） | コメントのバックアップがない完了済み動画を、1 回に `LIMIT` 本ずつ開始する（下記） |
| search | `entrypoints.search.handler` | HTTP API | 動画の検索（下記） |
| search_sync | `entrypoints.search_sync.handler` | 毎時 | 動画を Neon の検索用テーブルへ同期する（下記） |

Lambda を足すときは `entrypoints/` に 1 ファイル追加し、[build_lambda.py](build_lambda.py) の `HANDLERS` と [deploy-backend.yml](../.github/workflows/deploy-backend.yml) の `FUNCTIONS` に 1 行足す。関数本体は infra で作る。

## API

定義は [openapi/openapi.json](../openapi/openapi.json)。認証は API Gateway の Cognito JWT authorizer が行い、アプリは検証済みの `sub` を必須とする。

| エンドポイント | 内容 |
|---|---|
| `GET /videos` | 一覧（`upload_status`、`fetch_num` 最大 1000） |
| `POST /videos` | 登録（body: `url`）。新規は 202 でバックアップ開始、登録済みは 200 |
| `GET/PATCH /videos/{id}` | 取得・タイトル更新 |
| `DELETE /videos/{id}` | 削除。`complete` のみ（S3 ファイルと記録、コメントのバックアップを消す）。未完了は 409 |
| `GET /videos/{id}/playback_url` | 署名付き URL（1 時間） |
| `POST /videos/{id}/shares` | 完了済み動画の共有トークンを発行（Cognito必須、既定5分） |
| `POST /shared-playback` | 共有トークンを当該動画の署名付き再生 URL に引き換える（トークン必須、Cognito不要） |
| `GET /videos/{id}/backup` | バックアップ状態の照会 |
| `POST /videos/{id}/backup` | 失敗ジョブの再投入。処理中・完了は不可 |
| `DELETE /videos/{id}/backup` | 未完了バックアップの取り消し。`complete` は 409 |
| `GET /videos/{id}/comments/backup` | コメントバックアップの状態の照会 |
| `POST /videos/{id}/comments/backup` | コメントの取得開始（再取得も同じ）。開始は 202、取得中は 200。動画が未完了なら 409、YouTube 以外は 422 |
| `GET /videos/{id}/comments` | バックアップしたコメントをスレッド単位で返す（`offset`・`limit` 最大 100）。形式は platform ごと（現状 YouTube のみ、それ以外は 422） |
| `GET /youtube/playlist` | YouTube の再生リスト（query: `url`）を YouTube から読み、動画を並び順で返す。保存・登録はしない（下記） |
| `GET /search/videos` | 検索（query: `q`・`backup_from`・`backup_to`、`limit` 最大 100）。条件をすべて満たす動画を新しい順に返す。条件なしと日付の範囲が逆の場合は 422（下記） |

対応 URL は YouTube（watch・shorts・live・youtu.be）、TikTok（下記）とその他の URL（URL のハッシュを ID にする）。Twitter / X は未対応で 422。

### TikTok

- `tiktok.com/@<user>/video/<数字ID>`（`www.`・`m.`、クエリ付きも可）を受け付け、数字 ID を `video_id`、`platform` を `tiktok` にする。共有用の短縮リンク（`vt.`・`vm.tiktok.com/…`、`tiktok.com/t/…`）は登録時に 1 回だけリクエストして転送先を読み（転送はたどらない）、同じ動画として扱う。転送先が TikTok 以外、または取得に失敗したら 502 `tiktok_link_unavailable`。
- フォト投稿（`/photo/`）は 422 `unsupported_tiktok_post`、動画を指さない URL（プロフィール、無効な短縮リンクの転送先のトップページなど）は 422 `invalid_tiktok_url`。
- TikTok の oEmbed は本文（キャプション）を返さないため、タイトルは `@<user> の TikTok` で登録する（画面から変更できる）。
- ダウンロードは YouTube と同じ yt-dlp のジョブを使う。TikTok はブラウザを装わないリクエストを AWS から弾くため、イメージには `curl_cffi`（`yt-dlp[curl-cffi]`）が必要（CI で有無を確認する）。
- コメントのバックアップ、Scrapbox 巡回での自動登録は未対応。

### YouTube の再生リスト

`GET /youtube/playlist?url=...` は YouTube Data API の `playlistItems.list` で再生リストをその場で読み、各動画の `video_id`・`url`（`POST /videos` にそのまま渡せる watch URL）・`title` を返す。再生リストは保存しない（URL で指定して読むだけなので query にしている。保存する再生リストを作るなら `/youtube/playlists` を使う）。登録は呼び出し側が `POST /videos` で 1 本ずつ行う。

- 再生リスト ID は URL の `list` から取る。`playlist?list=`、動画を再生中の `watch?v=…&list=`、`youtu.be/…?list=`、`m.`・`music.youtube.com` を受け付ける。`list` がなければ 422 `not_a_youtube_playlist`。
- ミックス（`RD…`）、後で見る（`WL`）、高く評価した動画（`LL`）は 422 `unsupported_playlist`。ミックスは視聴者ごとに作られ、残りの 2 つは本人のログインが必要で、API キーでは読めない。
- 存在しない再生リストと非公開の再生リストは 404 `playlist_not_found`。それ以外の API の失敗（quota 超過を含む）は 502 `playlist_unavailable`。
- 非公開・削除済みの動画は `videos` に含めず、件数だけを `unavailable_count` で返す。同じ動画が 2 回入っていても 1 回だけ返す。
- 本数の上限はない。quota は 50 本ごとに 1 unit（1 日 10,000 unit。動画登録のタイトル取得と同じ API キー `SSM_YOUTUBE_API_KEY_PARAMETER` を共有）。

### 期限付きの動画共有

動画の詳細画面で「動画を共有」から 5分・1時間・1日・30日を選び、リンクを発行する。初期値は5分。所有者側は通常のログインが必要。受け取った人はログインなしで、そのバックアップ動画だけを視聴できる。アプリの一覧・元動画情報・コメント・編集機能は共有されない。

- 発行 API は `{"lifetime":"5m"}`（`1h`、`1d`、`30d` も可。省略時は `5m`）を受け取り、`token` と UTC の `expires_at` を返す。フロントが `/share#<token>` を作る。トークンをパスやクエリに含めない。
- 共有画面の「動画を開く」が、ログイン情報なしでトークンを引き換え API の JSON 本文に送る。期限・署名を確認した後にだけ動画レコードを読み、同じ保存物がまだ完了状態なら S3 URL を発行する。S3 URL はその時点で最長1時間、かつ共有リンクの残り時間以内。有効期間は**新たなアクセス**の期限で、開始済みの転送やダウンロード済みのコピーは止められない。
- 署名に保存物の識別情報を含めるため、削除中・削除済み・別のバックアップに差し替わった動画を古いリンクで開き直すことはできない。個別のリンク取り消しは未実装。署名鍵を交換すると、最大約1分のキャッシュ更新後に、それまで発行したリンクがすべて無効になる（発行済み S3 URL はその期限まで、または対象削除まで）。
- 有効な URL は譲渡できる。トークン・署名付き S3 URL・公開エンドポイントのリクエスト/レスポンス本文をログ、分析、エラー通知へ記録しないこと。

#### 本番有効化前の確認

認証境界が変わるため、本番への適用は別途レビューする。[`infra/youtube-backup/prod/api-gateway.tf`](https://github.com/hiroki1117/infra/blob/main/youtube-backup/prod/api-gateway.tf) に JWT 必須の `POST /videos/{video_id}/shares` と、**このルートだけ JWT なし**の `POST /shared-playback` を video Lambda 向けに追加する。公開ルートの絞り込み、スロットリング、ログの本文非出力を確認する。既存の GET・更新・削除ルートの認証を変更しない。現在の Amplify の SPA リライトと HTTP API の既存 CORS 設定は形の上では使えるが、環境上で要確認。

署名鍵は SSM の専用 SecureString `/youtube-backup-sharing/signing-key` に事前登録し、video Lambda にはパラメータ名だけを渡す。空・短い値、未登録、読み出し失敗時は共有のみ無効になる。本物の鍵をリポジトリ、Terraform state、ログに入れない。S3 の公開設定は一切変えない。承認後の疎通確認は、共有してよいテスト動画で発行・ログアウト状態の再生・期限後の拒否・他 API の匿名拒否を確認する。

## データの扱い

- 既存の DynamoDB 属性・GSI と Batch の環境変数を使い、ジョブ追跡用属性（job ID・attempt・state・削除 lock）を必要なレコードにだけ追加する。
- 再投入ごとに S3 キーへ attempt ID を含め、古い完了通知で新しい試行が完了扱いにならないようにする。
- 取り消しは S3 を確認してから Batch ジョブを止め、未完了の記録を消す（ジョブを止めないと定期再試行が再開する）。次の場合は何も変えず 409:
  - ジョブが SUCCEEDED、見つからない、状態が未知
  - 投入中、または投入結果が不明
  - S3 に該当キー配下のオブジェクトがある（FAILED でも拡張子付きファイルが後から届くため）
- job ID を持たない古い `init` レコードは、オブジェクトがなければ取り消せる。

### 動画の再投入（運用）

- `youtube-backup-retry` をイベント `{}` で手動実行する。未完了一覧をページ送りし、**1 回最大 100 件の投入**（確認件数ではない）で止める。`started` は投入数、`skipped` は見送り数、`skip_reasons` はその内訳。`limit_reached` は未確認の候補が残ったことを示し、失敗件数ではない。
- 旧版で登録したジョブIDのないレコードは、一括再投入しない。当時の Batch ジョブが残り、同じ動画を処理する別の旧ジョブが動いていないと運用者が確認できた場合に限り、既存の認証で `POST /videos/{id}/backup?legacy_failed_job_id=<旧BatchジョブID>` を使える。サーバー側でも `FAILED`、元URLとS3保存先の一致、成果物がないことを確認し、既存の動画IDを保持して新しい試行を作る。旧Lambdaでの再投入と並行して実施しない。
- 旧ジョブの履歴が消えている場合や、既に紐づくジョブが不明な場合、投入結果が不明な場合は再投入しない。旧通知の取りこぼしや重複を防ぐため、ログ・S3・Batch を個別に照合する。
- 送信結果が不明な投入や途中で失敗した削除は、自動再試行せず状態を残す（`*_needs_reconciliation`）。job ID のない古い `init`（`legacy_untracked`）も自動では再投入しない。

### Batch 履歴を確認できなくなった動画の管理者向け復旧

通常の再試行と Web API の判定は変更しない。次の操作は AWS IAM で許可された運用担当者が `youtube-backup-retry` で行う。

#### 管理画面から一度で全件を確認・再投入

旧版の登録・再投入経路から並行投入されないことを確認し、Lambda のテストイベントに次を保存する。以後はそのイベントを選んで **テストを1回**実行する。旧版を止める操作ではなく、停止を確認済みという指定。`plan` の実行やトークンの転記は不要。

```json
{"mode":"retry_all","legacy_writers_paused":true}
```

未完了の全ページを走査し、旧・現行の動画キューとS3を確認したうえで、確認済みの失敗と再投入可能な追跡不明分を処理する。実行中・保存済み・投入結果不明は見送り、`skip_reasons` に理由を返す。`started` は投入数で、保存完了数ではない。`all_checked: false` なら途中停止で、`stopped` に理由と動画IDが出る。特に投入結果が不明の場合は状態を確認するまで再実行しない。

#### 個別指定で調査・復旧する場合


1. `{"mode":"plan"}` を実行（読み取りのみ）。未完了を先頭から最大 100 件確認する。対象が分かる場合は `{"mode":"plan","video_ids":["対象の動画ID"]}` で最大 100 件を指定できる。全件調査では `limit_reached` を確認し、別途残る ID を特定して指定する。
2. `ready` のうち復旧したい行だけを選ぶ。旧登録・再投入から同じ動画が並行投入されないよう、作業中は旧版の投入経路を止める。続けて `{"mode":"apply","legacy_writers_paused":true,"selected":{"対象の動画ID":"plan の token"}}` を実行する。
3. apply は旧・現行キューの稼働ジョブと S3 を再確認し、同じレコードであることを確認してから、V2 の試行別保存先へ再投入する。保存済み候補は `stored_needs_completion_review` とし、そのオブジェクトの由来を確認するまで再投入も状態更新もしない。明示的な `FAILED` は通常のリトライ、投入結果が不明なものは個別照合の対象。結果が不明になったら連続実行しない。

Batch の監視範囲は設定済みの旧・現行の動画キューのみ。旧版や別の経路から並行投入できる環境では apply を実行しない。`ready` は「指定キューとS3で競合を確認できなかった候補」であり、過去に失敗したという判定ではない。新モードの実行には、先に infra の retry Lambda 専用の読み取り権限（Batch 一覧・動画バケット一覧）と環境変数を反映する。通常の `{}` はこれらがなくても従来どおり。

## コメントのバックアップ

動画のバックアップとは別系統で、既存のジョブ・バケット・テーブルは使わない。

```
POST /videos/{id}/comments/backup（comments Lambda）または動画の complete（s3_complete Lambda）
  → CommentService.start: comment_backups を submitting にして、platform のジョブ定義で Batch 投入
  → Batch（batch/scripts/youtube-comments）: yt-dlp でコメントだけ取得し、コメント JSON を gzip で
    コメント用バケットの youtube/<video_id>/<attempt_id>.json.gz へ置く
  → S3 通知 → youtube_comments Lambda: youtube_comments テーブルへ upsert し、comment_backups を complete にする
```

- コメントの形式はプラットフォームごとに違うため、共通化するのは要求の追跡（`comment_backups`）だけ。取得ジョブ・S3 の prefix・取り込み Lambda・コメントのテーブルはプラットフォームごとに持つ。対応 platform は [usecases/comments.py](usecases/comments.py) の `PLATFORMS`。
- S3 のコメント JSON（yt-dlp の `id`・`comment_count`・`comments` だけ。字幕・フォーマット一覧は含まない）が原本で、取得ごとに attempt 別のキーで残る。DynamoDB には検索に使う項目だけを入れる。
- 取り込みは現在の attempt のオブジェクトだけを反映する。置き換わった attempt の結果は無視するので、失敗・不明な取得は新しい attempt でやり直せる（ジョブが重複しても害がない）。
- 取り込みは upsert のみ。再取得で消えていたコメントも残り、`last_seen_attempt` で最後に取得できた回が分かる。
- 一覧は動画 1 本分のコメントをまとめて読み、固定コメント→新しい順に親コメントを並べ、返信を古い順で親の下に付けてからページを切り出す。最後に完了した取得（`completed_attempt`）に含まれなかったコメントは `removed`（YouTube では削除済み）になる。
- 状態: `not_started` / `submitting` / `running` / `awaiting_ingest`（ジョブ成功・取り込み待ち）/ `complete` / `failed`。`running` は照会時に Batch の状態を見て判定する。投入途中で止まった `submitting` は 5 分で `failed` 扱いになる。
- 動画のバックアップが完了すると、`s3_complete` が続けてコメントのバックアップを開始する（Scrapbox から登録した動画も含む）。開始に失敗してもログに残すだけで、動画の完了は失敗にしない（画面から後で開始できる）。
- 動画を削除すると、削除ロックを取った後・動画を消す前に、実行中のコメント取得ジョブを止め、`comment_backups` の記録、コメント用バケットの原本、コメントのテーブルを消す。途中で失敗したらロックを残して止まる（動画の部分削除と同じく要照合）。バケットは versioning 有効なので、原本は削除マーカーが付くだけで過去のバージョンは残る。

### 既存動画のコメントの一括取得（一時的）

コメントのバックアップ導入前に完了していた動画は、`comments_backfill` が毎時少しずつ取得する。

- 1 回に [entrypoints/comments_backfill.py](entrypoints/comments_backfill.py) の `LIMIT`（10）本まで、`complete` の YouTube 動画のうち `comment_backups` に記録がないものを新しい順に `CommentService.start` で開始する。
- 記録がない動画だけを選ぶので、失敗した動画をここで再試行することはなく、一巡すると終わる（失敗分は画面から再取得する）。投入が 503 で失敗したら、その回はそこで止める。
- 本数の調整は `LIMIT` を変えて配布する（スケジュールは本数を渡さない）。手動で invoke するときは `{"limit": N}` で上書きできる。
- 開始する動画がなくなると、自分のスケジュール（`COMMENTS_BACKFILL_RULE_NAME`）を無効化する。
- 一巡したら、[entrypoints/comments_backfill.py](entrypoints/comments_backfill.py)・[tests/test_comments_backfill.py](tests/test_comments_backfill.py)・`CommentService.backfill` と、`HANDLERS`・`FUNCTIONS` の行を消す。先に infra の関数を消すと配布が失敗するため、アプリ側を先に消す。

## 検索

動画の原本は DynamoDB で、検索には [Neon](../db/README.md) の `videos` テーブルを使う。`search_sync` が毎時 DynamoDB を全件読み、1 トランザクションで Neon の内容を置き換えるので、登録・更新・削除は次の同期まで検索結果に反映されない。削除済みの動画が結果に残っている間は、詳細を開くと 404 になる。

`q` は空白で区切った語がすべてタイトルか動画 ID の一部であるものを探す `ILIKE` の部分一致で、語の順序は問わない。`backup_from`・`backup_to` はバックアップ日の範囲（両端を含む）で、`q` なしでも使える。結果は `items` で返し、`limit` を超えて該当するときは `has_more` が true になる（続きの取得はない）。形態素解析はしないので、表記が違う語（全角と半角、ひらがなとカタカナ）は一致しない。接続情報は Lambda ごとに別の SSM パラメータ（`SSM_SEARCH_DATABASE_URL_PARAMETER`）から読み、API は読み取り専用の role で接続する。タイトルなどの属性が欠けた古い動画は同期しない（`skipped` の件数を返す）。
