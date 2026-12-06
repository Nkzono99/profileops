"""Private Registry: one YAML file per record under registry/records/<kind>/<id>.yaml."""

from __future__ import annotations

import hashlib
from datetime import date, datetime
from pathlib import Path
from typing import Any

from . import model, normalize
from .config import Workspace
from .model import Record
from .storage import load_yaml, write_yaml


class RegistryError(ValueError):
    pass


class Registry:
    def __init__(self, ws: Workspace):
        self.ws = ws
        self.records: dict[str, Record] = {}
        self.paths: dict[str, Path] = {}
        self.profile: dict[str, Any] = {}
        self._dirty: set[str] = set()
        self._deleted: set[str] = set()
        self._profile_dirty = False

    # ---------------------------------------------------------------- load/save
    def load(self) -> Registry:
        d = self.ws.records_dir
        if d.exists():
            for path in sorted(d.rglob("*.yaml")):
                data = load_yaml(path)
                if not isinstance(data, dict) or "id" not in data:
                    raise RegistryError(f"{path}: not a record (missing id)")
                rid = str(data["id"])
                for f in ("date", "end_date", "created_at", "updated_at"):
                    if isinstance(data.get(f), (date, datetime)):
                        # Hand-written YAML may hold unquoted dates; keep strings internally.
                        data[f] = data[f].isoformat()
                if rid in self.records:
                    raise RegistryError(f"duplicate record id {rid}: {self.paths[rid]} and {path}")
                self.records[rid] = data
                self.paths[rid] = path
        if self.ws.profile_path.exists():
            self.profile = load_yaml(self.ws.profile_path) or {}
        return self

    def path_for(self, record: Record) -> Path:
        return self.ws.records_dir / record["kind"] / f"{record['id']}.yaml"

    def save(self) -> list[Path]:
        changed: list[Path] = []
        for rid in sorted(self._deleted):
            p = self.paths.pop(rid, None)
            if p and p.exists():
                p.unlink()
                changed.append(p)
        for rid in sorted(self._dirty):
            rec = self.records[rid]
            new_path = self.path_for(rec)
            old_path = self.paths.get(rid)
            if old_path and old_path != new_path and old_path.exists():
                old_path.unlink()  # kind changed
            if write_yaml(new_path, model.ordered(rec)):
                changed.append(new_path)
            self.paths[rid] = new_path
        if self._profile_dirty:
            if write_yaml(self.ws.profile_path, model.ordered(self.profile, model.PROFILE_ORDER)):
                changed.append(self.ws.profile_path)
        self._dirty.clear()
        self._deleted.clear()
        self._profile_dirty = False
        return changed

    # ---------------------------------------------------------------- mutation
    def put(self, record: Record) -> None:
        if record.get("kind") not in model.KINDS:
            raise RegistryError(f"unknown kind {record.get('kind')!r}")
        self.records[record["id"]] = record
        self._dirty.add(record["id"])
        self._deleted.discard(record["id"])

    def delete(self, record_id: str) -> Record:
        rec = self.records.pop(record_id)
        self._deleted.add(record_id)
        self._dirty.discard(record_id)
        return rec

    def set_profile(self, profile: dict[str, Any]) -> None:
        self.profile = profile
        self._profile_dirty = True

    def new_id(self, kind: str, title: Any, date: Any, seed: str) -> str:
        prefix = model.KINDS.get(kind, "rec")
        y = (normalize.date(date) or "")[:4] or "nd"
        words = normalize.slug(model.text(title, "en"))
        h = hashlib.sha1(seed.encode("utf-8")).hexdigest()
        for n in range(4, 41):
            rid = f"{prefix}-{y}-{words}-{h[:n]}" if words else f"{prefix}-{y}-{h[:n]}"
            if rid not in self.records:
                return rid
        raise RegistryError("could not allocate a unique id")

    # ---------------------------------------------------------------- queries
    def by_kind(self, kind: str) -> list[Record]:
        return [r for r in self.records.values() if r.get("kind") == kind]

    def sorted_records(self) -> list[Record]:
        return sorted(self.records.values(), key=lambda r: (str(r.get("date") or ""), r["id"]), reverse=True)
