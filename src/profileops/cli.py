"""profileops command line interface."""

from __future__ import annotations

import json
import os
import shutil
import sys
from importlib import resources
from pathlib import Path
from typing import Annotated

import typer

from . import __version__
from .core import model
from .core.config import CONFIG_FILE, Workspace, load_workspace, now_iso
from .core.reconcile import Report, SafetyError
from .core.storage import LockedError, dump_yaml

app = typer.Typer(
    help="profileops: researcher profile registry (import, reconcile, validate, publish).",
    no_args_is_help=True,
    add_completion=False,
)
inbox_app = typer.Typer(help="Exception queue: items waiting for a decision.", no_args_is_help=True)
export_app = typer.Typer(help="Write individual outputs.", no_args_is_help=True)
app.add_typer(inbox_app, name="inbox")
app.add_typer(export_app, name="export")

RootOpt = Annotated[Path | None, typer.Option("--root", "-C", help="Data workspace (default: search upwards for profileops.yaml)")]


def _out(msg: str = "") -> None:
    sys.stdout.write(msg + "\n")


def _err(msg: str) -> None:
    sys.stderr.write(msg + "\n")


def _ws(root: Path | None) -> Workspace:
    try:
        return load_workspace(root)
    except FileNotFoundError as e:
        _err(f"error: {e}")
        raise typer.Exit(2) from e


def _print_report(r: Report, verbose: bool) -> None:
    _out(r.summary())
    for w in r.warnings:
        _out(f"  warning: {w}")
    if verbose:
        for rid in r.created:
            _out(f"  + {rid}")
        for rid, ch in r.updated.items():
            _out(f"  ~ {rid}: " + ", ".join(c["field"] for c in ch))
        for rid in r.linked:
            _out(f"  = {rid} (linked)")
        for s in r.suppressed:
            _out(f"  ! {s} (locked, not changed)")
    for i in r.queued:
        _out(f"  ? inbox {i}")


def _version_cb(value: bool) -> None:
    if value:
        _out(f"profileops {__version__}")
        raise typer.Exit()


@app.callback()
def main(version: Annotated[bool, typer.Option("--version", callback=_version_cb, is_eager=True)] = False) -> None:
    # Japanese titles must not turn into mojibake on Windows consoles (cp932).
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except (AttributeError, ValueError):
            pass


# --------------------------------------------------------------------------- init
@app.command()
def init(
    directory: Annotated[Path, typer.Argument(help="Directory for the new data workspace")] = Path("."),
    force: Annotated[bool, typer.Option(help="Overwrite existing scaffold files")] = False,
) -> None:
    """Create a private data workspace (profileops-data) with config, folders and CI workflow."""
    d = directory.resolve()
    d.mkdir(parents=True, exist_ok=True)
    tpl = resources.files("profileops") / "templates" / "init"
    files = {
        CONFIG_FILE: "profileops.yaml",
        ".gitignore": "gitignore",
        "README.md": "README.md",
        "AGENTS.md": "AGENTS.md",
        ".github/workflows/profileops.yml": "workflow.yml",
    }
    for dst, src in files.items():
        p = d / dst
        if p.exists() and not force:
            _out(f"skip   {dst} (exists)")
            continue
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text((tpl / src).read_text(encoding="utf-8"), encoding="utf-8", newline="\n")
        _out(f"create {dst}")
    for sub in ("registry/records", "inbox", "sync-state", "journal"):
        (d / sub).mkdir(parents=True, exist_ok=True)
        keep = d / sub / ".gitkeep"
        if not any((d / sub).iterdir()):
            keep.write_text("", encoding="utf-8")
    _out(f"\nWorkspace ready at {d}. Next: edit {CONFIG_FILE}, then "
         "`profileops import researchmap <export.jsonl> --dry-run`.")


