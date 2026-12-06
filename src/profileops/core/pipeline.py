"""High-level operations used by the CLI and CI: import, fetch, build, status."""

from __future__ import annotations

import hashlib
import os
import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from ..exporters import formats, public
from ..exporters.site import SiteBuilder, html_to_pdf
from ..sources import github as gh
from ..sources import researchmap as rm
from ..sources import scholarly
from ..sources.base import SourceResult
from . import model
from .config import Workspace, now, now_iso
from .http import Http, HttpError
from .inbox import Inbox
from .journal import Journal
from .profile import merge_profile
from .reconcile import Reconciler, Report, link_versions
from .registry import Registry
from .storage import load_yaml, process_lock, write_text_if_changed, write_yaml

SOURCES = ("researchmap", "orcid", "crossref", "openalex", "github")


@dataclass
class RunResult:
    reports: list[Report] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    profile_changes: list[str] = field(default_factory=list)
    relations: list[str] = field(default_factory=list)
    saved: list[Path] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return bool(self.saved) or any(r.changed for r in self.reports)


class _Session:
    """Load registry + inbox, run work, save everything at once (or nothing in dry-run)."""

    def __init__(self, ws: Workspace, *, dry_run: bool, actor: str):
        self.ws = ws
        self.dry_run = dry_run
        self.reg = Registry(ws).load()
        self.inbox = Inbox(ws).load()
        self.journal = Journal(ws.journal_dir, actor=actor, dry_run=dry_run)

    def save(self) -> list[Path]:
        if self.dry_run:
            return []
        saved = self.reg.save()
        self.inbox.save()
        self.journal.flush()
        return saved


def apply_results(ws: Workspace, results: list[SourceResult], *, dry_run: bool = False,
                  allow_bulk: bool = False, actor: str = "profileops") -> RunResult:
    run = RunResult()
    lock = process_lock(ws.root) if not dry_run else _nullcontext()
    with lock:
        s = _Session(ws, dry_run=dry_run, actor=actor)
        rec = Reconciler(ws, s.reg, s.inbox, s.journal, allow_bulk=allow_bulk)
        for result in results:
            run.reports.append(rec.apply(result))
            if result.profile:
                run.profile_changes += merge_profile(ws, s.reg, s.inbox, s.journal, result.source,
                                                     result.profile)
            if result.metrics and not dry_run:
                save_metrics(ws, result.metrics)
        run.relations = link_versions(s.reg, s.journal)
        run.saved = s.save()
    return run


class _nullcontext:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


# --------------------------------------------------------------------------- sources
def researchmap_from_file(ws: Workspace, path: Path, complete: bool | None = None,
                          password: str | None = None) -> SourceResult:
    result = rm.parse(path, password)
    if complete is None:
        complete = bool(ws.source_cfg("researchmap").get("complete", True))
    result.complete = complete
    return result


def fetch(ws: Workspace, names: list[str] | None = None, http: Http | None = None,
          exclude: tuple[str, ...] = ()) -> tuple[list[SourceResult], list[str]]:
    cfg = ws.config
    http = http or Http.from_config(cfg, token=os.environ.get("GITHUB_TOKEN"))
    researcher = cfg["researcher"]
    selected = [n for n in names or [n for n in SOURCES if ws.source_cfg(n).get("enabled")] if n not in exclude]
    results: list[SourceResult] = []
    errors: list[str] = []
    orcid = ws.source_cfg("orcid").get("id") or researcher.get("orcid")
    for name in selected:
        try:
            if name == "researchmap":
                permalink = ws.source_cfg("researchmap").get("permalink") or researcher.get("researchmap_permalink")
                if not permalink:
                    raise ValueError("researchmap permalink is not configured")
                results.append(rm.fetch_api(permalink, http))
            elif name == "orcid":
                if not orcid:
                    raise ValueError("ORCID iD is not configured")
                results.append(scholarly.orcid_works(orcid, http))
            elif name == "crossref":
                res = SourceResult("crossref")
                if orcid:
                    res.candidates += scholarly.crossref_by_orcid(orcid, http)
                reg = Registry(ws).load()
                have = {c.ref for c in res.candidates}
                todo = sorted({f"{(r.get('identifiers') or {}).get('doi')}" for r in reg.records.values()
                               if (r.get("identifiers") or {}).get("doi")
                               and not any(s["source"] == "crossref" for s in r.get("sources") or [])}
                              - {h.removeprefix("doi:") for h in have})
                res.candidates += scholarly.crossref_dois(todo, http)
                res.kinds = {c.kind for c in res.candidates}
                results.append(res)
            elif name == "openalex":
                if not orcid:
                    raise ValueError("ORCID iD is not configured")
                want_metrics = metrics_due(ws)
                results.append(scholarly.openalex_works(orcid, http, with_metrics=want_metrics))
            elif name == "github":
                gcfg = dict(ws.source_cfg("github"))
                gcfg.setdefault("user", researcher.get("github"))
                if not gcfg.get("user"):
                    gcfg["user"] = researcher.get("github")
                results.append(gh.github_repos(gcfg, http))
            else:
                raise ValueError(f"unknown source {name!r}")
        except (HttpError, ValueError, KeyError) as e:
            # Spec 11: keep the last good state, report the partial failure.
            errors.append(f"{name}: {e}")
    return results, errors


# --------------------------------------------------------------------------- export drop folder
EXPORT_SUFFIXES = (".jsonl", ".json", ".zip")
DROP_STATE = "researchmap-export.yaml"


