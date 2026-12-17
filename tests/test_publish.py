"""Public filter, site build, determinism, leak check, exports, CLI."""

import json

from conftest import EXPORT, by_ref, import_file, registry
from typer.testing import CliRunner

from profileops.cli import app
from profileops.core import pipeline
from profileops.exporters import formats, public

PRIVATE_TEXTS = ["Confidential manuscript about unannounced results",
                 "Members-only seminar on internal plans",
                 "Future talk that has not happened",
                 "secret-private@example.invalid",
                 "4290000"]  # grant amount is not allowlisted


def all_output(root):
    return "\n".join(p.read_text(encoding="utf-8", errors="ignore") for p in root.rglob("*") if p.is_file()
                     and p.suffix in (".html", ".json", ".bib", ".csv", ".jsonl"))


def test_public_dataset_allowlist(ws):
    import_file(ws, EXPORT)
    data = public.build_dataset(ws, registry(ws))
    ids = {r["id"] for r in data["records"]}
    reg = registry(ws)
    assert by_ref(reg, "published_papers/1004")["id"] not in ids  # closed
    assert by_ref(reg, "presentations/3003")["id"] not in ids  # planned
    assert by_ref(reg, "misc/2001")["id"] not in ids  # superseded preprint shown as a version
    paper = next(r for r in data["records"] if r["id"] == by_ref(reg, "published_papers/1001")["id"])
    assert paper["versions"][0]["identifiers"]["arxiv"] == "2301.00001"
    for r in data["records"]:
        assert set(r) <= set(public.RECORD_FIELDS) | {"identifiers", "flags", "extra", "relations", "versions"}
        assert "researchmap" not in r.get("identifiers", {})
    assert "erad" not in json.dumps(data)


def test_build_contains_no_private_data_and_is_deterministic(ws):
    import_file(ws, EXPORT)
    res = pipeline.build(ws)
    assert not res.leaks
    text = all_output(res.out)
    for s in PRIVATE_TEXTS:
        assert s not in text, s
    assert "Surface charging of lunar craters under solar wind" in text
    assert (res.out / "site" / "ja" / "index.html").exists()
    first = {p: p.read_bytes() for p in res.out.rglob("*") if p.is_file()}
    pipeline.build(ws)
    second = {p: p.read_bytes() for p in res.out.rglob("*") if p.is_file()}
    assert first == second


def test_leak_check_catches_injected_text(ws):
    import_file(ws, EXPORT)
    res = pipeline.build(ws)
    page = res.out / "site" / "news.html"
    page.write_text(page.read_text(encoding="utf-8") + "Confidential manuscript about unannounced results",
                    encoding="utf-8")
    reg = registry(ws)
    leaks = public.check_leaks(res.out, public.private_strings(ws, reg, public.build_dataset(ws, reg)))
    assert leaks and "news.html" in leaks[0]


def test_accepted_paper_published_only_when_allowed(ws):
    from profileops.core.storage import write_yaml

    import_file(ws, EXPORT)
    reg = registry(ws)
    rec = by_ref(reg, "published_papers/1002")
    rec["status"] = "submitted"
    write_yaml(reg.paths[rec["id"]], rec)
    data = public.build_dataset(ws, registry(ws))
    assert rec["id"] not in {r["id"] for r in data["records"]}


def test_bibtex_and_researchmap_export(ws):
    import_file(ws, EXPORT)
    data = public.build_dataset(ws, registry(ws))
    bib = formats.to_bibtex(data)
    assert "@article{kenkyu2023surface," in bib
    assert "doi = {10.1234/jfg.2023.0001}" in bib and "pages = {100--112}" in bib
    assert formats._bib_escape("50% & {x}_y") == "50\\% \\& \\{x\\}\\_y"
    # everything public already comes from researchmap -> nothing to import
    reg = registry(ws)
    rm_ids = {rid for rid, r in reg.records.items() if any(s["source"] == "researchmap" for s in r["sources"])}
    assert formats.researchmap_import_lines(data, rm_ids) == []
    lines = formats.researchmap_import_lines(data, set())
    first = json.loads(lines[0])
    assert first["priority"] == "similar_data" and "insert" in first


