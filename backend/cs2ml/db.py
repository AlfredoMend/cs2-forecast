"""Database schema (SQLAlchemy 2). Runs on PostgreSQL in production and SQLite locally."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone

from sqlalchemy import (JSON, Boolean, DateTime, ForeignKey, Index, Integer, LargeBinary, String, Text, UniqueConstraint,
                        create_engine, event, text)
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker
from sqlalchemy.types import TypeDecorator

from .config import settings


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class UTCDateTime(TypeDecorator):
    """Stores UTC and always returns timezone-aware datetimes, on SQLite too."""
    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("naive datetime passed to the database")
        value = value.astimezone(timezone.utc)
        return value.replace(tzinfo=None) if dialect.name == "sqlite" else value

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


class Base(DeclarativeBase):
    type_annotation_map = {datetime: UTCDateTime, dict: JSON, list: JSON}


class Source(Base):
    """One row per upstream feed: when we last heard from it and how fresh its data is."""
    __tablename__ = "sources"
    name: Mapped[str] = mapped_column(String(40), primary_key=True)
    title: Mapped[str] = mapped_column(String(120))
    url: Mapped[str] = mapped_column(Text)
    licence: Mapped[str] = mapped_column(String(200))
    role: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="never_run")  # ok | error | disabled | never_run
    last_checked_at: Mapped[datetime | None]
    last_success_at: Mapped[datetime | None]
    data_as_of: Mapped[datetime | None]
    version: Mapped[str | None] = mapped_column(String(200))
    rows: Mapped[int | None]
    error: Mapped[str | None] = mapped_column(Text)


class Team(Base):
    __tablename__ = "teams"
    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(120), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    logo_url: Mapped[str | None] = mapped_column(Text)


class TeamAlias(Base):
    __tablename__ = "team_aliases"
    alias_key: Mapped[str] = mapped_column(String(120), primary_key=True)
    team_key: Mapped[str] = mapped_column(String(120), index=True)
    method: Mapped[str] = mapped_column(String(40))  # manual | roster_overlap | shared_results
    votes: Mapped[int] = mapped_column(Integer, default=0)


class Player(Base):
    __tablename__ = "players"
    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(80), unique=True)
    nick: Mapped[str] = mapped_column(String(80))
    real_name: Mapped[str | None] = mapped_column(String(160))
    country: Mapped[str | None] = mapped_column(String(8))


class Match(Base):
    """A completed match, merged from every source that reported it."""
    __tablename__ = "matches"
    id: Mapped[int] = mapped_column(primary_key=True)
    uid: Mapped[str] = mapped_column(String(80), unique=True)
    content_hash: Mapped[str] = mapped_column(String(40))
    team_a_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), index=True)
    team_b_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), index=True)
    start_ts: Mapped[datetime] = mapped_column(index=True)
    ts_precision: Mapped[str] = mapped_column(String(8))  # time | date
    available_ts: Mapped[datetime]  # earliest moment the result may be used by a feature
    event: Mapped[str | None] = mapped_column(String(200))
    stage: Mapped[str | None] = mapped_column(String(200))
    tier: Mapped[int | None]
    best_of: Mapped[int | None]
    lan: Mapped[bool | None]
    score_a: Mapped[int | None]
    score_b: Mapped[int | None]
    winner: Mapped[int]  # 0 = team A, 1 = team B
    roster_a: Mapped[list | None]
    roster_b: Mapped[list | None]
    sources: Mapped[list]
    __table_args__ = (Index("ix_matches_pair", "team_a_id", "team_b_id"),)


class MatchMap(Base):
    __tablename__ = "match_maps"
    match_id: Mapped[int] = mapped_column(ForeignKey("matches.id", ondelete="CASCADE"), primary_key=True)
    map_no: Mapped[int] = mapped_column(primary_key=True)
    map_name: Mapped[str | None] = mapped_column(String(30), index=True)
    rounds_a: Mapped[int | None]
    rounds_b: Mapped[int | None]
    winner: Mapped[int]
    picker: Mapped[int | None]  # 0 = team A, 1 = team B, null = decider or unknown


class MatchPlayer(Base):
    """Per-player totals for one match."""
    __tablename__ = "match_players"
    match_id: Mapped[int] = mapped_column(ForeignKey("matches.id", ondelete="CASCADE"), primary_key=True)
    player_id: Mapped[int] = mapped_column(ForeignKey("players.id"), primary_key=True, index=True)
    side: Mapped[int]
    kills: Mapped[float | None]
    deaths: Mapped[float | None]
    assists: Mapped[float | None]
    adr: Mapped[float | None]
    kast: Mapped[float | None]
    rounds: Mapped[int | None]


class VrsRanking(Base):
    """Valve Regional Standings, one row per team per published snapshot."""
    __tablename__ = "vrs_rankings"
    snapshot_date: Mapped[datetime] = mapped_column(primary_key=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), primary_key=True)
    rank: Mapped[int]
    points: Mapped[float]
    roster: Mapped[list]


class Fixture(Base):
    """A match from a live schedule feed. Mutable: time, status and score follow the feed."""
    __tablename__ = "fixtures"
    id: Mapped[int] = mapped_column(primary_key=True)
    uid: Mapped[str] = mapped_column(String(80), unique=True)
    source: Mapped[str] = mapped_column(String(40))
    team_a_name: Mapped[str] = mapped_column(String(120))
    team_b_name: Mapped[str] = mapped_column(String(120))
    team_a_key: Mapped[str] = mapped_column(String(120), index=True)
    team_b_key: Mapped[str] = mapped_column(String(120), index=True)
    logo_a: Mapped[str | None] = mapped_column(Text)
    logo_b: Mapped[str | None] = mapped_column(Text)
    start_ts: Mapped[datetime] = mapped_column(index=True)
    original_start_ts: Mapped[datetime | None]
    best_of: Mapped[int | None]
    event: Mapped[str | None] = mapped_column(String(200))
    stage: Mapped[str | None] = mapped_column(String(200))
    tier: Mapped[int | None]
    status: Mapped[str] = mapped_column(String(16), index=True)  # scheduled|live|finished|postponed|cancelled|unknown
    score_a: Mapped[int | None]
    score_b: Mapped[int | None]
    map_scores: Mapped[list | None]
    winner: Mapped[int | None]
    roster_a: Mapped[list | None]  # only when the feed itself reports a lineup
    roster_b: Mapped[list | None]
    market_prob_a: Mapped[float | None]  # benchmark only, never a model input
    first_seen_at: Mapped[datetime]
    last_seen_at: Mapped[datetime]
    updated_at: Mapped[datetime]


class Quote(Base):
    """Last market price seen before a match started. Stops changing at the start, so it can be compared with the result."""
    __tablename__ = "market_quotes"
    fixture_id: Mapped[int] = mapped_column(ForeignKey("fixtures.id", ondelete="CASCADE"), primary_key=True)
    market_id: Mapped[str] = mapped_column(String(40))
    slug: Mapped[str] = mapped_column(String(200))
    bid: Mapped[float]  # for team A; team B costs 1 - bid
    ask: Mapped[float]
    fee_rate: Mapped[float]
    liquidity: Mapped[float]
    quoted_at: Mapped[datetime]


class ModelVersion(Base):
    __tablename__ = "model_versions"
    version: Mapped[str] = mapped_column(String(60), primary_key=True)
    created_at: Mapped[datetime]
    algorithm: Mapped[str] = mapped_column(String(60))
    is_active: Mapped[bool] = mapped_column(Boolean, default=False)
    train_start: Mapped[datetime]
    train_end: Mapped[datetime]
    n_train: Mapped[int]
    report: Mapped[dict]
    artifact: Mapped[str] = mapped_column(Text)


class ModelArtifact(Base):
    """The fitted model file. Kept in the database so hosts with a throwaway disk can still load it."""
    __tablename__ = "model_artifacts"
    version: Mapped[str] = mapped_column(ForeignKey("model_versions.version"), primary_key=True)
    data: Mapped[bytes] = mapped_column(LargeBinary)


class Prediction(Base):
    """Append-only. Database triggers reject UPDATE and DELETE, so history cannot be rewritten."""
    __tablename__ = "predictions"
    id: Mapped[int] = mapped_column(primary_key=True)
    fixture_id: Mapped[int] = mapped_column(ForeignKey("fixtures.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(index=True)
    fixture_start_ts: Mapped[datetime]
    model_version: Mapped[str] = mapped_column(String(60))
    status: Mapped[str] = mapped_column(String(16))  # ok | unavailable
    reason: Mapped[str | None] = mapped_column(Text)
    prob_a: Mapped[float | None]
    prob_b: Mapped[float | None]
    prob_a_low: Mapped[float | None]
    prob_a_high: Mapped[float | None]
    category: Mapped[str | None] = mapped_column(String(30))
    confidence: Mapped[str | None] = mapped_column(String(10))
    confidence_score: Mapped[float | None]
    factors: Mapped[list | None]
    analysis: Mapped[dict | None]  # everything the match page shows, frozen at prediction time
    features: Mapped[dict | None]
    data_as_of: Mapped[datetime | None]
    input_hash: Mapped[str] = mapped_column(String(40))
    trigger: Mapped[str] = mapped_column(String(200))
    market_prob_a: Mapped[float | None]


class PredictionResult(Base):
    """Outcome of the last snapshot taken before a match started. Kept apart from the prediction itself."""
    __tablename__ = "prediction_results"
    fixture_id: Mapped[int] = mapped_column(ForeignKey("fixtures.id"), primary_key=True)
    prediction_id: Mapped[int] = mapped_column(ForeignKey("predictions.id"), unique=True)
    settled_at: Mapped[datetime]
    winner: Mapped[int]
    correct: Mapped[bool]
    log_loss: Mapped[float]
    brier: Mapped[float]


class RosterChange(Base):
    __tablename__ = "roster_changes"
    id: Mapped[int] = mapped_column(primary_key=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), index=True)
    effective_ts: Mapped[datetime]
    detected_at: Mapped[datetime]
    players_in: Mapped[list]
    players_out: Mapped[list]
    __table_args__ = (UniqueConstraint("team_id", "effective_ts"),)


class JobRun(Base):
    __tablename__ = "job_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    job: Mapped[str] = mapped_column(String(40), index=True)
    started_at: Mapped[datetime] = mapped_column(index=True)
    finished_at: Mapped[datetime | None]
    status: Mapped[str] = mapped_column(String(12))  # running | ok | error
    detail: Mapped[dict | None]
    error: Mapped[str | None] = mapped_column(Text)


SQLITE_GUARDS = [
    f"""CREATE TRIGGER IF NOT EXISTS predictions_no_{op.lower()} BEFORE {op} ON predictions
        BEGIN SELECT RAISE(ABORT, 'predictions are append-only'); END"""
    for op in ("UPDATE", "DELETE")
]
POSTGRES_GUARDS = [
    """CREATE OR REPLACE FUNCTION predictions_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
       BEGIN RAISE EXCEPTION 'predictions are append-only'; END $$""",
    """CREATE OR REPLACE TRIGGER predictions_no_change BEFORE UPDATE OR DELETE ON predictions
       FOR EACH ROW EXECUTE FUNCTION predictions_append_only()""",
]


def make_engine(url: str | None = None):
    engine = create_engine(url or settings.db_url, pool_pre_ping=True)
    if engine.dialect.name == "sqlite":
        @event.listens_for(engine, "connect")
        def _pragmas(conn, _):
            cur = conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA foreign_keys=ON")
            cur.execute("PRAGMA busy_timeout=30000")
            cur.close()
    return engine


def init_db(engine) -> None:
    Base.metadata.create_all(engine)
    guards = SQLITE_GUARDS if engine.dialect.name == "sqlite" else POSTGRES_GUARDS
    with engine.begin() as conn:
        for stmt in guards:
            conn.execute(text(stmt))


_engine = None
_factory = None


def get_engine():
    global _engine, _factory
    if _engine is None:
        _engine = make_engine()
        init_db(_engine)
        _factory = sessionmaker(_engine, expire_on_commit=False)
    return _engine


@contextmanager
def session_scope():
    get_engine()
    s: Session = _factory()
    try:
        yield s
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()
