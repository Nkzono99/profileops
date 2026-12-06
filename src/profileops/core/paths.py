"""Flatten record data into field paths (``title.en``, ``identifiers.doi``) and back."""

from __future__ import annotations

from typing import Any

from . import model

NESTED = set(model.BILINGUAL_FIELDS) | set(model.MAP_FIELDS) | {"authors"}


def flatten(data: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for field in model.DATA_FIELDS:
        v = data.get(field)
        if model.is_empty(v):
            continue
        if field in NESTED and isinstance(v, dict):
            for k, sub in v.items():
                if not model.is_empty(sub):
                    out[f"{field}.{k}"] = sub
        else:
            out[field] = v
    return out


def get(record: dict[str, Any], path: str) -> Any:
    if "." in path:
        top, sub = path.split(".", 1)
        v = record.get(top)
        return v.get(sub) if isinstance(v, dict) else None
    return record.get(path)


def set_(record: dict[str, Any], path: str, value: Any) -> None:
    if "." in path:
        top, sub = path.split(".", 1)
        d = record.get(top)
        if not isinstance(d, dict):
            d = {}
            record[top] = d
        if model.is_empty(value):
            d.pop(sub, None)
        else:
            d[sub] = value
    elif model.is_empty(value):
        record.pop(path, None)
    else:
        record[path] = value


def top(path: str) -> str:
    return path.split(".", 1)[0]


def equal(a: Any, b: Any) -> bool:
    if model.is_empty(a) and model.is_empty(b):
        return True
    if isinstance(a, str) and isinstance(b, str):
        return a.strip() == b.strip()
    return a == b


def origin_of(record: dict[str, Any], path: str) -> str | None:
    o = record.get("origin") or {}
    return o.get(path) or o.get(top(path)) or o.get("*")


def set_origin(record: dict[str, Any], path: str, source: str) -> None:
    o = record.setdefault("origin", {})
    if o.get("*") == source:
        o.pop(path, None)
    else:
        o[path] = source
