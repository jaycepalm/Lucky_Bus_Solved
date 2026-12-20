"""
Trip planner: predicts how early/late the bus will be versus the posted schedule
(minutes late = actual - scheduled), with a calibrated prediction interval.
"""

import os
from datetime import datetime

from datetime import timedelta

from schedule import LABELS, ROUTE, TRIPS, holiday_info, scheduled_arrivals, trip_reversed
from intervals import IntervalModel

PLANNER_MODEL = "planner_model.json"
PLANNER_META = "planner_meta.json"

TIMETABLE_STOPS = sorted({n for n, col in ROUTE if col is not None})
PLANNER_FEATURES = (
    ["visit_seq", "trip_idx", "sched_min_of_day", "weekday", "month"]
    + [f"stop_{n}" for n in TIMETABLE_STOPS]
)


def planner_row(visit_idx, trip_idx, sched: datetime):
    r = {
        "visit_seq": visit_idx,
        "trip_idx": trip_idx,
        "sched_min_of_day": sched.hour * 60 + sched.minute,
        "weekday": sched.weekday(),
        "month": sched.month,
    }
    for n in TIMETABLE_STOPS:
        r[f"stop_{n}"] = int(ROUTE[visit_idx][0] == n)
    return r


def load_planner():
    if os.path.exists(PLANNER_MODEL) and os.path.exists(PLANNER_META):
        return IntervalModel(PLANNER_MODEL, PLANNER_META)
    return None


def plan(stop_name, start: datetime, model=None, limit=4):
    """Upcoming arrivals at a stop with scheduled time, estimate and range."""
    visits = [i for i, (n, col) in enumerate(ROUTE) if n == stop_name and col is not None]
    items = []
    for v in visits:
        for trip, sched in scheduled_arrivals(v, start, limit=limit):
            items.append((sched, v, trip))
    items.sort()
    items = items[:limit]

    preds = None
    if model and items:
        preds = model.predict([planner_row(v, t, s) for s, v, t in items])

    hist = model.meta.get("stops_with_history") if model else None
    has_history = hist is None or stop_name in hist
    out = []
    for k, (sched, v, trip) in enumerate(items):
        label = LABELS["reverse"][len(ROUTE) - 1 - v] if trip_reversed(trip) else LABELS["forward"][v]
        row = {"visit": label, "scheduled": sched.isoformat(),
               "trip_start": TRIPS[trip][0].strftime("%H:%M")}
        if preds is not None and not has_history:
            pass   # model never saw this stop in the data: show the schedule only
        elif preds is not None:
            lo, med, hi = (float(p[k]) for p in preds)
            row.update(late_lo=lo, late_med=med, late_hi=hi)
        out.append(row)

    # Holiday / break notes for every day from the start through the last result
    notes = {}
    if items:
        d = start.date()
        while d <= items[-1][0].date():
            h = holiday_info(d)
            if h and d.weekday() < 5:
                notes[d.isoformat()] = h
            d += timedelta(days=1)

    source = ("model" if has_history else "no_history") if preds is not None else "schedule"
    return {"stop": stop_name, "source": source, "arrivals": out, "day_notes": notes,
            "model": model.summary() if model else None}
