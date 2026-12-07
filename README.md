# profileops

研究者情報の **Single Source of Truth**。researchmap・ORCID・Crossref・OpenAlex・GitHub から業績を集め、
本人照合・重複排除・差分検出をしたうえで、非公開の Registry に蓄積し、許可された情報だけを個人
ホームページ・CV・BibTeX・researchmap/ORCID 用インポートファイルとして出力する。

仕様: [`profileops-spec.md`](profileops-spec.md)

## 構成（推奨: 3 リポジトリ）

| 役割 | リポジトリ例 | 公開 |
|---|---|---|
| 汎用ツール本体（このリポジトリ） | `profileops` | Public |
| 個人データ（Registry・設定・同期状態・定期実行） | `profileops-data` | **Private** |
| 公開サイト（生成物だけ） | `<name>.github.io` | Public |

データリポジトリの GitHub Actions が毎日 `profileops run` を実行し、Registry の変更をコミットし、
`build/site` を公開サイトリポジトリへデプロイする。公開側には生成済み HTML/JSON しか置かない。

独自ドメインで公開するときは、データワークスペースの `static/CNAME` にドメイン名を 1 行で書き
（`static/` はサイトの直下にそのままコピーされる）、`site.base_url` をそのドメインにする。
それまでの `https://<name>.github.io/` は `site.aliases` に入れておくと、プロフィールのリンクに残っていても
外部リンクとして並ばない。

## インストール

```bash
uv tool install git+https://github.com/Nkzono99/profileops   # または
uvx --from git+https://github.com/Nkzono99/profileops profileops --help
```

`profileops` と短縮名 `pfo` が同じ CLI を指す。

## はじめ方

```bash
profileops init profileops-data && cd profileops-data
# profileops.yaml を編集（名前、ORCID、サイト URL など）
profileops import researchmap ~/Downloads/researchmap.jsonl --dry-run   # 変更内容だけ表示
profileops import researchmap ~/Downloads/researchmap.jsonl
profileops validate
profileops build          # build/site, build/sync を生成し、非公開情報の混入を検査
profileops preview        # http://localhost:8000/
```

researchmap の JSON エクスポート（JSON Lines）と rmap.v2 API の JSON 応答（研究者・業績リスト・単一業績）を読める。
ディレクトリや zip もそのまま渡せる。CSV エクスポートは未対応。

## コマンド

| コマンド | 内容 |
|---|---|
| `init [DIR]` | データワークスペース（設定・フォルダ・CI workflow）を作る |
| `import researchmap FILE` | エクスポートファイルを取り込む（`--dry-run`, `--partial`, `--allow-bulk`） |
| `fetch [SOURCE...]` | オンライン情報源から取得して照合（ORCID / Crossref / OpenAlex / GitHub / researchmap API） |
| `submit FILE --agent NAME` | エージェントやスクリプトからの候補を提出（すべて例外キューへ） |
| `inbox list / show / approve / reject` | 例外キュー（競合・重複疑い・新規候補・削除候補・公開範囲拡大） |
| `validate` | スキーマ・日付・識別子・DOI 重複・関連の検証 |
| `status` | 件数、例外キュー、情報源ごとの同期状態、researchmap 未登録の公開業績 |
| `list` / `show ID` / `new KIND` / `lock ID FIELD...` | レコードの一覧・表示・手動追加・訂正の保護 |
| `build [--pdf]` | 公開サイト、`data/public.json`、BibTeX、CSV、CV、同期用ファイルを生成し漏洩検査 |
| `check-leaks DIR` | 任意のディレクトリに非公開テキストが含まれていないか検査 |
| `export bibtex|csv|json|researchmap` | 個別出力（標準出力） |
| `run [--ci]` | 定期実行用: fetch → 照合 → validate → build → 漏洩検査 |

## 安全性の考え方

- **欠落は削除ではない**: 情報源から項目やフィールドが消えても Registry からは消さない。完全なエクスポートから
  消えた項目だけが「削除候補」として例外キューに入る。前回から半分以上消えた種別があれば取込全体を止める。
- **3-way 差分**: 前回取込時のスナップショット・現在の Registry・現在の情報源を比較する。手元で直した値は
  情報源が変わらない限り保持し、両方が変わったら競合として保留する。
- **訂正の保護**: `locked:` に入れたフィールドは自動更新しない（`profileops lock`）。
- **曖昧な結合をしない**: DOI・arXiv・課題番号・情報源 ID などの識別子、または正規化タイトル＋日付（＋学会名）
  の完全一致でだけ同一視する。似ているだけのものは「重複疑い」として保留する。
- **公開は許可リスト方式**: `visibility: public`、種別ごとの許可状態（発表は `done` のみ、論文は
  `published`/`accepted` 等）、許可フィールドだけを公開データにコピーする。researchmap の「非公開」
  「研究者のみ公開」は private になる。非公開から公開への変更は必ず承認制。
- **漏洩検査**: build 後に非公開レコードのタイトル等が出力に含まれていないか全ファイルを走査し、見つかれば
  デプロイしない。
- **冪等性・再現性**: 同じ入力を何度取り込んでもファイルは書き換わらない（不要なコミットが発生しない）。
  build は同じ Registry から同じバイト列を生成する。
- **監査**: `journal/YYYY-MM.jsonl` に変更前後・情報源・根拠・実行者を追記する。

詳細は [`docs/data-model.md`](docs/data-model.md)、運用手順は [`docs/operations.md`](docs/operations.md)、
エージェント連携は [`agents/README.md`](agents/README.md)。

## 実装状況

| Phase | 状態 |
|---|---|
| 1 基盤・移行（researchmap 取込、Registry、正規化、検証、公開出力） | 実装済み |
| 2 個人 HP・CV（静的サイト日英、CV ページ/PDF、定期デプロイ workflow） | 実装済み |
| 3 自動収集（ORCID・Crossref・OpenAlex・GitHub） | アダプタ実装済み（実 API での検証は未実施） |
| 4 外部同期（researchmap インポート JSONL・ORCID 用 BibTeX の差分出力） | 差分ファイル出力のみ。自動書き込みはしない |
| 5 エージェント連携 | `submit` と例外キューによる提案・承認の分離のみ |
| 6 拡張 | 未着手 |

## 開発

```bash
uv sync
uv run pytest
uv run ruff check src tests
```

License: Apache-2.0