# --------------------------------------------------------------------------- import / fetch
@app.command("import")
def import_(
    source: Annotated[str, typer.Argument(help="Source format: researchmap")],
    path: Annotated[Path, typer.Argument(help="Export file, directory or .zip", exists=True)],
    dry_run: Annotated[bool, typer.Option("--dry-run", "-n", help="Show what would change; write nothing")] = False,
    partial: Annotated[bool, typer.Option(help="The file is not a complete export (disables deletion candidates)")] = False,
    allow_bulk: Annotated[bool, typer.Option(help="Allow changes beyond the safety limits")] = False,
    zip_password: Annotated[str | None, typer.Option(
        envvar="PROFILEOPS_ZIP_PASSWORD", help="Password of an encrypted researchmap export zip")] = None,
    verbose: Annotated[bool, typer.Option("--verbose", "-v")] = False,
    root: RootOpt = None,
) -> None:
    """Import an exported file (researchmap JSON / JSON Lines, or its zip)."""
    from .core import pipeline

    ws = _ws(root)
    if source != "researchmap":
        _err(f"error: unsupported import source {source!r} (supported: researchmap)")
        raise typer.Exit(2)
    try:
        result = pipeline.researchmap_from_file(ws, path, complete=False if partial else None,
                                                password=zip_password)
    except ValueError as e:
        _err(f"error: {e}")
        raise typer.Exit(2) from e
    _run_apply(ws, [result], dry_run=dry_run, allow_bulk=allow_bulk, verbose=verbose)


def _run_apply(ws: Workspace, results, *, dry_run: bool, allow_bulk: bool, verbose: bool,
               actor: str = "profileops") -> pipeline.RunResult:  # noqa: F821
    from .core import pipeline

    try:
        run = pipeline.apply_results(ws, results, dry_run=dry_run, allow_bulk=allow_bulk, actor=actor)
    except SafetyError as e:
        _err(f"stopped: {e}")
        raise typer.Exit(3) from e
    except LockedError as e:
        _err(f"error: {e}")
        raise typer.Exit(4) from e
    for r in run.reports:
        _print_report(r, verbose or dry_run)
    if run.profile_changes:
        _out(f"profile: updated {', '.join(run.profile_changes)}")
    if run.relations:
        _out(f"relations: linked {len(run.relations)} preprint(s) to published versions")
    if dry_run:
        _out("(dry run: nothing was written)")
    return run


@app.command()
def fetch(
    sources: Annotated[list[str] | None, typer.Argument(help="Sources (default: all enabled)")] = None,
    dry_run: Annotated[bool, typer.Option("--dry-run", "-n")] = False,
    allow_bulk: Annotated[bool, typer.Option()] = False,
    verbose: Annotated[bool, typer.Option("--verbose", "-v")] = False,
    root: RootOpt = None,
) -> None:
    """Fetch from online sources (researchmap API, ORCID, Crossref, OpenAlex, GitHub) and reconcile."""
    from .core import pipeline

    ws = _ws(root)
    results, errors = pipeline.fetch(ws, sources or None)
    for e in errors:
        _err(f"fetch failed: {e}")
    if results:
        _run_apply(ws, results, dry_run=dry_run, allow_bulk=allow_bulk, verbose=verbose)
    if errors:
        raise typer.Exit(1)


@app.command()
def submit(
    path: Annotated[Path, typer.Argument(help="JSON file with candidates (see agents/candidate.schema.json)", exists=True)],
    agent: Annotated[str, typer.Option(help="Name of the submitting agent")] = "agent",
    dry_run: Annotated[bool, typer.Option("--dry-run", "-n")] = False,
    root: RootOpt = None,
) -> None:
    """Submit candidates from an agent or a script. Everything new goes to the inbox."""
    from .sources.base import Candidate, SourceResult

    ws = _ws(root)
    doc = json.loads(path.read_text(encoding="utf-8"))
    items = doc.get("candidates", doc) if isinstance(doc, dict) else doc
    res = SourceResult("agent")
    for n, it in enumerate(items):
        if it.get("kind") not in model.KINDS or not isinstance(it.get("data"), dict):
            _err(f"error: candidate {n}: needs kind (one of {', '.join(model.KINDS)}) and data")
            raise typer.Exit(2)
        ev = dict(it.get("evidence") or {})
        ev["agent"] = agent
        res.candidates.append(Candidate("agent", str(it.get("ref") or f"{agent}:{n}"), it["kind"],
                                        it["data"], evidence=ev))
    _run_apply(ws, [res], dry_run=dry_run, allow_bulk=False, verbose=True, actor=f"agent:{agent}")


