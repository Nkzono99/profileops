"""Deterministic registry validation (spec 6 step 2, 11)."""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass

from . import model, normalize
from .registry import Registry

ID_RE = re.compile(r"^[a-z0-9][a-z0-9\-]{2,120}$")


@dataclass
class Issue:
    level: str  # error | warning
    record: str | None
    message: str

    def __str__(self) -> str:
        where = f"{self.record}: " if self.record else ""
        return f"[{self.level}] {where}{self.message}"


def validate(reg: Registry) -> list[Issue]:
    issues: list[Issue] = []
    dois: dict[str, list[str]] = defaultdict(list)
    for rid, rec in sorted(reg.records.items()):
        def err(msg: str, rid=rid) -> None:
            issues.append(Issue("error", rid, msg))

        def warn(msg: str, rid=rid) -> None:
            issues.append(Issue("warning", rid, msg))

        if not ID_RE.match(rid):
            err("id must be lowercase letters, digits and '-'")
        kind = rec.get("kind")
        if kind not in model.KINDS:
            err(f"unknown kind {kind!r}")
            continue
        path = reg.paths.get(rid)
        if path is not None and path.parent.name != kind:
            warn(f"stored under {path.parent.name}/ but kind is {kind}")
        title = rec.get("title")
        if not isinstance(title, dict) or model.is_empty(title):
            err("title is required ({en: ..., ja: ...})")
        elif set(title) - {"en", "ja"}:
            err(f"title has unknown languages {sorted(set(title) - {'en', 'ja'})}")
        vis = rec.get("visibility")
        if vis not in model.VISIBILITIES:
            err(f"visibility must be one of {model.VISIBILITIES} (got {vis!r})")
        ver = rec.get("verification", "verified")
        if ver not in model.VERIFICATIONS:
            err(f"verification must be one of {model.VERIFICATIONS}")
        status = rec.get("status")
        if status is not None and kind in model.STATUSES and status not in model.STATUSES[kind]:
            err(f"status {status!r} is not valid for {kind} (allowed: {model.STATUSES[kind]})")
        for f in ("date", "end_date"):
            v = rec.get(f)
            if v is not None and normalize.date(v) != str(v):
                err(f"{f} must be YYYY, YYYY-MM or YYYY-MM-DD (got {v!r})")
        if rec.get("date") and rec.get("end_date") and str(rec["end_date"]) < str(rec["date"])[: len(str(rec["end_date"]))]:
            err("end_date is before date")
        if kind == "presentation" and status == "done" and rec.get("date") and str(rec["date"]) > _today():
            warn("presentation marked done but its date is in the future")
        ids = rec.get("identifiers") or {}
        if "doi" in ids:
            d = normalize.doi(ids["doi"])
            if not d:
                err(f"invalid DOI {ids['doi']!r}")
            elif d != ids["doi"]:
                warn(f"DOI should be normalized to {d!r}")
            else:
                dois[d].append(rid)
        authors = rec.get("authors")
        if authors is not None and not (isinstance(authors, dict) and all(isinstance(v, list) for v in authors.values())):
            err("authors must be {en: [names], ja: [names]}")
        for f in rec.get("locked") or []:
            if f.split(".")[0] not in model.DATA_FIELDS:
                err(f"locked field {f!r} is not a data field")
        for rel in rec.get("relations") or []:
            if rel.get("id") not in reg.records:
                err(f"relation to unknown record {rel.get('id')!r}")
        for s in rec.get("sources") or []:
            if not s.get("source") or not s.get("ref"):
                err("each sources entry needs source and ref")
    for d, rids in sorted(dois.items()):
        if len(rids) > 1:
            issues.append(Issue("error", None, f"DOI {d} is used by several records: {', '.join(rids)}"))
    prof = reg.profile or {}
    if prof and not model.text(prof.get("name")):
        issues.append(Issue("warning", "profile", "name is empty"))
    for key, val in (prof.get("contact") or {}).items():
        if isinstance(val, dict) and val.get("visibility") not in (None, *model.VISIBILITIES):
            issues.append(Issue("error", "profile", f"contact.{key}.visibility is invalid"))
    return issues


def _today() -> str:
    from .config import today

    return today()