def test_cli_end_to_end(tmp_path, monkeypatch):
    runner = CliRunner()
    root = tmp_path / "w"
    assert runner.invoke(app, ["init", str(root)]).exit_code == 0
    assert (root / ".github/workflows/profileops.yml").exists()
    r = runner.invoke(app, ["import", "researchmap", str(EXPORT), "-C", str(root)])
    assert r.exit_code == 0 and "16 created" in r.output
    assert runner.invoke(app, ["validate", "-C", str(root)]).exit_code == 0
    r = runner.invoke(app, ["status", "--json", "-C", str(root)])
    assert json.loads(r.output)["public_records"] == 13
    r = runner.invoke(app, ["new", "news", "--en", "Our paper was accepted", "--date", "2026-11-30",
                            "--public", "-C", str(root)])
    assert r.exit_code == 0
    r = runner.invoke(app, ["build", "-C", str(root)])
    assert r.exit_code == 0 and "leak check: ok" in r.output
    assert "Our paper was accepted" in (root / "build/site/news.html").read_text(encoding="utf-8")
    r = runner.invoke(app, ["export", "bibtex", "-C", str(root)])
    assert "@article" in r.output


def test_name_variants():
    from profileops.exporters.site import name_variants

    v = name_variants("Jin NAKAZONO")
    assert "J. NAKAZONO" in v and "NAKAZONO, J." in v
    assert name_variants("中園 仁") == set()


