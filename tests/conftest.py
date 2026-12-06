from __future__ import annotations

import json
from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"
EXPORT = FIXTURES / "researchmap_export.jsonl"


@pytest.fixture(autouse=True)
def fixed_now(monkeypatch):
    monkeypatch.setenv("PROFILEOPS_NOW", "2026-12-01T00:00:00")
    monkeypatch.delenv("PROFILEOPS_ROOT", raising=False)


@pytest.fixture
def ws(tmp_path):
    from profileops.core.config import load_workspace

    root = tmp_path / "data"
    root.mkdir()
    (root / "profileops.yaml").write_text(
        "researcher:\n  name: {en: Taro Kenkyu, ja: 研究 太郎}\n"
        "site:\n  base_url: https://example.github.io/\n  title: {en: Taro Kenkyu, ja: 研究 太郎}\n",
        encoding="utf-8",
    )
    return load_workspace(root)


def export_lines() -> list[dict]:
    return [json.loads(x) for x in EXPORT.read_text(encoding="utf-8").splitlines() if x.strip()]


def write_export(path: Path, lines: list[dict]) -> Path:
    path.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in lines) + "\n", encoding="utf-8")
    return path


def find_line(lines: list[dict], rid: str) -> dict:
    return next(x for x in lines if x["insert"].get("id") == rid)


def import_file(ws, path: Path, **kw):
    from profileops.core import pipeline

    complete = kw.pop("complete", None)
    res = pipeline.researchmap_from_file(ws, path, complete=complete)
    return pipeline.apply_results(ws, [res], **kw)


def registry(ws):
    from profileops.core.registry import Registry

    return Registry(ws).load()


def by_ref(reg, ref: str):
    for r in reg.records.values():
        if any(s["ref"] == ref for s in r.get("sources") or []):
            return r
    raise KeyError(ref)


def inbox(ws):
    from profileops.core.inbox import Inbox

    return Inbox(ws).load()
