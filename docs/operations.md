# 運用手順

## 1. リポジトリを用意する

1. このツール本体: `profileops`（Public）
2. 個人データ: `profileops-data`（**Private**）
   ```bash
   profileops init profileops-data
   cd profileops-data && git init -b main && git add -A && git commit -m "init"
   gh repo create <owner>/profileops-data --private --source . --push
   ```
3. 公開サイト: `<name>.github.io`（Public、空でよい）
   - GitHub Pages の「ユーザーサイト」はアカウント名または Organization 名と同じ名前のリポジトリでだけ
     `https://<name>.github.io/` になる。別名にしたい場合は Organization を作るか独自ドメインを使う。
   - Settings → Pages → Source: `Deploy from a branch`, `main` / root

## 2. デプロイ鍵（データ → サイト）

```bash
ssh-keygen -t ed25519 -N "" -f site_deploy_key -C profileops
gh repo deploy-key add site_deploy_key.pub --repo <owner>/<name>.github.io --allow-write --title profileops
gh secret set SITE_DEPLOY_KEY --repo <owner>/profileops-data < site_deploy_key
rm site_deploy_key site_deploy_key.pub
```

`profileops-data/.github/workflows/profileops.yml` の `SITE_REPO` に `<owner>/<name>.github.io` を書く。

## 3. researchmap から初期移行（spec 5.1）

1. researchmap にログインし、業績のエクスポート機能で **JSON 形式** を選んでダウンロードする
   （CSV は未対応）。ファイルはデータリポジトリの外、または `imports/`（.gitignore 済み）に置く。
2. `profileops import researchmap <file> --dry-run` で件数と警告を確認する。
3. `profileops import researchmap <file>` → `profileops status` → `profileops validate`。
4. researchmap 側の件数と `status` の件数を照合し、`warning: unsupported researchmap type` があれば未対応項目として記録する。
5. `profileops build && profileops preview` で公開内容を確認する。非公開にしたいものは
   レコードの `visibility: private` にするか researchmap 側で非公開にして再取込する。

以後も researchmap で直接修正した内容は、エクスポートを再取込すれば差分として取り込まれる（手元の修正とぶつかれば競合）。

## 4. 日常運用

- 定期実行（毎日 06:17 JST）: 有効な情報源を取得 → 照合 → validate → build → 漏洩検査 →
  Registry の変更だけコミット → サイトをデプロイ。変更がなければコミットもデプロイも起きない。
- 例外キュー: `profileops inbox list` → `inbox show <id>` → `inbox approve|reject <id>`。
  却下した提案は情報源のデータが変わらない限り再提案されない。
- 手入力: `profileops new news --en "..." --ja "..." --date 2026-12-01 --public`、
  研究テーマは `profileops new theme --en ...` で作り、`abstract` と `relations: [{type: related, id: ...}]` を書く。
- 本人の訂正を固定: `profileops lock <id> title venue`。
- researchmap へ反映したいもの: `build/sync/researchmap-import.jsonl` を researchmap のインポート画面へ
  （`similar_merge` + `priority: similar_data` なので researchmap 側の既存値は上書きしない）。
- ORCID: `build/sync/orcid-import.bib` を ORCID の BibTeX インポートで使う。DOI のある論文は
  Crossref の ORCID auto-update を有効にするのが基本。

## 5. オンライン情報源を有効にする

```yaml
researcher:
  orcid: 0000-0000-0000-0000
sources:
  orcid: {enabled: true}
  crossref: {enabled: true}     # ORCID 付き DOI の取得と、既存 DOI の書誌補完（1 回 50 件まで）
  openalex: {enabled: true}     # 論文と研究指標（publish.metrics: true で公開）
  github: {enabled: true, user: <github-user>, repos: [repo-a, repo-b]}
http:
  contact_email: ""             # Crossref/OpenAlex の polite pool 用（任意）
```

researchmap の Web API は既定で無効。

researchmap の公開 API（`api.researchmap.jp/<permalink>`）は認証なしで読めるが、2026-12-21 から
「申請時に登録された IP アドレス以外からの API アクセス」が制限される予定（researchmap のお知らせ
2026-12-03）。GitHub Actions のように IP が固定されない環境では使えなくなる見込み。

### API が使えないとき: エクスポートファイルを置く

1. researchmap の業績エクスポート（JSON）をダウンロードする。
2. データリポジトリの `researchmap-export/`（`sources.researchmap.export_dir`）に置き、commit / push する。
   GitHub の Web 画面からアップロードしてもよい。
3. 次の `profileops run`（push で起動）が **ファイル名順で最後の 1 件** を一度だけ取り込む。
   取り込んだファイルの sha256 は `sync-state/researchmap-export.yaml` に記録され、同じファイルは二度取り込まない。
   新しいファイルを取り込む回は researchmap API を呼ばない。
4. パスワード付き zip のままでもよい: リポジトリの secret `RESEARCHMAP_ZIP_PASSWORD` を設定する。

エクスポートは非公開項目も含むので、置くのは **非公開のデータリポジトリだけ**（Registry と同じ扱い）。
API が恒久的に失敗するようになったら `sources.researchmap.enabled: false` にして、エクスポート運用に切り替える
（API とエクスポートは同じ ID を使うので、切り替えても重複しない）。

## 6. 検索エンジン（SEO）と AI 検索（GEO）

`build` は公開データだけから次を生成する（`site.base_url` が必要）。

- 各ページの title / meta description / canonical / hreflang（`x-default` は既定言語）/ Open Graph
- Home に schema.org `ProfilePage` + `Person` の JSON-LD（所属、研究分野・キーワード、`sameAs` に ORCID・researchmap・Google Scholar・GitHub・プロフィールのリンク）
- `sitemap.xml`（言語別 URL の相互参照つき）と `robots.txt`
- `llms.txt`（llmstxt.org 形式）: AI アシスタント・回答エンジン向けの要約（自己紹介、識別子、研究テーマ、全論文と DOI、ソフトウェア、ページ一覧、日本語の要約）
- 論文一覧と Software ページに schema.org `ScholarlyArticle` / `SoftwareSourceCode` の JSON-LD（本人の著者欄は Home の `Person` を `@id` で指す）

- Home の JSON-LD に `WebSite`（検索結果のサイト名）。研究テーマの図は `assets/` の原寸を残したまま、
  ビルド時に幅 480 / 640 / 800 / 960 / 1200 px の WebP（メタデータなし）を作って `srcset` で配る。Home の最初の図は優先読み込み

データワークスペースの `static/` に置いたファイルはサイトのルートにそのまま置かれる（Search Console の確認ファイル、favicon など）。

設定は `site.tagline`（Home の title に名前と並べる一言）と、共有画像 `site.og_image`（既定は最初の研究ハイライトの図）。

Google Search Console への登録（初回だけ手動）:

1. https://search.google.com/search-console で「URL プレフィックス」に `site.base_url` を入れる。
2. 確認方法「HTML タグ」の `content="..."` の値を `site.google_site_verification` に入れて push し、デプロイ後に「確認」。
3. 「サイトマップ」に `sitemap.xml` を送信する。

## 7. 障害時

- 情報源の取得失敗は他の情報源の処理を止めない。失敗した情報源の既存データは変更されない。
- `SafetyError`（大量更新・大量消失）は何も変更せずに止まる。内容を確認して `--allow-bulk`。
- 漏洩検査に失敗した build はデプロイされない（`run` が `build/site` を削除する）。
- 元に戻す: データリポジトリの Git 履歴で `git revert`。`journal/` に変更前の値も残る。
- 同期停止: workflow を無効化するか、`sources.*.enabled: false`。
