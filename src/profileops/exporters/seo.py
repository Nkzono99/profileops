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
