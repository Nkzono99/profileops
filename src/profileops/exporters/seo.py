"""Search-engine metadata for the public site: titles, descriptions, canonical and
hreflang URLs, Open Graph, JSON-LD (schema.org ProfilePage / Person), sitemap.xml
and robots.txt.

Everything here is derived from the public dataset only, so it cannot carry
anything the allowlist did not already publish.
"""

from __future__ import annotations

import html
import json
import re
from typing import Any

from ..core import model

LOCALES = {"en": "en_US", "ja": "ja_JP"}


def plain(value: Any, limit: int = 0) -> str:
    """Text without markup, whitespace collapsed, cut at a word or sentence boundary."""
    text = re.sub(r"<[^>]+>", " ", str(value or ""))
    text = re.sub(r"\s+", " ", html.unescape(text)).strip()
    text = re.sub(r"\s+([,.;:、。])", r"\1", text)
    if not limit or len(text) <= limit:
        return text
    cut = text[:limit]
    for stop in ("。", ". "):
        i = cut.rfind(stop)
        if i >= limit // 2:
            return cut[: i + 1].strip()
    i = cut.rfind(" ")
    return (cut[:i] if i >= limit // 2 else cut).rstrip(" ,;:、") + "…"


def page_path(page_file: str, lang: str, default_lang: str) -> str:
    prefix = "" if lang == default_lang else f"{lang}/"
    return prefix + ("" if page_file == "index.html" else page_file)


def absolute(base: str, path: str) -> str:
    return f"{base.rstrip('/')}/{path.lstrip('/')}" if base else path


def json_ld(obj: dict[str, Any]) -> str:
    """JSON for a <script> element: deterministic and unable to close the element."""
    return json.dumps(model.prune(obj), ensure_ascii=False, sort_keys=False, indent=None) \
        .replace("</", "<\\/")


def website(name: str, alternate: list[str], base: str, langs: list[str]) -> dict[str, Any]:
    """WebSite node of the home page: the site name Google shows in results."""
    return {
        "@type": "WebSite",
        "@id": absolute(base, "#website"),
        "url": absolute(base, ""),
        "name": name,
        "alternateName": sorted({a for a in alternate if a and a != name}) or None,
        "inLanguage": langs if len(langs) > 1 else (langs[0] if langs else None),
    }


def person(profile: dict[str, Any], lang: str, base: str, same_as: list[str],
           knows_about: list[str], image: str | None) -> dict[str, Any]:
    names = profile.get("name") or {}
    name = model.text(names, lang)
    aff = (profile.get("affiliations") or [{}])[0]
    org = model.text(aff.get("organization"), lang)
    dept = model.text(aff.get("section"), lang)
    return {
        "@type": "Person",
        "@id": absolute(base, "#person") if base else None,
        "name": name,
        "alternateName": sorted({v for v in names.values() if v and v != name}) or None,
        "jobTitle": model.text(aff.get("job"), lang) or None,
        "affiliation": {"@type": "Organization", "name": org,
                        "department": {"@type": "Organization", "name": dept} if dept else None} if org else None,
        "url": absolute(base, "") if base else None,
        "image": image,
        "description": plain(model.text(profile.get("bio"), lang), 300) or None,
        "knowsAbout": knows_about or None,
        "sameAs": same_as or None,
    }


def article(rec: dict[str, Any], lang: str, person_id: str | None, is_self) -> dict[str, Any]:
    """schema.org ScholarlyArticle; the researcher's own author entry points at the Person."""
    ids = rec.get("identifiers") or {}
    doi = ids.get("doi")
    authors = []
    for name in model.authors_list(rec, lang):
        if person_id and is_self(name):
            authors.append({"@id": person_id})
        else:
            authors.append({"@type": "Person", "name": name})
    venue = model.text(rec.get("venue"), lang)
    return {
        "@type": "ScholarlyArticle",
        "name": model.text(rec.get("title"), lang),
        "author": authors or None,
        "datePublished": str(rec.get("date") or "")[:10] or None,
        "isPartOf": {"@type": "Periodical", "name": venue} if venue else None,
        "volumeNumber": rec.get("volume"),
        "issueNumber": rec.get("issue"),
        "pagination": rec.get("pages"),
        "identifier": {"@type": "PropertyValue", "propertyID": "DOI", "value": doi} if doi else None,
        "sameAs": f"https://doi.org/{doi}" if doi else None,
        "url": (rec.get("urls") or [None])[0],
        "isAccessibleForFree": True if (rec.get("flags") or {}).get("open_access") else None,
    }


def software(rec: dict[str, Any], lang: str, person_id: str | None) -> dict[str, Any]:
    """Software the researcher wrote is `author`; with `extra.role` other than "author" (e.g. a
    developer of someone else's code) it is `contributor`. `codeRepository` only for a GitHub
    repository; any other first URL (a paper, a homepage) is `url`."""
    ex = rec.get("extra") or {}
    gh = (rec.get("identifiers") or {}).get("github")
    first = (rec.get("urls") or [None])[0]
    person = {"@id": person_id} if person_id else None
    role = str(ex.get("role") or "author").lower()
    return {
        "@type": "SoftwareSourceCode",
        "name": model.text(rec.get("title"), lang),
        "description": model.text(rec.get("abstract"), lang) or None,
        "codeRepository": f"https://github.com/{gh}" if gh else None,
        "url": None if gh else first,
        "programmingLanguage": ex.get("language"),
        "license": ex.get("license"),
        "softwareVersion": ex.get("latest_release"),
        "author": person if role == "author" else None,
        "contributor": person if role != "author" else None,
    }


def item_list(page_type: str, url: str | None, lang: str, person_id: str | None,
              items: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "@context": "https://schema.org", "@type": page_type, "url": url, "inLanguage": lang,
        "about": {"@id": person_id} if person_id else None,
        "mainEntity": {"@type": "ItemList", "numberOfItems": len(items),
                       "itemListElement": [{"@type": "ListItem", "position": i, "item": it}
                                           for i, it in enumerate(items, 1)]},
    }


def sitemap(urls: list[tuple[str, dict[str, str]]], lastmod: str | None) -> str:
    """urls: (loc, {hreflang: href}) pairs."""
    lines = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
             'xmlns:xhtml="http://www.w3.org/1999/xhtml">']
    for loc, alts in urls:
        lines.append("  <url>")
        lines.append(f"    <loc>{html.escape(loc)}</loc>")
        if lastmod:
            lines.append(f"    <lastmod>{html.escape(lastmod[:10])}</lastmod>")
        for hl, href in alts.items():
            lines.append(f'    <xhtml:link rel="alternate" hreflang="{hl}" href="{html.escape(href)}"/>')
        lines.append("  </url>")
    lines.append("</urlset>")
    return "\n".join(lines) + "\n"


def robots(base: str) -> str:
    out = "User-agent: *\nAllow: /\n"
    if base:
        out += f"\nSitemap: {absolute(base, 'sitemap.xml')}\n"
    return out
