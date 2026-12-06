"""ORCID (Public API), Crossref and OpenAlex adapters (spec 4, phase 3).

All three are read-only. Works are selected by the researcher's ORCID iD, so a
work returned here is matched to the researcher by identifier (spec 8: "本人IDで
確実に照合された公開論文"). Crossref can also enrich existing DOIs.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any
from urllib.parse import quote

from ..core import normalize
from ..core.config import now_iso
from .base import Candidate, SourceResult

ORCID_TYPES = {
    "journal-article": ("publication", "journal_article"),
    "conference-paper": ("publication", "conference_paper"),
    "preprint": ("publication", "preprint"),
    "book": ("book", None),
    "book-chapter": ("publication", "book_chapter"),
    "dissertation-thesis": ("publication", "thesis_doctoral"),
    "data-set": ("dataset", None),
    "software": ("software", None),
    "conference-abstract": ("misc", "conference_abstract"),
    "conference-poster": ("misc", "conference_abstract"),
    "review": ("misc", "review"),
    "report": ("misc", "report"),
}
CROSSREF_TYPES = {
    "journal-article": ("publication", "journal_article"),
    "proceedings-article": ("publication", "conference_paper"),
    "posted-content": ("publication", "preprint"),
    "book": ("book", None),
    "monograph": ("book", None),
    "edited-book": ("book", None),
    "book-chapter": ("publication", "book_chapter"),
    "dataset": ("dataset", None),
    "dissertation": ("publication", "thesis_doctoral"),
    "report": ("misc", "report"),
}
OPENALEX_TYPES = {
    "article": ("publication", "journal_article"),
    "preprint": ("publication", "preprint"),
    "book": ("book", None),
    "book-chapter": ("publication", "book_chapter"),
    "dataset": ("dataset", None),
    "dissertation": ("publication", "thesis_doctoral"),
    "review": ("publication", "review"),
    "letter": ("publication", "journal_article"),
    "report": ("misc", "report"),
}


def _v(d: Any, *keys: str) -> Any:
    for k in keys:
        if not isinstance(d, dict):
            return None
        d = d.get(k)
    return d


def _en(s: Any) -> dict[str, str] | None:
    s = normalize.clean_text(s)
    return {"en": s} if s else None


# --------------------------------------------------------------------------- ORCID
def orcid_works(orcid_id: str, http) -> SourceResult:
    oid = normalize.orcid(orcid_id)
    if not oid:
        raise ValueError(f"invalid ORCID iD: {orcid_id!r}")
    doc = http.get_json(f"https://pub.orcid.org/v3.0/{oid}/works")
    result = SourceResult("orcid", complete=False)
    for group in (doc or {}).get("group") or []:
        summaries = group.get("work-summary") or []
        if not summaries:
            continue
        w = sorted(summaries, key=lambda s: -int(s.get("display-index") or 0))[0]
        cand = map_orcid_work(w)
        if cand:
            result.candidates.append(cand)
            result.kinds.add(cand.kind)
    return result


# Copernicus meeting abstracts (EGU, EPSC, EMS, ...) are registered as "posted content"
# and appear as preprints in ORCID / Crossref / OpenAlex. They are conference abstracts.
MEETING_ABSTRACT_DOI = re.compile(r"^10\.5194/(egusphere-)?(egu|epsc|ems|icg|iahs)\d", re.I)


def _meeting_abstract(cand: Candidate) -> Candidate:
    d = (cand.data.get("identifiers") or {}).get("doi") or ""
    if MEETING_ABSTRACT_DOI.match(d):
        cand.kind = "misc"
        cand.data["subtype"] = "conference_abstract"
    return cand


def map_orcid_work(w: dict[str, Any]) -> Candidate | None:
    kind, subtype = ORCID_TYPES.get(w.get("type") or "", ("misc", None))
    title = _en(_v(w, "title", "title", "value"))
    if not title:
        return None
    ids: dict[str, Any] = {}
    for e in _v(w, "external-ids", "external-id") or []:
        if e.get("external-id-relationship") not in (None, "self"):
            continue
        t, val = e.get("external-id-type"), e.get("external-id-value")
        if t == "doi" and (d := normalize.doi(val)):
            ids.setdefault("doi", d)
        elif t == "arxiv" and (a := normalize.arxiv(val)):
            ids.setdefault("arxiv", a)
        elif t == "isbn" and (i := normalize.isbn(val)):
            ids.setdefault("isbn", i)
    put = w.get("put-code")
    if put is not None:
        ids["orcid_put_code"] = str(put)
    pd = w.get("publication-date") or {}
    date = normalize.date("-".join(str(_v(pd, k, "value")) for k in ("year", "month", "day")
                                   if _v(pd, k, "value")))
    data = {
        "subtype": subtype,
        "status": "published" if kind in ("publication", "misc", "book") else None,
        "title": title,
        "date": date,
        "venue": _en(_v(w, "journal-title", "value")),
        "identifiers": ids,
        "urls": [u] if (u := _v(w, "url", "value")) else [],
    }
    ref = f"doi:{ids['doi']}" if "doi" in ids else f"put:{put}"
    return _meeting_abstract(Candidate("orcid", ref, kind, data, evidence={"orcid_put_code": put}))


# --------------------------------------------------------------------------- Crossref
def _crossref_authors(item: dict[str, Any]) -> list[str]:
    out = []
    for a in item.get("author") or []:
        name = normalize.clean_text(f"{a.get('given', '')} {a.get('family', '')}") or a.get("name")
        if name:
            out.append(name)
    return out


def map_crossref(item: dict[str, Any]) -> Candidate | None:
    d = normalize.doi(item.get("DOI"))
    if not d:
        return None
    kind, subtype = CROSSREF_TYPES.get(item.get("type") or "", ("misc", None))
    title = _en((item.get("title") or [None])[0])
    if not title:
        return None
    parts = (_v(item, "published-print", "date-parts") or _v(item, "published-online", "date-parts")
             or _v(item, "issued", "date-parts") or [[None]])[0]
    authors = _crossref_authors(item)
    data = {
        "subtype": subtype,
        "status": "published",
        "title": title,
        "authors": {"en": authors} if authors else None,
        "date": normalize.date(parts) if parts and parts[0] else None,
        "venue": _en((item.get("container-title") or [None])[0]),
        "publisher": _en(item.get("publisher")),
        "volume": item.get("volume"),
        "issue": item.get("issue"),
        "pages": item.get("page") or item.get("article-number"),
        "identifiers": {"doi": d},
    }
    return _meeting_abstract(Candidate("crossref", f"doi:{d}", kind, data))


def crossref_by_orcid(orcid_id: str, http) -> list[Candidate]:
    oid = normalize.orcid(orcid_id)
    if not oid:
        raise ValueError(f"invalid ORCID iD: {orcid_id!r}")
    out: list[Candidate] = []
    cursor = "*"
    while True:
        doc = http.get_json(f"https://api.crossref.org/works?filter=orcid:{oid}&rows=200&cursor={quote(cursor)}")
        msg = (doc or {}).get("message") or {}
        items = msg.get("items") or []
        out.extend(c for c in (map_crossref(i) for i in items) if c)
        cursor = msg.get("next-cursor")
        if not items or not cursor:
            break
    return out


def crossref_dois(dois: Iterable[str], http, limit: int = 50) -> list[Candidate]:
    out = []
    for d in list(dois)[:limit]:
        try:
            doc = http.get_json(f"https://api.crossref.org/works/{quote(d, safe='/')}")
        except Exception:  # noqa: BLE001 - one bad DOI must not stop the run
            continue
        c = map_crossref((doc or {}).get("message") or {})
        if c:
            out.append(c)
    return out


# --------------------------------------------------------------------------- OpenAlex
def _openalex_date(w: dict[str, Any]) -> str | None:
    """OpenAlex writes Jan 1 when only the year is known: keep just the year then."""
    d = normalize.date(w.get("publication_date"))
    if d and d.endswith("-01-01"):
        return d[:4]
    return d or (str(w["publication_year"]) if w.get("publication_year") else None)


def map_openalex(w: dict[str, Any]) -> Candidate | None:
    kind, subtype = OPENALEX_TYPES.get(w.get("type") or "", ("misc", None))
    title = _en(w.get("display_name") or w.get("title"))
    if not title:
        return None
    ids: dict[str, Any] = {}
    if d := normalize.doi(w.get("doi")):
        ids["doi"] = d
    oa = str(w.get("id") or "").rsplit("/", 1)[-1]
    if oa:
        ids["openalex"] = oa
    loc = w.get("primary_location") or {}
    b = w.get("biblio") or {}
    authors = [normalize.clean_text(_v(a, "author", "display_name"))
               for a in w.get("authorships") or [] if _v(a, "author", "display_name")]
    data = {
        "subtype": subtype,
        "status": "published",
        "title": title,
        "authors": {"en": authors} if authors else None,
        "date": _openalex_date(w),
        "venue": _en(_v(loc, "source", "display_name")),
        "volume": b.get("volume"),
        "issue": b.get("issue"),
        "pages": normalize.pages(b.get("first_page"), b.get("last_page")),
        "identifiers": ids,
        "flags": {"open_access": True} if _v(w, "open_access", "is_oa") else None,
    }
    ref = f"doi:{ids['doi']}" if "doi" in ids else f"openalex:{oa}"
    return _meeting_abstract(Candidate("openalex", ref, kind, data))


def openalex_works(orcid_id: str, http, with_metrics: bool = True) -> SourceResult:
    oid = normalize.orcid(orcid_id)
    if not oid:
        raise ValueError(f"invalid ORCID iD: {orcid_id!r}")
    result = SourceResult("openalex", complete=False)
    cursor = "*"
    citations: dict[str, int] = {}
    while cursor:
        doc = http.get_json(
            f"https://api.openalex.org/works?filter=author.orcid:{oid}&per-page=200&cursor={quote(cursor)}")
        items = (doc or {}).get("results") or []
        for w in items:
            c = map_openalex(w)
            if c:
                result.candidates.append(c)
                result.kinds.add(c.kind)
                if "doi" in c.data["identifiers"] and w.get("cited_by_count") is not None:
                    citations[c.data["identifiers"]["doi"]] = int(w["cited_by_count"])
        cursor = _v(doc, "meta", "next_cursor") if items else None
    if with_metrics:
        a = http.get_json(f"https://api.openalex.org/authors/orcid:{oid}") or {}
        stats = a.get("summary_stats") or {}
        result.metrics = {
            "source": "openalex",
            "fetched_at": now_iso(),
            "works_count": a.get("works_count"),
            "cited_by_count": a.get("cited_by_count"),
            "h_index": stats.get("h_index"),
            "i10_index": stats.get("i10_index"),
            "citations_by_doi": dict(sorted(citations.items())),
        }
    return result
