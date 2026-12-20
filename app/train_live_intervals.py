"""
Add a prediction interval to the LIVE tracker.

Rebuilds the notebook's training table from your wrangled GPS data, then trains a
quantile model on the same 24 features as trained_model.json and calibrates it on
held-out days. trained_model.json stays the point estimate.

  python train_live_intervals.py --data ../data/location_data_wrangled.csv
"""

import argparse
import json

import pandas as pd  # pip install -r requirements-train.txt
import xgboost as xgb

from data_prep import build_live_table, load_pings
from intervals import train_with_coverage

LIVE_MODEL, LIVE_META = "live_interval_model.json", "live_interval_meta.json"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True, help="location_data_wrangled.csv")
    ap.add_argument("--coverage", type=float, default=0.90)
    args = ap.parse_args()

    b = xgb.Booster()
    b.load_model("trained_model.json")
    feats = b.feature_names

    model_df = build_live_table(load_pings(args.data))
    # Only the stops the live model was trained on (same as main.ipynb's get_dummies);
    # e.g. Washington / Notre Dame Ave isn't one, so its rows are dropped.
    modeled = {f[len("target_stop_"):] for f in feats if f.startswith("target_stop_")}
    model_df = model_df[model_df["target_stop"].isin(modeled)]
    raw = ["latitude", "longitude", "distance_remaining", "target_stop", "Route_Window",
           "hour", "minute", "weekday", "prev_latitude", "prev_longitude", "prev_latitude_2",
           "prev_longitude_2", "latitude_change", "longitude_change", "seconds_elapsed"]
    X = pd.get_dummies(model_df[raw], dtype=int).reindex(columns=feats, fill_value=0)
    y = model_df["minutes_until_arrival"].to_numpy()
    days = model_df["date"].astype(str).to_numpy()
    print(f"{len(X):,} rows on {len(set(days))} days")

    booster, meta = train_with_coverage(X.to_numpy(dtype=float), y, days, feats,
                                        coverage=args.coverage)
    booster.save_model(LIVE_MODEL)
    json.dump(meta, open(LIVE_META, "w"), indent=2)
    print(f"\nTarget {meta['target_coverage']:.0%} interval -> covered {meta['test_coverage']:.1%} "
          f"of rows across {meta['days_test']} days (cross-validated by day)")
    print(f"Average width {meta['test_mean_width_min']:.1f} min, "
          f"median error {meta['test_median_abs_error_min']:.1f} min")
    print(f"Saved {LIVE_MODEL} and {LIVE_META}. Restart server.py to use it.")


if __name__ == "__main__":
    main()
