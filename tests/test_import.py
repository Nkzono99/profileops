"""researchmap import: mapping, idempotency, three-way sync, safety rules."""

import copy
import json
import shutil

import pytest
from conftest import (
    EXPORT,
    by_ref,
    export_lines,
    find_line,
    import_file,
    inbox,
    registry,
    write_export,
)

from profileops.core.reconcile import SafetyError


def test_initial_import_maps_everything(ws):
    run = import_file(ws, EXPORT)
    rep = run.reports[0]
    assert len(rep.created) == 16 and not rep.queued
    reg = registry(ws)
    paper = by_ref(reg, "published_papers/1001")
    assert paper["kind"] == "publication" and paper["subtype"] == "journal_article"
    assert paper["identifiers"]["doi"] == "10.1234/jfg.2023.0001"
    assert paper["flags"] == {"refereed": True, "major": True}
    assert paper["visibility"] == "public" and paper["status"] == "published"
    # closed / researchers_only -> private
    assert by_ref(reg, "published_papers/1004")["visibility"] == "private"
    assert by_ref(reg, "presentations/3004")["visibility"] == "private"
    # scheduled vs. done
    assert by_ref(reg, "presentations/3003")["status"] == "planned"
    assert by_ref(reg, "presentations/3001")["status"] == "done"
    assert by_ref(reg, "presentations/3001")["flags"]["invited"] is True
    # same title, different meeting -> two records
    assert by_ref(reg, "presentations/3001")["id"] != by_ref(reg, "presentations/3002")["id"]
    grant = by_ref(reg, "research_projects/4001")
    assert grant["identifiers"]["grant_number"] == "22K12345"
    assert grant["end_date"] == "2025-03" and grant["status"] == "completed"
    # open-ended experience ("9999") has no end date
    assert "end_date" not in by_ref(reg, "research_experience/6001")
    # preprint linked to its published version, not merged
    pre = by_ref(reg, "misc/2001")
    assert pre["relations"] == [{"type": "version_of", "id": paper["id"]}]
    # profile: e-Rad id and account email are never stored
    assert reg.profile["name"] == {"en": "Taro Kenkyu", "ja": "研究 太郎"}
    assert "erad" not in reg.profile.get("identifiers", {})
    assert "secret-private" not in str(reg.profile)


def test_reimport_is_idempotent(ws):
    import_file(ws, EXPORT)
    files = {p: p.read_bytes() for p in ws.root.rglob("*") if p.is_file()}
    run = import_file(ws, EXPORT)
    rep = run.reports[0]
    assert not rep.created and not rep.updated and not rep.queued and rep.unchanged == 16
    assert not run.saved
    after = {p: p.read_bytes() for p in ws.root.rglob("*") if p.is_file()}
    assert after == files  # nothing rewritten, no journal entry -> no commit


def test_dry_run_writes_nothing(ws):
    run = import_file(ws, EXPORT, dry_run=True)
    assert len(run.reports[0].created) == 16
    assert not (ws.root / "registry").exists()
    assert not (ws.root / "sync-state").exists()


def test_external_change_is_applied(ws, tmp_path):
    import_file(ws, EXPORT)
    lines = export_lines()
    find_line(lines, "1002")["merge"]["volume"] = "8"
    run = import_file(ws, write_export(tmp_path / "e.jsonl", lines))
    rec = by_ref(registry(ws), "published_papers/1002")
    assert rec["volume"] == "8"
    assert run.reports[0].updated[rec["id"]] == [{"field": "volume", "before": "7", "after": "8"}]
    journal = (ws.journal_dir / "2026-12.jsonl").read_text(encoding="utf-8")
    assert '"action": "update"' in journal and '"field": "volume"' in journal