# --------------------------------------------------------------------------- validate / status / show
@app.command()
def validate(root: RootOpt = None) -> None:
    """Check the registry (schema, dates, identifiers, duplicate DOIs, relations)."""
    from .core.registry import Registry, RegistryError
    from .core.validate import validate as run

    ws = _ws(root)
    try:
        reg = Registry(ws).load()
    except RegistryError as e:
        _err(f"[error] {e}")
        raise typer.Exit(1) from e
    issues = run(reg)
    for i in issues:
        _out(str(i))
    errors = sum(1 for i in issues if i.level == "error")
    _out(f"{len(reg.records)} records, {errors} error(s), {len(issues) - errors} warning(s)")
    if errors:
        raise typer.Exit(1)


@app.command()
def status(json_out: Annotated[bool, typer.Option("--json")] = False, root: RootOpt = None) -> None:
    """Summary: record counts, inbox, source sync state, items missing from researchmap."""
    from .core import pipeline

    ws = _ws(root)
    s = pipeline.status(ws)
    if json_out:
        _out(json.dumps(s, ensure_ascii=False, indent=2))
        return
    _out(f"records: {s['records']} ({s['public_records']} public)")
    for k, v in s["by_kind"].items():
        _out(f"  {k:<14} {v}")
    _out(f"inbox: {sum(s['inbox'].values())} open" + (f" ({', '.join(f'{k} {v}' for k, v in s['inbox'].items())})" if s["inbox"] else ""))
    for src, v in s["sources"].items():
        _out(f"source {src}: {v['items']} items seen, {v['linked']} linked to records")
    if s["not_in_researchmap"]:
        _out(f"not yet in researchmap: {len(s['not_in_researchmap'])} public record(s) "
             "(see build/sync/researchmap-import.jsonl)")
    if not s["profile"]:
        _out("profile: empty (import researchmap or edit registry/profile.yaml)")


@app.command()
def show(record_id: str, root: RootOpt = None) -> None:
    """Print one record."""
    from .core.registry import Registry

    ws = _ws(root)
    reg = Registry(ws).load()
    if record_id not in reg.records:
        _err(f"error: no record {record_id!r}")
        raise typer.Exit(1)
    _out(dump_yaml(model.ordered(reg.records[record_id])).rstrip())


@app.command("list")
def list_(
    kind: Annotated[str | None, typer.Option("--kind", "-k")] = None,
    private: Annotated[bool, typer.Option(help="Only non-public records")] = False,
    root: RootOpt = None,
) -> None:
    """List records (id, date, visibility, title)."""
    from .core.registry import Registry
    from .exporters.public import is_public

    ws = _ws(root)
    reg = Registry(ws).load()
    for r in reg.sorted_records():
        if kind and r["kind"] != kind:
            continue
        pub = is_public(r, ws.config)
        if private and pub:
            continue
        mark = "P" if pub else "-"
        _out(f"{mark} {str(r.get('date') or ''):<10} {r['id']:<50} {model.text(r.get('title'))[:70]}")


