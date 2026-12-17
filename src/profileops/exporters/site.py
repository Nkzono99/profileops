"""Static personal website and CV, generated only from the public dataset.

The display layer is deliberately thin and replaceable (spec 9): it consumes
``public.json`` and nothing else, so a different generator (Astro etc.) can be
used later on the same data.
"""

from __future__ import annotations

import html
import re
import shutil
import subprocess
from importlib import resources
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup

from ..core import model, normalize
from ..core.match import is_preprint
from . import images as imagesmod
from . import news as newsmod
from . import seo

LABELS: dict[str, dict[str, str]] = {
    "home": {"en": "Home", "ja": "ホーム"},
    "research": {"en": "Research", "ja": "研究"},
    "publications": {"en": "Publications", "ja": "論文・業績"},
    "presentations": {"en": "Presentations", "ja": "学会発表"},
    "software": {"en": "Software", "ja": "ソフトウェア"},
    "cv": {"en": "CV", "ja": "経歴"},
    "news": {"en": "News", "ja": "お知らせ"},
    "contact": {"en": "Contact", "ja": "連絡先"},
    "selected": {"en": "Selected publications", "ja": "主要業績"},
    "recent_news": {"en": "Recent news", "ja": "最近のお知らせ"},
    "journal_articles": {"en": "Peer-reviewed articles", "ja": "査読付き論文"},
    "other_publications": {"en": "Other publications", "ja": "その他の論文・記事"},
    "preprints": {"en": "Preprints", "ja": "プレプリント"},
    "books": {"en": "Books", "ja": "書籍"},
    "theses": {"en": "Theses", "ja": "学位論文"},
    "invited_talks": {"en": "Invited talks", "ja": "招待講演"},
    "talks": {"en": "Talks and posters", "ja": "口頭・ポスター発表"},
    "education": {"en": "Education", "ja": "学歴"},
    "experience": {"en": "Professional experience", "ja": "職歴"},
    "grants": {"en": "Research funding", "ja": "研究資金"},
    "awards": {"en": "Awards", "ja": "受賞"},
    "committees": {"en": "Committees and service", "ja": "委員歴"},
    "teaching": {"en": "Teaching", "ja": "担当授業"},
    "memberships": {"en": "Memberships", "ja": "所属学協会"},
    "degrees": {"en": "Degrees", "ja": "学位"},
    "keywords": {"en": "Keywords", "ja": "研究キーワード"},
    "areas": {"en": "Research areas", "ja": "研究分野"},
    "updated": {"en": "Last updated", "ja": "最終更新"},
    "present": {"en": "present", "ja": "現在"},
    "in_press": {"en": "in press", "ja": "印刷中"},
    "invited": {"en": "invited", "ja": "招待"},
    "refereed": {"en": "refereed", "ja": "査読有"},
    "preprint": {"en": "preprint", "ja": "プレプリント"},
    "poster": {"en": "poster", "ja": "ポスター"},
    "print": {"en": "Save as PDF", "ja": "PDFで保存"},
    "all_publications": {"en": "All publications", "ja": "すべての業績"},
    "projects": {"en": "Research themes", "ja": "研究テーマ"},
    "highlights": {"en": "Research highlights", "ja": "研究ハイライト"},
    "more_research": {"en": "More about my research", "ja": "研究内容をもっと見る"},
    "related": {"en": "Related publications", "ja": "関連業績"},
    "links": {"en": "Links", "ja": "リンク"},
    "about": {"en": "About", "ja": "自己紹介"},
    "affiliation": {"en": "Affiliation", "ja": "所属"},
    "career": {"en": "Career", "ja": "略歴"},
    "full_cv": {"en": "Full CV", "ja": "経歴の詳細"},
    "email": {"en": "Email", "ja": "メール"},
    "affiliation_note": {"en": "(affiliation)", "ja": "（所属）"},
    "address": {"en": "Address", "ja": "所在地"},
    "data": {"en": "Data", "ja": "データ"},
    "role_principal_investigator": {"en": "Principal investigator", "ja": "研究代表者"},
    "role_coinvestigator_use_grants": {"en": "Co-investigator", "ja": "研究分担者"},
    "role_coinvestigator_not_use_grants": {"en": "Co-investigator", "ja": "研究分担者"},
    "role_coinvestigator": {"en": "Co-investigator", "ja": "研究分担者"},
    "role_partner": {"en": "Collaborator", "ja": "連携研究者"},
    "role_research_collaborator": {"en": "Collaborator", "ja": "研究協力者"},
    "other_software": {"en": "Other", "ja": "その他"},
    "datasets": {"en": "Datasets", "ja": "データセット"},
    "no_items": {"en": "Nothing to show yet.", "ja": "まだ掲載できる項目はありません。"},
}