def test_local_edit_survives_reimport(ws):
    from profileops.core.storage import write_yaml

    import_file(ws, EXPORT)
    reg = registry(ws)
    rec = by_ref(reg, "published_papers/1002")
    rec["venue"]["en"] = "Fictional Plasma Letters (corrected)"
    write_yaml(reg.paths[rec["id"]], rec)
    run = import_file(ws, EXPORT)
    assert by_ref(registry(ws), "published_papers/1002")["venue"]["en"] == "Fictional Plasma Letters (corrected)"
    assert not run.reports[0].queued


def test_both_sides_changed_is_a_conflict(ws, tmp_path):
    from profileops.core import review
    from profileops.core.journal import Journal
    from profileops.core.storage import write_yaml

    import_file(ws, EXPORT)
    reg = registry(ws)
    rec = by_ref(reg, "published_papers/1002")
    rec["pages"] = "100-113"
    write_yaml(reg.paths[rec["id"]], rec)
    lines = export_lines()
    find_line(lines, "1002")["merge"]["ending_page"] = "120"
    run = import_file(ws, write_export(tmp_path / "e.jsonl", lines))
    assert by_ref(registry(ws), "published_papers/1002")["pages"] == "100-113"  # not overwritten
    items = inbox(ws).open_items()
    assert [i["type"] for i in items] == ["conflict"] and run.reports[0].queued
    # re-running does not queue the same conflict twice
    import_file(ws, write_export(tmp_path / "e.jsonl", lines))
    assert len(inbox(ws).open_items()) == 1
    # approve -> take the source value
    reg, ib = registry(ws), inbox(ws)
    j = Journal(ws.journal_dir, actor="user")
    review.approve(reg, ib, j, items[0]["id"])
    reg.save(), ib.save(), j.flush()
    assert by_ref(registry(ws), "published_papers/1002")["pages"] == "100-120"
    assert not inbox(ws).open_items()


def test_locked_field_is_protected(ws, tmp_path):
    from profileops.core.storage import write_yaml

    import_file(ws, EXPORT)
    reg = registry(ws)
    rec = by_ref(reg, "published_papers/1002")
    rec["locked"] = ["title"]
    write_yaml(reg.paths[rec["id"]], rec)
    lines = export_lines()
    find_line(lines, "1002")["merge"]["paper_title"]["en"] = "Particle simulation of photoelectron sheath layers"
    run = import_file(ws, write_export(tmp_path / "e.jsonl", lines))
    assert by_ref(registry(ws), "published_papers/1002")["title"]["en"] == "Particle simulation of photoelectron sheaths"
    assert run.reports[0].suppressed == [f"{rec['id']}:title.en"]


def test_missing_data_is_not_deletion(ws, tmp_path):
    import_file(ws, EXPORT)
    lines = export_lines()
    del find_line(lines, "1002")["merge"]["volume"]  # field missing upstream
    import_file(ws, write_export(tmp_path / "e.jsonl", lines))
    assert by_ref(registry(ws), "published_papers/1002")["volume"] == "7"
    # partial file: other items are not deletion candidates
    only = [find_line(export_lines(), "1001")]
    import_file(ws, write_export(tmp_path / "one.jsonl", only), complete=False)
    assert len(registry(ws).records) == 16 and not inbox(ws).open_items()


def test_removed_item_becomes_deletion_candidate(ws, tmp_path):
    import_file(ws, EXPORT)
    lines = [x for x in export_lines() if x["insert"].get("id") != "1003"]
    run = import_file(ws, write_export(tmp_path / "e.jsonl", lines))
    assert len(registry(ws).records) == 16  # never deleted automatically
    assert [i["type"] for i in inbox(ws).open_items()] == ["deletion_candidate"]
    assert run.reports[0].queued


def test_mass_disappearance_stops_the_run(ws, tmp_path):
    import_file(ws, EXPORT)
    lines = [x for x in export_lines() if x["insert"]["type"] not in ("published_papers", "presentations", "misc")]
    lines.append(find_line(export_lines(), "1001"))
    with pytest.raises(SafetyError):
        import_file(ws, write_export(tmp_path / "e.jsonl", lines))
    assert len(registry(ws).records) == 16


