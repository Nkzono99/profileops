"""researchmap adapter.

Accepted inputs (spec 4, 5.1):
- the personal JSON export / bulk-import format: JSON Lines whose lines look like
  ``{"insert": {"type": "published_papers", "id": "123"}, "merge": {...}}``
  (``merge`` / ``force`` / ``similar_merge`` / ``doc`` payloads are all read);
- rmap.v2 API responses: a researcher document with ``@graph``, an achievement
  list (``{"@type": ..., "items": [...]}``) or a single achievement;
- a directory or .zip containing any of the above (*.json, *.jsonl, *.ndjson).

The Web API needs an approved application for most uses; ``fetch_api`` only tries
public reads and the adapter works fully from exported files without it.
CSV exports are not supported yet (use the JSON export).
"""

from __future__ import annotations

import io
import json
import zipfile
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from ..core import normalize
from ..core.config import today
from .base import Candidate, SourceResult

NAME = "researchmap"

# researchmap achievement type -> (kind, title key, people key)
TYPES: dict[str, tuple[str, str, str | None]] = {
    "published_papers": ("publication", "paper_title", "authors"),
    "misc": ("misc", "paper_title", "authors"),
    "books_etc": ("book", "book_title", "authors"),
    "presentations": ("presentation", "presentation_title", "presenters"),
    "research_projects": ("grant", "research_project_title", "investigators"),
    "awards": ("award", "award_name", "winners"),
    "research_experience": ("experience", "affiliation", None),
    "education": ("education", "affiliation", None),
    "committee_memberships": ("committee", "committee_name", None),
    "teaching_experience": ("teaching", "subject_name", None),
    "association_memberships": ("membership", "academic_society_name", None),
    "works": ("work", "work_title", "creators"),
    "research_data": ("dataset", "research_data_title", "creators"),
    "academic_contribution": ("contribution", "academic_contribution_title", None),
    "social_contribution": ("outreach", "social_contribution_title", None),
    "media_coverage": ("media", "media_coverage_title", None),
    "industrial_property_rights": ("patent", "industrial_property_right_title", "inventors"),
    "others": ("other", "other_title", None),
    "research_interests": ("keyword", "keyword", None),
    "research_areas": ("research_area", "research_field", None),
}

PAPER_SUBTYPES = {
    "scientific_journal": "journal_article",
    "international_conference_proceedings": "conference_paper",
    "research_institution": "bulletin",
    "symposium": "symposium_paper",
    "research_society": "conference_paper",
    "in_book": "book_chapter",
    "master_thesis": "thesis_master",
    "doctoral_thesis": "thesis_doctoral",
    "others": "other",
}
PRESENTATION_SUBTYPES = {
    "oral_presentation": "oral",
    "invited_oral_presentation": "invited",
    "keynote_oral_presentation": "keynote",
    "poster_presentation": "poster",
    "public_symposium": "symposium",
    "nominated_symposium": "symposium",
    "public_discourse": "lecture",
    "media_report": "media",
    "others": "other",
}
DISPLAY = {"disclosed": "public", "researchers_only": "private", "closed": "private"}

PROFILE_TYPES = {"researchers", "researcher", "profile"}


# --------------------------------------------------------------------------- parsing
def _iter_json_docs(text: str) -> Iterable[Any]:
    text = text.lstrip("﻿").strip()
    if not text:
        return
    try:
        yield json.loads(text)
        return
    except json.JSONDecodeError:
        pass
    for n, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            yield json.loads(line)
        except json.JSONDecodeError as e:
            raise ValueError(f"line {n}: invalid JSON ({e.msg})") from e


class EncryptedZipError(ValueError):
    pass


def _iter_inputs(path: Path, password: str | None = None) -> Iterable[tuple[str, str]]:
    exts = (".json", ".jsonl", ".ndjson", ".txt")
    if path.is_dir():
        for p in sorted(path.rglob("*")):
            if p.suffix.lower() in exts and p.is_file():
                yield str(p), p.read_text(encoding="utf-8-sig")
    elif path.suffix.lower() == ".zip":
        with zipfile.ZipFile(path) as z:
            for name in sorted(z.namelist()):
                if not name.lower().endswith(exts):
                    continue
                encrypted = bool(z.getinfo(name).flag_bits & 0x1)
                if encrypted and not password:
                    raise EncryptedZipError(
                        f"{path.name} is password protected (researchmap export password). "
                        "Pass --zip-password, or extract the .jsonl and import that file.")
                try:
                    raw = z.read(name, pwd=password.encode("utf-8") if password else None)
                except RuntimeError as e:
                    raise EncryptedZipError(f"{path.name}: wrong zip password ({e})") from e
                except NotImplementedError as e:
                    raise EncryptedZipError(
                        f"{path.name}: unsupported zip encryption ({e}); extract it with an archiver "
                        "and import the .jsonl") from e
                yield name, io.TextIOWrapper(io.BytesIO(raw), encoding="utf-8-sig").read()
    else:
        yield str(path), path.read_text(encoding="utf-8-sig")


