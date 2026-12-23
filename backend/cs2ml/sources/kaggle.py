"""Two openly licensed Kaggle datasets: match/player history and map vetoes."""
from __future__ import annotations

import io
import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from ..config import settings
from ..http import Http, SourceError
from ..names import map_name, split_player
from ..records import MapResult, PlayerLine, RawMatch

API = "https://www.kaggle.com/api/v1/datasets"
HISTORY = "ektarr/counter-strike-pro-matches"
# The dataset documents `datetime` as UTC. Against the live feed it runs exactly 3 hours ahead (2,883 of 3,191 shared
# matches; the rest are reschedules), i.e. Moscow time, which has no daylight saving. Verified 2026-12-23.
CLOCK_OFFSET = pd.Timedelta(hours=3)
VETO = "griffindesroches/comprhensive-pro-cs2-hltv-map-veto-data"


def fetch(http: Http, ref: str) -> dict:
    """Download the dataset when a newer version exists. Returns {path, version, updated, changed}."""
    meta = http.json(f"{API}/view/{ref}")
    version, updated = meta.get("currentVersionNumber"), meta.get("lastUpdated")
    if version is None or not updated:
        raise SourceError(f"Kaggle returned no version for {ref}")
    dest = settings.raw_dir / (ref.replace("/", "__") + ".zip")
    stamp = dest.with_suffix(".json")
    have = json.loads(stamp.read_text()) if stamp.exists() and dest.exists() else {}
    changed = have.get("version") != version
    if changed:
        http.download(f"{API}/download/{ref}", dest)
        if not zipfile.is_zipfile(dest):
            dest.unlink()
            raise SourceError(f"Kaggle did not return a zip file for {ref}")
        stamp.write_text(json.dumps({"version": version, "updated": updated}))
    return {"path": dest, "version": f"v{version}", "changed": changed,
            "updated": datetime.fromisoformat(updated.replace("Z", "+00:00"))}


def _read(path: Path, member: str, **kw) -> pd.DataFrame:
    with zipfile.ZipFile(path) as z:
        if member not in z.namelist():
            raise SourceError(f"{path.name} no longer contains {member}")
        return pd.read_csv(io.BytesIO(z.read(member)), low_memory=False, **kw)


def _num(v):
    return None if v is None or v != v else float(v)


def parse_history(path: Path) -> list[RawMatch]:
    df = _read(path, "cs2_all_tiers_games.csv")
    need = {"match_id", "is_total", "team1", "team2", "score1_match", "score2_match", "datetime", "bestOf", "map_name"}
    if missing := need - set(df.columns):
        raise SourceError(f"history dataset lost columns: {sorted(missing)}")
    tiers = {}
    for t in (3, 2, 1):  # a match listed twice keeps its highest tier
        ids = _read(path, f"cs2_tier{t}_games.csv", usecols=["match_id"]).match_id
        tiers.update(dict.fromkeys(ids.tolist(), t))
    df["datetime"] = pd.to_datetime(df.datetime, errors="coerce", utc=True) - CLOCK_OFFSET
    games: dict[int, list[dict]] = {}
    totals: dict[int, dict] = {}
    for row in df.to_dict("records"):
        if row["is_total"]:
            totals.setdefault(row["match_id"], row)
        else:
            games.setdefault(row["match_id"], []).append(row)

    out = []
    for mid, r in totals.items():
        a, b = _num(r["score1_match"]), _num(r["score2_match"])
        # The dataset's own team1_win flag contradicts the score on most aggregated rows, so only scores are used.
        if a is None or b is None or a == b or pd.isna(r["datetime"]) or not isinstance(r["team1"], str) \
                or not isinstance(r["team2"], str) or r["team1"] == r["team2"]:
            continue
        bo = _num(r["bestOf"])
        maps, rounds_total = [], 0
        for g in sorted(games.get(mid, []), key=lambda g: abs(g["game_id"]) if g["game_id"] == g["game_id"] else 0):
            ra, rb = _num(g["score1_game"]), _num(g["score2_game"])
            if ra is None or rb is None or ra == rb:
                continue
            maps.append(MapResult(len(maps) + 1, map_name(g["map_name"]), int(ra), int(rb), 0 if ra > rb else 1))
            rounds_total += int(ra + rb)
        players = []
        for side in (0, 1):
            for i in range(1, 6):
                p = f"team{side + 1}_player{i}"
                if not isinstance(r.get(p), str) or not r[p].strip():
                    continue
                nick, real, cc = split_player(r[p])
                players.append(PlayerLine(side, nick, real, cc, *(_num(r.get(f"{p}_{k}")) for k in
                                          ("kills", "deaths", "assists", "adr", "kast")), rounds_total or None))
        roster = [[p.nick for p in players if p.side == s] for s in (0, 1)]
        out.append(RawMatch(
            "kaggle_history", str(mid), r["datetime"].to_pydatetime(), True, r["team1"].strip(), r["team2"].strip(),
            0 if a > b else 1, int(bo) if bo in (1, 3, 5) else None, int(a), int(b), event=str(r["tournament"]),
            tier=tiers.get(mid), roster_a=roster[0] if len(roster[0]) == 5 else None,
            roster_b=roster[1] if len(roster[1]) == 5 else None, maps=maps, players=players))
    return out


def parse_vetoes(path: Path) -> list[RawMatch]:
    """BO3 results with veto and LAN flags. The dataset has no dates: `ts` is a placeholder set when merging."""
    df = _read(path, "veto_summary.csv")
    placeholder = datetime(1970, 1, 1, tzinfo=timezone.utc)
    out = []
    for r in df.sort_values("hltv_match_id").to_dict("records"):
        a, b = _num(r["team1_score"]), _num(r["team2_score"])
        if a is None or b is None or a == b or not isinstance(r["team1_name"], str) or not isinstance(r["team2_name"], str):
            continue
        maps = []
        for i in (1, 2, 3):
            ra, rb = _num(r[f"map{i}_team1_rounds"]), _num(r[f"map{i}_team2_rounds"])
            if ra is None or rb is None or ra == rb or map_name(r[f"map{i}_name"]) is None:  # "Default" = forfeited map
                continue
            picker = r[f"map{i}_picker_team_id"]
            side = {r["team1_id"]: 0, r["team2_id"]: 1}.get(picker) if r[f"map{i}_pick_side"] != "decider" else None
            maps.append(MapResult(len(maps) + 1, map_name(r[f"map{i}_name"]), int(ra), int(rb), 0 if ra > rb else 1, side))
        out.append(RawMatch("kaggle_veto", str(r["hltv_match_id"]), placeholder, False, r["team1_name"].strip(),
                            r["team2_name"].strip(), 0 if a > b else 1, int(r["best_of"]), int(a), int(b),
                            event=r["event_name"] if isinstance(r["event_name"], str) else None,
                            lan={"LAN": True, "Online": False}.get(r["environment"]), maps=maps))
    return out