@app.command()
def new(
    kind: Annotated[str, typer.Argument(help=f"One of: {', '.join(model.KINDS)}")],
    title_en: Annotated[str | None, typer.Option("--en", help="English title")] = None,
    title_ja: Annotated[str | None, typer.Option("--ja", help="Japanese title")] = None,
    date: Annotated[str | None, typer.Option(help="YYYY[-MM[-DD]]")] = None,
    status_: Annotated[str | None, typer.Option("--status")] = None,
    public: Annotated[bool, typer.Option("--public", help="Mark public now (default: private)")] = False,
    root: RootOpt = None,
) -> None:
    """Create a manual record (e.g. news, research theme, accepted paper) and print its path."""
    from .core import normalize
    from .core.journal import Journal
    from .core.registry import Registry

    ws = _ws(root)
    if kind not in model.KINDS:
        _err(f"error: unknown kind {kind!r}")
        raise typer.Exit(2)
    title = {k: v for k, v in (("en", title_en), ("ja", title_ja)) if v}
    if not title:
        _err("error: give --en and/or --ja")
        raise typer.Exit(2)
    reg = Registry(ws).load()
    d = normalize.date(date) if date else None
    rid = reg.new_id(kind, title, d, f"manual:{now_iso()}:{title}")
    ts = now_iso()
    rec = {"id": rid, "kind": kind, "title": title, "date": d, "status": status_,
           "visibility": "public" if public else "private", "verification": "verified",
           "origin": {"*": "manual"}, "sources": [{"source": "manual", "ref": rid}],
           "created_at": ts, "updated_at": ts}
    reg.put(model.prune(rec))
    reg.save()
    j = Journal(ws.journal_dir, actor="user")
    j.log("create", rid, source="manual")
    j.flush()
    _out(str(reg.paths[rid]))


@app.command()
def lock(record_id: str, fields: list[str], unlock: Annotated[bool, typer.Option("--unlock")] = False,
         root: RootOpt = None) -> None:
    """Protect fields of a record from automatic updates (or --unlock them)."""
    from .core.journal import Journal
    from .core.registry import Registry

    ws = _ws(root)
    reg = Registry(ws).load()
    rec = reg.records.get(record_id)
    if rec is None:
        _err(f"error: no record {record_id!r}")
        raise typer.Exit(1)
    locked = set(rec.get("locked") or [])
    locked = locked - set(fields) if unlock else locked | set(fields)
    rec["locked"] = sorted(locked)
    if not unlock:
        for f in fields:
            from .core import paths

            paths.set_origin(rec, f, "manual")
    reg.put(rec)
    reg.save()
    j = Journal(ws.journal_dir, actor="user")
    j.log("unlock" if unlock else "lock", record_id, changes=[{"field": f} for f in fields])
    j.flush()
    _out(f"{record_id}: locked = {rec['locked']}")


# --------------------------------------------------------------------------- inbox
@inbox_app.command("list")
def inbox_list(root: RootOpt = None) -> None:
    from .core.inbox import Inbox

    ws = _ws(root)
    items = Inbox(ws).load().open_items()
    if not items:
        _out("inbox is empty")
    for i in items:
        _out(f"{i['id']:<44} {i['type']:<20} {i['summary']}")


@inbox_app.command("show")
def inbox_show(item_id: str, root: RootOpt = None) -> None:
    from .core.inbox import ITEM_TYPES, Inbox

    ws = _ws(root)
    ib = Inbox(ws).load()
    if item_id not in ib.items:
        _err(f"error: no open item {item_id!r}")
        raise typer.Exit(1)
    item = ib.items[item_id]
    _out(f"# {ITEM_TYPES.get(item['type'], item['type'])}")
    _out(dump_yaml(item).rstrip())
    hints = {
        "new_record": "approve: create it (add --public to publish) | reject: never propose again",
        "possible_duplicate": "approve: create as new | approve --merge-into <id>: same item | reject",
        "ambiguous_match": "approve --merge-into <id> | reject",
        "source_duplicate": "approve: link both to the record | reject",
        "conflict": "approve [--field f]: take the source value | reject: keep the registry value",
        "visibility_widening": "approve: make it public | reject: keep private",
        "title_change": "approve: take the new title | reject: keep",
        "proposed_update": "approve [--field f]: apply the proposed values | reject",
        "deletion_candidate": "approve: delete the record | reject: keep it",
    }
    _out(f"\n{hints.get(item['type'], '')}")