def test_visibility_widening_needs_approval_narrowing_does_not(ws, tmp_path):
    import_file(ws, EXPORT)
    lines = export_lines()
    find_line(lines, "1004")["merge"]["display"] = "disclosed"
    find_line(lines, "1003")["merge"]["display"] = "closed"
    import_file(ws, write_export(tmp_path / "e.jsonl", lines))
    reg = registry(ws)
    assert by_ref(reg, "published_papers/1004")["visibility"] == "private"
    assert by_ref(reg, "published_papers/1003")["visibility"] == "private"
    assert [i["type"] for i in inbox(ws).open_items()] == ["visibility_widening"]


def test_bulk_update_guard(ws, tmp_path):
    from profileops.core.config import load_workspace

    import_file(ws, EXPORT)
    cfg = ws.root / "profileops.yaml"
    cfg.write_text(cfg.read_text(encoding="utf-8") + "policy:\n  max_auto_updates: 1\n", encoding="utf-8")
    ws2 = load_workspace(ws.root)
    lines = export_lines()
    for rid in ("1001", "1002"):
        find_line(lines, rid)["merge"]["volume"] = "99"
    with pytest.raises(SafetyError):
        import_file(ws2, write_export(tmp_path / "e.jsonl", lines))
    import_file(ws2, write_export(tmp_path / "e.jsonl", lines), allow_bulk=True)
    assert by_ref(registry(ws2), "published_papers/1001")["volume"] == "99"


def test_item_moved_between_types_is_relinked(ws, tmp_path):
    import_file(ws, EXPORT)
    lines = export_lines()
    line = find_line(lines, "1002")
    moved = copy.deepcopy(line)
    moved["insert"] = {"type": "misc", "id": "2099"}
    lines.remove(line)
    lines.append(moved)
    import_file(ws, write_export(tmp_path / "e.jsonl", lines))
    reg = registry(ws)
    rec = by_ref(reg, "misc/2099")
    assert [s["ref"] for s in rec["sources"]] == ["misc/2099"]
    assert len(reg.records) == 16


def test_process_lock(ws):
    from profileops.core.storage import LockedError

    (ws.root / ".profileops.lock").write_text("1")
    with pytest.raises(LockedError):
        import_file(ws, EXPORT)


def test_api_response_shapes(tmp_path):
    import json

    from profileops.sources import researchmap as rm

    doc = {"@type": "published_papers", "items": [
        {"@type": "published_papers", "rm:id": "77", "paper_title": {"en": "A title long enough"},
         "identifiers": {"doi": ["10.1/x"]}, "display": "disclosed"}]}
    p = tmp_path / "list.json"
    p.write_text(json.dumps(doc), encoding="utf-8")
    res = rm.parse(p)
    assert [c.ref for c in res.candidates] == ["published_papers/77"]
    graph = {"family_name": {"en": "Kenkyu"}, "given_name": {"en": "Taro"}, "@graph": [doc]}
    p.write_text(json.dumps(graph), encoding="utf-8")
    res = rm.parse(p)
    assert res.profile["name"]["en"] == "Taro Kenkyu" and len(res.candidates) == 1


def test_encrypted_zip_needs_password(tmp_path):
    import zipfile

    from profileops.sources import researchmap as rm

    p = tmp_path / "plain.zip"
    with zipfile.ZipFile(p, "w") as z:
        z.write(EXPORT, "rm.jsonl")
    assert len(rm.parse(p).candidates) == 16
    # mark the entry as encrypted (flag bit 0) to exercise the error path
    data = bytearray(p.read_bytes())
    for sig in (b"PK\x03\x04", b"PK\x01\x02"):
        i = data.find(sig)
        off = i + (6 if sig == b"PK\x03\x04" else 8)
        data[off] |= 0x1
    enc = tmp_path / "enc.zip"
    enc.write_bytes(bytes(data))
    with pytest.raises(rm.EncryptedZipError, match="password"):
        rm.parse(enc)