def _entries(doc: Any) -> Iterable[tuple[str | None, str | None, dict[str, Any]]]:
    """Yield (type, id, payload) from any supported document shape."""
    if isinstance(doc, list):
        for d in doc:
            yield from _entries(d)
        return
    if not isinstance(doc, dict):
        return
    for action in ("insert", "update"):
        if action in doc and isinstance(doc[action], dict):
            head = doc[action]
            payload = doc.get("merge") or doc.get("force") or doc.get("similar_merge") or doc.get("doc") or {}
            yield head.get("type"), head.get("id"), payload
            return
    if "delete" in doc:
        return
    if "@graph" in doc:
        prof = {k: v for k, v in doc.items() if k != "@graph"}
        yield "researchers", None, prof
        for d in doc["@graph"]:
            yield from _entries(d)
        return
    if "items" in doc and isinstance(doc["items"], list):
        t = str(doc.get("@type") or "").strip() or None
        for item in doc["items"]:
            it = str(item.get("@type") or t or "").strip() or None
            yield it, item.get("rm:id"), item
        return
    t = str(doc.get("@type") or "").strip() or None
    if t or "rm:id" in doc:
        yield t, doc.get("rm:id"), doc


# --------------------------------------------------------------------------- mapping
def _bi(v: Any) -> dict[str, str] | None:
    if v is None:
        return None
    if isinstance(v, str):
        return {"en": normalize.clean_text(v)} if v.strip() else None
    if isinstance(v, dict):
        out = {}
        for lang in ("en", "ja"):
            s = normalize.clean_text(v.get(lang))
            if s:
                out[lang] = s
        return out or None
    return None


def _people(v: Any) -> dict[str, list[str]] | None:
    if not isinstance(v, dict):
        return None
    out = {}
    for lang in ("en", "ja"):
        names = [normalize.clean_text(p.get("name") if isinstance(p, dict) else p) for p in v.get(lang) or []]
        names = [n for n in names if n]
        if names:
            out[lang] = names
    return out or None


def _first(v: Any) -> Any:
    if isinstance(v, list):
        return v[0] if v else None
    return v