def test_theme_figures_software_order_and_links(ws):
    from profileops.core.storage import write_yaml

    import_file(ws, EXPORT)
    reg = registry(ws)
    prof = dict(reg.profile)
    prof["identifiers"] = {**(prof.get("identifiers") or {}), "orcid": "0000-0002-1825-0097"}
    prof["links"] = [{"label": "orcid", "url": "https://orcid.org/0000-0002-1825-0097/"},
                     {"label": "j_global", "url": "https://jglobal.jst.go.jp/detail?JGLOBAL_ID=1"},
                     {"label": "url", "url": "https://example.github.io/ja/"}]
    prof["contact"] = {"email": {"value": "taro@example.org", "visibility": "public"},
                       "affiliation_email": {"value": "kenkyu@fictional-u.example", "visibility": "public"}}
    prof["lead"] = {"en": "Charging of airless bodies, in one line."}
    prof["affiliations"] = [{"organization": {"en": "Fictional University", "ja": "架空大学"},
                             "section": {"en": "School of Science", "ja": "理学部"},
                             "section_url": "https://sci.example.org/",
                             "job": {"en": "Assistant Professor", "ja": "助教"},
                             "lab": {"en": "Plasma Lab", "ja": "プラズマ研究室"},
                             "url": {"en": "https://lab.example.org/en/", "ja": "https://lab.example.org/"}}]
    prof["bio"] = {"en": "<p>First paragraph.</p><p>Second paragraph.</p>"}
    reg.set_profile(prof)
    base = {"visibility": "public", "verification": "verified", "origin": {"*": "manual"}}
    reg.put({"id": "theme-cave", "kind": "theme", "title": {"en": "Cave plasma"},
             "extra": {"image": "research/cave.jpg", "credit": {"en": "From Kenkyu (2025)"},
                       "license": "CC BY 4.0", "summary": {"en": "Charging in caves."}}, **base})
    for rid, date, extra in [("sw-a-old", "2019-01-01", {}), ("sw-b-new", "2025-01-01", {}),
                             ("sw-c-main", "2018-01-01", {"order": 1}), ("sw-d-lib", "2017-01-01", {})]:
        reg.put({"id": rid, "kind": "software", "title": {"en": rid}, "date": date, "extra": extra,
                 "identifiers": {"github": f"taro/{rid}"}, **base})
    reg.save()
    write_yaml(ws.root / "assets" / "research" / "cave.jpg", "not really a jpeg")

    res = pipeline.build(ws)
    assert not res.leaks
    site = res.out / "site"
    assert (site / "assets" / "research" / "cave.jpg").exists()
    home = (site / "index.html").read_text(encoding="utf-8")
    assert 'src="assets/research/cave.jpg"' in home and "CC BY 4.0" in home
    # Lead, then the bio in its paragraphs.
    assert '<p class="lead">Charging of airless bodies, in one line.</p>' in home
    assert home.index('class="lead"') < home.index("<p>First paragraph.</p><p>Second paragraph.</p>")
    # At a glance, before the bio: fields, short links, email, career (latest first, with years).
    facts = home.split('<dl class="facts">', 1)[1].split("</dl>", 1)[0]
    assert facts.index("<dt>Affiliation</dt>") < facts.index("<dt>Research areas</dt>")
    assert ('<p class="affiliation">Assistant Professor, <a href="https://sci.example.org/">School of Science</a>, '
            'Fictional University</p>') in facts
    assert '<a href="https://lab.example.org/en/">Plasma Lab</a>' in facts
    assert '<p class="fields">Space plasma, Particle simulation</p>' in facts
    assert '>ORCID</a>' in facts and "ORCID: 0000" not in facts and "J-GLOBAL" in facts
    assert "mailto:taro@example.org" in facts
    assert facts.index("mailto:taro@example.org") < facts.index("mailto:kenkyu@fictional-u.example")
    assert '<span class="note">(affiliation)</span>' in facts
    career = facts.split('<ul class="career">', 1)[1]
    assert career.index("2020 – present") < career.index("Assistant Professor, Graduate School of Science, "
                                                         "Fictional University") < career.index("2015 – 2020")
    assert home.index('<dl class="facts">') < home.index('<section class="bio">')
    import re
    year = re.search(r"Last updated: (\d{4})-", home).group(1)
    assert f"<span>© {year} Taro Kenkyu</span>" in home
    ja_home = (site / "ja" / "index.html").read_text(encoding="utf-8")
    assert "2020 – 現在" in ja_home and "<dt>略歴</dt>" in ja_home
    assert '架空大学 <a href="https://sci.example.org/">理学部</a> 助教' in ja_home and '<a href="https://lab.example.org/">プラズマ研究室</a>' in ja_home
    # Highlight: image, title, summary, source, in one figure.
    hl = home.split('<article class="highlight">', 1)[1].split("</article>", 1)[0]
    assert (hl.index('class="highlight-media"') < hl.index("Cave plasma") < hl.index("Charging in caves.")
            < hl.index('class="credit"') < hl.index("From Kenkyu (2025)"))
    assert 'src="../assets/research/cave.jpg"' in (site / "ja" / "index.html").read_text(encoding="utf-8")
    sw = (site / "software.html").read_text(encoding="utf-8").split("<main", 1)[1]
    assert sw.index("sw-c-main") < sw.index("sw-b-new") < sw.index("sw-a-old")
    assert 'class="sw-group"' in sw and "toc" not in sw  # a single unnamed group

    ws.config["site"]["software_groups"] = [
        {"title": {"en": "Libraries", "ja": "ライブラリ"}, "items": ["SW-D-LIB", "missing-repo"]},
        {"title": {"en": "Empty"}, "items": ["nothing"]},
    ]
    res = pipeline.build(ws)
    sw = (site / "software.html").read_text(encoding="utf-8").split("<main", 1)[1]
    assert sw.index("<h2>Libraries</h2>") < sw.index("sw-d-lib") < sw.index("<h2>Other</h2>") < sw.index("sw-c-main")
    assert ">Empty<" not in sw and 'href="#libraries"' in sw
    assert "<h2>ライブラリ</h2>" in (site / "ja" / "software.html").read_text(encoding="utf-8")
    contact = (site / "contact.html").read_text(encoding="utf-8")
    assert contact.count("orcid.org/0000-0002-1825-0097") == 1
    assert "J-GLOBAL" in contact and "mailto:taro@example.org" in contact
    assert "mailto:kenkyu@fictional-u.example" in contact and "<dt>affiliation_email</dt>" not in contact
    assert "taro@example.org · kenkyu@fictional-u.example" in (site / "cv.html").read_text(encoding="utf-8")
    assert '<a href="https://example.github.io/ja/">' not in contact
    # After a move to a custom domain the old address is an alias, still not an external link.
    ws.config["site"]["base_url"] = "https://taro.example.com/"
    pipeline.build(ws)
    assert '<a href="https://example.github.io/ja/">' in (site / "contact.html").read_text(encoding="utf-8")
    ws.config["site"]["aliases"] = ["https://example.github.io"]
    pipeline.build(ws)
    contact = (site / "contact.html").read_text(encoding="utf-8")
    assert '<a href="https://example.github.io/ja/">' not in contact
    assert '<link rel="canonical" href="https://taro.example.com/contact.html">' in contact