def test_export_drop_folder_imported_once_and_replaces_api(ws, monkeypatch):
    from typer.testing import CliRunner

    from profileops.cli import app
    from profileops.core import pipeline

    drop = ws.root / "researchmap-export"
    drop.mkdir()
    (drop / "rm_researchers20261101-1.jsonl").write_text("not the newest\n", encoding="utf-8")
    shutil.copy(EXPORT, drop / "rm_researchers20261201-1.jsonl")
    runner = CliRunner()
    r = runner.invoke(app, ["run", "--no-fetch", "-C", str(ws.root)])
    assert r.exit_code == 0, r.output
    assert "rm_researchers20261201-1.jsonl" in r.output and "16 created" in r.output
    assert (ws.state_dir / "researchmap-export.yaml").exists()
    # The same file is not imported again.
    r = runner.invoke(app, ["run", "--no-fetch", "-C", str(ws.root)])
    assert r.exit_code == 0 and "researchmap export file" not in r.output

    # A new file stands in for the researchmap API in that run.
    seen = {}

    def fake_fetch(ws_, names=None, http=None, exclude=()):
        seen["exclude"] = exclude
        return [], []

    monkeypatch.setattr(pipeline, "fetch", fake_fetch)
    lines = [json.loads(x) for x in EXPORT.read_text(encoding="utf-8").splitlines() if x.strip()]
    (drop / "rm_researchers20261205-1.jsonl").write_text(
        "\n".join(json.dumps(x, ensure_ascii=False) for x in lines) + "\n\n", encoding="utf-8")
    results, errors, got = pipeline.collect(ws)
    assert got and got[0].name == "rm_researchers20261205-1.jsonl" and not errors
    assert seen["exclude"] == ("researchmap",) and results[0].source == "researchmap"


def test_profile_identifiers_merge_per_key(ws, tmp_path):
    from profileops.core import review
    from profileops.core.journal import Journal

    import_file(ws, EXPORT)
    reg = registry(ws)
    prof = dict(reg.profile)
    prof["identifiers"] = {**prof["identifiers"], "google_scholar": "ABCDEFGHIJKL"}
    reg.set_profile(prof)
    reg.save()

    # researchmap changes its own identifier: applied, the hand-added one is kept, no conflict.
    lines = export_lines()
    lines[0]["merge"]["identifiers"]["researcher_id"] = ["A-1234-2020"]
    import_file(ws, write_export(tmp_path / "e2.jsonl", lines))
    ids = registry(ws).profile["identifiers"]
    assert ids["researcher_id"] == "A-1234-2020" and ids["google_scholar"] == "ABCDEFGHIJKL"
    assert ids["orcid"] == "0000-0002-1825-0097"
    assert not inbox(ws).open_items()

    # Changed on both sides: a conflict for that key only, approved into the nested field.
    reg = registry(ws)
    prof = dict(reg.profile)
    prof["identifiers"] = {**prof["identifiers"], "researcher_id": "B-9999-2020"}
    reg.set_profile(prof)
    reg.save()
    lines[0]["merge"]["identifiers"]["researcher_id"] = ["C-5555-2021"]
    import_file(ws, write_export(tmp_path / "e3.jsonl", lines))
    box = inbox(ws)
    (item,) = box.open_items()
    assert [c["field"] for c in item["changes"]] == ["identifiers.researcher_id"]
    reg = registry(ws)
    review.approve(reg, box, Journal(ws.journal_dir, actor="test"), item["id"])
    reg.save()
    ids = registry(ws).profile["identifiers"]
    assert ids["researcher_id"] == "C-5555-2021" and ids["google_scholar"] == "ABCDEFGHIJKL"
    assert "identifiers.researcher_id" not in registry(ws).profile
