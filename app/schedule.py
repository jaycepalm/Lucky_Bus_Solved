"""
Lucky Bus stops, route order and posted schedule.

Source: https://ndapartments.rent/lbusschedule/  (Mon–Fri, times are "approximate")
Shared by server.py, planner.py and the training scripts.
"""

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

TZ = ZoneInfo("America/Indiana/Indianapolis")   # South Bend = Eastern time

# name -> (lat, lon)
STOPS = {
    "Notre Dame Apartments": (41.6867257, -86.237684),
    "Main Circle": (41.699118, -86.238759),
    "Mendoza College of Business": (41.696889, -86.235356),
    "The Bend": (41.7000267, -86.2204072),
    "Library Circle": (41.70209, -86.232541),
    "Saint Mary's": (41.7082933, -86.2554595),
    "Holy Cross": (41.698348, -86.2568529),
    "Navarre / St. Joseph": (41.683187, -86.248886),
    "Washington / St. Peter": (41.676429, -86.239985),
    # Posted stop right next to St. Peter. Not in the live model, but it keeps the route
    # line going east on Washington to Notre Dame Ave before turning north.
    "Washington / Notre Dame Ave": (41.676420, -86.237750),
    "Madison / Frances": (41.680526, -86.236862),
    "Corby / St. Louis": (41.687044, -86.241531),
    "Trader Joe's": (41.6875722, -86.2358401),
}

# The loop in driving order. Main Circle is visited twice.
# Second value = column in the posted timetable (None = not on the timetable).
#   Mendoza isn't on the posted schedule; it's placed between Library Circle and the
#   second Main Circle visit because that's where it sits geographically.
#   "Washington / St. Peter" uses the timetable's Washington / St. Louis time (col 8).
ROUTE = [
    ("Notre Dame Apartments", 0),
    ("Main Circle", 1),
    ("The Bend", 2),
    ("Library Circle", 3),
    ("Mendoza College of Business", None),
    ("Main Circle", 4),
    ("Saint Mary's", 5),
    ("Holy Cross", 6),
    ("Navarre / St. Joseph", 7),
    ("Washington / St. Peter", 8),
    ("Washington / Notre Dame Ave", 9),
    ("Madison / Frances", 10),
    ("Corby / St. Louis", 11),
    ("Trader Joe's", 12),
]

# Direction of travel. The posted page lists one order, but the live model (trained
# on the real GPS history) clearly matches the posted order in the morning and the
# REVERSE order in the afternoon: moving the bus backwards around the loop at 3–5 PM
# makes its ETAs line up with road distance, moving it forwards doesn't. So the live
# tracker drives the loop backwards in the Afternoon window. Set to False to undo.
REVERSE_IN_AFTERNOON = True


def labels_for(route):
    """Visit labels; the two Main Circle stops are told apart by where they head next."""
    names = [n for n, _ in route]
    out = []
    for i, name in enumerate(names):
        if names.count(name) > 1:
            out.append(f"{name} (to {names[(i + 1) % len(names)]})")
        else:
            out.append(name)
    return out


ROUTE_REVERSE = list(reversed(ROUTE))   # Trader Joe's first, Notre Dame Apartments last
ROUTES = {"forward": ROUTE, "reverse": ROUTE_REVERSE}
VISIT_LABELS = labels_for(ROUTE)
LABELS = {"forward": VISIT_LABELS, "reverse": labels_for(ROUTE_REVERSE)}

