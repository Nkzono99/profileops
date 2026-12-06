"""Append-only audit journal (spec 11: who changed what, when, why, from which source)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .config import now_iso


class Journal:
    def __init__(self, directory: Path, actor: str = "profileops", dry_run: bool = False):
        self.directory = directory
        self.actor = actor
        self.dry_run = dry_run
        self.entries: list[dict[str, Any]] = []

    def log(
        self,
        action: str,
        record_id: str | None,
        *,
        source: str | None = None,
        changes: list[dict[str, Any]] | None = None,
        reason: str | None = None,
        evidence: Any = None,
    ) -> None:
        entry: dict[str, Any] = {"time": now_iso(), "actor": self.actor, "action": action}
        if record_id:
            entry["record"] = record_id
        if source:
            entry["source"] = source
        if changes:
            entry["changes"] = changes
        if reason:
            entry["reason"] = reason
        if evidence is not None:
            entry["evidence"] = evidence
        self.entries.append(entry)

    def flush(self) -> None:
        if self.dry_run or not self.entries:
            return
        self.directory.mkdir(parents=True, exist_ok=True)
        path = self.directory / f"{self.entries[0]['time'][:7]}.jsonl"
        with path.open("a", encoding="utf-8", newline="\n") as f:
            for e in self.entries:
                f.write(json.dumps(e, ensure_ascii=False, sort_keys=False) + "\n")
        self.entries = []
