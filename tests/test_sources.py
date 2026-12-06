"""ORCID / Crossref / OpenAlex / GitHub adapters and multi-source reconciliation (offline)."""

import json

from conftest import EXPORT, by_ref, import_file, inbox, registry

from profileops.core import model, pipeline
from profileops.core.http import HttpError
from profileops.sources import github, scholarly
from profileops.sources.base import Candidate, SourceResult

ORCID_ID = "0000-0002-1825-0097"


class FakeHttp:
    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def get_json(self, url, headers=None):
        self.calls.append(url)
        for prefix, payload in self.routes.items():
            if url.startswith(prefix):
                if isinstance(payload, Exception):
                    raise payload
                return payload
        raise HttpError(url, 404, "not found")


def crossref_item(doi, title, venue="Journal of Fictional Geophysics", volume="128"):
    return {"DOI": doi, "type": "journal-article", "title": [title], "container-title": [venue],
            "author": [{"given": "Taro", "family": "Kenkyu"}], "issued": {"date-parts": [[2023, 5, 10]]},
            "volume": volume, "issue": "5", "page": "e2023JA000001", "publisher": "Fictional Union"}


def test_orcid_mapping():
    w = {"put-code": 42, "type": "journal-article", "title": {"title": {"value": "A new paper on dust"}},
         "publication-date": {"year": {"value": "2025"}, "month": {"value": "02"}},
         "journal-title": {"value": "Icarus Fictional"},
         "external-ids": {"external-id": [{"external-id-type": "doi", "external-id-value": "10.9999/NEW",
                                           "external-id-relationship": "self"}]}}
    http = FakeHttp({"https://pub.orcid.org/v3.0/": {"group": [{"work-summary": [w]}]}})
    res = scholarly.orcid_works(ORCID_ID, http)
    c = res.candidates[0]
    assert (c.kind, c.ref, c.data["date"], c.data["identifiers"]["doi"]) == ("publication", "doi:10.9999/new", "2025-02", "10.9999/new")


def test_crossref_enriches_existing_record_by_doi(ws):
    import_file(ws, EXPORT)
    cand = scholarly.map_crossref(crossref_item("10.1234/JFG.2023.0001", "Surface charging of lunar craters under solar wind",
                                                venue="Journal of Fictional Geophysics: Planets", volume="129"))
    res = SourceResult("crossref", [cand], kinds={"publication"})
    run = pipeline.apply_results(ws, [res])
    rec = by_ref(registry(ws), "published_papers/1001")
    # Matched by DOI, linked, not duplicated
    assert {s["source"] for s in rec["sources"]} == {"crossref", "researchmap"}
    assert len(registry(ws).records) == 16 and not run.reports[0].created
    # researchmap (curated by the researcher) keeps what is displayed: venue, date, authors
    assert rec["venue"]["en"] == "Journal of Fictional Geophysics" and rec["date"] == "2023-05-10"
    # Crossref wins for volume/issue/pages and fills what is empty (publisher)
    assert rec["volume"] == "129" and rec["origin"]["volume"] == "crossref"
    assert rec["publisher"]["en"] == "Fictional Union"
    # A later researchmap import does not undo the higher-priority value
    import_file(ws, EXPORT)
    assert by_ref(registry(ws), "published_papers/1001")["volume"] == "129"


def test_meeting_abstract_doi_is_a_conference_abstract_and_checked_against_talks(ws):
    import_file(ws, EXPORT)
    reg = registry(ws)
    talk = next(r for r in reg.records.values() if r["kind"] == "presentation")
    title = model.text(talk["title"], "en")
    w = {"put-code": 7, "type": "preprint", "title": {"title": {"value": title}},
         "publication-date": {"year": {"value": str(talk["date"])[:4]}},
         "external-ids": {"external-id": [{"external-id-type": "doi", "external-id-value": "10.5194/epsc2026-1171",
                                           "external-id-relationship": "self"}]}}
    c = scholarly.map_orcid_work(w)
    assert (c.kind, c.data["subtype"]) == ("misc", "conference_abstract")
    run = pipeline.apply_results(ws, [SourceResult("orcid", [c], kinds={"misc"})])
    assert not run.reports[0].created  # not published as a second item; a human decides
    assert any(i["type"] == "possible_duplicate" for i in inbox(ws).open_items())