# Posted timetable: one row per trip, 13 columns in timetable order (24-hour clock)
_TIMETABLE = """
07:00 07:05 07:12 07:18 07:25 07:33 07:35 07:41 07:46 07:47 07:48 07:51 07:53
08:00 08:05 08:12 08:18 08:25 08:33 08:35 08:41 08:46 08:47 08:48 08:51 08:53
09:00 09:02 09:12 09:21 09:27 09:32 09:37 09:41 09:44 09:45 09:48 09:51 09:53
10:00 10:02 10:08 10:17 10:24 10:29 10:32 10:37 10:41 10:42 10:44 10:46 10:49
15:00 15:08 15:15 15:21 15:28 15:35 15:38 15:43 15:48 15:49 15:50 15:52 15:54
16:00 16:03 16:09 16:25 16:32 16:38 16:42 16:48 16:52 16:53 16:55 16:58 17:00
17:00 17:10 17:19 17:25 17:31 17:37 17:41 17:44 17:48 17:49 17:51 17:53 17:54
18:00 18:10 18:18 18:26 18:32 18:39 18:42 18:47 18:52 18:53 18:55 18:58 19:00
"""
TRIPS = [[time.fromisoformat(t) for t in row.split()]
         for row in _TIMETABLE.strip().splitlines()]

SERVICE_WEEKDAYS = {0, 1, 2, 3, 4}   # Mon–Fri

# --------------------------------------------------------------- holidays ---
# Based on Notre Dame's academic calendar (registrar.nd.edu/calendars).
# 2026–27 is official; 2027–28 comes from the registrar's "future calendars" sheet,
# which is marked unofficial. The Lucky Bus is run for Irish Gold residents, not by
# the university, so these are best guesses: check with the office (574-203-2212)
# and edit freely.
#
#   CLOSED  -> treated as no service (no trips shown, "No service expected")
#   REDUCED -> trips still shown, with a "hours may differ" notice
CLOSED, REDUCED = "closed", "reduced"
D = date.fromisoformat
HOLIDAYS = [
    # 2026–27
    (D("2026-11-25"), D("2026-11-29"), "Thanksgiving break", REDUCED),
    (D("2026-11-26"), D("2026-11-27"), "Thanksgiving", CLOSED),
    (D("2026-12-18"), D("2027-01-10"), "Winter break", REDUCED),
    (D("2026-12-24"), D("2026-12-25"), "Christmas", CLOSED),
    (D("2026-12-31"), D("2027-01-01"), "New Year's", CLOSED),
    (D("2027-01-18"), D("2027-01-18"), "Martin Luther King Jr. Day", REDUCED),
    (D("2027-03-06"), D("2027-03-14"), "Spring break", REDUCED),
    (D("2027-03-26"), D("2027-03-29"), "Easter break", REDUCED),
    (D("2027-05-08"), D("2027-08-22"), "Summer break", REDUCED),
    (D("2027-05-31"), D("2027-05-31"), "Memorial Day", CLOSED),
    (D("2027-07-05"), D("2027-07-05"), "Independence Day (observed)", CLOSED),
    (D("2027-09-06"), D("2027-09-06"), "Labor Day", REDUCED),
    # 2027–28 (unofficial dates)
    (D("2027-10-16"), D("2027-10-24"), "Fall break", REDUCED),
    (D("2027-11-24"), D("2027-11-28"), "Thanksgiving break", REDUCED),
    (D("2027-11-25"), D("2027-11-26"), "Thanksgiving", CLOSED),
    (D("2027-12-17"), D("2028-01-09"), "Winter break", REDUCED),
    (D("2027-12-24"), D("2027-12-24"), "Christmas (observed)", CLOSED),
    (D("2027-12-31"), D("2027-12-31"), "New Year's (observed)", CLOSED),
    (D("2028-01-17"), D("2028-01-17"), "Martin Luther King Jr. Day", REDUCED),
    (D("2028-03-04"), D("2028-03-12"), "Spring break", REDUCED),
    (D("2028-04-14"), D("2028-04-17"), "Easter break", REDUCED),
    (D("2028-05-06"), D("2028-08-20"), "Summer break", REDUCED),
]
# Extra one-off days with no service can go here, e.g. date(2027, 2, 1)
NO_SERVICE_DATES = set()


