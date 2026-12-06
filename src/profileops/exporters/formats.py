"""BibTeX / CSV / JSON exports and researchmap import files, all from the public dataset."""

from __future__ import annotations

import csv
import io
import json
import re
import unicodedata
from typing import Any

from ..core import model

BIB_TYPES = {
    "journal_article": "article",
    "conference_paper": "inproceedings",
    "symposium_paper": "inproceedings",
    "book_chapter": "incollection",
    "thesis_doctoral": "phdthesis",
    "thesis_master": "mastersthesis",
    "preprint": "misc",
}
BIB_KINDS = ("publication", "misc", "book")


def _bib_escape(s: str) -> str:
    s = s.replace("\\", "\x00")
    for ch in "&%$#_{}":
        s = s.replace(ch, "\\" + ch)
    return s.replace("\x00", "\\textbackslash{}")


def _ascii(s: str) -> str:
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()


def bib_key(rec: dict[str, Any], used: set[str]) -> str:
    authors = model.authors_list(rec, "en")
    last = re.sub(r"[^A-Za-z]", "", _ascii(authors[0].split()[-1])) if authors else ""
    y = str(model.year(rec) or "nd")
    words = re.findall(r"[A-Za-z]+", _ascii(model.text(rec.get("title"), "en")))
    stop = {"a", "an", "the", "of", "on", "in", "for", "and", "to", "with"}
    first = next((w for w in words if w.lower() not in stop), "")
    base = (last.lower() or rec["id"].split("-")[0]) + y + first.lower()
    key = base or rec["id"]
    n = 0
    while key in used:
        n += 1
        key = f"{base}{chr(ord('a') + n)}" if n < 26 else f"{base}{n}"
    used.add(key)
    return key


def to_bibtex(dataset: dict[str, Any], lang: str = "en") -> str:
    out = []
    used: set[str] = set()
    for rec in dataset["records"]:
        if rec["kind"] not in BIB_KINDS:
            continue
        if rec["kind"] == "book":
            etype = "book"
        else:
            etype = BIB_TYPES.get(rec.get("subtype") or "", "article" if rec["kind"] == "publication" else "misc")
        fields: list[tuple[str, str]] = []
        fields.append(("title", model.text(rec.get("title"), lang)))
        authors = model.authors_list(rec, lang)
        if authors:
            fields.append(("author", " and ".join(authors)))
        venue = model.text(rec.get("venue"), lang)
        if venue:
            fields.append({"article": ("journal", venue), "inproceedings": ("booktitle", venue),
                           "incollection": ("booktitle", venue)}.get(etype, ("howpublished", venue)))
        if rec.get("date"):
            fields.append(("year", str(rec["date"])[:4]))
            if len(str(rec["date"])) >= 7:
                fields.append(("month", str(int(str(rec["date"])[5:7]))))
        for f, b in (("volume", "volume"), ("issue", "number"), ("pages", "pages")):
            if rec.get(f):
                fields.append((b, str(rec[f]).replace("-", "--") if f == "pages" else str(rec[f])))
        pub = model.text(rec.get("publisher"), lang)
        if pub:
            fields.append(("publisher", pub))
        ids = rec.get("identifiers") or {}
        if ids.get("doi"):
            fields.append(("doi", ids["doi"]))
        if ids.get("arxiv"):
            fields.append(("eprint", ids["arxiv"]))
            fields.append(("archiveprefix", "arXiv"))
        if ids.get("isbn"):
            fields.append(("isbn", ids["isbn"]))
        if rec.get("status") == "accepted":
            fields.append(("note", "in press"))
        body = ",\n".join(f"  {k} = {{{_bib_escape(v)}}}" for k, v in fields if v)
        out.append(f"@{etype}{{{bib_key(rec, used)},\n{body}\n}}\n")
    return "\n".join(out)


CSV_COLUMNS = ["id", "kind", "subtype", "status", "date", "title_en", "title_ja", "authors_en",
               "authors_ja", "venue_en", "venue_ja", "volume", "issue", "pages", "doi", "arxiv",
               "refereed", "invited", "url"]


def to_csv(dataset: dict[str, Any]) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=CSV_COLUMNS, lineterminator="\n")
    w.writeheader()
    for rec in dataset["records"]:
        if rec["kind"] in ("theme", "news"):
            continue
        a = rec.get("authors") or {}
        w.writerow({
            "id": rec["id"], "kind": rec["kind"], "subtype": rec.get("subtype", ""),
            "status": rec.get("status", ""), "date": rec.get("date", ""),
            "title_en": (rec.get("title") or {}).get("en", ""), "title_ja": (rec.get("title") or {}).get("ja", ""),
            "authors_en": "; ".join(a.get("en", [])), "authors_ja": "; ".join(a.get("ja", [])),
            "venue_en": (rec.get("venue") or {}).get("en", ""), "venue_ja": (rec.get("venue") or {}).get("ja", ""),
            "volume": rec.get("volume", ""), "issue": rec.get("issue", ""), "pages": rec.get("pages", ""),
            "doi": (rec.get("identifiers") or {}).get("doi", ""),
            "arxiv": (rec.get("identifiers") or {}).get("arxiv", ""),
            "refereed": "1" if (rec.get("flags") or {}).get("refereed") else "",
            "invited": "1" if (rec.get("flags") or {}).get("invited") else "",
            "url": (rec.get("urls") or [""])[0],
        })
    return buf.getvalue()