def test_seo_metadata_sitemap_and_json_ld(ws):
    import re

    import_file(ws, EXPORT)
    ws.config["site"]["tagline"] = {"en": "Space plasma physics", "ja": "宇宙プラズマ物理"}
    ws.config["site"]["google_site_verification"] = "tok123"
    res = pipeline.build(ws)
    assert not res.leaks
    site = res.out / "site"
    home = (site / "index.html").read_text(encoding="utf-8")
    assert "<title>Taro Kenkyu (研究 太郎) | Space plasma physics</title>" in home
    assert '<link rel="canonical" href="https://example.github.io/">' in home
    assert '<link rel="alternate" hreflang="ja" href="https://example.github.io/ja/">' in home
    assert '<link rel="alternate" hreflang="x-default" href="https://example.github.io/">' in home
    assert '<meta name="google-site-verification" content="tok123">' in home
    assert '<meta property="og:locale" content="en_US">' in home
    ld = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', home, re.S).group(1))
    nodes = {n["@type"]: n for n in ld["@graph"]}
    site_node, ld = nodes["WebSite"], nodes["ProfilePage"]
    assert site_node["@id"] == "https://example.github.io/#website" and site_node["url"] == "https://example.github.io/"
    assert site_node["name"] == "Taro Kenkyu" and site_node["alternateName"] == ["研究 太郎"]
    assert ld["isPartOf"] == {"@id": "https://example.github.io/#website"}
    person = ld["mainEntity"]
    assert person["@type"] == "Person"
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", ld["dateModified"])
    assert person["name"] == "Taro Kenkyu" and "研究 太郎" in person["alternateName"]
    assert person["@id"] == "https://example.github.io/#person"
    assert any("orcid.org" in u for u in person["sameAs"])
    ja = (site / "ja" / "research.html").read_text(encoding="utf-8")
    assert '<link rel="canonical" href="https://example.github.io/ja/research.html">' in ja
    assert "<title>研究 | 研究 太郎</title>" in ja and "application/ld+json" not in ja
    sm = (site / "sitemap.xml").read_text(encoding="utf-8")
    assert sm.count("<url>") == 2 * 8
    assert "<loc>https://example.github.io/ja/software.html</loc>" in sm
    assert "Sitemap: https://example.github.io/sitemap.xml" in (site / "robots.txt").read_text(encoding="utf-8")


