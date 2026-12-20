"""
Train the trip-planner model: minutes early/late vs. the posted schedule, with a
calibrated prediction interval (default 90%).

Give it ONE of:
  --data location_data_wrangled.csv   your GPS data (arrivals detected the same way
                                      as main.ipynb: within 50 m, 3+ min apart)
  --arrivals arrivals.csv             columns: stop, arrival_time

  python train_planner.py --data ../data/location_data_wrangled.csv
"""

import argparse
import json

import pandas as pd  # pip install -r requirements-train.txt

from intervals import train_with_coverage
from planner import PLANNER_FEATURES, PLANNER_META, PLANNER_MODEL, planner_row
from data_prep import all_arrivals, load_pings
from schedule import ROUTE, TRIPS, TZ, runs_on, scheduled_time

MATCH_WINDOW_MIN = 30  # an arrival must be within ±30 min of a scheduled time


def parse_times(s):
    if pd.api.types.is_numeric_dtype(s):
        unit = "ms" if s.max() > 1e11 else "s"
        return pd.to_datetime(s, unit=unit, utc=True).dt.tz_convert(TZ)
    t = pd.to_datetime(s)
    return t.dt.tz_localize(TZ) if t.dt.tz is None else t.dt.tz_convert(TZ)


def match_to_schedule(arr):
    rows = {}
    for stop, t in zip(arr["stop"], arr["arrival_time"]):
        d = t.date()
        if not runs_on(d):
            continue
        best = None
        for v, (n, col) in enumerate(ROUTE):
            if n != stop or col is None:
                continue
            for trip in range(len(TRIPS)):
                s = scheduled_time(v, trip, d)
                late = (t - s).total_seconds() / 60
                if abs(late) <= MATCH_WINDOW_MIN and (best is None or abs(late) < abs(best[2])):
                    best = (v, trip, late, s)
        if best:
            key = (d, best[0], best[1])
            if key not in rows or abs(best[2]) < abs(rows[key][2]):
                rows[key] = best
    recs = []
    for (d, v, trip), (_, _, late, s) in rows.items():
        r = planner_row(v, trip, s)
        r.update(day=str(d), late=late)
        recs.append(r)
    return pd.DataFrame(recs)


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--arrivals")
    g.add_argument("--data")
    ap.add_argument("--coverage", type=float, default=0.90)
    args = ap.parse_args()

    if args.data:
        arr = all_arrivals(load_pings(args.data))
        print(f"Detected {len(arr)} stop arrivals in the GPS data")
    else:
        arr = pd.read_csv(args.arrivals)
        arr["arrival_time"] = parse_times(arr["arrival_time"])

    data = match_to_schedule(arr)
    if data.empty:
        raise SystemExit("No arrivals matched the schedule. Check stop names / time zone.")
    print(f"Matched {len(data)} arrivals on {data['day'].nunique()} operating days")
    print(f"Minutes late: median {data['late'].median():+.1f}, "
          f"5th–95th pct {data['late'].quantile(.05):+.1f} to {data['late'].quantile(.95):+.1f}")

    X = data[PLANNER_FEATURES].to_numpy(dtype=float)
    booster, meta = train_with_coverage(X, data["late"].to_numpy(), data["day"].to_numpy(),
                                        PLANNER_FEATURES, coverage=args.coverage)
    meta["stops_with_history"] = sorted(
        {n for n in data.filter(like="stop_").columns if data[n].sum() > 0})
    meta["stops_with_history"] = [n[len("stop_"):] for n in meta["stops_with_history"]]
    print("Stops with history:", ", ".join(meta["stops_with_history"]))
    booster.save_model(PLANNER_MODEL)
    json.dump(meta, open(PLANNER_META, "w"), indent=2)
    print(f"\nTarget {meta['target_coverage']:.0%} interval -> covered "
          f"{meta['test_coverage']:.1%} of arrivals across {meta['days_test']} days (cross-validated by day)")
    print(f"Average interval width {meta['test_mean_width_min']:.1f} min, "
          f"median error {meta['test_median_abs_error_min']:.1f} min")
    print(f"Saved {PLANNER_MODEL} and {PLANNER_META}. Restart server.py to use it.")


if __name__ == "__main__":
    main()