PAGE_FILES = {
    "home": "index.html", "research": "research.html", "publications": "publications.html",
    "presentations": "presentations.html", "software": "software.html", "cv": "cv.html",
    "news": "news.html", "contact": "contact.html",
}


def _template_dir() -> Path:
    return Path(str(resources.files("profileops") / "templates" / "site"))


LINK_LABELS = {
    "orcid": "ORCID", "researchmap": "researchmap", "google_scholar": "Google Scholar",
    "github": "GitHub", "j_global": "J-GLOBAL", "kaken": "KAKEN", "scopus": "Scopus",
    "researcher_id": "Web of Science ResearcherID", "researchgate": "ResearchGate",
    "linkedin": "LinkedIn", "x": "X", "twitter": "X",
}
ID_URLS = {
    "orcid": ("https://orcid.org/{}", "ORCID: {}"),
    "researchmap": ("https://researchmap.jp/{}", "researchmap"),
    "google_scholar": ("https://scholar.google.com/citations?user={}", "Google Scholar"),
    "github": ("https://github.com/{}", "GitHub"),
}


def profile_links(profile: dict[str, Any], lang: str, own: str | list[str] = "",
                  short: bool = False) -> list[tuple[str, str]]:
    """Identifier links first, then profile.links, without repeating a URL or linking to this site.

    own: this site's URL, or a list of its URLs (base_url and aliases).

    short: service names only ("ORCID", not "ORCID: 0000-..."), for a compact row of links.
    """
    out: list[tuple[str, str]] = []

    def norm(url: str) -> str:
        return url.strip().rstrip("/").lower().removeprefix("https://").removeprefix("http://")

    homes = [norm(u) for u in ([own] if isinstance(own, str) else own) if u]
    seen: set[str] = set()

    def add(url: str, label: str) -> None:
        key = norm(url)
        if any(key == home or key.startswith(home + "/") for home in homes):
            return
        if url and key not in seen:
            seen.add(key)
            out.append((url, label))

    ids = profile.get("identifiers") or {}
    for key, (url, label) in ID_URLS.items():
        if ids.get(key):
            add(url.format(ids[key]), LINK_LABELS[key] if short else label.format(ids[key]))
    for link in profile.get("links") or []:
        label = link.get("label")
        label = model.text(label, lang) if isinstance(label, dict) else str(label or link.get("url", ""))
        add(str(link.get("url") or ""), LINK_LABELS.get(label.lower(), label))
    return out


def _link_label(url: str) -> str:
    """Short text for an extra link: DOI, PDF, or the host name."""
    u = str(url)
    if "doi.org/" in u:
        return "DOI"
    if u.split("?")[0].split("#")[0].lower().endswith(".pdf"):
        return "PDF"
    host = re.sub(r"^[a-z]+://", "", u, flags=re.I).split("/")[0]
    return host.removeprefix("www.") or u


def _text_html(value: Any) -> Markup:
    """Render plain/limited-HTML text safely: paragraphs and line breaks only."""
    s = str(value or "")
    s = re.sub(r"(?i)<br\s*/?>", "\n", s)
    s = re.sub(r"(?i)</p\s*>", "\n\n", s)
    s = re.sub(r"<[^>]+>", "", s)
    s = html.unescape(s)
    paras = [p.strip() for p in re.split(r"\n\s*\n", s) if p.strip()]
    return Markup("".join(
        "<p>" + "<br>".join(html.escape(line) for line in p.splitlines()) + "</p>" for p in paras))


