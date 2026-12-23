"""Source-neutral record of a completed match, before merging."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime


@dataclass(slots=True)
class MapResult:
    no: int
    name: str | None
    rounds_a: int | None
    rounds_b: int | None
    winner: int
    picker: int | None = None

    def flipped(self) -> "MapResult":
        return MapResult(self.no, self.name, self.rounds_b, self.rounds_a, 1 - self.winner,
                         None if self.picker is None else 1 - self.picker)


@dataclass(slots=True)
class PlayerLine:
    side: int
    nick: str
    real_name: str | None = None
    country: str | None = None
    kills: float | None = None
    deaths: float | None = None
    assists: float | None = None
    adr: float | None = None
    kast: float | None = None
    rounds: int | None = None


@dataclass(slots=True)
class RawMatch:
    source: str
    ext_id: str
    ts: datetime  # UTC; midnight when only the date is known
    precise: bool
    name_a: str
    name_b: str
    winner: int
    best_of: int | None = None
    score_a: int | None = None
    score_b: int | None = None
    event: str | None = None
    stage: str | None = None
    tier: int | None = None
    lan: bool | None = None
    roster_a: list[str] | None = None
    roster_b: list[str] | None = None
    maps: list[MapResult] = field(default_factory=list)
    players: list[PlayerLine] = field(default_factory=list)