def researchmap_drop(ws: Workspace) -> tuple[Path, str] | None:
    """The newest researchmap export in `sources.researchmap.export_dir` not imported yet.

    For when the API cannot be used: commit the export file researchmap gives you to this
    folder and the next `run` imports it once. "Newest" is the last file name in sort
    order (researchmap names its exports with the date).
    """
    d = ws.source_cfg("researchmap").get("export_dir")
    folder = ws.root / d if d else None
    if not folder or not folder.is_dir():
        return None
    files = sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in EXPORT_SUFFIXES)
    if not files:
        return None
    digest = hashlib.sha256(files[-1].read_bytes()).hexdigest()
    state = ws.state_dir / DROP_STATE
    if state.exists() and (load_yaml(state) or {}).get("sha256") == digest:
        return None
    return files[-1], digest


def mark_drop_imported(ws: Workspace, path: Path, digest: str) -> None:
    write_yaml(ws.state_dir / DROP_STATE, {"file": path.name, "sha256": digest, "imported_at": now_iso()})


def collect(ws: Workspace, online: bool = True) -> tuple[list[SourceResult], list[str], tuple[Path, str] | None]:
    """Sources for a scheduled run: a new export file, then the enabled online sources.

    A new researchmap export replaces the researchmap API for that run, so an older
    file and the live API never pull the same records back and forth.
    """
    results: list[SourceResult] = []
    errors: list[str] = []
    drop = researchmap_drop(ws)
    if drop:
        try:
            results.append(researchmap_from_file(ws, drop[0], password=os.environ.get("PROFILEOPS_ZIP_PASSWORD")))
        except (ValueError, OSError, zipfile.BadZipFile) as e:
            errors.append(f"researchmap export {drop[0].name}: {e}")
            drop = None
    if not online:
        return results, errors, drop
    fetched, errs = fetch(ws, exclude=("researchmap",) if drop else ())
    return results + fetched, errors + errs, drop


def metrics_due(ws: Workspace) -> bool:
    p = ws.registry_dir / "metrics.yaml"
    if not p.exists():
        return True
    m = load_yaml(p) or {}
    try:
        last = datetime.fromisoformat(str(m.get("fetched_at", "")).replace("Z", "+00:00"))
    except ValueError:
        return True
    days = int(ws.source_cfg("openalex").get("metrics_interval_days", 7))
    return (now() - last).days >= days


def save_metrics(ws: Workspace, metrics: dict[str, Any]) -> None:
    write_yaml(ws.registry_dir / "metrics.yaml", metrics)


# --------------------------------------------------------------------------- build
@dataclass
class BuildResult:
    out: Path
    files: list[Path]
    leaks: list[str]
    pdf: list[Path] = field(default_factory=list)


def build(ws: Workspace, out: Path | None = None, *, pdf: bool = False) -> BuildResult:
    reg = Registry(ws).load()
    data = public.build_dataset(ws, reg)
    out = (out or ws.build_dir).resolve()
    site_dir = out / "site"
    builder = SiteBuilder(data, ws.config)
    files = builder.build(site_dir, assets=ws.root / "assets", static=ws.root / "static")
    data_dir = site_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    exports = {
        "public.json": formats.to_json(data),
        "publications.bib": formats.to_bibtex(data, "en"),
        "publications-ja.bib": formats.to_bibtex(data, "ja"),
        "records.csv": formats.to_csv(data),
    }
    for name, content in exports.items():
        (data_dir / name).write_text(content, encoding="utf-8", newline="\n")
        files.append(data_dir / name)
    # Files for external services (not deployed): researchmap import lines.
    sync_dir = out / "sync"
    rm_ids = {rid for rid, r in reg.records.items()
              if any(s["source"] == "researchmap" for s in r.get("sources") or [])}
    lines = formats.researchmap_import_lines(data, rm_ids)
    write_text_if_changed(sync_dir / "researchmap-import.jsonl", "\n".join(lines) + ("\n" if lines else ""))
    write_text_if_changed(sync_dir / "orcid-import.bib", exports["publications.bib"])
    pdfs: list[Path] = []
    if pdf:
        for lang in builder.langs:
            src = site_dir / ("cv.html" if lang == builder.default_lang else f"{lang}/cv.html")
            dst = out / "cv" / f"cv-{lang}.pdf"
            if src.exists() and html_to_pdf(src, dst):
                pdfs.append(dst)
    leaks = public.check_leaks(out, public.private_strings(ws, reg, data))
    return BuildResult(out, files, leaks, pdfs)


# --------------------------------------------------------------------------- status
def status(ws: Workspace) -> dict[str, Any]:
    reg = Registry(ws).load()
    inbox = Inbox(ws).load()
    by_kind: dict[str, int] = {}
    pub_count = 0
    no_rm = []
    for r in reg.records.values():
        by_kind[r["kind"]] = by_kind.get(r["kind"], 0) + 1
        if public.is_public(r, ws.config):
            pub_count += 1
            if r["kind"] in ("publication", "misc", "presentation", "book", "software") and \
                    not any(s["source"] == "researchmap" for s in r.get("sources") or []):
                no_rm.append(r["id"])
    snaps = {}
    sdir = ws.state_dir / "snapshots"
    if sdir.exists():
        for p in sorted(sdir.glob("*.json")):
            if p.name.endswith(".profile.json"):
                continue
            import json

            d = json.loads(p.read_text(encoding="utf-8"))
            snaps[p.stem] = {"items": len(d), "linked": sum(1 for v in d.values() if v.get("record"))}
    open_items: dict[str, int] = {}
    for i in inbox.open_items():
        open_items[i["type"]] = open_items.get(i["type"], 0) + 1
    return {
        "records": len(reg.records),
        "public_records": pub_count,
        "by_kind": dict(sorted(by_kind.items())),
        "inbox": open_items,
        "sources": snaps,
        "not_in_researchmap": sorted(no_rm),
        "profile": bool(reg.profile and model.text(reg.profile.get("name"))),
    }
