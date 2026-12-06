"""GitHub adapter: public repositories as software records (allowlist or topic based)."""

from __future__ import annotations

from typing import Any

from ..core import normalize
from ..core.http import HttpError
from .base import Candidate, SourceResult


def map_repo(repo: dict[str, Any], release: dict[str, Any] | None = None) -> Candidate:
    full = repo["full_name"]
    extra = {
        "license": (repo.get("license") or {}).get("spdx_id") if repo.get("license") else None,
        "language": repo.get("language"),
        "homepage": repo.get("homepage") or None,
    }
    if release:
        extra["latest_release"] = release.get("tag_name")
    if extra.get("license") == "NOASSERTION":
        extra["license"] = None
    urls = [repo["html_url"]]
    if repo.get("homepage"):
        urls.append(repo["homepage"])
    data = {
        "title": {"en": repo["name"]},
        "abstract": {"en": normalize.clean_text(repo.get("description"))} if repo.get("description") else None,
        "date": normalize.date(repo.get("created_at")),
        "identifiers": {"github": full},
        "urls": urls,
        "extra": extra,
    }
    return Candidate("github", f"repo:{full.lower()}", "software", data)


def github_repos(cfg: dict[str, Any], http) -> SourceResult:
    user = cfg.get("user")
    if not user:
        raise ValueError("sources.github.user is not set")
    allow = {r.lower() for r in cfg.get("repos") or []}
    topic = cfg.get("topic")
    result = SourceResult("github", complete=False)
    page = 1
    repos: list[dict[str, Any]] = []
    while True:
        batch = http.get_json(f"https://api.github.com/users/{user}/repos?per_page=100&type=owner&page={page}")
        if not batch:
            break
        repos.extend(batch)
        if len(batch) < 100:
            break
        page += 1
    for repo in sorted(repos, key=lambda r: r["full_name"].lower()):
        if repo.get("private") or repo.get("fork"):
            continue
        name = repo["name"].lower()
        selected = name in allow or repo["full_name"].lower() in allow or \
            (topic and topic in (repo.get("topics") or []))
        if not selected:
            continue
        release = None
        try:
            release = http.get_json(f"https://api.github.com/repos/{repo['full_name']}/releases/latest")
        except HttpError as e:
            if e.status != 404:
                result.warnings.append(f"github: {repo['full_name']}: {e}")
        c = map_repo(repo, release)
        result.candidates.append(c)
        result.kinds.add("software")
    return result