def name_variants(name: str) -> set[str]:
    """Common bibliographic spellings of a Latin-script name: "J. Nakazono", "Nakazono, J." ..."""
    parts = [p for p in re.split(r"[\s,]+", name.strip()) if p]
    if len(parts) < 2 or not all(p.isascii() for p in parts):
        return set()
    out = set()
    for given, family in ((parts[0], parts[-1]), (parts[-1], parts[0])):
        out |= {f"{given[0]}. {family}", f"{given[0]} {family}", f"{family}, {given[0]}.",
                f"{family} {given[0]}", f"{given} {family}", f"{family} {given}"}
    return out


class SiteBuilder:
    def __init__(self, dataset: dict[str, Any], cfg: dict[str, Any]):
        self.data = dataset
        self.cfg = cfg
        site = cfg["site"]
        self.langs = [lang for lang in site.get("langs") or ["en"] if lang in ("en", "ja")] or ["en"]
        self.default_lang = site.get("default_lang") if site.get("default_lang") in self.langs else self.langs[0]
        self.pages = [p for p in site.get("pages") or PAGE_FILES if p in PAGE_FILES]
        variants = set(cfg["researcher"].get("name_variants") or [])
        for v in ((dataset.get("profile") or {}).get("name") or {}).values():
            variants.add(v)
        for v in (cfg["researcher"].get("name") or {}).values():
            if v:
                variants.add(v)
        for v in list(variants):
            variants |= name_variants(v)
        self.self_keys = {normalize.name_key(v) for v in variants if v}
        self.env = Environment(loader=FileSystemLoader(str(_template_dir())),
                               autoescape=select_autoescape(["html"]), trim_blocks=True,
                               lstrip_blocks=True, keep_trailing_newline=True)
        self.env.filters["textblock"] = _text_html
        self.env.filters["link_label"] = _link_label

    # ------------------------------------------------------------------ helpers
    def by_kind(self, *kinds: str) -> list[dict[str, Any]]:
        return [r for r in self.data["records"] if r["kind"] in kinds]

    def ctx_helpers(self, lang: str) -> dict[str, Any]:
        def t(v: Any) -> str:
            return model.text(v, lang)

        def label(key: str) -> str:
            return LABELS.get(key, {}).get(lang) or LABELS.get(key, {}).get("en") or key

        def authors(rec: dict[str, Any]) -> Markup:
            names = model.authors_list(rec, lang)
            parts = []
            for n in names:
                esc = html.escape(n)
                parts.append(f"<span class=\"me\">{esc}</span>" if normalize.name_key(n) in self.self_keys else esc)
            sep = "、" if lang == "ja" and any(ord(c) > 0x3000 for n in names for c in n) else ", "
            return Markup(sep.join(parts))

        def period(rec: dict[str, Any]) -> str:
            d, e = rec.get("date"), rec.get("end_date")
            fmt = (lambda x: str(x).replace("-", "/")[:7]) if lang == "ja" else (lambda x: str(x)[:7])
            if d and e:
                return f"{fmt(d)} – {fmt(e)}"
            if d and rec["kind"] in ("experience", "education", "grant", "committee", "membership", "teaching"):
                return f"{fmt(d)} – {label('present')}"
            return fmt(d) if d else ""

        def cite(rec: dict[str, Any]) -> Markup:
            bits = []
            venue = t(rec.get("venue"))
            if venue:
                bits.append(f"<em>{html.escape(venue)}</em>")
            vol = rec.get("volume")
            iss = rec.get("issue")
            if vol:
                bits.append(html.escape(f"{vol}({iss})" if iss else str(vol)))
            if rec.get("pages"):
                bits.append(html.escape(str(rec["pages"])))
            if rec.get("date"):
                bits.append(html.escape(str(rec["date"])[:4]))
            if rec.get("status") == "accepted":
                bits.append(label("in_press"))
            return Markup(", ".join(bits))

        def doi_url(rec: dict[str, Any]) -> str | None:
            d = (rec.get("identifiers") or {}).get("doi")
            return f"https://doi.org/{d}" if d else None

        def arxiv_url(rec: dict[str, Any]) -> str | None:
            a = (rec.get("identifiers") or {}).get("arxiv")
            return f"https://arxiv.org/abs/{a}" if a else None

        def page_url(page: str, target_lang: str | None = None) -> str:
            tl = target_lang or lang
            prefix = "" if tl == self.default_lang else f"{tl}/"
            depth = "" if lang == self.default_lang else "../"
            f = PAGE_FILES[page]
            return f"{depth}{prefix}{f}".replace("index.html", "") or "./"

        def by_year(recs: list[dict[str, Any]]) -> list[tuple[str, list[dict[str, Any]]]]:
            groups: dict[str, list[dict[str, Any]]] = {}
            for r in recs:
                groups.setdefault(str(r.get("date") or "")[:4] or "—", []).append(r)
            return sorted(groups.items(), key=lambda kv: kv[0], reverse=True)

        def years(rec: dict[str, Any]) -> str:
            """Years of an appointment or study: "2023 – 2026", "2025 – present"."""
            d, e = str(rec.get("date") or "")[:4], str(rec.get("end_date") or "")[:4]
            if d and e:
                return d if d == e else f"{d} – {e}"
            return f"{d} – {label('present')}" if d else e

        def career_line(rec: dict[str, Any]) -> str:
            """Organization, unit and position in one line, in the order each language reads them."""
            ex = rec.get("extra") or {}
            parts = [t(rec.get("title"))] + [t(ex[k]) if isinstance(ex[k], dict) else str(ex[k])
                                             for k in ("department", "section", "course", "job") if ex.get(k)]
            parts = [p for i, p in enumerate(parts) if p and p not in parts[:i]]
            return " ".join(parts) if lang == "ja" else ", ".join(reversed(parts))

        def role(code: str) -> str:
            key = f"role_{code}"
            return label(key) if key in LABELS else str(code).replace("_", " ")

        return {"t": t, "label": label, "role": role, "authors": authors, "period": period, "cite": cite,
                "doi_url": doi_url, "arxiv_url": arxiv_url, "page_url": page_url, "by_year": by_year,
                "years": years, "career_line": career_line,
                "profile_links": lambda p, short=False: profile_links(p or {}, lang, self.own_urls(), short)}

    def software_groups(self) -> list[dict[str, Any]]:
        """Software in the groups of `site.software_groups`, in the listed order.

        Each group is {title: {en, ja}, items: [repository name | record id, ...]}.
        Records not listed follow in an "Other" group (or alone when no groups are
        configured), by extra.order and then newest first.
        """
        recs = sorted(sorted(self.by_kind("software"), key=lambda r: (r.get("date") or "", r["id"]), reverse=True),
                      key=lambda r: (r.get("extra") or {}).get("order", 999))
        names: dict[str, dict[str, Any]] = {}
        for r in recs:
            gh = str((r.get("identifiers") or {}).get("github") or "")
            for key in (r["id"], gh, gh.rsplit("/", 1)[-1], model.text(r.get("title"), "en")):
                if key:
                    names.setdefault(key.lower(), r)
        used: set[str] = set()
        groups = []
        for g in (self.cfg.get("site") or {}).get("software_groups") or []:
            items = []
            for name in g.get("items") or []:
                r = names.get(str(name).lower())
                if r and r["id"] not in used:
                    used.add(r["id"])
                    items.append(r)
            if items:
                groups.append({"title": g.get("title"), "id": g.get("id") or normalize.slug(model.text(g.get("title"), "en")),
                               "summary": g.get("summary"), "items": items})
        rest = [r for r in recs if r["id"] not in used]
        if rest:
            groups.append({"title": LABELS["other_software"] if groups else None, "id": "other", "items": rest})
        return groups

    def page_meta(self, page: str, lang: str, secs: dict[str, Any], h: dict[str, Any]) -> dict[str, Any]:
        """Title, description, canonical/hreflang URLs, share image and JSON-LD of one page."""
        site = self.data.get("site") or {}
        base = site.get("base_url") or ""
        prof = self.data.get("profile") or {}
        t, label = h["t"], h["label"]
        name = t(prof.get("name")) or t(site.get("title"))
        other = [v for k, v in sorted((prof.get("name") or {}).items()) if k != lang and v and v != name]
        tagline = t(site.get("tagline"))
        aff = (prof.get("affiliations") or [{}])[0]
        affil = ", ".join(x for x in (t(aff.get("job")), t(aff.get("section")), t(aff.get("organization"))) if x)
        if page == "home":
            title = name + (f" ({other[0]})" if other else "") + (f" | {tagline}" if tagline else "")
            # Japanese shows fewer characters in search results.
            desc = seo.plain(t(prof.get("bio")), 110 if lang == "ja" else 160) or " — ".join(x for x in (name, affil) if x)
        else:
            title = f"{label(page)} | {name}"
            items = []
            if page == "research":
                items = [t(r.get("title")) for r in secs["themes"]]
            elif page == "software":
                items = [t(r.get("title")) for g in secs["software"] for r in g["items"]]
            lead = f"{label(page)} — {name}" + (f" ({affil})" if affil else "")
            tail = ("、" if lang == "ja" else ", ").join(items) if items else tagline
            desc = seo.plain(f"{lead}: {tail}" if tail else lead, 130 if lang == "ja" else 200)
        f = PAGE_FILES[page]
        url = seo.absolute(base, seo.page_path(f, lang, self.default_lang)) if base else None
        alts = {}
        if base and len(self.langs) > 1:
            alts = {code: seo.absolute(base, seo.page_path(f, code, self.default_lang)) for code in self.langs}
            alts["x-default"] = alts[self.default_lang]
        img = site.get("og_image") or next((f"assets/{r['extra']['image']}" for r in secs["highlights"]), None)
        image = img if not img or img.startswith("http") else (seo.absolute(base, img) if base else None)
        ld = None
        person_id = seo.absolute(base, "#person") if base else None
        if page == "home":
            portrait = prof.get("image")
            if portrait and not str(portrait).startswith("http"):
                portrait = seo.absolute(base, portrait) if base else None
            knows = [t(r.get("title")) for r in secs["areas"] + secs["keywords"] if t(r.get("title"))]
            same = [u for u, _ in profile_links(prof, lang, self.own_urls())]
            page_node = {
                "@type": "ProfilePage", "url": url, "inLanguage": lang,
                "dateModified": self.data.get("updated_at") or None,
                "mainEntity": seo.person(prof, lang, base, same, knows, portrait),
            }
            if base:
                names = prof.get("name") or {}
                site_name = t(site.get("title")) or t(names)
                alternate = [model.text(site.get("title"), lg) or model.text(names, lg) for lg in self.langs]
                page_node["isPartOf"] = {"@id": seo.absolute(base, "#website")}
                graph = [seo.website(site_name, alternate, base, self.langs), page_node]
                ld = seo.json_ld({"@context": "https://schema.org", "@graph": graph})
            else:
                ld = seo.json_ld({"@context": "https://schema.org", **page_node})
        elif page == "publications":
            items = [seo.article(r, lang, person_id, self.is_self) for r in self.publication_records(secs)]
            ld = seo.json_ld(seo.item_list("CollectionPage", url, lang, person_id, items)) if items else None
        elif page == "software":
            items = [seo.software(r, lang, person_id) for g in secs["software"] for r in g["items"]]
            ld = seo.json_ld(seo.item_list("CollectionPage", url, lang, person_id, items)) if items else None
        return {"title": title, "description": desc, "url": url, "alternates": alts, "image": image,
                "site_name": name, "locale": seo.LOCALES.get(lang, lang),
                "locale_alt": [seo.LOCALES.get(c, c) for c in self.langs if c != lang], "jsonld": ld}

    def own_urls(self) -> list[str]:
        """Addresses of this site: base_url and site.aliases."""
        site = self.cfg.get("site") or {}
        return [u for u in [site.get("base_url") or "", *(site.get("aliases") or [])] if u]

    def is_self(self, name: str) -> bool:
        return normalize.name_key(name) in self.self_keys

    @staticmethod
    def publication_records(secs: dict[str, Any]) -> list[dict[str, Any]]:
        """Publications in page order (journal, preprints, books, other, theses), each once."""
        seen: set[str] = set()
        out = []
        for key in ("journal", "preprints", "books", "other_pubs", "theses"):
            for r in secs.get(key) or []:
                if r["id"] not in seen:
                    seen.add(r["id"])
                    out.append(r)
        return out

    def sections(self) -> dict[str, Any]:
        pubs = self.by_kind("publication")
        pre = [r for r in pubs + self.by_kind("misc") if is_preprint(r)]
        pre_ids = {r["id"] for r in pre}

        def thesis(r: dict[str, Any]) -> bool:
            return str(r.get("subtype", "")).startswith("thesis")

        return {
            "journal": [r for r in pubs if (r.get("flags") or {}).get("refereed") and r["id"] not in pre_ids and not thesis(r)],
            "other_pubs": [r for r in pubs + self.by_kind("misc")
                           if not (r.get("flags") or {}).get("refereed") and r["id"] not in pre_ids and not thesis(r)],
            "preprints": pre,
            "theses": [r for r in pubs if str(r.get("subtype", "")).startswith("thesis")],
            "books": self.by_kind("book"),
            "invited": [r for r in self.by_kind("presentation") if (r.get("flags") or {}).get("invited")],
            "talks": [r for r in self.by_kind("presentation") if not (r.get("flags") or {}).get("invited")],
            # Manual extra.order first, then the most recent.
            "software": self.software_groups(),
            "themes": sorted(self.by_kind("theme"), key=lambda r: ((r.get("extra") or {}).get("order", 999), r["id"])),
            "highlights": sorted([r for r in self.by_kind("theme") if (r.get("extra") or {}).get("image")
                                  and (r.get("extra") or {}).get("featured", True)],
                                 key=lambda r: ((r.get("extra") or {}).get("order", 999), r["id"])),
            "news": newsmod.items(self.data["records"], self.cfg.get("site") or {}, self.langs, self.self_keys),
            "datasets": self.by_kind("dataset"),
            "education": self.by_kind("education"),
            "experience": self.by_kind("experience"),
            "grants": self.by_kind("grant"),
            "awards": self.by_kind("award"),
            "committees": self.by_kind("committee"),
            "teaching": self.by_kind("teaching"),
            "memberships": self.by_kind("membership"),
            # Home page career summary: positions and studies, the latest first.
            "career": sorted(self.by_kind("experience", "education"),
                             key=lambda r: (str(r.get("date") or ""), str(r.get("end_date") or "9999"), r["id"]),
                             reverse=True),
            "keywords": self.by_kind("keyword"),
            "areas": self.by_kind("research_area"),
            "selected": [r for r in pubs + self.by_kind("book") if (r.get("flags") or {}).get("major")][:8]
                        or [r for r in pubs if (r.get("flags") or {}).get("refereed")][:5],
            "records_by_id": {r["id"]: r for r in self.data["records"]},
        }

    # ------------------------------------------------------------------ build
    def build(self, out: Path, assets: Path | None = None, static: Path | None = None) -> list[Path]:
        if out.exists():
            shutil.rmtree(out)
        out.mkdir(parents=True)
        if static is not None and static.is_dir():
            # Files served as-is at the site root (search-engine verification, favicon, ...).
            # Copied first, so a generated file of the same name wins.
            shutil.copytree(static, out, dirs_exist_ok=True)
        written = []
        secs = self.sections()
        contexts: dict[str, dict[str, Any]] = {}
        # Site icons dropped into static/ are linked from every page. favicon-dark.svg
        # (and optionally favicon-light.svg) make the tab icon follow the theme live.
        icons = {name: (static / name).is_file() if static is not None else False
                 for name in ("favicon.svg", "favicon-light.svg", "favicon-dark.svg",
                              "favicon.ico", "apple-touch-icon.png")}
        # Smaller copies of the figures for srcset (written into out/assets/).
        figures = [(r.get("extra") or {}).get("image") for r in self.by_kind("theme")]
        images = imagesmod.variants(assets if assets is not None and assets.is_dir() else None, out,
                                    [f for f in figures if f])
        for lang in self.langs:
            base = out if lang == self.default_lang else out / lang
            base.mkdir(parents=True, exist_ok=True)
            ctx = {
                "lang": lang, "langs": self.langs, "default_lang": self.default_lang,
                "data": self.data, "profile": self.data.get("profile") or {},
                "site": self.data.get("site") or {}, "pages": self.pages, "sec": secs,
                "asset": "" if lang == self.default_lang else "../",
                "icons": icons, "images": images,
                **self.ctx_helpers(lang),
            }
            contexts[lang] = ctx
            for page in self.pages:
                tpl = self.env.get_template(f"{page}.html")
                path = base / PAGE_FILES[page]
                meta = self.page_meta(page, lang, secs, ctx)
                path.write_text(tpl.render(page=page, meta=meta, **ctx), encoding="utf-8", newline="\n")
                written.append(path)
        base_url = (self.data.get("site") or {}).get("base_url") or ""
        if base_url:
            urls = []
            for page in self.pages:
                f = PAGE_FILES[page]
                alts = {code: seo.absolute(base_url, seo.page_path(f, code, self.default_lang)) for code in self.langs}
                if len(self.langs) > 1:
                    alts["x-default"] = alts[self.default_lang]
                else:
                    alts = {}
                for code in self.langs:
                    urls.append((seo.absolute(base_url, seo.page_path(f, code, self.default_lang)), alts))
            (out / "sitemap.xml").write_text(seo.sitemap(urls, self.data.get("updated")), encoding="utf-8", newline="\n")
            written.append(out / "sitemap.xml")
        (out / "robots.txt").write_text(seo.robots(base_url), encoding="utf-8", newline="\n")
        written.append(out / "robots.txt")
        if base_url and secs["news"]:
            feed_lang = "en" if "en" in contexts else self.default_lang
            fctx = contexts[feed_lang]
            name = model.text(fctx["profile"].get("name"), feed_lang)
            (out / "news.xml").write_text(newsmod.atom(
                secs["news"], base=base_url, title=f"{name} — {fctx['label']('news')}", author=name,
                lang=feed_lang, page_url=seo.absolute(base_url, seo.page_path("news.html", feed_lang, self.default_lang))),
                encoding="utf-8", newline="\n")
            written.append(out / "news.xml")
        # llms.txt (llmstxt.org): a plain summary for AI assistants and answer engines.
        llm_lang = "en" if "en" in contexts else self.default_lang
        ctx = contexts[llm_lang]
        ja = None
        if "ja" in contexts and llm_lang != "ja":
            prof = ctx["profile"]
            aff = (prof.get("affiliations") or [{}])[0]
            ja = {"name": model.text(prof.get("name"), "ja"),
                  "affiliation": " ".join(x for x in (model.text(aff.get(k), "ja") for k in
                                                      ("organization", "section", "job")) if x),
                  "bio": seo.plain(model.text(prof.get("bio"), "ja"))}
        text = self.env.get_template("llms.txt").render(
            page="home", url=lambda page, code=llm_lang: seo.absolute(
                base_url, seo.page_path(PAGE_FILES[page], code, self.default_lang)),
            plain=seo.plain, names=lambda r: ", ".join(model.authors_list(r, llm_lang)),
            pubs=self.publication_records(secs), links=profile_links(ctx["profile"], llm_lang, self.own_urls()), ja=ja,
            **ctx)
        (out / "llms.txt").write_text(re.sub(r"\n{3,}", "\n\n", text).strip() + "\n", encoding="utf-8", newline="\n")
        written.append(out / "llms.txt")
        if assets is not None and assets.is_dir():
            # Public media (figures etc.) kept in the data workspace under assets/.
            shutil.copytree(assets, out / "assets", dirs_exist_ok=True)
        shutil.copyfile(_template_dir() / "style.css", out / "style.css")
        (out / ".nojekyll").write_text("", encoding="utf-8")
        written.append(out / "style.css")
        return written


def find_browser() -> str | None:
    import os

    env = os.environ.get("PROFILEOPS_BROWSER")
    if env:
        return env
    for name in ("google-chrome", "chromium", "chromium-browser", "chrome", "msedge"):
        p = shutil.which(name)
        if p:
            return p
    for p in (r"C:\Program Files\Google\Chrome\Application\chrome.exe",
              r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
              r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
              "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"):
        if Path(p).exists():
            return p
    return None


def html_to_pdf(src: Path, dst: Path) -> bool:
    browser = find_browser()
    if not browser:
        return False
    dst.parent.mkdir(parents=True, exist_ok=True)
    cmd = [browser, "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
           f"--print-to-pdf={dst.resolve()}", src.resolve().as_uri()]
    try:
        subprocess.run(cmd, check=True, capture_output=True, timeout=120)
    except (subprocess.SubprocessError, OSError):
        return False
    return dst.exists()
