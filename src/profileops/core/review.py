"""Resolve inbox items (approve / reject). Approval is the explicit human decision of spec 8."""

from __future__ import annotations

from typing import Any

from . import model, paths
from .config import now_iso
from .inbox import Inbox
from .journal import Journal
from .registry import Registry
from .storage import load_json, write_json


class ReviewError(ValueError):
    pass


def _create_from_candidate(reg: Registry, item: dict[str, Any], visibility: str | None) -> str:
    cand = item.get("candidate") or {}
    data = model.deepcopy(cand.get("data") or {})
    kind = cand.get("kind")
    if not kind:
        raise ReviewError("item has no candidate to create")
    rid = reg.new_id(kind, data.get("title"), data.get("date"), f"{item['source']}:{item.get('ref')}")
    # The candidate's own visibility is trusted only for sources whose policy says so
    # (researchmap's display flag); an agent cannot make something public by proposing it.
    rule = (reg.ws.config["policy"].get("default_visibility") or {}).get(item["source"], "private")
    proposed = data.pop("visibility", None)
    if visibility:
        vis = visibility
    elif rule == "from_source":
        vis = proposed if proposed in model.VISIBILITIES else "private"
    else:
        vis = rule if rule in model.VISIBILITIES else "private"
    ts = now_iso()
    rec = {"id": rid, "kind": kind, **data, "visibility": vis, "verification": "verified",
           "origin": {"*": item["source"]},
           "sources": [{"source": item["source"], "ref": item["ref"]}] if item.get("ref") else [],
           "created_at": ts, "updated_at": ts}
    reg.put(rec)
    return rid


def _merge_into(reg: Registry, target: str, item: dict[str, Any]) -> list[dict[str, Any]]:
    if target not in reg.records:
        raise ReviewError(f"unknown record {target!r}")
    rec = reg.records[target]
    data = (item.get("candidate") or {}).get("data") or {}
    filled = []
    for path, value in paths.flatten(data).items():
        if path == "visibility":
            continue
        if model.is_empty(paths.get(rec, path)):
            paths.set_(rec, path, value)
            paths.set_origin(rec, path, item["source"])
            filled.append({"field": path, "after": value})
    if item.get("ref"):
        srcs = rec.setdefault("sources", [])
        entry = {"source": item["source"], "ref": item["ref"]}
        if entry not in srcs:
            srcs.append(entry)
            srcs.sort(key=lambda s: (s["source"], s["ref"]))
    rec["updated_at"] = now_iso()
    reg.put(rec)
    return filled


def _point_snapshot(reg: Registry, item: dict[str, Any], record_id: str | None) -> None:
    """Remember which record a reviewed external item belongs to."""
    if not item.get("ref"):
        return
    path = reg.ws.state_dir / "snapshots" / f"{item['source']}.json"
    data = load_json(path, {}) or {}
    if item["ref"] in data:
        data[item["ref"]]["record"] = record_id
        write_json(path, dict(sorted(data.items())))


def approve(reg: Registry, inbox: Inbox, journal: Journal, item_id: str, *,
            merge_into: str | None = None, visibility: str | None = None,
            fields: list[str] | None = None) -> str:
    if item_id not in inbox.items:
        raise ReviewError(f"no open inbox item {item_id!r}")
    item = inbox.items[item_id]
    t = item["type"]
    msg: str
    if t in ("new_record", "possible_duplicate", "ambiguous_match", "source_duplicate"):
        if merge_into or (t == "source_duplicate" and item.get("record")):
            target = merge_into or item["record"]
            filled = _merge_into(reg, target, item)
            journal.log("merge", target, source=item["source"], changes=filled,
                        reason=f"inbox {item_id}")
            if not journal.dry_run:
                _point_snapshot(reg, item, target)
            msg = f"merged into {target}"
        else:
            if t == "ambiguous_match":
                raise ReviewError("ambiguous_match needs --merge-into <record-id>")
            rid = _create_from_candidate(reg, item, visibility)
            journal.log("create", rid, source=item["source"], reason=f"inbox {item_id}")
            if not journal.dry_run:
                _point_snapshot(reg, item, rid)
            msg = f"created {rid}"
    elif t in ("conflict", "visibility_widening", "title_change", "proposed_update"):
        target = item.get("record")
        changes = [c for c in item.get("changes") or [] if not fields or c["field"] in fields]
        if target == "profile":
            prof = model.deepcopy(reg.profile or {})
            for c in changes:
                paths.set_(prof, c["field"], c["after"])
                prof.setdefault("origin", {})[c["field"]] = item["source"]
            prof["updated_at"] = now_iso()
            reg.set_profile(prof)
        else:
            if target not in reg.records:
                raise ReviewError(f"record {target!r} no longer exists")
            rec = reg.records[target]
            for c in changes:
                paths.set_(rec, c["field"], c["after"])
                paths.set_origin(rec, c["field"], item["source"])
            rec["updated_at"] = now_iso()
            reg.put(rec)
        journal.log("update", target, source=item["source"],
                    changes=[{"field": c["field"], "before": c.get("before"), "after": c["after"]} for c in changes],
                    reason=f"inbox {item_id}")
        msg = f"applied {len(changes)} field(s) to {target}"
    elif t == "deletion_candidate":
        target = item.get("record")
        if target in reg.records:
            before = reg.delete(target)
            journal.log("delete", target, source=item["source"], reason=f"inbox {item_id}",
                        evidence={"before": before})
            for other in reg.records.values():
                rels = [r for r in other.get("relations") or [] if r.get("id") != target]
                if rels != (other.get("relations") or []):
                    other["relations"] = rels
                    reg.put(other)
            msg = f"deleted {target}"
        else:
            msg = f"{target} already gone"
    else:
        raise ReviewError(f"unknown item type {t!r}")
    inbox.resolve(item_id, "approved", dismiss=False)
    journal.log("resolve", item.get("record"), reason=f"approved {item_id}: {msg}")
    return msg


def reject(inbox: Inbox, journal: Journal, item_id: str, note: str | None = None) -> str:
    if item_id not in inbox.items:
        raise ReviewError(f"no open inbox item {item_id!r}")
    item = inbox.resolve(item_id, "rejected", dismiss=True)
    journal.log("resolve", item.get("record"), source=item.get("source"),
                reason=f"rejected {item_id}" + (f": {note}" if note else ""))
    return f"rejected {item_id} (will not be proposed again unless the source data changes)"
