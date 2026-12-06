"""Exception queue (spec 2/6/8): items that need a human (or an authorised agent) decision.

Each item is one YAML file under ``inbox/``. Items are deduplicated by a
fingerprint so re-running the same import never queues the same question twice,
and rejected fingerprints are remembered in ``sync-state/dismissed.yaml`` so a
rejected proposal is not raised again unless the external data changes.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from .config import Workspace, now_iso, today
from .storage import dump_yaml, load_yaml, write_text_if_changed, write_yaml

ITEM_TYPES = {
    "new_record": "New record from a source that is not trusted for automatic creation",
    "possible_duplicate": "Looks similar to an existing record (fuzzy title match); not merged automatically",
    "ambiguous_match": "Matches more than one existing record",
    "source_duplicate": "Two items of the same source resolve to one record",
    "conflict": "Both the registry and the source changed the same field since the last sync",
    "visibility_widening": "The source would make a private record public",
    "title_change": "The source changes the title substantially",
    "proposed_update": "A reviewed source (e.g. an agent) proposes field values",
    "deletion_candidate": "The item disappeared from a complete source listing",
}


def fingerprint(*parts: Any) -> str:
    raw = json.dumps(parts, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


class Inbox:
    def __init__(self, ws: Workspace):
        self.ws = ws
        self.dir = ws.inbox_dir
        self.items: dict[str, dict[str, Any]] = {}
        self.paths: dict[str, Path] = {}
        self.dismissed: set[str] = set()
        self._new: list[str] = []
        self._removed: set[str] = set()
        self._dismissed_dirty = False

    def load(self) -> Inbox:
        if self.dir.exists():
            for p in sorted(self.dir.glob("*.yaml")):
                item = load_yaml(p) or {}
                if "id" in item:
                    self.items[item["id"]] = item
                    self.paths[item["id"]] = p
        dp = self.ws.state_dir / "dismissed.yaml"
        if dp.exists():
            self.dismissed = set(load_yaml(dp) or [])
        return self

    def has(self, fp: str) -> bool:
        return fp in self.dismissed or any(i.get("fingerprint") == fp for i in self.items.values())

    def add(self, type_: str, *, source: str, fp: str, summary: str, **fields: Any) -> str | None:
        if self.has(fp):
            return None
        base = f"{today()}-{type_.replace('_', '-')}-{fp[:6]}"
        item_id = base
        n = 2
        while item_id in self.items:
            item_id = f"{base}-{n}"
            n += 1
        item: dict[str, Any] = {
            "id": item_id,
            "type": type_,
            "status": "open",
            "source": source,
            "summary": summary,
            "fingerprint": fp,
            "created_at": now_iso(),
        }
        item.update({k: v for k, v in fields.items() if v not in (None, [], {})})
        self.items[item_id] = item
        self._new.append(item_id)
        return item_id

    def resolve(self, item_id: str, decision: str, *, dismiss: bool) -> dict[str, Any]:
        item = self.items.pop(item_id)
        self._removed.add(item_id)
        if dismiss:
            self.dismissed.add(item["fingerprint"])
            self._dismissed_dirty = True
        item["status"] = decision
        return item

    def open_items(self) -> list[dict[str, Any]]:
        return sorted(self.items.values(), key=lambda i: i["id"])

    @property
    def new_ids(self) -> list[str]:
        return list(self._new)

    def save(self) -> None:
        for item_id in self._removed:
            p = self.paths.pop(item_id, None) or self.dir / f"{item_id}.yaml"
            if p.exists():
                p.unlink()
        for item_id in self._new:
            if item_id in self.items:
                write_text_if_changed(self.dir / f"{item_id}.yaml", dump_yaml(self.items[item_id]))
        if self._dismissed_dirty:
            write_yaml(self.ws.state_dir / "dismissed.yaml", sorted(self.dismissed))
        self._new.clear()
        self._removed.clear()
        self._dismissed_dirty = False
