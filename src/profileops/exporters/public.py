"""Public dataset: the allowlist boundary between the private registry and every output.

Everything public (site, CV, BibTeX, CSV, JSON) is generated from this dataset only
(spec 11: 公開処理は許可リスト方式). A record is public when
  - its kind is in publish.kinds,
  - visibility == public,
  - its status is allowed for the kind (e.g. presentations: done),
  - (optionally) verification == verified.
Only allowlisted fields are copied.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from ..core import model
from ..core.config import Workspace
from ..core.registry import Registry

RECORD_FIELDS = ("id", "kind", "subtype", "status", "title", "authors", "date", "end_date",
                 "venue", "publisher", "volume", "issue", "pages", "location", "abstract", "urls",
                 "roles")
PUBLIC_IDENTIFIERS = ("doi", "arxiv", "isbn", "github", "grant_number", "zenodo")
PUBLIC_FLAGS = ("refereed", "invited", "international", "international_collaboration",
                "open_access", "major")
PROFILE_FIELDS = ("name", "name_kana", "affiliations", "degrees", "research_fields", "bio", "lead",
                  "links", "image")
PROFILE_IDENTIFIERS = ("orcid", "researchmap", "researcher_id", "google_scholar", "github",
                       "kaken", "scopus_author_id")


def is_public(rec: dict[str, Any], cfg: dict[str, Any]) -> bool:
    pub = cfg["publish"]
    kind = rec.get("kind")
    if kind not in pub["kinds"]:
        return False
    if rec.get("visibility") != "public":
        return False
    allowed = (pub.get("statuses") or {}).get(kind)
    if allowed is not None and rec.get("status") is not None and rec.get("status") not in allowed:
        return False
    if allowed is not None and rec.get("status") is None and kind in ("presentation",):
        return False
    if pub.get("require_verified") and rec.get("verification", "verified") != "verified":
        return False
    return True


def _public_record(rec: dict[str, Any], cfg: dict[str, Any]) -> dict[str, Any]:
    out = {k: rec[k] for k in RECORD_FIELDS if not model.is_empty(rec.get(k))}
    ids = {k: v for k, v in (rec.get("identifiers") or {}).items() if k in PUBLIC_IDENTIFIERS}
    if ids:
        out["identifiers"] = ids
    flags = {k: True for k, v in (rec.get("flags") or {}).items() if k in PUBLIC_FLAGS and v}
    if flags:
        out["flags"] = flags
    allowed_extra = (cfg["publish"].get("extra_fields") or {}).get(rec["kind"], [])
    extra = {k: v for k, v in (rec.get("extra") or {}).items() if k in allowed_extra and not model.is_empty(v)}
    if extra:
        out["extra"] = extra
    return out


def _public_profile(profile: dict[str, Any]) -> dict[str, Any]:
    hidden = set(profile.get("private_fields") or [])
    out = {k: profile[k] for k in PROFILE_FIELDS if k not in hidden and not model.is_empty(profile.get(k))}
    ids = {k: v for k, v in (profile.get("identifiers") or {}).items()
           if k in PROFILE_IDENTIFIERS and "identifiers" not in hidden}
    if ids:
        out["identifiers"] = ids
    contact = {}
    for key, val in (profile.get("contact") or {}).items():
        if isinstance(val, dict) and val.get("visibility") == "public" and val.get("value"):
            contact[key] = val["value"]
    if contact:
        out["contact"] = contact
    return out


def _stamp(v: Any) -> str:
    """An updated_at value as an ISO 8601 UTC date-time ('' when missing)."""
    if not v:
        return ""
    t = (v.isoformat() if hasattr(v, "isoformat") else str(v)).strip().replace(" ", "T")
    if len(t) == 10:
        return f"{t}T00:00:00Z"
    if t.endswith("+00:00"):
        t = t[:-6] + "Z"
    return t if t.endswith("Z") or "+" in t[10:] or "-" in t[10:] else f"{t}Z"


def build_dataset(ws: Workspace, reg: Registry) -> dict[str, Any]:
    cfg = ws.config
    public_ids = {rid for rid, r in reg.records.items() if is_public(r, cfg)}
    show_pre = cfg["site"].get("show_superseded_preprints", False)
    records = []
    versions: dict[str, list[dict[str, Any]]] = {}
    for rec in reg.sorted_records():
        if rec["id"] not in public_ids:
            continue
        rels = [r for r in rec.get("relations") or [] if r.get("id") in public_ids]
        superseded = any(r.get("type") == "version_of" for r in rels)
        if superseded:
            target = next(r["id"] for r in rels if r.get("type") == "version_of")
            v = {"id": rec["id"]}
            ids = {k: x for k, x in (rec.get("identifiers") or {}).items() if k in ("doi", "arxiv")}
            if ids:
                v["identifiers"] = ids
            versions.setdefault(target, []).append(v)
            if not show_pre:
                continue
        out = _public_record(rec, cfg)
        if rels:
            out["relations"] = rels
        records.append(out)
    for out in records:
        if out["id"] in versions:
            out["versions"] = versions[out["id"]]
    metrics_path = ws.registry_dir / "metrics.yaml"
    metrics = None
    if metrics_path.exists() and cfg["publish"].get("metrics", False):
        from ..core.storage import load_yaml

        m = load_yaml(metrics_path) or {}
        metrics = {k: m.get(k) for k in ("source", "fetched_at", "h_index", "cited_by_count", "works_count") if m.get(k) is not None} or None
    site = cfg["site"]
    data: dict[str, Any] = {
        "schema": "profileops.public/1",
        "site": {"base_url": site.get("base_url", ""), "title": site.get("title"),
                 "langs": site.get("langs"), "default_lang": site.get("default_lang"),
                 "tagline": site.get("tagline"), "og_image": site.get("og_image"),
                 "google_site_verification": site.get("google_site_verification")},
        "profile": _public_profile(reg.profile or {}),
        "records": records,
    }
    if metrics:
        data["metrics"] = metrics
    stamp = max([_stamp(r.get("updated_at")) for rid, r in reg.records.items() if rid in public_ids]
                + [_stamp((reg.profile or {}).get("updated_at"))])
    data["updated"] = stamp[:10]
    # Full date-time with time zone, as schema.org dateModified wants it.
    data["updated_at"] = stamp
    data["digest"] = hashlib.sha1(json.dumps(data, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:12]
    return data


# --------------------------------------------------------------------------- leak check
def private_strings(ws: Workspace, reg: Registry, dataset: dict[str, Any]) -> list[tuple[str, str]]:
    """Strings that must never appear in public outputs (titles of non-public items, private contacts)."""
    public_text = json.dumps(dataset, ensure_ascii=False)
    out: list[tuple[str, str]] = []
    public_ids = {r["id"] for r in dataset["records"]}
    for rid, rec in sorted(reg.records.items()):
        if rid in public_ids or is_public(rec, ws.config):
            continue
        for t in (rec.get("title") or {}).values():
            t = str(t).strip()
            if len(t) >= 12 and t not in public_text:
                out.append((rid, t))
        if (rec.get("notes")):
            n = str(rec["notes"]).strip()
            if len(n) >= 12:
                out.append((rid, n[:80]))
    for key, val in ((reg.profile or {}).get("contact") or {}).items():
        if isinstance(val, dict) and val.get("visibility") != "public" and val.get("value"):
            v = str(val["value"])
            if len(v) >= 6 and v not in public_text:
                out.append((f"profile.contact.{key}", v))
    from ..core.inbox import Inbox

    for item in Inbox(ws).load().open_items():
        data = (item.get("candidate") or {}).get("data") or {}
        for t in (data.get("title") or {}).values():
            t = str(t).strip()
            if len(t) >= 12 and t not in public_text:
                out.append((f"inbox:{item['id']}", t))
    return out


def _html_unescape_variants(s: str) -> list[str]:
    import html

    return list({s, html.escape(s, quote=True), html.escape(s, quote=False)})


def check_leaks(directory: Path, forbidden: list[tuple[str, str]]) -> list[str]:
    problems = []
    files = [p for p in directory.rglob("*") if p.is_file() and p.suffix.lower() in
             (".html", ".json", ".bib", ".csv", ".md", ".txt", ".xml", ".js", ".tex")]
    contents = {p: p.read_text(encoding="utf-8", errors="ignore") for p in files}
    for origin, s in forbidden:
        variants = _html_unescape_variants(s)
        norm = re.sub(r"\s+", " ", s)
        for p, text in contents.items():
            if any(v in text for v in variants) or (norm != s and norm in text):
                problems.append(f"{p.relative_to(directory)}: contains non-public text from {origin}: {s[:60]!r}")
    return problems