@inbox_app.command("approve")
def inbox_approve(
    item_id: str,
    merge_into: Annotated[str | None, typer.Option("--merge-into")] = None,
    public: Annotated[bool, typer.Option("--public", help="Create as public (new_record)")] = False,
    field: Annotated[list[str] | None, typer.Option("--field", help="Only these fields (conflict)")] = None,
    root: RootOpt = None,
) -> None:
    from .core import review
    from .core.inbox import Inbox
    from .core.journal import Journal
    from .core.registry import Registry

    ws = _ws(root)
    reg = Registry(ws).load()
    ib = Inbox(ws).load()
    j = Journal(ws.journal_dir, actor=os.environ.get("PROFILEOPS_ACTOR", "user"))
    try:
        msg = review.approve(reg, ib, j, item_id, merge_into=merge_into,
                             visibility="public" if public else None, fields=field)
    except review.ReviewError as e:
        _err(f"error: {e}")
        raise typer.Exit(1) from e
    reg.save()
    ib.save()
    j.flush()
    _out(msg)


@inbox_app.command("reject")
def inbox_reject(item_id: str, note: Annotated[str | None, typer.Option()] = None,
                 root: RootOpt = None) -> None:
    from .core import review
    from .core.inbox import Inbox
    from .core.journal import Journal

    ws = _ws(root)
    ib = Inbox(ws).load()
    j = Journal(ws.journal_dir, actor=os.environ.get("PROFILEOPS_ACTOR", "user"))
    try:
        msg = review.reject(ib, j, item_id, note)
    except review.ReviewError as e:
        _err(f"error: {e}")
        raise typer.Exit(1) from e
    ib.save()
    j.flush()
    _out(msg)


# --------------------------------------------------------------------------- build / export
@app.command()
def build(
    out: Annotated[Path | None, typer.Option(help="Output directory (default: build/)")] = None,
    pdf: Annotated[bool, typer.Option(help="Also print the CV to PDF (needs Chrome/Edge)")] = False,
    root: RootOpt = None,
) -> None:
    """Generate the public website, data files, CV and sync files; then check for leaks."""
    from .core import pipeline

    ws = _ws(root)
    res = pipeline.build(ws, out, pdf=pdf)
    _out(f"built {len(res.files)} files in {res.out}")
    for p in res.pdf:
        _out(f"pdf    {p}")
    if pdf and not res.pdf:
        _out("pdf    skipped (no Chrome/Edge found; set PROFILEOPS_BROWSER)")
    if res.leaks:
        for leak in res.leaks:
            _err(f"LEAK: {leak}")
        _err("build output contains non-public text; do not deploy it.")
        raise typer.Exit(5)
    _out("leak check: ok")


@app.command("check-leaks")
def check_leaks(directory: Path, root: RootOpt = None) -> None:
    """Scan a directory (e.g. the site to deploy) for text of non-public records."""
    from .core.registry import Registry
    from .exporters import public

    ws = _ws(root)
    reg = Registry(ws).load()
    data = public.build_dataset(ws, reg)
    leaks = public.check_leaks(directory, public.private_strings(ws, reg, data))
    for leak in leaks:
        _err(f"LEAK: {leak}")
    if leaks:
        raise typer.Exit(5)
    _out("leak check: ok")


@export_app.command("bibtex")
def export_bibtex(lang: str = "en", root: RootOpt = None) -> None:
    """Public publications as BibTeX (stdout)."""
    from .core.registry import Registry
    from .exporters import formats, public

    ws = _ws(root)
    sys.stdout.write(formats.to_bibtex(public.build_dataset(ws, Registry(ws).load()), lang))


