#!/usr/bin/env python3
"""Undervisited Radar: rank the Roblox games most likely to pass 100,000 visits.

Reads one snapshot of game records and writes a ranked shortlist of at most
ten eligible game ids (total visits under 25,000) that are expected to pass
100,000 visits within the 30 days after the snapshot, likeliest first.

Grading harness layout: the snapshot is /input/<id>.in and the answer goes to
/output/<id>.out. When no /input directory is present the program falls back
to reading the snapshot from stdin and writing the answer to stdout, which is
how the brief describes the interface and how local checks run it.

Method
------
For every eligible game we project its visits 30 days out and rank by the
projected total as a fraction of the 100,000 target:

* level -- the game's current daily rate, taken as the mean of its last three
  daily counts after spike-capping each day at three times the median of its
  non-zero days. A single viral day must not masquerade as a new baseline.
* growth -- the slope of a log-linear fit over the game's non-zero daily
  counts, clipped to [-0.25, 0.25] per day. The projected 30-day multiplier is
  the integral of that exponential over the horizon, capped at 5x, so steady
  growers are rewarded and one-day spikers (whose capped slope collapses) and
  faders (negative slope shrinks the multiplier below 1) are penalised.
* staying power -- the favourite share (favorites / visits) nudges the
  projection up or down: games people favourite keep growing longer.
* week drift -- the platform's own drift that week, measured as the median
  last-week / first-week daily-visits ratio over the established games
  (25,000+ visits). In a viral week everything grows faster, so projections
  are scaled by drift ** 4; in a slow week they are scaled down. This is what
  keeps the shortlist empty in a week where nothing can break out.

Only games whose drift-adjusted projection reaches at least 1.15x the target
are named, at most ten, best first. When no game clears the bar the answer is
an empty list -- naming a game in a dead week scores zero, while an empty
list scores full marks there.

Standard library only, deterministic (ties break by game id), and far inside
the two-second cap: a snapshot is a few hundred games of fourteen numbers.
"""

import json
import math
import os
import sys

TARGET_VISITS = 100_000
ELIGIBLE_UNDER = 25_000
HORIZON_DAYS = 30
MAX_PICKS = 10

# Tuned on the twelve public practice snapshots (see README for the scores).
GATE = 1.15          # minimum drift-adjusted projection, as a share of target
DRIFT_POWER = 4.0    # how strongly the week's platform drift scales projections
SPIKE_CAP = 3.0      # daily counts are capped at this many times the median
SLOPE_CAP = 0.25     # log-linear daily slope is clipped to +/- this
GROWTH_CAP = 5.0     # the 30-day growth multiplier is capped at this
FAV_WEIGHT = 1.5     # projection nudge per point of favourite share off 0.05


def median(values):
    ordered = sorted(values)
    count = len(ordered)
    if count == 0:
        return 0.0
    middle = count // 2
    if count % 2:
        return float(ordered[middle])
    return (ordered[middle - 1] + ordered[middle]) / 2.0


def platform_drift(games):
    """Median last-week / first-week daily ratio over established games.

    Established games (25,000+ visits) are not eligible picks, but their
    week-over-week drift reveals the kind of week the snapshot comes from:
    viral weeks drift up, quiet weeks drift down, dead weeks drift down
    further. Falls back to 1.0 when nothing can be measured.
    """
    ratios = []
    for game in games:
        if game.get("visits", 0) < ELIGIBLE_UNDER:
            continue
        daily = game.get("daily_visits") or []
        if len(daily) < 14:
            continue
        early = sum(daily[:7]) / 7.0
        late = sum(daily[-7:]) / 7.0
        if early > 0:
            ratios.append(late / early)
    return median(ratios) if ratios else 1.0