def _urls(item: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for s in item.get("see_also") or []:
        u = s.get("@id") if isinstance(s, dict) else None
        label = (s.get("label") or "") if isinstance(s, dict) else ""
        if u and u.startswith("http") and not label.startswith("rm:") and "api.researchmap.jp" not in u:
            out.append(u.strip())
    for u in item.get("related_url") or []:
        if isinstance(u, str) and u.strip().startswith("http"):
            out.append(u.strip())
    seen: list[str] = []
    for u in out:
        if u not in seen:
            seen.append(u)
    return seen


def _identifiers(rtype: str, rid: str | None, item: dict[str, Any]) -> dict[str, Any]:
    ids = item.get("identifiers") or {}
    out: dict[str, Any] = {}
    if d := normalize.doi(ids.get("doi")):
        out["doi"] = d
    else:
        for s in item.get("see_also") or []:
            if isinstance(s, dict) and s.get("label") == "doi" and (d := normalize.doi(s.get("@id"))):
                out["doi"] = d
                break
    if a := normalize.arxiv(ids.get("arxiv_id")):
        out["arxiv"] = a
    if i := normalize.isbn(ids.get("isbn")):
        out["isbn"] = i
    if g := normalize.grant_number(ids.get("grant_number") or ids.get("national_grant_number")):
        out["grant_number"] = g
    for src, dst in (("openalex_id", "openalex"), ("orcid_put_cd", "orcid_put_code"),
                     ("scopus_id", "scopus"), ("wos_id", "wos"), ("j_global_id", "j_global"),
                     ("cinii_cr_id", "cinii"), ("pm_id", "pmid"), ("bibcode", "bibcode")):
        v = _first(ids.get(src))
        if v:
            out[dst] = str(v).strip()
    if rid:
        out["researchmap"] = f"{rtype}/{rid}"
    return out


def _status(kind: str, date: str | None, end: str | None) -> str | None:
    if kind in ("publication", "misc", "book"):
        return "published"
    if kind == "presentation":
        d = end or date
        return "planned" if d and d > today() else "done"
    if kind == "grant":
        if end and end[:7] < today()[:7]:
            return "completed"
        return "active"
    return None


def map_item(rtype: str, rid: str | None, item: dict[str, Any]) -> Candidate | None:
    rtype = rtype.strip()
    if rtype not in TYPES:
        return None
    kind, title_key, people_key = TYPES[rtype]
    data: dict[str, Any] = {}
    title = _bi(item.get(title_key))
    if kind == "keyword":
        title = _bi(item.get("keyword"))
    elif kind == "research_area":
        title = _bi(item.get("research_field")) or _bi(item.get("discipline"))
    elif kind in ("experience", "education"):
        title = _bi(item.get("affiliation"))
    data["title"] = title
    if people_key:
        data["authors"] = _people(item.get(people_key))

    date = normalize.date(item.get("publication_date") or item.get("award_date")
                          or item.get("from_date") or item.get("from_event_date")
                          or item.get("posted_date") or item.get("application_date"))
    end = normalize.date(item.get("to_date") or item.get("to_event_date"))
    if end == "9999" or (end or "").startswith("9999"):
        end = None
    data["date"] = date
    data["end_date"] = end
    data["status"] = _status(kind, date, end)

    venue = None
    if kind in ("publication", "misc"):
        venue = _bi(item.get("publication_name"))
    elif kind in ("presentation", "outreach", "media"):
        venue = _bi(item.get("event")) or _bi(item.get("promoter"))
    elif kind == "award":
        venue = _bi(item.get("association"))
    elif kind == "committee":
        venue = _bi(item.get("association"))
    elif kind == "grant":
        venue = _bi(item.get("offer_organization"))
    elif kind == "teaching":
        venue = _bi(item.get("institution_name"))
    elif kind == "contribution":
        venue = _bi(item.get("promoter"))
    data["venue"] = venue
    data["publisher"] = _bi(item.get("publisher"))
    data["volume"] = normalize.clean_text(item.get("volume")) or None
    data["issue"] = normalize.clean_text(item.get("number")) or None
    data["pages"] = normalize.pages(item.get("starting_page"), item.get("ending_page"))
    data["location"] = _bi(item.get("location"))
    data["abstract"] = _bi(item.get("description"))
    data["identifiers"] = _identifiers(rtype, rid, item)
    data["urls"] = _urls(item)

    flags: dict[str, Any] = {}
    for src, dst in (("referee", "refereed"), ("invited", "invited"),
                     ("is_international_journal", "international"),
                     ("is_international_presentation", "international"),
                     ("is_international_collaboration", "international_collaboration"),
                     ("rm:is_open_access", "open_access"), ("major_achievement", "major")):
        if isinstance(item.get(src), bool) and item.get(src):
            flags[dst] = True
    data["flags"] = flags
    data["roles"] = [r for r in item.get("published_paper_owner_roles") or [] if isinstance(r, str)]

    subtype = None
    extra: dict[str, Any] = {}
    if rtype == "published_papers":
        subtype = PAPER_SUBTYPES.get(item.get("published_paper_type") or "")
    elif rtype == "misc":
        subtype = item.get("misc_type")
    elif rtype == "books_etc":
        subtype = item.get("book_type")
        extra["book_owner_role"] = item.get("book_owner_role")
    elif rtype == "presentations":
        subtype = PRESENTATION_SUBTYPES.get(item.get("presentation_type") or "")
        extra["presentation_type"] = item.get("presentation_type")
        if subtype in ("invited", "keynote"):
            flags["invited"] = True
    elif rtype == "research_projects":
        extra["system_name"] = _bi(item.get("system_name"))
        extra["category"] = _bi(item.get("category"))
        extra["institution"] = _bi(item.get("institution_name"))
        extra["offer_organization"] = _bi(item.get("offer_organization"))
        extra["role"] = item.get("research_project_owner_role")
        extra["fund_type"] = item.get("fund_type")
        amt = item.get("overall_grant_amount") or {}
        if isinstance(amt, dict) and amt.get("total_cost"):
            extra["amount_total"] = str(amt.get("total_cost"))
    elif rtype in ("research_experience", "education"):
        extra["section"] = _bi(item.get("section"))
        extra["job"] = _bi(item.get("job"))
        extra["department"] = _bi(item.get("department"))
        extra["course"] = _bi(item.get("cource") or item.get("course"))
    elif rtype == "committee_memberships":
        extra["association"] = _bi(item.get("association"))
        extra["committee_type"] = item.get("committee_type")
    elif rtype == "awards":
        extra["award_title"] = _bi(item.get("award_title"))
        extra["award_type"] = item.get("award_type")
    elif rtype == "academic_contribution":
        subtype = item.get("academic_contribution_type")
    elif rtype == "industrial_property_rights":
        subtype = item.get("industrial_property_right_type")
        extra["application_number"] = item.get("application_number")
    data["subtype"] = subtype
    data["extra"] = extra

    display = item.get("display")
    data["visibility"] = DISPLAY.get(display, "public" if display is None else "private")

    if not data.get("title"):
        return None
    ref = f"{rtype}/{rid}" if rid else f"{rtype}/~{normalize.title_key(normalize.nfkc(str(title)))[:40]}"
    evidence = {"researchmap_type": rtype}
    if rid:
        evidence["researchmap_id"] = str(rid)
    return Candidate(NAME, ref, kind, data, evidence=evidence)


def map_profile(p: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    fam, giv = p.get("family_name") or {}, p.get("given_name") or {}
    name = {}
    if fam.get("en") or giv.get("en"):
        name["en"] = normalize.clean_text(f"{giv.get('en', '')} {fam.get('en', '')}")
    if fam.get("ja") or giv.get("ja"):
        name["ja"] = normalize.clean_text(f"{fam.get('ja', '')} {giv.get('ja', '')}")
    out["name"] = name
    if fam.get("ja-Kana") or giv.get("ja-Kana"):
        out["name_kana"] = normalize.clean_text(f"{fam.get('ja-Kana', '')} {giv.get('ja-Kana', '')}")
    affs = []
    for a in p.get("affiliations") or []:
        if a.get("display_affiliation") == "closed":
            continue
        affs.append({k: v for k, v in {
            "organization": _bi(a.get("affiliation")),
            "section": _bi(a.get("section")),
            "job": _bi(a.get("job")),
        }.items() if v})
    out["affiliations"] = affs
    degs = []
    for d in p.get("degrees") or []:
        if d.get("display_degree") == "closed":
            continue
        degs.append({k: v for k, v in {
            "degree": _bi(d.get("degree")),
            "institution": _bi(d.get("degree_institution")),
            "date": normalize.date(d.get("degree_date")),
        }.items() if v})
    out["degrees"] = degs
    if p.get("display_profile") != "closed":
        out["bio"] = _bi(p.get("profile"))
    ids = p.get("identifiers") or {}
    out["identifiers"] = {k: v for k, v in {
        "orcid": normalize.orcid(_first(ids.get("orc_id"))),
        "researcher_id": _first(ids.get("researcher_id")),
        "erad": None,  # e-Rad id is never published
        "researchmap": p.get("permalink"),
    }.items() if v}
    links = []
    if p.get("display_url") != "closed":
        for s in p.get("see_also") or []:
            if isinstance(s, dict) and str(s.get("@id", "")).startswith("http"):
                links.append({"label": s.get("label") or "url", "url": s["@id"]})
    out["links"] = links
    return out


# --------------------------------------------------------------------------- entry points
def parse(path: Path, password: str | None = None) -> SourceResult:
    result = SourceResult(NAME, complete=False)
    seen: set[str] = set()
    for name, text in _iter_inputs(path, password):
        try:
            docs = list(_iter_json_docs(text))
        except ValueError as e:
            result.warnings.append(f"{name}: {e}")
            continue
        for doc in docs:
            for rtype, rid, payload in _entries(doc):
                if not rtype:
                    continue
                rtype = rtype.strip()
                if rtype in PROFILE_TYPES:
                    result.profile = map_profile(payload)
                    continue
                if rtype not in TYPES:
                    result.warnings.append(f"{name}: unsupported researchmap type {rtype!r} (skipped)")
                    continue
                cand = map_item(rtype, str(rid) if rid is not None else None, payload)
                if cand is None:
                    result.warnings.append(f"{name}: {rtype} {rid}: no title (skipped)")
                    continue
                if cand.ref in seen:
                    continue
                seen.add(cand.ref)
                result.candidates.append(cand)
                result.kinds.add(cand.kind)
    # Deduplicate warnings while keeping order.
    result.warnings = list(dict.fromkeys(result.warnings))
    return result


def fetch_api(permalink: str, http) -> SourceResult:
    """Read public achievements through the rmap.v2 API (may require an approved client)."""
    result = SourceResult(NAME, complete=True)
    base = f"https://api.researchmap.jp/{permalink}"
    prof = http.get_json(f"{base}/profile")
    if isinstance(prof, dict):
        result.profile = map_profile(prof)
    for rtype in TYPES:
        start = 1
        while True:
            doc = http.get_json(f"{base}/{rtype}?limit=1000&start={start}")
            items = (doc or {}).get("items") or []
            for item in items:
                cand = map_item(rtype, item.get("rm:id"), item)
                if cand:
                    result.candidates.append(cand)
            result.kinds.add(TYPES[rtype][0])
            if not (doc or {}).get("_links", {}).get("next") or not items:
                break
            start += len(items)
    return result
