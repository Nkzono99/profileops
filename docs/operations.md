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

researchmap の Web API は利用申請・承認が必要なため既定で無効。

## 6. 障害時

- 情報源の取得失敗は他の情報源の処理を止めない。失敗した情報源の既存データは変更されない。
- `SafetyError`（大量更新・大量消失）は何も変更せずに止まる。内容を確認して `--allow-bulk`。
- 漏洩検査に失敗した build はデプロイされない（`run` が `build/site` を削除する）。
- 元に戻す: データリポジトリの Git 履歴で `git revert`。`journal/` に変更前の値も残る。
- 同期停止: workflow を無効化するか、`sources.*.enabled: false`。