def to_json(dataset: dict[str, Any]) -> str:
    return json.dumps(dataset, ensure_ascii=False, indent=2) + "\n"


# --------------------------------------------------------------------------- researchmap import
RM_PAPER_TYPES = {
    "journal_article": "scientific_journal", "conference_paper": "international_conference_proceedings",
    "bulletin": "research_institution", "symposium_paper": "symposium", "book_chapter": "in_book",
    "thesis_master": "master_thesis", "thesis_doctoral": "doctoral_thesis",
}
RM_PRESENTATION_TYPES = {
    "oral": "oral_presentation", "invited": "invited_oral_presentation",
    "keynote": "keynote_oral_presentation", "poster": "poster_presentation",
    "symposium": "public_symposium", "lecture": "public_discourse",
}


def _rm_people(rec: dict[str, Any]) -> dict[str, list[dict[str, str]]]:
    a = rec.get("authors") or {}
    return {lang: [{"name": n} for n in names] for lang, names in a.items() if names}


def _rm_pages(rec: dict[str, Any]) -> dict[str, str]:
    p = str(rec.get("pages") or "")
    if not p:
        return {}
    if "-" in p:
        s, e = p.split("-", 1)
        return {"starting_page": s, "ending_page": e}
    return {"starting_page": p}


def researchmap_import_lines(dataset: dict[str, Any], records_with_rm: set[str]) -> list[str]:
    """JSON Lines for researchmap's import screen: public records researchmap does not have yet.

    Uses ``similar_merge`` with ``priority: similar_data`` so researchmap keeps its own
    values when it already holds a similar item (no unintended overwrite, spec 5.3).
    """
    lines = []
    for rec in dataset["records"]:
        if rec["id"] in records_with_rm:
            continue
        kind = rec["kind"]
        ids = rec.get("identifiers") or {}
        body: dict[str, Any]
        if kind in ("publication", "misc"):
            rtype = "published_papers" if kind == "publication" and rec.get("subtype") != "preprint" else "misc"
            body = {"paper_title": rec.get("title"), "authors": _rm_people(rec),
                    "publication_name": rec.get("venue"), "publication_date": rec.get("date"),
                    "volume": rec.get("volume"), "number": rec.get("issue"), **_rm_pages(rec)}
            if rtype == "published_papers":
                body["referee"] = bool((rec.get("flags") or {}).get("refereed"))
                if rec.get("subtype") in RM_PAPER_TYPES:
                    body["published_paper_type"] = RM_PAPER_TYPES[rec["subtype"]]
            if ids.get("doi") or ids.get("arxiv"):
                body["identifiers"] = {k: [v] for k, v in
                                       (("doi", ids.get("doi")), ("arxiv_id", ids.get("arxiv"))) if v}
        elif kind == "presentation":
            rtype = "presentations"
            body = {"presentation_title": rec.get("title"), "presenters": _rm_people(rec),
                    "event": rec.get("venue"), "publication_date": rec.get("date"),
                    "invited": bool((rec.get("flags") or {}).get("invited"))}
            if rec.get("subtype") in RM_PRESENTATION_TYPES:
                body["presentation_type"] = RM_PRESENTATION_TYPES[rec["subtype"]]
        elif kind == "book":
            rtype = "books_etc"
            body = {"book_title": rec.get("title"), "authors": _rm_people(rec),
                    "publisher": rec.get("publisher"), "publication_date": rec.get("date")}
            if ids.get("isbn"):
                body["identifiers"] = {"isbn": [ids["isbn"]]}
        elif kind == "software":
            rtype = "works"
            body = {"work_title": rec.get("title"), "work_type": "software",
                    "from_date": rec.get("date"), "description": rec.get("abstract"),
                    "see_also": [{"@id": u, "label": "url"} for u in rec.get("urls") or []]}
        else:
            continue
        body = {k: v for k, v in body.items() if not model.is_empty(v)}
        body["display"] = "disclosed"
        line = {"insert": {"type": rtype}, "similar_merge": body, "priority": "similar_data"}
        lines.append(json.dumps(line, ensure_ascii=False, separators=(",", ":")))
    return lines
