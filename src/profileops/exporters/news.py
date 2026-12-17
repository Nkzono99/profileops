"""News items for the site: written news records plus items derived from achievements.

Three routes feed the same list:
- news records written by hand (`profileops new news`) or proposed by an agent
  (`profileops submit`, reviewed in the inbox);
- items derived at build time from public records (a paper published, an award,
  a grant, an invited talk, ...). Nothing is written to the registry, so a
  derived item changes or disappears with the record it comes from;
- a written news record with `relations: [{type: about, id: <record>}]`
  replaces the derived item of that record (to reword it or add context).

`site.news` chooses what is derived: `auto`, `kinds`, `since`, `exclude`, and
`authorship` (default on): a journal paper is announced as first-author or
co-authored when the researcher's name is found in its author list.
"""

from __future__ import annotations

import html
from typing import Any

from ..core import model, normalize
from ..core.match import is_preprint

# kind -> {lang: template}. Fields: {title} {venue} {extra}
TEMPLATES: dict[str, dict[str, str]] = {
    "journal": {"en": "Paper published in {venue}: “{title}”", "ja": "論文が {venue} に掲載されました：「{title}」"},
    "preprint": {"en": "Preprint posted: “{title}”", "ja": "プレプリントを公開しました：「{title}」"},
    "book": {"en": "Book published: “{title}”", "ja": "書籍を出版しました：「{title}」"},
    "award": {"en": "Received the {title}{extra}", "ja": "{title}を受賞しました{extra}"},
    "grant": {"en": "Grant awarded: “{title}”{extra}", "ja": "研究課題「{title}」が採択されました{extra}"},
    "invited_talk": {"en": "Invited talk at {venue}: “{title}”", "ja": "{venue}で招待講演を行いました：「{title}」"},
    "dataset": {"en": "Dataset published: “{title}”", "ja": "データを公開しました：「{title}」"},
}
NO_VENUE = {
    "journal": {"en": "Paper published: “{title}”", "ja": "論文が掲載されました：「{title}」"},
    "invited_talk": {"en": "Invited talk: “{title}”", "ja": "招待講演を行いました：「{title}」"},
}
# Journal papers by the researcher's place in the author list (site.news.authorship).
ROLE_TEMPLATES: dict[str, dict[str, str]] = {
    "first": {"en": "First-author paper published in {venue}: “{title}”",
              "ja": "主著論文が {venue} に掲載されました：「{title}」"},
    "coauthor": {"en": "Co-authored paper published in {venue}: “{title}”",
                 "ja": "共著論文が {venue} に掲載されました：「{title}」"},
}
ROLE_NO_VENUE: dict[str, dict[str, str]] = {
    "first": {"en": "First-author paper published: “{title}”", "ja": "主著論文が掲載されました：「{title}」"},
    "coauthor": {"en": "Co-authored paper published: “{title}”", "ja": "共著論文が掲載されました：「{title}」"},
}
DEFAULT_KINDS = ["journal", "preprint", "book", "award", "grant", "invited_talk"]


def news_kind(rec: dict[str, Any]) -> str | None:
    k = rec["kind"]
    flags = rec.get("flags") or {}
    if k in ("publication", "misc") and is_preprint(rec):
        return "preprint"
    if k == "publication" and flags.get("refereed") and not str(rec.get("subtype", "")).startswith("thesis"):
        return "journal"
    if k == "presentation" and flags.get("invited"):
        return "invited_talk"
    return {"book": "book", "award": "award", "grant": "grant", "dataset": "dataset"}.get(k)


def author_role(rec: dict[str, Any], self_keys: set[str] | frozenset[str]) -> str | None:
    """"first" if the researcher is the first author (in any language's list), "coauthor" if listed
    later, None if the researcher's name is not found (or not known)."""
    if not self_keys:
        return None
    found = False
    for names in ((rec.get("authors") or {}).values()):
        for i, name in enumerate(names or []):
            if normalize.name_key(name) in self_keys:
                if i == 0:
                    return "first"
                found = True
                break
    return "coauthor" if found else None


def _extra(rec: dict[str, Any], kind: str, lang: str) -> str:
    ex = rec.get("extra") or {}
    if kind == "award":
        v = model.text(ex.get("association"), lang)
    elif kind == "grant":
        v = model.text(ex.get("system_name"), lang)
    else:
        v = ""
    if not v:
        return ""
    return f"（{v}）" if lang == "ja" else f" ({v})"