def test_new_orcid_matched_work_is_created_public(ws):
    import_file(ws, EXPORT)
    c = Candidate("orcid", "doi:10.9/new", "publication",
                  {"title": {"en": "A brand new paper on regolith"}, "date": "2026-10",
                   "status": "published", "identifiers": {"doi": "10.9/new"}})
    run = pipeline.apply_results(ws, [SourceResult("orcid", [c], kinds={"publication"})])
    rid = run.reports[0].created[0]
    assert registry(ws).records[rid]["visibility"] == "public"


def test_untrusted_kind_goes_to_inbox(ws):
    c = Candidate("openalex", "openalex:W1", "dataset", {"title": {"en": "Some dataset of grains"}})
    run = pipeline.apply_results(ws, [SourceResult("openalex", [c], kinds={"dataset"})])
    assert not run.reports[0].created
    assert [i["type"] for i in inbox(ws).open_items()] == ["new_record"]


def test_similar_title_is_possible_duplicate_not_merged(ws):
    import_file(ws, EXPORT)
    c = Candidate("orcid", "put:9", "publication",
                  {"title": {"en": "Surface charging of lunar crater under the solar wind"}, "date": "2023"})
    pipeline.apply_results(ws, [SourceResult("orcid", [c], kinds={"publication"})])
    assert len(registry(ws).records) == 16
    items = inbox(ws).open_items()
    assert items[0]["type"] == "possible_duplicate" and items[0]["matches"]


def test_openalex_mapping_and_metrics():
    work = {"id": "https://openalex.org/W123", "doi": "https://doi.org/10.1234/x", "display_name": "T",
            "type": "article", "publication_date": "2024-01-02", "primary_location": {"source": {"display_name": "J"}},
            "biblio": {"volume": "1", "first_page": "2", "last_page": "3"},
            "authorships": [{"author": {"display_name": "Taro Kenkyu"}}], "cited_by_count": 5}
    http = FakeHttp({"https://api.openalex.org/works": {"results": [work], "meta": {"next_cursor": None}},
                     "https://api.openalex.org/authors/": {"works_count": 1, "cited_by_count": 5,
                                                           "summary_stats": {"h_index": 1}}})
    res = scholarly.openalex_works(ORCID_ID, http)
    c = res.candidates[0]
    assert c.data["pages"] == "2-3" and c.data["identifiers"]["openalex"] == "W123"
    assert res.metrics["h_index"] == 1 and res.metrics["citations_by_doi"] == {"10.1234/x": 5}


def test_github_allowlist_and_release():
    repos = [
        {"name": "emout", "full_name": "U/emout", "html_url": "https://github.com/U/emout", "description": "EMSES output",
         "license": {"spdx_id": "MIT"}, "language": "Python", "created_at": "2020-01-01T00:00:00Z", "topics": []},
        {"name": "private-thing", "full_name": "U/private-thing", "private": True, "html_url": "x", "topics": ["profileops"]},
        {"name": "fork", "full_name": "U/fork", "fork": True, "html_url": "x", "topics": ["profileops"]},
        {"name": "tagged", "full_name": "U/tagged", "html_url": "https://github.com/U/tagged", "topics": ["profileops"],
         "created_at": "2021-01-01T00:00:00Z"},
        {"name": "other", "full_name": "U/other", "html_url": "x", "topics": []},
    ]
    http = FakeHttp({"https://api.github.com/users/U/repos": repos,
                     "https://api.github.com/repos/U/emout/releases/latest": {"tag_name": "v1.2.0"}})
    res = github.github_repos({"user": "U", "repos": ["emout"], "topic": "profileops"}, http)
    names = [c.data["title"]["en"] for c in res.candidates]
    assert names == ["emout", "tagged"]
    assert res.candidates[0].data["extra"] == {"license": "MIT", "language": "Python", "homepage": None,
                                               "latest_release": "v1.2.0"}


