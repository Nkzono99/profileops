# AGENTS.md — profileops

開発用の入口。内容は `CLAUDE.md` と同じ方針に従う（日本語で応答、commit message は英語）。

- 仕様: `profileops-spec.md`、データモデル: `docs/data-model.md`、運用: `docs/operations.md`
- エージェントがデータワークスペースを操作するときの契約: `agents/README.md`
- 品質ゲート: `uv run pytest` と `uv run ruff check src tests`
- 実データをこのリポジトリに入れない。テストは `tests/fixtures/` の架空データのみ
- 公開境界は `src/profileops/exporters/public.py` だけ。新しい出力形式は `build_dataset()` の結果から作る
- 安全性の性質（欠落≠削除、曖昧結合しない、private→public は承認制、冪等、漏洩検査）を変える変更は
  テストを先に書き換えず、理由を説明して確認を取る
