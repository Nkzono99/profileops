"""Source adapter contract.

A source adapter turns external data into ``Candidate`` objects. Candidates carry
normalized record fields (see core.model.DATA_FIELDS) plus a source-local stable
reference used to recognise the same external item on the next run.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass
class Candidate:
    source: str
    ref: str
    kind: str
    data: dict[str, Any]
    # Free-form evidence kept in inbox items (never published).
    evidence: dict[str, Any] = field(default_factory=dict)

    @property
    def key(self) -> str:
        return f"{self.source}:{self.ref}"


@dataclass
class SourceResult:
    source: str
    candidates: list[Candidate] = field(default_factory=list)
    profile: dict[str, Any] | None = None
    # True when the result is the source's complete list for the kinds in `kinds`
    # (enables deletion-candidate detection). Never true for partial fetches.
    complete: bool = False
    kinds: set[str] = field(default_factory=set)
    warnings: list[str] = field(default_factory=list)
    metrics: dict[str, Any] | None = None


class Source(Protocol):
    name: str

    def fetch(self) -> SourceResult: ...
