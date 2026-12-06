"""Record data model.

Records are plain dicts (YAML-friendly). This module defines the vocabulary,
the canonical field order used for serialization, and small helpers.

A record looks like::

    id: pub-2023-surface-charging-3f9a
    kind: publication
    subtype: journal_article
    status: published
    title: {en: ..., ja: ...}
    authors: {en: [..], ja: [..]}
    date: 2023-05
    venue: {en: ..., ja: ...}
    identifiers: {doi: ..., researchmap: published_papers/123}
    flags: {refereed: true}
    visibility: public
    verification: verified
    locked: [title]
    origin: {title: researchmap, venue: crossref}
    sources: [{source: researchmap, ref: published_papers/123}]
"""

from __future__ import annotations

import copy
from typing import Any

Record = dict[str, Any]

KINDS: dict[str, str] = {
    "publication": "pub",
    "misc": "misc",
    "book": "book",
    "presentation": "pres",
    "grant": "grant",
    "award": "award",
    "experience": "exp",
    "education": "edu",
    "committee": "comm",
    "teaching": "teach",
    "membership": "memb",
    "work": "work",
    "dataset": "data",
    "software": "sw",
    "contribution": "contrib",
    "outreach": "outreach",
    "media": "media",
    "patent": "patent",
    "keyword": "kw",
    "research_area": "area",
    "theme": "theme",
    "news": "news",
    "other": "other",
}

STATUSES: dict[str, list[str]] = {
    # manuscript lifecycle (spec 3: submitted / accepted / published are distinct)
    "publication": ["in_preparation", "submitted", "accepted", "published"],
    "misc": ["in_preparation", "submitted", "accepted", "published"],
    "book": ["in_preparation", "accepted", "published"],
    # scheduled vs. done (an acceptance notice is not a talk given)
    "presentation": ["planned", "done", "cancelled"],
    "grant": ["applied", "awarded", "active", "completed"],
}

VISIBILITIES = ("public", "private")
VERIFICATIONS = ("verified", "unverified")

# Fields that carry {en, ja} values.
BILINGUAL_FIELDS = ("title", "venue", "publisher", "location", "abstract")
# Fields that are dicts merged key-by-key.
MAP_FIELDS = ("identifiers", "flags", "extra")
# Scalar fields.
SCALAR_FIELDS = ("subtype", "status", "date", "end_date", "volume", "issue", "pages")
# List fields compared as a whole.
LIST_FIELDS = ("urls", "roles")

# Data fields that sources may provide (and that merge/diff operate on).
DATA_FIELDS = (
    "subtype",
    "status",
    "title",
    "authors",
    "date",
    "end_date",
    "venue",
    "publisher",
    "volume",
    "issue",
    "pages",
    "location",
    "identifiers",
    "urls",
    "flags",
    "roles",
    "abstract",
    "extra",
    "visibility",
)

FIELD_ORDER = (
    "id",
    "kind",
    *DATA_FIELDS[:-1],
    "relations",
    "visibility",
    "verification",
    "locked",
    "origin",
    "sources",
    "notes",
    "created_at",
    "updated_at",
)

PROFILE_ORDER = (
    "name",
    "name_kana",
    "affiliations",
    "degrees",
    "research_fields",
    "bio",
    "lead",
    "identifiers",
    "contact",
    "links",
    "image",
    "visibility",
    "locked",
    "origin",
    "updated_at",
)


def is_empty(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return value.strip() == ""
    if isinstance(value, (list, tuple, set)):
        return len(value) == 0 or all(is_empty(v) for v in value)
    if isinstance(value, dict):
        return len(value) == 0 or all(is_empty(v) for v in value.values())
    return False


def prune(value: Any) -> Any:
    """Recursively drop empty values (None, '', [], {})."""
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            pv = prune(v)
            if not is_empty(pv):
                out[k] = pv
        return out
    if isinstance(value, list):
        return [prune(v) for v in value if not is_empty(prune(v))]
    if isinstance(value, str):
        return value.strip()
    return value


def ordered(record: Record, order: tuple[str, ...] = FIELD_ORDER) -> Record:
    """Return a copy with keys in canonical order (unknown keys appended, sorted)."""
    out: Record = {}
    for key in order:
        if key in record and not is_empty(record[key]):
            out[key] = record[key]
    for key in sorted(k for k in record if k not in order):
        if not is_empty(record[key]):
            out[key] = record[key]
    return out


def text(value: Any, lang: str = "en", fallback: bool = True) -> str:
    """Pick a language from a bilingual value."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        v = value.get(lang)
        if not is_empty(v):
            return str(v)
        if fallback:
            for alt in ("en", "ja", *value.keys()):
                if not is_empty(value.get(alt)):
                    return str(value[alt])
    return ""


def authors_list(record: Record, lang: str = "en") -> list[str]:
    a = record.get("authors") or {}
    if isinstance(a, list):
        return [str(x) for x in a]
    names = a.get(lang) or a.get("en") or a.get("ja") or []
    return [str(x) for x in names]


def year(record: Record) -> int | None:
    d = str(record.get("date") or "")
    return int(d[:4]) if len(d) >= 4 and d[:4].isdigit() else None


def deepcopy(record: Record) -> Record:
    return copy.deepcopy(record)