def holiday_info(d: date):
    """{'name', 'kind', 'until'} for a date, or None. A closure beats a break."""
    hits = [h for h in HOLIDAYS if h[0] <= d <= h[1]]
    if d in NO_SERVICE_DATES:
        hits.append((d, d, "No service", CLOSED))
    if not hits:
        return None
    start, end, name, kind = sorted(hits, key=lambda h: h[3] != CLOSED)[0]
    return {"name": name, "kind": kind, "until": end.isoformat()}


def direction_for(hour):
    if REVERSE_IN_AFTERNOON and route_window(hour) == "Afternoon":
        return "reverse"
    return "forward"


def next_scheduled_for(name, col, start, limit=1):
    """Next posted arrival for a (stop, timetable column) visit."""
    v = ROUTE.index((name, col))
    return scheduled_arrivals(v, start, limit=limit)


def runs_on(d: date) -> bool:
    if d.weekday() not in SERVICE_WEEKDAYS:
        return False
    h = holiday_info(d)
    return not (h and h["kind"] == CLOSED)


def calendar(start: date, days: int = 21):
    """Per-day service info for the UI."""
    out = []
    for i in range(days):
        d = start + timedelta(days=i)
        out.append({"date": d.isoformat(), "weekday": d.weekday() in SERVICE_WEEKDAYS,
                    "runs": runs_on(d), "holiday": holiday_info(d)})
    return out


# Training data labels every point Morning or Afternoon (never neither)
HOURS_TEXT = "Mon–Fri, 7–11 AM and 3–7 PM"

MORNING_HOURS = range(0, 12)
AFTERNOON_HOURS = range(12, 24)


def route_window(hour):
    return "Morning" if hour in MORNING_HOURS else "Afternoon"



def trip_reversed(trip_idx: int) -> bool:
    return REVERSE_IN_AFTERNOON and route_window(TRIPS[trip_idx][0].hour) == "Afternoon"


def stop_time(trip_idx: int, col: int, d: date):
    """When a trip reaches a timetable column. Afternoon trips run the loop in reverse,
    so their posted times are mirrored: same start time and leg lengths, opposite order
    (Trader Joe's first, Notre Dame Apartments last)."""
    row = TRIPS[trip_idx]
    t = datetime.combine(d, row[col], tzinfo=TZ)
    if not trip_reversed(trip_idx):
        return t
    start = datetime.combine(d, row[0], tzinfo=TZ)
    end = datetime.combine(d, row[-1], tzinfo=TZ)
    return start + (end - t)


def scheduled_time(visit_idx: int, trip_idx: int, d: date):
    """Scheduled arrival (aware datetime) of a visit on a trip, or None."""
    col = ROUTE[visit_idx][1]
    if col is None:
        return None
    return stop_time(trip_idx, col, d)


def scheduled_arrivals(visit_idx: int, start: datetime, limit: int = 4, max_days: int = 14):
    """Next scheduled arrivals of one visit at or after `start`."""
    out = []
    d = start.date()
    for _ in range(max_days):
        if runs_on(d):
            for t in range(len(TRIPS)):
                s = scheduled_time(visit_idx, t, d)
                if s and s >= start:
                    out.append((t, s))
                    if len(out) >= limit:
                        return out
        d += timedelta(days=1)
        start = datetime.combine(d, time(0, 0), tzinfo=TZ)
    return out


def in_service_window(now: datetime, slack_min: int = 15) -> bool:
    if not runs_on(now.date()):
        return False
    for trip in TRIPS:
        first = datetime.combine(now.date(), trip[0], tzinfo=TZ) - timedelta(minutes=slack_min)
        last = datetime.combine(now.date(), trip[-1], tzinfo=TZ) + timedelta(minutes=slack_min)
        if first <= now <= last:
            return True
    return False


def next_trip_start(now: datetime, max_days: int = 14):
    d = now.date()
    for _ in range(max_days):
        if runs_on(d):
            for trip in TRIPS:
                t = datetime.combine(d, trip[0], tzinfo=TZ)
                if t >= now:
                    return t
        d += timedelta(days=1)
    return None