def test_geo_llms_txt_item_lists_and_static_files(ws):
    import re

    import_file(ws, EXPORT)
    (ws.root / "static").mkdir()
    (ws.root / "static" / "favicon.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg"/>', encoding="utf-8")
    (ws.root / "static" / "google123.html").write_text("google-site-verification: google123.html\n",
                                                        encoding="utf-8")
    res = pipeline.build(ws)
    assert not res.leaks
    site = res.out / "site"
    assert (site / "google123.html").read_text(encoding="utf-8").startswith("google-site-verification")
    assert (site / "favicon.svg").exists()
    home = (site / "index.html").read_text(encoding="utf-8")
    assert '<link rel="icon" href="favicon.svg" type="image/svg+xml" id="favicon-svg">' in home
    assert 'href="../favicon.svg"' in (site / "ja" / "index.html").read_text(encoding="utf-8")
    assert "apple-touch-icon" not in home
    assert "favicon-dark.svg" not in home
    llms = (site / "llms.txt").read_text(encoding="utf-8")
    assert llms.startswith("# Taro Kenkyu (研究 太郎)\n")
    assert "Surface charging of lunar craters under solar wind" in llms
    assert "https://example.github.io/publications.html" in llms and "## 日本語" in llms
    assert " ," not in llms and "\n\n\n" not in llms

    pubs = (site / "publications.html").read_text(encoding="utf-8")
    ld = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', pubs, re.S).group(1))
    items = [x["item"] for x in ld["mainEntity"]["itemListElement"]]
    assert ld["about"] == {"@id": "https://example.github.io/#person"}
    assert all(x["@type"] == "ScholarlyArticle" for x in items)
    assert any({"@id": "https://example.github.io/#person"} in x.get("author", []) for x in items)
    assert any("doi.org" in x.get("sameAs", "") for x in items)


def test_news_derived_from_records_with_override_and_feed(ws):
    import xml.etree.ElementTree as ET

    from profileops.core import normalize
    from profileops.exporters import news as newsmod

    import_file(ws, EXPORT)
    reg = registry(ws)
    paper = by_ref(reg, "published_papers/1001")  # refereed journal article, public
    res = pipeline.build(ws)
    site = res.out / "site"
    page = (site / "news.html").read_text(encoding="utf-8")
    assert f'id="news-{paper["id"]}"' in page
    assert '<time datetime="' in page and '<time datetime="' in (site / "index.html").read_text(encoding="utf-8")
    # Journal papers say whether the researcher is the first author or a co-author.
    assert "First-author paper published in Journal of Fictional Geophysics" in page
    assert "Co-authored paper published in Fictional Plasma Letters" in page
    page_ja = (site / "ja" / "news.html").read_text(encoding="utf-8")
    assert "主著論文が Journal of Fictional Geophysics に掲載されました" in page_ja
    assert "共著論文が Fictional Plasma Letters に掲載されました" in page_ja
    feed = ET.fromstring((site / "news.xml").read_text(encoding="utf-8"))
    assert feed.tag == "{http://www.w3.org/2005/Atom}feed"
    assert len(feed.findall("{http://www.w3.org/2005/Atom}entry")) >= 1
    assert 'type="application/atom+xml"' in (site / "index.html").read_text(encoding="utf-8")

    # A written news item about the record replaces the derived one.
    reg.put({"id": "news-2026-accepted", "kind": "news", "date": "2023-05-12",
             "title": {"en": "Our crater paper is out, with a press release"},
             "urls": ["https://www.example.ac.jp/news/press-1", "https://www.example.ac.jp/files/press-1_en.pdf",
                      "https://doi.org/10.1234/JFG.2023.0001"],
             "relations": [{"type": "about", "id": paper["id"]}],
             "visibility": "public", "verification": "verified", "origin": {"*": "manual"}})
    reg.save()
    res = pipeline.build(ws)
    page = (res.out / "site" / "news.html").read_text(encoding="utf-8")
    assert "with a press release" in page and f'id="news-{paper["id"]}"' not in page
    # Links after the first are a row of short labels, not bare URLs run together.
    # A real space between them, so copied text and an old cached stylesheet still read "PDF DOI".
    assert ('<div class="links"><a href="https://www.example.ac.jp/files/press-1_en.pdf">PDF</a> '
            '<a href="https://doi.org/10.1234/JFG.2023.0001">DOI</a></div>') in page

    # site.news: kinds / since / exclude, and nothing private is derived.
    data = public.build_dataset(ws, registry(ws))
    items = newsmod.items(data["records"], {"news": {"kinds": ["journal"], "since": "2099"}}, ["en"])
    assert [i["id"] for i in items] == ["news-2026-accepted"]
    keys = {normalize.name_key("Taro Kenkyu")}
    titles = [i["title"]["en"] for i in newsmod.items(data["records"], {}, ["en"], keys) if i.get("derived")]
    assert any(t.startswith("Co-authored paper published in Fictional Plasma Letters") for t in titles)
    titles = [i["title"]["en"] for i in newsmod.items(data["records"], {"news": {"authorship": False}}, ["en"], keys)
              if i.get("derived")]
    assert any(t.startswith("Paper published in Fictional Plasma Letters") for t in titles)
    assert not any(t.startswith(("First-author", "Co-authored")) for t in titles)
    items = newsmod.items(data["records"], {"news": {"auto": False}}, ["en"])
    assert all(not i.get("derived") for i in items)
    public_ids = {r["id"] for r in data["records"]}
    assert all(i["about"] in public_ids for i in newsmod.items(data["records"], {}, ["en"]) if i.get("derived"))


def test_theme_favicon_swaps_with_color_scheme(ws):
    import_file(ws, EXPORT)
    static = ws.root / "static"
    static.mkdir()
    for name in ("favicon.svg", "favicon-light.svg", "favicon-dark.svg"):
        (static / name).write_text('<svg xmlns="http://www.w3.org/2000/svg"/>', encoding="utf-8")
    res = pipeline.build(ws)
    assert not res.leaks
    site = res.out / "site"
    home = (site / "index.html").read_text(encoding="utf-8")
    assert 'id="favicon-svg"' in home
    assert 'matchMedia("(prefers-color-scheme: dark)")' in home
    assert '"favicon-dark.svg"' in home and '"favicon-light.svg"' in home
    ja = (site / "ja" / "index.html").read_text(encoding="utf-8")
    assert '"../favicon-dark.svg"' in ja


def test_figure_copies_for_srcset_and_link_names(ws):
    from PIL import Image

    import_file(ws, EXPORT)
    reg = registry(ws)
    base = {"visibility": "public", "verification": "verified", "origin": {"*": "manual"}}
    for rid, size in (("theme-a", (1200, 900)), ("theme-b", (400, 300))):
        reg.put({"id": rid, "kind": "theme", "title": {"en": rid},
                 "extra": {"image": f"research/{rid}.png"}, **base})
        (ws.root / "assets" / "research").mkdir(parents=True, exist_ok=True)
        Image.new("RGB", size, (20, 40, 60)).save(ws.root / "assets" / "research" / f"{rid}.png")
    reg.save()
    res = pipeline.build(ws)
    assert not res.leaks
    site = res.out / "site"
    for w in (480, 960):
        with Image.open(site / "assets" / "research" / f"theme-a-{w}.webp") as im:
            assert im.width == w
    assert not list((site / "assets" / "research").glob("theme-b-*.webp"))  # already small
    assert not list((ws.root / "assets").rglob("*.webp"))  # the workspace is not touched
    home = (site / "index.html").read_text(encoding="utf-8")
    first = home.split('class="highlight-media"', 1)[1].split(">", 2)[1]
    assert 'assets/research/theme-a-480.webp 480w' in first and 'width="1200" height="900"' in first
    assert 'fetchpriority="high"' in first and 'loading="lazy"' not in first
    ja = (site / "ja" / "research.html").read_text(encoding="utf-8")
    assert "../assets/research/theme-a-960.webp 960w" in ja
    pubs = (site / "publications.html").read_text(encoding="utf-8")
    assert 'aria-label="DOI: ' in pubs
    first_build = {p: p.read_bytes() for p in (site / "assets").rglob("*.webp")}
    pipeline.build(ws)
    assert {p: p.read_bytes() for p in (site / "assets").rglob("*.webp")} == first_build


def test_software_json_ld_author_or_contributor():
    from profileops.exporters import seo

    pid = "https://example.github.io/#person"
    own = seo.software({"title": {"en": "tool"}, "identifiers": {"github": "me/tool"},
                        "urls": ["https://github.com/me/tool", "https://me.github.io/tool/"]}, "en", pid)
    assert own["author"] == {"@id": pid} and own["contributor"] is None
    assert own["codeRepository"] == "https://github.com/me/tool" and own["url"] is None
    joined = seo.software({"title": {"en": "CODE"}, "urls": ["https://doi.org/10.1/x"],
                           "extra": {"role": "developer"}}, "en", pid)
    assert joined["contributor"] == {"@id": pid} and joined["author"] is None
    assert joined["codeRepository"] is None and joined["url"] == "https://doi.org/10.1/x"