@export_app.command("csv")
def export_csv(root: RootOpt = None) -> None:
    """Public records as CSV (stdout)."""
    from .core.registry import Registry
    from .exporters import formats, public

    ws = _ws(root)
    sys.stdout.write(formats.to_csv(public.build_dataset(ws, Registry(ws).load())))


@export_app.command("json")
def export_json(root: RootOpt = None) -> None:
    """The public dataset (stdout)."""
    from .core.registry import Registry
    from .exporters import formats, public

    ws = _ws(root)
    sys.stdout.write(formats.to_json(public.build_dataset(ws, Registry(ws).load())))


@export_app.command("researchmap")
def export_researchmap(root: RootOpt = None) -> None:
    """JSON Lines for researchmap's import screen: public records researchmap does not have."""
    from .core.registry import Registry
    from .exporters import formats, public

    ws = _ws(root)
    reg = Registry(ws).load()
    rm_ids = {rid for rid, r in reg.records.items()
              if any(s["source"] == "researchmap" for s in r.get("sources") or [])}
    for line in formats.researchmap_import_lines(public.build_dataset(ws, reg), rm_ids):
        _out(line)


@app.command()
def preview(port: int = 8000, root: RootOpt = None) -> None:
    """Serve build/site locally."""
    import functools
    import http.server

    ws = _ws(root)
    site = ws.build_dir / "site"
    if not site.exists():
        _err("error: run `profileops build` first")
        raise typer.Exit(1)
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(site))
    _out(f"serving {site} at http://localhost:{port}/ (Ctrl+C to stop)")
    http.server.ThreadingHTTPServer(("127.0.0.1", port), handler).serve_forever()


# --------------------------------------------------------------------------- run (CI)
@app.command()
def run(
    ci: Annotated[bool, typer.Option(help="CI mode: write a GitHub job summary")] = False,
    no_fetch: Annotated[bool, typer.Option(help="Skip online sources (a new export file is still imported)")] = False,
    root: RootOpt = None,
) -> None:
    """Scheduled pipeline: export file / online sources -> reconcile -> validate -> build -> leak check.

    A new researchmap export in sources.researchmap.export_dir is imported once and
    replaces the researchmap API for that run. A source failure is reported and the
    others continue; the last good registry and site stay untouched for that source (spec 11).
    """
    from .core import pipeline
    from .core.registry import Registry
    from .core.validate import validate as run_validate

    ws = _ws(root)
    lines = [f"## profileops run ({now_iso()})", ""]
    results, errors, drop = pipeline.collect(ws, online=not no_fetch)
    if drop:
        lines.append(f"- researchmap export file: {drop[0].name}")
    if results:
        try:
            run_res = pipeline.apply_results(ws, results, actor="profileops-ci")
            for r in run_res.reports:
                lines.append(f"- {r.summary()}")
                lines += [f"  - inbox: {i}" for i in r.queued]
            if drop:
                pipeline.mark_drop_imported(ws, *drop)
        except SafetyError as e:
            errors.append(str(e))
    issues = run_validate(Registry(ws).load())
    n_err = sum(1 for i in issues if i.level == "error")
    lines.append(f"- validate: {n_err} error(s), {len(issues) - n_err} warning(s)")
    if n_err:
        errors.append("registry has validation errors; site not rebuilt")
        for i in issues:
            _err(str(i))
    else:
        res = pipeline.build(ws)
        if res.leaks:
            errors += [f"leak: {x}" for x in res.leaks]
            shutil.rmtree(res.out / "site", ignore_errors=True)  # never deploy a leaking build
        lines.append(f"- build: {len(res.files)} files, leak check {'FAILED' if res.leaks else 'ok'}")
    s = pipeline.status(ws)
    lines.append(f"- inbox open: {sum(s['inbox'].values())}")
    for e in errors:
        lines.append(f"- **error**: {e}")
    text = "\n".join(lines) + "\n"
    _out(text)
    if ci and os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write(text)
    if errors:
        raise typer.Exit(1)


if __name__ == "__main__":
    app()
