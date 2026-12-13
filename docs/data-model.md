# データモデルと照合規則

## ワークスペース

```
profileops.yaml                 設定（既定値は src/profileops/core/config.py の DEFAULTS）
registry/profile.yaml           基本プロフィール
registry/records/<kind>/<id>.yaml  業績 1 件 = 1 ファイル
registry/metrics.yaml           研究指標（OpenAlex、既定 7 日ごと）
inbox/<item-id>.yaml            例外キュー
sync-state/snapshots/<source>.json  情報源ごとの前回取込時の値（3-way 差分用）
sync-state/dismissed.yaml       却下済み提案の fingerprint
journal/YYYY-MM.jsonl           監査ログ（追記のみ）
build/                          生成物（コミットしない）
```

## レコード

```yaml
id: pub-2023-surface-charging-lunar-craters-6203   # 安定 ID。作成後は変わらない
kind: publication          # 下表
subtype: journal_article   # 種別ごとの細分
status: published          # 原稿: in_preparation / submitted / accepted / published
                           # 発表: planned / done / cancelled
                           # 資金: applied / awarded / active / completed
title: {en: ..., ja: ...}
authors: {en: [..], ja: [..]}
date: 2023-05-10           # YYYY / YYYY-MM / YYYY-MM-DD
end_date: ...
venue: {en: ..., ja: ...}  # 雑誌名・学会名・助成機関など
publisher / volume / issue / pages / location / abstract
identifiers: {doi, arxiv, isbn, grant_number, github, researchmap, openalex, orcid_put_code, ...}
urls: [...]
flags: {refereed, invited, international, open_access, major}
roles: [lead, corresponding, last]
extra: {...}               # 種別固有（資金の制度名・役割・金額、経歴の部署・職名など）
                           # software の extra.role（author 以外、例: developer）は JSON-LD で contributor になる
relations: [{type: version_of, id: ...}]   # プレプリント → 出版版、テーマ → 業績 (related)
visibility: public | private
verification: verified | unverified
locked: [title, venue.en]  # 自動更新しないフィールド（本人訂正の保護）
origin: {'*': researchmap, venue.en: crossref}   # フィールドの出所（優先順位判定に使う）
sources: [{source: researchmap, ref: published_papers/1001}]
notes: 非公開メモ（出力されない）
created_at / updated_at
```

| kind | researchmap の種別 |
|---|---|
| publication | published_papers |
| misc | misc |
| book | books_etc |
| presentation | presentations |
| grant | research_projects |
| award | awards |
| experience / education | research_experience / education |
| committee / teaching / membership | committee_memberships / teaching_experience / association_memberships |
| work / dataset / patent | works / research_data / industrial_property_rights |
| contribution / outreach / media / other | academic_contribution / social_contribution / media_coverage / others |
| keyword / research_area | research_interests / research_areas |
| software | （GitHub） |
| theme / news | （手動: 研究テーマ・お知らせ） |

researchmap の `display` は `disclosed` → public、`researchers_only` / `closed` → private。
e-Rad ID やアカウント情報（メール等）は取り込まない。

## 照合（spec 5.2）

1. 情報源の参照（例 `researchmap:published_papers/1001`）
2. 識別子: DOI、arXiv（プレプリント側と出版側は区別）、ISBN（書籍）、課題番号（資金）、GitHub リポジトリ
3. 識別子がない場合: 正規化タイトル＋年（論文系）／＋年月＋学会名（発表系）の**完全一致**
4. 一致しないがタイトル類似度 ≥ 0.9 → `possible_duplicate`（自動結合しない）
5. 複数に一致 → `ambiguous_match`

プレプリントと出版版は同じ arXiv ID を持っていても別レコードにし、`relations: version_of` で関連づける。
公開出力では出版版にまとめて表示する（`site.show_superseded_preprints: true` で別掲）。

## 3-way 差分（spec 5.3）

P = 前回取込時の情報源の値、R = Registry の値、C = 今回の情報源の値。

| 条件 | 動作 |
|---|---|
| C が空 | 何もしない（欠落は削除ではない） |
| R が空 | 補完 |
| locked | 変更しない（suppressed として報告） |
| P == C | 情報源は変わっていない → R を保持（手元の修正が勝つ） |
| P == R | 情報源だけが変わった → 更新（出所の優先順位が上なら） |
| それ以外 | 競合 → 例外キュー |
| P なし（初めて見る情報源） | 優先順位が上の場合だけ更新 |

優先順位（`policy.field_priority`）: 書誌フィールドは Crossref > OpenAlex > researchmap > ORCID。
手動（`origin: manual`、`lock` したフィールド）は常に最優先。

常に例外キューに入るもの: `visibility_widening`（private → public）、`title_change`（タイトルの大幅な変更）、
`deletion_candidate`、`possible_duplicate`、`ambiguous_match`、`source_duplicate`、
`policy.trusted_create` にない情報源・種別の `new_record`、`policy.review_sources`（既定: agent）からの
すべての提案（`proposed_update`）。

安全上限: 1 回の自動更新が `policy.max_auto_updates`（既定 100）件を超える、または完全なエクスポートで
ある種別の既知項目が `policy.max_missing_fraction`（既定 50%）を超えて消えた場合、何も変更せず停止する
（`--allow-bulk` で解除）。

## 公開判定（spec 8, 11）

`exporters/public.py` が唯一の境界。条件:

- `publish.kinds` に含まれる種別
- `visibility: public`
- `publish.statuses` で許可された状態（既定: 論文 published/accepted、発表 done、資金 awarded/active/completed）
- `publish.require_verified: true` なら verified のみ

コピーするフィールドも許可リスト（`RECORD_FIELDS`, `PUBLIC_IDENTIFIERS`, `PUBLIC_FLAGS`,
`publish.extra_fields`）。資金の金額、内部 ID、notes、出所情報は出力しない。
プロフィールの連絡先は `contact: {email: {value: ..., visibility: public}}` のように明示したものだけ出す。
`affiliation_email`（所属先のアドレス）を同じ形で足すと、`email` の下に「（所属）」付きで並ぶ。
`bio` は空行か `</p><p>` で段落に分かれる。`lead: {en: ..., ja: ...}`（手入力のみ、どの取込元も書かない）を
置くと、Home の自己紹介の前に短いリード文として出る。
`affiliations` の各項目には手入力で `lab: {en: ..., ja: ...}` と `url`（文字列か `{en: ..., ja: ...}`）を
足せる。Home の「所属」欄で所属の下に研究室名のリンクとして出る。同じく `organization_url` /
`section_url`（文字列か `{en: ..., ja: ...}`）を足すと、所属の機関名・部局名がそのページへのリンクになる。取込元がこの所属を変えると、
上書きせず衝突として例外キューに入る。
