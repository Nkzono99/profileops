# エージェント連携の契約（spec 7）

profileops はエージェント（dot、Claude Code、Codex など）に Registry を直接編集させない。
エージェントは **候補を提出** し、profileops が照合・ポリシー適用・例外キュー登録を行い、
本人（または本人が許可したエージェント）が承認する。提案・適用・結果照合を分離する。

## 提出

```bash
profileops submit candidates.json --agent dot --dry-run
profileops submit candidates.json --agent dot
```

`candidates.json` の形式は [`candidate.schema.json`](candidate.schema.json)。

```json
{
  "candidates": [
    {
      "kind": "presentation",
      "ref": "mail:2026-11-01:abc",
      "data": {
        "title": {"en": "Charging of small bodies", "ja": "小天体の帯電"},
        "authors": {"en": ["Taro Kenkyu"]},
        "date": "2026-11-20",
        "venue": {"en": "Fictional Workshop 2026"},
        "status": "planned"
      },
      "evidence": {"source": "acceptance mail", "received": "2026-11-01"}
    }
  ]
}
```

- `ref` は同じ候補を再提出したときに同一と分かる安定した文字列にする（メール ID など）。
- `evidence` は例外キューにだけ残り、公開されない。メール本文などの機密原本は入れない。
- 採択通知だけで `status: done` にしない（予定は `planned`）。
- 新規候補は `new_record`、既存レコードへの値の提案は `proposed_update` として必ず例外キューに入る
  （`policy.review_sources`）。

## 例外処理

```bash
profileops inbox list
profileops inbox show <id>
profileops inbox approve <id> [--merge-into <record-id>] [--public] [--field <f>]
profileops inbox reject <id> --note "not mine"
```

承認・却下は本人の指示がある場合だけ行い、判断理由を報告する。承認は `PROFILEOPS_ACTOR=agent:<name>`
を付けて実行すると journal に実行者が残る。

## 読み取り専用で使えるもの

`profileops status --json`、`profileops validate`、`profileops list`、`profileops show <id>`、
`profileops export json`（公開データのみ）。
