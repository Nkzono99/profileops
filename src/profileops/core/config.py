"""Workspace (data repository) layout and configuration."""

from __future__ import annotations

import copy
import os
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

CONFIG_FILE = "profileops.yaml"

DEFAULTS: dict[str, Any] = {
    "researcher": {
        "name": {"en": "", "ja": ""},
        "orcid": "",
        "researchmap_permalink": "",
        "github": "",
        # Author-name variants used to mark "self" in author lists.
        "name_variants": [],
    },
    "site": {
        "base_url": "",
        # Other addresses of this same site (e.g. the github.io URL after moving to a custom
        # domain): profile links to them are not listed as external links.
        "aliases": [],
        "title": {"en": "", "ja": ""},
        # SEO: shown after the name in the home page title, e.g. {en: "Space plasma physics"}.
        "tagline": {"en": "", "ja": ""},
        "og_image": "",                  # share image (path under assets/ or URL); default: first highlight
        "google_site_verification": "",  # Search Console "HTML tag" verification token
        # News: written news records plus items derived from public achievements.
        # kinds: journal, preprint, book, award, grant, invited_talk, dataset.
        # authorship: announce journal papers as first-author / co-authored (by researcher name).
        "news": {"auto": True, "kinds": ["journal", "preprint", "book", "award", "grant", "invited_talk"],
                 "since": "", "exclude": [], "authorship": True},
        "langs": ["en", "ja"],
        "default_lang": "en",
        "pages": ["home", "research", "publications", "presentations", "software", "cv", "news", "contact"],
        # Show a preprint separately even when a published version exists.
        "show_superseded_preprints": False,
    },
    "sources": {
        "researchmap": {"enabled": False, "permalink": "", "complete": True, "export_dir": "researchmap-export"},
        "orcid": {"enabled": False, "id": ""},
        "crossref": {"enabled": False},
        "openalex": {"enabled": False, "metrics_interval_days": 7},
        "github": {"enabled": False, "user": "", "repos": [], "topic": "profileops"},
    },
    "publish": {
        # Kinds that may appear in public outputs at all.
        "kinds": [
            "publication", "misc", "book", "presentation", "grant", "award",
            "experience", "education", "committee", "teaching", "membership",
            "work", "dataset", "software", "contribution", "outreach", "media",
            "patent", "keyword", "research_area", "theme", "news", "other",
        ],
        # Allowed statuses per kind (kinds not listed: any status).
        "statuses": {
            "publication": ["published", "accepted"],
            "misc": ["published", "accepted"],
            "book": ["published", "accepted"],
            "presentation": ["done"],
            "grant": ["awarded", "active", "completed"],
        },
        # Require verification == verified before publishing.
        "require_verified": False,
        # Publish citation metrics (h-index etc.) collected from OpenAlex.
        "metrics": False,
        # Grant amounts are not published unless listed here.
        "extra_fields": {
            "grant": ["system_name", "category", "role", "offer_organization"],
            "experience": ["section", "job"],
            "education": ["department", "course"],
            "software": ["license", "language", "homepage", "latest_release", "order", "role"],
            "award": ["association"],
            "committee": ["association", "committee_type"],
            "presentation": ["presentation_type"],
            # Research themes: figure (path under assets/), alt text, attribution, ordering.
            "theme": ["image", "image_alt", "credit", "credit_url", "license", "order", "featured", "summary"],
        },
    },
    "policy": {
        # Sources whose new records are created without review.
        "trusted_create": {
            "researchmap": "*",
            "manual": "*",
            "orcid": ["publication", "misc", "dataset", "software"],
            "crossref": ["publication", "misc", "book", "dataset"],
            "openalex": ["publication"],
            "github": ["software"],
        },
        # Field-level source priority (higher wins). "manual" always wins.
        # researchmap is curated by the researcher, so it wins for what is displayed
        # (title, authors, venue, date); Crossref wins for volume/issue/pages/publisher.
        # A lower-priority source still fills a field that is empty.
        "field_priority": {
            "default": {"researchmap": 40, "crossref": 35, "orcid": 25, "openalex": 20, "github": 20},
            "display": {"researchmap": 45, "crossref": 40, "orcid": 30, "openalex": 20, "github": 20},
            "bibliographic": {"crossref": 50, "openalex": 35, "researchmap": 30, "orcid": 25},
        },
        "field_groups": {
            "display": ["title", "authors", "venue", "date"],
            "bibliographic": ["volume", "issue", "pages", "publisher"],
        },
        # Default visibility for records created by each source.
        "default_visibility": {
            "researchmap": "from_source",
            "orcid": "public",
            "crossref": "public",
            "openalex": "public",
            "github": "public",
            "manual": "private",
            "agent": "private",
        },
        # Every change proposed by these sources goes to the inbox (spec 7).
        "review_sources": ["agent"],
        # Safety: refuse to auto-apply more updates than this in one run.
        "max_auto_updates": 100,
        # Safety: refuse an import that lost more than this fraction of known items.
        "max_missing_fraction": 0.5,
        # Title similarity at or above this (but not exact) is a "possible duplicate".
        "duplicate_title_similarity": 0.9,
        # Title changes with similarity below this need review.
        "title_change_review_below": 0.6,
    },
    "http": {"timeout": 30, "retries": 3, "min_interval": 1.0, "contact_email": ""},
}


def _merge(base: dict[str, Any], over: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


@dataclass
class Workspace:
    root: Path
    config: dict[str, Any]

    @property
    def registry_dir(self) -> Path:
        return self.root / "registry"

    @property
    def records_dir(self) -> Path:
        return self.registry_dir / "records"

    @property
    def profile_path(self) -> Path:
        return self.registry_dir / "profile.yaml"

    @property
    def inbox_dir(self) -> Path:
        return self.root / "inbox"

    @property
    def state_dir(self) -> Path:
        return self.root / "sync-state"

    @property
    def journal_dir(self) -> Path:
        return self.root / "journal"

    @property
    def build_dir(self) -> Path:
        return self.root / "build"

    @property
    def cache_dir(self) -> Path:
        return self.root / ".cache"

    def source_cfg(self, name: str) -> dict[str, Any]:
        return self.config.get("sources", {}).get(name, {}) or {}


def find_root(start: Path | None = None) -> Path | None:
    p = (start or Path.cwd()).resolve()
    for cand in (p, *p.parents):
        if (cand / CONFIG_FILE).exists():
            return cand
    return None


def load_workspace(root: Path | None = None) -> Workspace:
    if root is None:
        env = os.environ.get("PROFILEOPS_ROOT")
        root = Path(env) if env else find_root()
    if root is None:
        raise FileNotFoundError(
            f"{CONFIG_FILE} not found in this directory or its parents. "
            "Run `profileops init` to create a data workspace."
        )
    root = Path(root).resolve()
    cfg_path = root / CONFIG_FILE
    user_cfg: dict[str, Any] = {}
    if cfg_path.exists():
        user_cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    return Workspace(root=root, config=_merge(DEFAULTS, user_cfg))


def now() -> datetime:
    """Current time; PROFILEOPS_NOW (ISO 8601) overrides it for reproducible runs/tests."""
    env = os.environ.get("PROFILEOPS_NOW")
    if env:
        dt = datetime.fromisoformat(env)
        return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
    return datetime.now(UTC).replace(microsecond=0)


def now_iso() -> str:
    return now().strftime("%Y-%m-%dT%H:%M:%SZ")


def today() -> str:
    return now().strftime("%Y-%m-%d")
