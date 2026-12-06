"""Reconcile a source result with the registry (spec 5.2, 5.3, 6, 8).

Three-way, field-level comparison between
  P = the source's value at the last sync (snapshot),
  R = the current registry value,
  C = the source's current value.

- C empty                  -> nothing (missing data is never a deletion)
- R empty                  -> fill
- field locked             -> suppressed (explicit user corrections are protected)
- P == C                   -> source unchanged; keep R (local edits win)
- P == R                   -> only the source changed; update (if priority allows)
- otherwise                -> conflict -> inbox
- no snapshot yet          -> update only if the source outranks the field's origin

Some changes always go to the inbox regardless: widening visibility, large title
changes, possible duplicates, ambiguous matches and deletion candidates.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..sources.base import Candidate, SourceResult
from . import model, normalize, paths
from .config import Workspace, now_iso
from .inbox import Inbox, fingerprint
from .journal import Journal
from .match import MatchIndex, title_similarity
from .model import Record
from .registry import Registry
from .storage import load_json, write_json

MANUAL = "manual"


class SafetyError(RuntimeError):
    """Raised when a run would exceed a safety limit (bulk update, mass disappearance)."""


# --------------------------------------------------------------------------- snapshots
class Snapshots:
    def __init__(self, ws: Workspace, source: str):
        self.path = ws.state_dir / "snapshots" / f"{source}.json"
        self.data: dict[str, dict[str, Any]] = load_json(self.path, {}) or {}

    def get(self, ref: str) -> dict[str, Any] | None:
        return self.data.get(ref)

    def put(self, ref: str, kind: str, record_id: str | None, flat: dict[str, Any]) -> None:
        self.data[ref] = {"kind": kind, "record": record_id, "data": flat}

    def drop(self, ref: str) -> None:
        self.data.pop(ref, None)

    def save(self) -> bool:
        return write_json(self.path, dict(sorted(self.data.items())))


# --------------------------------------------------------------------------- plan/report
@dataclass
class Report:
    source: str
    created: list[str] = field(default_factory=list)
    updated: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    linked: list[str] = field(default_factory=list)
    queued: list[str] = field(default_factory=list)
    suppressed: list[str] = field(default_factory=list)
    unchanged: int = 0
    warnings: list[str] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return bool(self.created or self.updated or self.linked or self.queued)

    def summary(self) -> str:
        return (
            f"{self.source}: {len(self.created)} created, {len(self.updated)} updated, "
            f"{len(self.linked)} linked, {len(self.queued)} queued for review, "
            f"{len(self.suppressed)} suppressed (locked), {self.unchanged} unchanged"
        )


@dataclass
class _Op:
    kind: str  # create | update | review | snapshot
    cand: Candidate | None = None
    record: Record | None = None
    record_id: str | None = None
    changes: list[dict[str, Any]] = field(default_factory=list)
    link: bool = False
    review: dict[str, Any] | None = None
    relink_from: list[str] = field(default_factory=list)


class Reconciler:
    def __init__(self, ws: Workspace, registry: Registry, inbox: Inbox, journal: Journal,
                 *, allow_bulk: bool = False):
        self.ws = ws
        self.reg = registry
        self.inbox = inbox
        self.journal = journal
        self.allow_bulk = allow_bulk
        self.policy = ws.config["policy"]
        self._current_refs: dict[str, set[str]] = {}

    # ------------------------------------------------------------------ policy helpers
    def priority(self, source: str | None, path: str) -> int:
        if source == MANUAL:
            return 1000
        if source is None:
            return 0
        fp = self.policy["field_priority"]
        top = paths.top(path)
        groups = dict(self.policy.get("field_groups") or {})
        if self.policy.get("bibliographic_fields"):  # older configs
            groups.setdefault("bibliographic", self.policy["bibliographic_fields"])
        group = next((g for g, fields in groups.items() if top in fields), "default")
        table = fp.get(group) or fp.get("default") or {}
        return int(table.get(source, fp.get("default", {}).get(source, 10)))

    def trusted_create(self, source: str, kind: str) -> bool:
        rule = (self.policy.get("trusted_create") or {}).get(source)
        return rule == "*" or (isinstance(rule, list) and kind in rule)

    def initial_visibility(self, cand: Candidate) -> str:
        rule = (self.policy.get("default_visibility") or {}).get(cand.source, "private")
        if rule == "from_source":
            v = cand.data.get("visibility")
            return v if v in model.VISIBILITIES else "private"
        return rule if rule in model.VISIBILITIES else "private"

    # ------------------------------------------------------------------ main entry
    def apply(self, result: SourceResult) -> Report:
        source = result.source
        report = Report(source, warnings=list(result.warnings))
        snaps = Snapshots(self.ws, source)
        index = MatchIndex(self.reg.records)
        incoming_refs = {c.ref for c in result.candidates}
        self._current_refs[source] = incoming_refs
        self._guard_missing(result, snaps, incoming_refs)

        ops: list[_Op] = []
        provisional: dict[str, Record] = {}
        for cand in sorted(result.candidates, key=lambda c: (c.kind, c.ref)):
            ops.extend(self._plan_one(cand, index, snaps, provisional))
        if result.complete:
            ops.extend(self._plan_deletions(result, snaps, incoming_refs))

        n_updates = sum(1 for o in ops if o.kind == "update" and not o.link)
        limit = int(self.policy.get("max_auto_updates", 100))
        if n_updates > limit and not self.allow_bulk:
            raise SafetyError(
                f"{source}: {n_updates} records would be updated automatically (limit {limit}). "
                "Review with --dry-run and re-run with --allow-bulk if intended."
            )
        for op in ops:
            self._execute(op, snaps, report)
        if not self.journal.dry_run:
            snaps.save()
        return report

    # ------------------------------------------------------------------ planning
    def _guard_missing(self, result: SourceResult, snaps: Snapshots, incoming: set[str]) -> None:
        if not result.complete:
            return
        if self.allow_bulk:
            return
        limit = float(self.policy.get("max_missing_fraction", 0.5))
        per_kind: dict[str, list[str]] = {}
        for ref, s in snaps.data.items():
            if s.get("kind") in result.kinds and s.get("record"):
                per_kind.setdefault(s["kind"], []).append(ref)
        for kind, known in sorted(per_kind.items()):
            missing = [r for r in known if r not in incoming]
            if len(known) >= 3 and len(missing) / len(known) > limit:
                raise SafetyError(
                    f"{result.source}: {len(missing)}/{len(known)} previously seen {kind} items are "
                    "missing. This looks like a failed or partial export; nothing was changed. "
                    "Use --allow-bulk if the items were really removed."
                )

    def _plan_one(self, cand: Candidate, index: MatchIndex, snaps: Snapshots,
                  provisional: dict[str, Record]) -> list[_Op]:
        data = model.prune(cand.data)
        flat = paths.flatten(data)
        sim = float(self.policy.get("duplicate_title_similarity", 0.9))
        m = index.match(cand.kind, data, cand.key, similarity=sim)
        snap_op = _Op("snapshot", cand=cand, changes=[{"flat": flat}])

        if m.ambiguous:
            snap_op.record_id = None
            return [self._review_op(
                "ambiguous_match", cand, fp=fingerprint("ambiguous", cand.key, m.ambiguous),
                summary=f"{model.text(data.get('title'))!r} matches several records",
                matches=m.ambiguous), snap_op]

        if m.record_id is None:
            if m.similar:
                return [self._review_op(
                    "possible_duplicate", cand, fp=fingerprint("dup", cand.key, m.similar),
                    summary=f"{model.text(data.get('title'))!r} resembles existing records",
                    matches=m.similar), snap_op]
            if not self.trusted_create(cand.source, cand.kind):
                return [self._review_op(
                    "new_record", cand, fp=fingerprint("new", cand.key),
                    summary=f"new {cand.kind} from {cand.source}: {model.text(data.get('title'))!r}"),
                    snap_op]
            rec = self._new_record(cand, data, provisional)
            provisional[rec["id"]] = rec
            index.add(rec)
            snap_op.record_id = rec["id"]
            return [_Op("create", cand=cand, record=rec), snap_op]

        rid = m.record_id
        snap_op.record_id = rid
        if rid in provisional:
            rec = provisional[rid]
        else:
            rec = self.reg.records[rid]
        ops: list[_Op] = []

        # Same source, different reference -> a duplicate inside the source.
        refs_same_source = [s["ref"] for s in rec.get("sources") or []
                            if s["source"] == cand.source and s["ref"] != cand.ref]
        link = False
        relink_from: list[str] = []
        if m.method != "ref":
            current = self._current_refs.get(cand.source, set())
            if any(r in current for r in refs_same_source):
                ops.append(self._review_op(
                    "source_duplicate", cand, fp=fingerprint("srcdup", cand.key, rid),
                    summary=f"{cand.key} and {refs_same_source[0]} both resolve to {rid}",
                    record=rid))
                return [*ops, snap_op]
            link = True
            relink_from = refs_same_source  # the item moved (e.g. changed type) upstream
        if rid in provisional:
            return ops + [snap_op]

        snap = snaps.get(cand.ref)
        prev = snap["data"] if snap and snap.get("record") == rid else None
        changes, reviews = self._diff(rec, cand, flat, prev)
        ops.extend(reviews)
        if cand.source in (self.policy.get("review_sources") or []):
            proposed = [c for c in changes if not c.get("suppressed")]
            if proposed:
                ops.append(self._review_op(
                    "proposed_update", cand, fp=fingerprint("proposed", cand.key, rid, proposed),
                    summary=f"{rid}: {cand.source} proposes {', '.join(c['field'] for c in proposed)}",
                    record=rid, changes=[{k: c[k] for k in ("field", "before", "after")} for c in proposed]))
            changes = []
            if link and not proposed:
                ops.append(self._review_op(
                    "proposed_update", cand, fp=fingerprint("proposed-link", cand.key, rid),
                    summary=f"{rid}: {cand.source} item matches this record", record=rid, changes=[]))
                link = False
        if changes or link:
            ops.append(_Op("update", cand=cand, record_id=rid, changes=changes,
                           link=link and not changes, relink_from=relink_from))
        return [*ops, snap_op]

    def _diff(self, rec: Record, cand: Candidate, flat: dict[str, Any],
              prev: dict[str, Any] | None) -> tuple[list[dict[str, Any]], list[_Op]]:
        locked = set(rec.get("locked") or [])
        changes: list[dict[str, Any]] = []
        conflicts: list[dict[str, Any]] = []
        widen: list[dict[str, Any]] = []
        titles: list[dict[str, Any]] = []
        for path, c in flat.items():
            if path == "visibility" and self.policy["default_visibility"].get(cand.source) != "from_source":
                continue
            r = paths.get(rec, path)
            if paths.equal(c, r):
                continue
            if path in ("date", "end_date") and isinstance(c, str) and isinstance(r, str) and r.startswith(c):
                continue  # a coarser date that agrees (2026 vs 2026-08) adds nothing
            if path in locked or paths.top(path) in locked:
                changes.append({"field": path, "suppressed": True})
                continue
            origin = paths.origin_of(rec, path)
            change = {"field": path, "before": r, "after": c}
            if model.is_empty(r):
                action = "fill"
            elif prev is not None:
                p = prev.get(path)
                if paths.equal(p, c):
                    continue  # source unchanged; registry was edited locally
                if paths.equal(p, r):
                    if origin not in (None, cand.source) and self.priority(origin, path) > self.priority(cand.source, path):
                        continue
                    action = "update"
                else:
                    conflicts.append(change)
                    continue
            else:
                if origin == MANUAL or self.priority(cand.source, path) <= self.priority(origin, path):
                    continue
                action = "update"
            if path == "visibility" and r == "private" and c == "public":
                widen.append(change)
                continue
            if paths.top(path) == "title" and action == "update":
                thr = float(self.policy.get("title_change_review_below", 0.6))
                if title_similarity(r, c) < thr:
                    titles.append(change)
                    continue
            change["action"] = action
            changes.append(change)

        reviews: list[_Op] = []
        rid = rec["id"]
        if conflicts:
            reviews.append(self._review_op(
                "conflict", cand, fp=fingerprint("conflict", cand.key, rid, conflicts),
                summary=f"{rid}: {', '.join(c['field'] for c in conflicts)} changed on both sides",
                record=rid, changes=conflicts))
        if widen:
            reviews.append(self._review_op(
                "visibility_widening", cand, fp=fingerprint("widen", cand.key, rid),
                summary=f"{rid}: {cand.source} marks this record public", record=rid, changes=widen))
        if titles:
            reviews.append(self._review_op(
                "title_change", cand, fp=fingerprint("title", cand.key, rid, titles),
                summary=f"{rid}: substantial title change", record=rid, changes=titles))
        return changes, reviews

    def _plan_deletions(self, result: SourceResult, snaps: Snapshots, incoming: set[str]) -> list[_Op]:
        ops = []
        for ref, s in sorted(snaps.data.items()):
            if ref in incoming or s.get("kind") not in result.kinds:
                continue
            rid = s.get("record")
            ops.append(_Op("snapshot", cand=Candidate(result.source, ref, s.get("kind", ""), {}),
                           record_id=None, changes=[{"drop": True}]))
            if rid and rid in self.reg.records:
                title = model.text(self.reg.records[rid].get("title"))
                ops.append(_Op("review", review={
                    "type": "deletion_candidate", "source": result.source,
                    "fp": fingerprint("delete", result.source, ref, rid),
                    "summary": f"{rid} ({title!r}) is no longer listed by {result.source}",
                    "ref": ref, "record": rid}))
        return ops

    def _review_op(self, type_: str, cand: Candidate, *, fp: str, summary: str, **extra: Any) -> _Op:
        return _Op("review", cand=cand, review={
            "type": type_, "source": cand.source, "fp": fp, "summary": summary,
            "ref": cand.ref,
            "candidate": {"kind": cand.kind, "data": model.prune(cand.data)},
            "evidence": cand.evidence or None,
            **extra})

    def _new_record(self, cand: Candidate, data: dict[str, Any], provisional: dict[str, Record]) -> Record:
        seed = cand.key
        rid = self.reg.new_id(cand.kind, data.get("title"), data.get("date"), seed)
        while rid in provisional:
            seed += "+"
            rid = self.reg.new_id(cand.kind, data.get("title"), data.get("date"), seed)
        rec: Record = {"id": rid, "kind": cand.kind}
        for k, v in data.items():
            if k != "visibility":
                rec[k] = v
        rec["visibility"] = self.initial_visibility(cand)
        rec["verification"] = "verified"
        rec["origin"] = {"*": cand.source}
        rec["sources"] = [{"source": cand.source, "ref": cand.ref}]
        ts = now_iso()
        rec["created_at"] = ts
        rec["updated_at"] = ts
        return rec

    # ------------------------------------------------------------------ execution
    def _execute(self, op: _Op, snaps: Snapshots, report: Report) -> None:
        if op.kind == "create":
            assert op.record and op.cand
            self.reg.put(op.record)
            self.journal.log("create", op.record["id"], source=op.cand.source,
                             evidence={"ref": op.cand.ref})
            report.created.append(op.record["id"])
        elif op.kind == "update":
            assert op.cand and op.record_id
            rec = self.reg.records[op.record_id]
            applied = []
            for ch in op.changes:
                if ch.get("suppressed"):
                    report.suppressed.append(f"{op.record_id}:{ch['field']}")
                    continue
                paths.set_(rec, ch["field"], ch["after"])
                paths.set_origin(rec, ch["field"], op.cand.source)
                applied.append({k: ch[k] for k in ("field", "before", "after") if k in ch})
            linked = self._add_source(rec, op.cand)
            if op.relink_from:
                rec["sources"] = [s for s in rec["sources"]
                                  if not (s["source"] == op.cand.source and s["ref"] in op.relink_from)]
            if not applied and not linked and not op.relink_from:
                return
            rec["updated_at"] = now_iso()
            self.reg.put(rec)
            if applied:
                report.updated[op.record_id] = applied
                self.journal.log("update", op.record_id, source=op.cand.source, changes=applied,
                                 evidence={"ref": op.cand.ref})
            if linked:
                report.linked.append(op.record_id)
                self.journal.log("link", op.record_id, source=op.cand.source,
                                 evidence={"ref": op.cand.ref})
        elif op.kind == "review":
            r = dict(op.review or {})
            type_, source, fp, summary = r.pop("type"), r.pop("source"), r.pop("fp"), r.pop("summary")
            item_id = self.inbox.add(type_, source=source, fp=fp, summary=summary, **r)
            if item_id:
                report.queued.append(item_id)
                self.journal.log("queue", r.get("record"), source=source, reason=type_,
                                 evidence={"inbox": item_id})
        elif op.kind == "snapshot":
            assert op.cand
            if op.changes and op.changes[0].get("drop"):
                snaps.drop(op.cand.ref)
                return
            snaps.put(op.cand.ref, op.cand.kind, op.record_id, op.changes[0]["flat"])
            rid = op.record_id
            done = (*report.updated, *report.created, *report.linked)
            if rid and rid not in done:
                report.unchanged += 1

    @staticmethod
    def _add_source(rec: Record, cand: Candidate) -> bool:
        sources = rec.setdefault("sources", [])
        if any(s["source"] == cand.source and s["ref"] == cand.ref for s in sources):
            return False
        sources.append({"source": cand.source, "ref": cand.ref})
        sources.sort(key=lambda s: (s["source"], s["ref"]))
        return True


def link_versions(reg: Registry, journal: Journal) -> list[str]:
    """Relate preprints to their published versions via shared arXiv ids (spec 3)."""
    from .match import is_preprint

    by_arxiv: dict[str, dict[str, list[Record]]] = {}
    for rec in reg.records.values():
        a = normalize.arxiv((rec.get("identifiers") or {}).get("arxiv"))
        if a:
            side = "pre" if is_preprint(rec) else "pub"
            by_arxiv.setdefault(a, {}).setdefault(side, []).append(rec)
    changed = []
    for a, sides in sorted(by_arxiv.items()):
        if len(sides.get("pub", [])) != 1:
            continue
        pub = sides["pub"][0]
        for pre in sides.get("pre", []):
            rel = {"type": "version_of", "id": pub["id"]}
            rels = pre.setdefault("relations", [])
            if rel not in rels:
                rels.append(rel)
                pre["updated_at"] = now_iso()
                reg.put(pre)
                journal.log("relate", pre["id"], reason=f"arXiv {a}", evidence=rel)
                changed.append(pre["id"])
    return changed
