"""
Data prep shared by the training scripts. Mirrors main.ipynb exactly so the
interval models see the same features/targets as trained_model.json.

Input: data/location_data_wrangled.csv  (Time [UTC], Event, Route_Window, latitude, longitude, ...)
"""

import numpy as np
import pandas as pd

from schedule import STOPS, TZ

ARRIVE_M = 50            # notebook: within 50 m of a stop = arrived
NEW_VISIT_GAP = "3min"   # notebook: a new arrival needs a 3+ min gap


def flat_distance_m(lat, lon, slat, slon):
    """Same distance formula as the notebook."""
    return 111320 * np.hypot(lat - slat, (lon - slon) * np.cos(np.radians(slat)))


def load_pings(path):
    """Read the wrangled CSV, convert to Eastern, drop inactive days (as in the notebook)."""
    df = pd.read_csv(path)
    df["Time"] = pd.to_datetime(df["Time"], utc=True).dt.tz_convert(TZ)
    df = df.set_index("Time").sort_index()

    daily = df.groupby(df.index.date).size()
    uniq = (df[["latitude", "longitude"]].dropna()
            .groupby(lambda x: x.date()).apply(lambda x: len(x.drop_duplicates())))
    valid = daily[(daily >= 100) & (uniq.reindex(daily.index).fillna(0) >= 10)].index
    df = df[pd.Index(df.index.date).isin(valid)].copy()

    if "Event" in df.columns:
        df = df[df["Event"] == "Entered"]
    df = df.sort_index().reset_index()
    df["date"] = df["Time"].dt.date
    return df


def add_live_features(df):
    df = df.copy()
    df["hour"] = df["Time"].dt.hour
    df["minute"] = df["Time"].dt.minute
    df["weekday"] = df["Time"].dt.dayofweek
    g = df.groupby(["date", "Route_Window"])
    for col in ["latitude", "longitude"]:
        df[f"prev_{col}"] = g[col].shift(1)
        df[f"prev_{col}_2"] = g[col].shift(2)
        df[f"{col}_change"] = g[col].diff()
    df["seconds_elapsed"] = g["Time"].diff().dt.total_seconds()
    return df


def stop_arrivals(group):
    """{stop: DataFrame[arrival_time]} for one (date, window) group."""
    out = {}
    for stop, (slat, slon) in STOPS.items():
        d = flat_distance_m(group["latitude"], group["longitude"], slat, slon)
        visits = group.loc[d <= ARRIVE_M, ["Time"]]
        arr = visits[visits["Time"].diff().fillna(pd.Timedelta("4min")) > pd.Timedelta(NEW_VISIT_GAP)]
        if not arr.empty:
            out[stop] = (arr.rename(columns={"Time": "arrival_time"}), d)
    return out


def build_live_table(df):
    """The notebook's model_df: one row per ping x stop, target = minutes until arrival."""
    df = add_live_features(df)
    results = []
    for _, group in df.groupby(["date", "Route_Window"]):
        for stop, (arrivals, dist) in stop_arrivals(group).items():
            temp = pd.merge_asof(group, arrivals, left_on="Time",
                                 right_on="arrival_time", direction="forward")
            temp["target_stop"] = stop
            temp["distance_remaining"] = dist.to_numpy()
            temp["minutes_until_arrival"] = (temp["arrival_time"] - temp["Time"]).dt.total_seconds() / 60
            results.append(temp[temp["minutes_until_arrival"].between(0, 60)])
    return pd.concat(results, ignore_index=True)


def all_arrivals(df):
    """Every detected stop arrival: DataFrame[stop, arrival_time]."""
    rows = []
    for _, group in df.groupby(["date", "Route_Window"]):
        for stop, (arrivals, _) in stop_arrivals(group).items():
            rows += [(stop, t) for t in arrivals["arrival_time"]]
    return pd.DataFrame(rows, columns=["stop", "arrival_time"])