def test_fetch_partial_failure_keeps_other_sources(ws):
    cfg = ws.root / "profileops.yaml"
    cfg.write_text(cfg.read_text(encoding="utf-8") +
                   f"sources:\n  orcid: {{enabled: true, id: '{ORCID_ID}'}}\n  openalex: {{enabled: true}}\n",
                   encoding="utf-8")
    from profileops.core.config import load_workspace

    ws2 = load_workspace(ws.root)
    http = FakeHttp({"https://pub.orcid.org/": HttpError("u", 503, "down"),
                     "https://api.openalex.org/works": {"results": [], "meta": {}},
                     "https://api.openalex.org/authors/": {}})
    results, errors = pipeline.fetch(ws2, http=http)
    assert [r.source for r in results] == ["openalex"]
    assert errors and errors[0].startswith("orcid:")


def test_agent_submission_is_always_reviewed(ws, tmp_path):
    from typer.testing import CliRunner

    from profileops.cli import app

    import_file(ws, EXPORT)
    sub = tmp_path / "cands.json"
    sub.write_text(json.dumps({"candidates": [
        {"kind": "presentation", "ref": "mail:2026-11-01",
         "data": {"title": {"en": "A talk found in mail announcements"}, "date": "2026-11-20",
                  "venue": {"en": "Fictional Workshop"}, "status": "done"},
         "evidence": {"source": "acceptance mail"}},
        {"kind": "publication", "ref": "doi-fix",
         "data": {"title": {"en": "Particle simulation of photoelectron sheaths"}, "date": "2021",
                  "identifiers": {"doi": "10.1234/fpl.2021.77"}, "issue": "3"}},
    ]}), encoding="utf-8")
    r = CliRunner().invoke(app, ["submit", str(sub), "--agent", "dot", "-C", str(ws.root)])
    assert r.exit_code == 0, r.output
    types = sorted(i["type"] for i in inbox(ws).open_items())
    assert types == ["new_record", "proposed_update"]
    reg = registry(ws)
    assert len(reg.records) == 16
    assert "issue" not in by_ref(reg, "published_papers/1002")  # not applied without approval
    # reject -> not proposed again
    item = next(i for i in inbox(ws).open_items() if i["type"] == "new_record")
    r = CliRunner().invoke(app, ["inbox", "reject", item["id"], "-C", str(ws.root)])
    assert r.exit_code == 0
    CliRunner().invoke(app, ["submit", str(sub), "--agent", "dot", "-C", str(ws.root)])
    assert sorted(i["type"] for i in inbox(ws).open_items()) == ["proposed_update"]


def test_approving_agent_candidate_never_publishes_by_itself(ws, tmp_path):
    from profileops.core import review
    from profileops.core.journal import Journal

    c = Candidate("agent", "x:1", "news", {"title": {"en": "Agent says this is public news"},
                                           "visibility": "public"})
    pipeline.apply_results(ws, [SourceResult("agent", [c], kinds={"news"})])
    reg, ib = registry(ws), inbox(ws)
    item = ib.open_items()[0]
    msg = review.approve(reg, ib, Journal(ws.journal_dir), item["id"])
    rid = msg.split()[-1]
    assert reg.records[rid]["visibility"] == "private"


def test_openalex_year_only_date_is_not_jan_first():
    w = {"id": "https://openalex.org/W1", "type": "article", "display_name": "A year-only work",
         "publication_date": "2026-01-01", "publication_year": 2026}
    assert scholarly.map_openalex(w).data["date"] == "2026"
    w["publication_date"] = "2026-03-15"
    assert scholarly.map_openalex(w).data["date"] == "2026-03-15"


def test_coarser_agreeing_date_is_not_a_change_or_conflict(ws):
    import_file(ws, EXPORT)
    rec = by_ref(registry(ws), "published_papers/1001")  # date 2023-05-10 from researchmap
    doi = rec["identifiers"]["doi"]
    for date in ("2023-05-01", "2023"):  # second import: snapshot differs, registry differs
        c = Candidate("openalex", f"doi:{doi}", "publication",
                      {"title": rec["title"], "date": date, "identifiers": {"doi": doi}})
        pipeline.apply_results(ws, [SourceResult("openalex", [c], kinds={"publication"})])
    assert by_ref(registry(ws), "published_papers/1001")["date"] == "2023-05-10"
    assert not [i for i in inbox(ws).open_items() if i["type"] == "conflict"]