def derive(rec: dict[str, Any], kind: str, langs: list[str], role: str | None = None) -> dict[str, Any] | None:
    date = str(rec.get("date") or "")
    if not date:
        return None
    title: dict[str, str] = {}
    for lang in langs:
        t = model.text(rec.get("title"), lang)
        if not t:
            continue
        venue = model.text(rec.get("venue"), lang)
        templates, no_venue = (ROLE_TEMPLATES[role], ROLE_NO_VENUE[role]) if role else (TEMPLATES[kind], NO_VENUE.get(kind, {}))
        code = lang if lang in templates else "en"
        tpl = templates[code]
        if "{venue}" in tpl and not venue:
            tpl = no_venue[code]
        title[lang] = tpl.format(title=t, venue=venue, extra=_extra(rec, kind, lang))
    if not title:
        return None
    doi = (rec.get("identifiers") or {}).get("doi")
    item = {"id": f"news-{rec['id']}", "kind": "news", "date": date, "title": title,
            "urls": [f"https://doi.org/{doi}"] if doi else [], "about": rec["id"], "derived": True}
    if role:
        item["role"] = role
    return item


def items(records: list[dict[str, Any]], cfg: dict[str, Any], langs: list[str],
          self_keys: set[str] | frozenset[str] = frozenset()) -> list[dict[str, Any]]:
    """Written news and derived items, newest first. `self_keys`: name keys of the researcher."""
    ncfg = {"auto": True, "kinds": DEFAULT_KINDS, "since": "", "exclude": [], "authorship": True,
            **(cfg.get("news") or {})}
    written = [r for r in records if r["kind"] == "news"]
    covered = {rel.get("id") for r in written for rel in r.get("relations") or [] if rel.get("type") == "about"}
    out = [dict(r) for r in written]
    if ncfg.get("auto"):
        kinds = set(ncfg.get("kinds") or [])
        since = str(ncfg.get("since") or "")
        exclude = set(ncfg.get("exclude") or [])
        for r in records:
            k = news_kind(r)
            if not k or k not in kinds or r["id"] in exclude or r["id"] in covered:
                continue
            if since and str(r.get("date") or "") < since:
                continue
            role = author_role(r, self_keys) if k == "journal" and ncfg.get("authorship") else None
            if item := derive(r, k, langs, role):
                out.append(item)
    return sorted(out, key=lambda n: (str(n.get("date") or ""), n["id"]), reverse=True)


def atom(news: list[dict[str, Any]], *, base: str, title: str, author: str, lang: str,
         page_url: str) -> str:
    """Atom 1.0 feed of the news (deterministic: timestamps come from the item dates)."""
    def ts(d: str) -> str:
        d = (d + "-01-01")[:10] if len(d) < 10 else d[:10]
        return f"{d}T00:00:00Z"

    esc = html.escape
    feed_id = f"{base.rstrip('/')}/news.xml"
    updated = ts(str(news[0]["date"])) if news else "1970-01-01T00:00:00Z"
    lines = ['<?xml version="1.0" encoding="utf-8"?>',
             f'<feed xmlns="http://www.w3.org/2005/Atom" xml:lang="{lang}">',
             f"  <title>{esc(title)}</title>", f"  <id>{esc(feed_id)}</id>",
             f'  <link rel="self" href="{esc(feed_id)}"/>', f'  <link rel="alternate" href="{esc(page_url)}"/>',
             f"  <updated>{updated}</updated>", f"  <author><name>{esc(author)}</name></author>"]
    for n in news:
        text = model.text(n.get("title"), lang)
        link = (n.get("urls") or [f"{page_url}#{n['id']}"])[0]
        lines += ["  <entry>", f"    <title>{esc(text)}</title>",
                  f"    <id>{esc(page_url)}#{esc(n['id'])}</id>", f'    <link href="{esc(link)}"/>',
                  f"    <updated>{ts(str(n.get('date') or ''))}</updated>"]
        summary = model.text(n.get("abstract"), lang)
        if summary:
            lines.append(f"    <summary>{esc(summary)}</summary>")
        lines.append("  </entry>")
    lines.append("</feed>")
    return "\n".join(lines) + "\n"
