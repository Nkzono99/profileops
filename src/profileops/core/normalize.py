"""Deterministic normalization helpers (identifiers, dates, titles, names)."""

from __future__ import annotations

import re
import unicodedata
from typing import Any

_DOI_PREFIX = re.compile(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", re.IGNORECASE)
_DOI_VALID = re.compile(r"^10\.\d{4,9}/\S+$")
_ARXIV_PREFIX = re.compile(r"^(?:https?://arxiv\.org/(?:abs|pdf)/|arxiv:\s*)", re.IGNORECASE)
_ARXIV_NEW = re.compile(r"^(\d{4}\.\d{4,5})(v\d+)?$")
_ARXIV_OLD = re.compile(r"^([a-z\-]+(?:\.[A-Z]{2})?/\d{7})(v\d+)?$", re.IGNORECASE)


def nfkc(s: str) -> str:
    return unicodedata.normalize("NFKC", s)


def clean_text(s: Any) -> str:
    """Collapse whitespace and apply NFKC except for full-width Japanese text shape."""
    if s is None:
        return ""
    s = str(s).replace("　", " ")
    return re.sub(r"\s+", " ", s).strip()


def doi(value: Any) -> str | None:
    if not value:
        return None
    if isinstance(value, (list, tuple)):
        for v in value:
            d = doi(v)
            if d:
                return d
        return None
    s = nfkc(str(value)).strip()
    s = _DOI_PREFIX.sub("", s).strip().rstrip(".")
    s = s.lower()
    return s if _DOI_VALID.match(s) else None


def arxiv(value: Any) -> str | None:
    if not value:
        return None
    if isinstance(value, (list, tuple)):
        for v in value:
            a = arxiv(v)
            if a:
                return a
        return None
    s = nfkc(str(value)).strip()
    s = _ARXIV_PREFIX.sub("", s).strip()
    if s.lower().endswith(".pdf"):
        s = s[:-4]
    for pat in (_ARXIV_NEW, _ARXIV_OLD):
        m = pat.match(s)
        if m:
            return m.group(1).lower()
    # DOI form 10.48550/arXiv.2101.00001
    m = re.match(r"^10\.48550/arxiv\.(.+)$", s, re.IGNORECASE)
    if m:
        return arxiv(m.group(1))
    return None


def isbn(value: Any) -> str | None:
    if not value:
        return None
    if isinstance(value, (list, tuple)):
        for v in value:
            i = isbn(v)
            if i:
                return i
        return None
    s = re.sub(r"[^0-9Xx]", "", nfkc(str(value)))
    return s.upper() if len(s) in (10, 13) else None


def grant_number(value: Any) -> str | None:
    if not value:
        return None
    if isinstance(value, (list, tuple)):
        for v in value:
            g = grant_number(v)
            if g:
                return g
        return None
    s = re.sub(r"\s+", "", nfkc(str(value))).upper()
    return s or None


def orcid(value: Any) -> str | None:
    if not value:
        return None
    s = nfkc(str(value)).strip()
    s = re.sub(r"^https?://orcid\.org/", "", s, flags=re.IGNORECASE)
    m = re.match(r"^(\d{4})-?(\d{4})-?(\d{4})-?(\d{3}[\dX])$", s, re.IGNORECASE)
    return "-".join(m.groups()).upper() if m else None


def date(value: Any) -> str | None:
    """Normalize to partial ISO date: YYYY, YYYY-MM or YYYY-MM-DD."""
    if value is None:
        return None
    if isinstance(value, (list, tuple)):
        # Crossref date-parts style: [2023, 5, 1]
        parts = [int(p) for p in value if p is not None]
        if not parts:
            return None
        return "-".join([f"{parts[0]:04d}", *[f"{p:02d}" for p in parts[1:3]]])
    s = nfkc(str(value)).strip()
    if not s:
        return None
    m = re.match(r"^(\d{4})(?:[-/.年](\d{1,2})(?:[-/.月](\d{1,2}))?)?", s)
    if not m:
        return None
    y, mo, d = m.groups()
    out = y
    if mo and 1 <= int(mo) <= 12:
        out += f"-{int(mo):02d}"
        if d and 1 <= int(d) <= 31:
            out += f"-{int(d):02d}"
    return out


def title_key(value: Any) -> str:
    """A strict comparison key for titles: NFKC, casefold, alnum + CJK only."""
    if not value:
        return ""
    s = nfkc(str(value)).casefold()
    s = re.sub(r"<[^>]+>", "", s)  # strip markup such as <i>
    return "".join(ch for ch in s if ch.isalnum())


def name_key(value: Any) -> str:
    if not value:
        return ""
    s = nfkc(str(value)).casefold()
    return "".join(ch for ch in s if ch.isalnum())


def slug(value: str, max_words: int = 4) -> str:
    s = nfkc(value).lower()
    words = re.findall(r"[a-z0-9]+", s)
    stop = {"a", "an", "the", "of", "on", "in", "for", "and", "to", "with", "by", "at"}
    words = [w for w in words if w not in stop][:max_words]
    return "-".join(words)


def pages(start: Any, end: Any = None) -> str | None:
    s = clean_text(start)
    e = clean_text(end)
    if s and e and s != e:
        return f"{s}-{e}"
    return s or e or None
