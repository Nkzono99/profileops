"""Identity matching and duplicate detection.

Rules (spec 5.2):
- Identifiers first: source reference, DOI, arXiv, ISBN, grant number, GitHub repo.
- Without identifiers: an exact composite key of normalized title + date (+ venue
  for presentations). Fuzzy similarity never merges automatically; it only raises
  a "possible duplicate" for review.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any

from . import model, normalize
from .model import Record

PUB_GROUP = {"publication", "misc", "book"}


def kind_group(kind: str) -> str:
    return "pub" if kind in PUB_GROUP else kind


def is_preprint(data: dict[str, Any]) -> bool:
    if data.get("subtype") == "preprint":
        return True
    d = normalize.doi((data.get("identifiers") or {}).get("doi")) or ""
    if d.startswith(("10.48550/", "10.1101/", "10.22541/", "10.1002/essoar", "10.31223/", "10.21203/")):
        return True
    venue = model.text(data.get("venue"), "en").lower()
    return any(s in venue for s in ("arxiv", "biorxiv", "essoar", "preprint"))


def identifier_keys(kind: str, data: dict[str, Any]) -> list[tuple[str, str]]:
    ids = data.get("identifiers") or {}
    keys: list[tuple[str, str]] = []
    if d := normalize.doi(ids.get("doi")):
        keys.append(("doi", d))
    if a := normalize.arxiv(ids.get("arxiv")):
        # A preprint and its published version share an arXiv id but stay separate
        # records (linked by relations), so the key carries the version side.
        keys.append(("arxiv", f"{a}|{'pre' if is_preprint(data) else 'pub'}"))
    if kind == "book" and (i := normalize.isbn(ids.get("isbn"))):
        keys.append(("isbn", i))
    if kind == "grant" and (g := normalize.grant_number(ids.get("grant_number"))):
        keys.append(("grant", g))
    if gh := ids.get("github"):
        keys.append(("github", str(gh).lower()))
    return keys


def composite_keys(kind: str, data: dict[str, Any]) -> list[tuple[str, ...]]:
    title = data.get("title") or {}
    titles = title.values() if isinstance(title, dict) else [title]
    date = normalize.date(data.get("date")) or ""
    venue = data.get("venue") or {}
    venues = venue.values() if isinstance(venue, dict) else [venue]
    out: list[tuple[str, ...]] = []
    for t in titles:
        tk = normalize.title_key(t)
        if len(tk) < 4:
            continue
        if kind in ("presentation", "outreach", "contribution", "media"):
            for v in venues or [""]:
                out.append(("ck", kind_group(kind), tk, date[:7], normalize.title_key(v)))
        elif kind in ("keyword", "research_area", "membership"):
            out.append(("ck", kind, tk))
        elif kind_group(kind) == "pub":
            side = "pre" if is_preprint(data) else "pub"
            out.append(("ck", "pub", tk, date[:4], side))
        else:
            out.append(("ck", kind_group(kind), tk, date[:4]))
    return out


def source_keys(record: Record) -> list[tuple[str, str]]:
    return [("ref", f"{s['source']}:{s['ref']}") for s in record.get("sources") or [] if s.get("ref")]


@dataclass
class MatchResult:
    record_id: str | None
    method: str | None = None
    ambiguous: list[str] | None = None
    similar: list[str] | None = None


class MatchIndex:
    def __init__(self, records: dict[str, Record]):
        self.records = records
        self.index: dict[tuple, set[str]] = defaultdict(set)
        for rec in records.values():
            self.add(rec)

    def add(self, rec: Record) -> None:
        for k in self._keys(rec["kind"], rec, source_keys(rec)):
            self.index[k].add(rec["id"])

    def remove(self, rec: Record) -> None:
        for ids in self.index.values():
            ids.discard(rec["id"])

    @staticmethod
    def _keys(kind: str, data: dict[str, Any], refs: list[tuple[str, str]]) -> list[tuple]:
        return [*refs, *identifier_keys(kind, data), *composite_keys(kind, data)]

    def match(self, kind: str, data: dict[str, Any], ref_key: str | None,
              similarity: float = 0.9) -> MatchResult:
        if ref_key:
            ids = self.index.get(("ref", ref_key), set())
            if len(ids) == 1:
                return MatchResult(next(iter(ids)), "ref")
            if len(ids) > 1:
                return MatchResult(None, "ref", ambiguous=sorted(ids))
        found: dict[str, str] = {}
        for k in identifier_keys(kind, data):
            for rid in self.index.get(k, set()):
                found.setdefault(rid, k[0])
        if not found:
            for k in composite_keys(kind, data):
                for rid in self.index.get(k, set()):
                    found.setdefault(rid, "composite")
        if len(found) == 1:
            rid, method = next(iter(found.items()))
            return MatchResult(rid, method)
        if len(found) > 1:
            return MatchResult(None, "multiple", ambiguous=sorted(found))
        similar = self.similar(kind, data, similarity)
        return MatchResult(None, None, similar=similar or None)

    def similar(self, kind: str, data: dict[str, Any], threshold: float) -> list[str]:
        title = data.get("title") or {}
        tkeys = [normalize.title_key(t) for t in (title.values() if isinstance(title, dict) else [title])]
        tkeys = [t for t in tkeys if len(t) >= 8]
        if not tkeys:
            return []
        y = model.year(data)
        groups = {kind_group(kind)}
        if data.get("subtype") == "conference_abstract":
            groups.add("presentation")  # an abstract of a talk already listed as a presentation
        out = []
        for rec in self.records.values():
            if kind_group(rec["kind"]) not in groups:
                continue
            ry = model.year(rec)
            if y and ry and abs(y - ry) > 1:
                continue
            rt = rec.get("title") or {}
            for rk in (normalize.title_key(t) for t in rt.values()) if isinstance(rt, dict) else []:
                if not rk:
                    continue
                if any(SequenceMatcher(None, t, rk).ratio() >= threshold for t in tkeys):
                    out.append(rec["id"])
                    break
        return sorted(out)


def title_similarity(a: Any, b: Any) -> float:
    ta = normalize.title_key(model.text(a, "en"))
    tb = normalize.title_key(model.text(b, "en"))
    if not ta or not tb:
        return 1.0
    return SequenceMatcher(None, ta, tb).ratio()
