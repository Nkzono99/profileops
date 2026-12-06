# CLAUDE.md — profileops

研究者情報の Single Source of Truth となる CLI ツール。researchmap 等から業績を取り込み、照合・差分・
検証を経て非公開 Registry に蓄積し、許可された情報だけを個人サイト・CV・同期用ファイルに出力する。

仕様書: `profileops-spec.md`（全体構成・責務・制約）。データモデルと照合規則: `docs/data-model.md`。

## コミュニケーション

- 日本語で応答する。コード・コマンド・変数名・エラーメッセージは英語のまま
- commit message は英語 (`feat:`, `fix:`, `refactor:`, `test:`, `docs:`)

## 開発

- Python 3.11+ / uv / Typer / PyYAML / Jinja2 / pytest / ruff
- `uv run pytest`、`uv run ruff check src tests` を通してからコミットする
- 実データ（個人の業績・メール・researchmap エクスポート）をこのリポジトリに入れない。
  テストは `tests/fixtures/` の架空研究者データだけを使う

## アーキテクチャ境界

| 層 | 場所 | 責務 |
|---|---|---|
| sources | `src/profileops/sources/` | 外部形式 → `Candidate`（正規化済みフィールド + 安定 ref）。Registry を触らない |
| core | `src/profileops/core/` | 照合 `match`、3-way 差分 `reconcile`、例外キュー `inbox`/`review`、検証 `validate`、保存 `registry`/`storage`、監査 `journal` |
| exporters | `src/profileops/exporters/` | `public.build_dataset` が唯一の公開境界。サイト・BibTeX・CSV・同期ファイルはその出力だけを使う |
| cli | `src/profileops/cli.py` | 薄いラッパー。ロジックは core/pipeline に置く |

## 変えてはいけない性質（テストで固定済み）

- 欠落は削除ではない。削除は `deletion_candidate` の承認でのみ起きる
- 曖昧な類似で自動結合しない
- private → public は自動で起きない
- 同じ入力の再取込でファイルが書き換わらない（不要なコミットを作らない）
- build は決定論的で、漏洩検査に失敗した出力はデプロイしない
- `policy.review_sources`（agent）からの提案は必ず例外キューを通る
