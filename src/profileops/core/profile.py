"""Profile (basic information) reconciliation: same three-way rules, top-level fields."""

from __future__ import annotations

from typing import Any

from . import model, paths
from .config import Workspace, now_iso
from .inbox import Inbox, fingerprint
from .journal import Journal
from .registry import Registry
from .storage import load_json, write_json

PROFILE_DATA = ("name", "name_kana", "affiliations", "degrees", "research_fields", "bio",
                "identifiers", "links", "image")
# Compared key by key, so an identifier added by hand (e.g. google_scholar) never
# conflicts with the ones a source provides.
PER_KEY = ("identifiers",)


def merge_profile(ws: Workspace, reg: Registry, inbox: Inbox, journal: Journal, source: str,
                  incoming: dict[str, Any]) -> list[str]:
    snap_path = ws.state_dir / "snapshots" / f"{source}.profile.json"
    prev = load_json(snap_path, None)
    prof = model.deepcopy(reg.profile or {})
    locked = set(prof.get("locked") or [])
    origin = prof.setdefault("origin", {})
    changed: list[str] = []
    conflicts = []
    incoming = model.prune(incoming)
    fields = [f for f in PROFILE_DATA if f not in PER_KEY]
    for f in PER_KEY:
        if isinstance(incoming.get(f), dict):
            fields += [f"{f}.{k}" for k in sorted(incoming[f])]
    for f in fields:
        c = paths.get(incoming, f)
        if model.is_empty(c):
            continue
        r = paths.get(prof, f)
        if paths.equal(c, r) or f in locked or paths.top(f) in locked:
            continue
        if model.is_empty(r):
            pass
        elif prev is not None:
            p = paths.get(prev, f)
            if paths.equal(p, c):
                continue
            if not paths.equal(p, r):
                conflicts.append({"field": f, "before": r, "after": c})
                continue
        elif origin.get(f, origin.get(paths.top(f), origin.get("*"))) == "manual":
            continue
        paths.set_(prof, f, c)
        if origin.get("*") != source:
            origin[f] = source
        changed.append(f)
    if not prof.get("origin", {}).get("*") and not reg.profile:
        prof["origin"] = {"*": source}
    if changed:
        prof["updated_at"] = now_iso()
        reg.set_profile(model.ordered(prof, model.PROFILE_ORDER))
        journal.log("update", "profile", source=source,
                    changes=[{"field": f, "after": paths.get(prof, f)} for f in changed])
    if conflicts:
        inbox.add("conflict", source=source, fp=fingerprint("profile-conflict", source, conflicts),
                  summary=f"profile: {', '.join(c['field'] for c in conflicts)} changed on both sides",
                  record="profile", changes=conflicts)
    if not journal.dry_run:
        write_json(snap_path, incoming)
    return changed