def projected_share(game, drift):
    """Projected visits 30 days out, as a share of the 100,000 target."""
    visits = game.get("visits", 0)
    daily = game.get("daily_visits") or []
    if not daily:
        return visits / TARGET_VISITS

    nonzero = [count for count in daily if count > 0]
    baseline = median(nonzero)
    cap = SPIKE_CAP * baseline if baseline > 0 else 0.0
    capped = [min(count, cap) if cap > 0 else count for count in daily]

    # Current daily rate: mean of the last three (spike-capped) days.
    level = sum(capped[-3:]) / 3.0

    # Log-linear growth slope over the non-zero days.
    points = [(i, math.log(count + 1.0))
              for i, count in enumerate(capped) if count > 0]
    slope = 0.0
    if len(points) >= 2:
        mean_x = sum(p[0] for p in points) / len(points)
        mean_y = sum(p[1] for p in points) / len(points)
        spread = sum((p[0] - mean_x) ** 2 for p in points)
        if spread > 0:
            slope = sum((p[0] - mean_x) * (p[1] - mean_y)
                        for p in points) / spread
    slope = max(-SLOPE_CAP, min(SLOPE_CAP, slope))

    # Integral of exp(slope * t) over the horizon, as an average multiplier.
    if abs(slope) < 1e-9:
        growth = 1.0
    else:
        growth = (math.exp(slope * HORIZON_DAYS) - 1.0) / (slope * HORIZON_DAYS)
    growth = min(growth, GROWTH_CAP)

    # Staying power: favourite share above/below the typical 0.05.
    fav_share = game.get("favorites", 0) / visits if visits > 0 else 0.0
    staying = 1.0 + FAV_WEIGHT * (fav_share - 0.05)
    staying = max(0.5, min(1.6, staying))

    projected = visits + level * growth * HORIZON_DAYS * staying
    return (projected / TARGET_VISITS) * (drift ** DRIFT_POWER)


def rank_games(snapshot):
    """Ranked shortlist of eligible game ids, best first, at most ten."""
    games = snapshot.get("games") or []
    drift = platform_drift(games)
    scored = []
    for game in games:
        visits = game.get("visits", 0)
        if visits >= ELIGIBLE_UNDER:
            continue
        game_id = game.get("id")
        if not isinstance(game_id, str):
            continue
        share = projected_share(game, drift)
        if share >= GATE:
            scored.append((-share, game_id))
    # Highest projection first; game id breaks ties deterministically.
    scored.sort()
    return [game_id for _, game_id in scored[:MAX_PICKS]]


def read_snapshot():
    """Return (snapshot, case_id) from /input/<id>.in, else stdin.

    An explicit input path in argv[1] wins over the /input directory, so the
    program also works when a caller hands it the case file directly.
    """
    if len(sys.argv) > 1:
        with open(sys.argv[1], "r", encoding="utf-8") as fh:
            name = os.path.basename(sys.argv[1])
            case_id = name[:-3] if name.endswith(".in") else None
            return json.load(fh), case_id
    input_dir = "/input"
    try:
        names = sorted(os.listdir(input_dir))
    except OSError:
        names = []
    inputs = [name for name in names if name.endswith(".in")]
    if inputs:
        name = inputs[0]
        with open(os.path.join(input_dir, name), "r", encoding="utf-8") as fh:
            return json.load(fh), name[:-3]
    raw = sys.stdin.read()
    if not raw.strip():
        return {"games": []}, None
    return json.loads(raw), None


def write_answer(picks, case_id):
    payload = json.dumps({"ranked": picks}) + "\n"
    if len(sys.argv) > 2:
        with open(sys.argv[2], "w", encoding="utf-8") as fh:
            fh.write(payload)
    elif case_id is not None:
        os.makedirs("/output", exist_ok=True)
        path = os.path.join("/output", case_id + ".out")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(payload)
    else:
        sys.stdout.write(payload)


def main():
    snapshot, case_id = read_snapshot()
    picks = rank_games(snapshot)
    write_answer(picks, case_id)


if __name__ == "__main__":
    main()
