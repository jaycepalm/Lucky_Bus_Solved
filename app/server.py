"""
Lucky Bus, Solved. — backend

  * Polls the Samsara live-share link for the Lucky Bus GPS position
  * Works out where the bus is along the loop and which stop is next
  * Runs the XGBoost model per stop for minutes-until-arrival (+ optional interval)
  * Trip planner: scheduled times + predicted lateness range (needs planner model)
  * Serves the web UI and JSON at /api/state, /api/route, /api/plan

Run locally:  python server.py   then open http://localhost:8000
Production:   gunicorn wsgi:app --workers 1 --threads 8 --bind 127.0.0.1:8000
"""

import argparse
import json
import math
import os
import threading
import time
from collections import deque
from datetime import datetime

import numpy as np
import requests
import xgboost as xgb
from flask import Flask, jsonify, request, send_from_directory

import planner
from intervals import IntervalModel
from schedule import (HOURS_TEXT, LABELS, ROUTES, STOPS, TZ, calendar, direction_for,
                      holiday_info, in_service_window, next_scheduled_for, next_trip_start,
                      route_window)

# Run from this folder so model/static/cache paths work under systemd or gunicorn
os.chdir(os.path.dirname(os.path.abspath(__file__)))


def load_env_file(path=".env"):
    """Read KEY=value lines from a local .env file (never committed) into the environment."""
    if not os.path.exists(path):
        return
    for line in open(path):
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


load_env_file()

# ---------------------------------------------------------------- config ---

SHARE_TOKEN = "s3ANXo3COSTRcRxgvSvm"          # from the Samsara share URL
SHARE_URL = f"https://cloud.samsara.com/o/6001000/fleet/viewer/{SHARE_TOKEN}"
SAMSARA_API = "https://us6-ws.cloud.samsara.com/r"

POLL_SECONDS = 10
STALE_AFTER_SECONDS = 300    # GPS fix older than this -> "not reporting"
OFF_ROUTE_METERS = 150       # farther than this from the route line -> off route
AT_STOP_METERS = 30          # this close to a stop (just before/after) -> "Now"
FAR_MINUTES = 50             # anything estimated past this shows as "50+ min"
# The training points were address-change events (~every 18 s while moving), not raw
# GPS fixes, so a new "event" is only recorded once the bus has moved this far.
EVENT_MIN_MOVE_M = 75

MODEL_PATH = "trained_model.json"
LIVE_INTERVAL_MODEL = ("live_interval_model.json", "live_interval_meta.json")

OSRM_URL = "https://router.project-osrm.org/route/v1/driving/"
ROUTE_CACHE = "route_cache_{}.json"   # one per direction

GRAPHQL_QUERY = """query FleetViewer($token: string!, $duration: int64!) {
  fleetViewerToken(token: $token) {
    description
    devices(feature: "fleetTrackable") {
      name
      id
      location: fleetViewerLocation(duration: $duration) {
        time
        latitude
        longitude
        heading
        speed
        formatted
      }
    }
  }
}"""

# ---------------------------------------------------------------- models ---

booster = xgb.Booster()
booster.load_model(MODEL_PATH)
FEATURES = booster.feature_names
MODELED_STOPS = {f[len("target_stop_"):] for f in FEATURES if f.startswith("target_stop_")}

live_iv = IntervalModel(*LIVE_INTERVAL_MODEL) if all(map(os.path.exists, LIVE_INTERVAL_MODEL)) else None
plan_model = planner.load_planner()


def flat_distance_m(lat, lon, slat, slon):
    """Same distance formula as main.ipynb."""
    return 111320 * math.hypot(lat - slat, (lon - slon) * math.cos(math.radians(slat)))


def live_rows(cur, past, now_local):
    """One feature row per modeled stop. `past` = earlier events in this run (oldest first).
    Missing history stays NaN, like the first rows of each run in the notebook."""
    nan = float("nan")
    prev = past[-1] if len(past) >= 1 else None
    prev2 = past[-2] if len(past) >= 2 else None
    window = route_window(now_local.hour)
    base = {
        "latitude": cur["lat"], "longitude": cur["lon"],
        "hour": now_local.hour, "minute": now_local.minute,
        "weekday": now_local.weekday(),
        "prev_latitude": prev["lat"] if prev else nan,
        "prev_longitude": prev["lon"] if prev else nan,
        "prev_latitude_2": prev2["lat"] if prev2 else nan,
        "prev_longitude_2": prev2["lon"] if prev2 else nan,
        "latitude_change": cur["lat"] - prev["lat"] if prev else nan,
        "longitude_change": cur["lon"] - prev["lon"] if prev else nan,
        "seconds_elapsed": cur["t"] - prev["t"] if prev else nan,
        "Route_Window_Morning": int(window == "Morning"),
        "Route_Window_Afternoon": int(window == "Afternoon"),
    }
    names, rows = [], []
    for name in sorted(MODELED_STOPS):
        r = dict.fromkeys(FEATURES, 0.0)
        r.update(base)
        r["distance_remaining"] = flat_distance_m(cur["lat"], cur["lon"], *STOPS[name])
        r[f"target_stop_{name}"] = 1
        names.append(name)
        rows.append(r)
    return names, rows


def predict_live(cur, past):
    names, rows = live_rows(cur, past, datetime.now(TZ))
    X = np.array([[r[f] for f in FEATURES] for r in rows], dtype=float)
    pts = booster.predict(xgb.DMatrix(X, feature_names=FEATURES))
    out = {n: {"eta": max(0.0, float(p))} for n, p in zip(names, pts)}
    if live_iv:
        lo, _, hi = live_iv.predict(rows)
        for n, a, b in zip(names, lo, hi):
            a, b = max(0.0, float(a)), max(0.0, float(b))
            # The range comes from a separate model; only show it if it agrees
            # with the point estimate (contains it), otherwise it's misleading.
            if a <= out[n]["eta"] <= b:
                out[n].update(lo=a, hi=b)
    return out

# ----------------------------------------------------------------- route ---


class Route:
    """Road line for the loop + where each stop visit sits along it."""

    def __init__(self, coords, visit_vertex, source):
        self.coords, self.source = coords, source
        lat0, lon0 = coords[0]
        kx, ky = math.cos(math.radians(lat0)) * 111320, 110540
        self.xy = [((lon - lon0) * kx, (lat - lat0) * ky) for lat, lon in coords]
        self.to_xy = lambda lat, lon: ((lon - lon0) * kx, (lat - lat0) * ky)
        self.cum = [0.0]
        for (x1, y1), (x2, y2) in zip(self.xy, self.xy[1:]):
            self.cum.append(self.cum[-1] + math.hypot(x2 - x1, y2 - y1))
        self.length = self.cum[-1]
        self.visit_pos = [self.cum[i] for i in visit_vertex]
        self.last_s = None

    def locate(self, lat, lon, heading=None, moving=False):
        """Distance along the loop (m) and distance from the line (m)."""
        px, py = self.to_xy(lat, lon)
        best = None
        for i, ((x1, y1), (x2, y2)) in enumerate(zip(self.xy, self.xy[1:])):
            dx, dy = x2 - x1, y2 - y1
            L2 = dx * dx + dy * dy or 1e-9
            t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / L2))
            d = math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))
            s = self.cum[i] + t * math.sqrt(L2)
            score = d
            if moving and heading is not None:           # wrong direction of travel
                seg_hdg = math.degrees(math.atan2(dx, dy)) % 360
                if abs((seg_hdg - heading + 180) % 360 - 180) > 100:
                    score += 80
            if self.last_s is not None:                  # prefer staying near last spot
                ahead = (s - self.last_s) % self.length
                if 300 < ahead < self.length - 100:
                    score += 40
            if best is None or score < best[0]:
                best = (score, s, d)
        self.last_s = best[1]
        return best[1], best[2]

    def ahead(self, s, v):
        a = (self.visit_pos[v] - s) % self.length
        return 0.0 if a > self.length - AT_STOP_METERS else a


def load_route(direction):
    route = ROUTES[direction]
    cache = ROUTE_CACHE.format(direction)
    pts = [STOPS[n] for n, _ in route] + [STOPS[route[0][0]]]
    key = "|".join(n for n, _ in route)
    if os.path.exists(cache):
        try:
            c = json.load(open(cache))
            if c.get("key") == key:
                return Route(c["coords"], c["visit_vertex"], c["source"])
        except Exception:
            pass
    try:
        r = requests.get(OSRM_URL + ";".join(f"{lon},{lat}" for lat, lon in pts),
                         params={"overview": "full", "geometries": "geojson",
                                 "annotations": "distance"}, timeout=15)
        r.raise_for_status()
        rt = r.json()["routes"][0]
        coords = [[lat, lon] for lon, lat in rt["geometry"]["coordinates"]]
        vv, k = [0], 0
        for leg in rt["legs"][:-1]:
            k += len(leg["annotation"]["distance"])
            vv.append(min(k, len(coords) - 1))
        json.dump({"key": key, "source": "roads", "coords": coords, "visit_vertex": vv},
                  open(cache, "w"))
        print(f"Route ({direction}): {len(coords)} points from OSRM (cached to {cache})")
        return Route(coords, vv, "roads")
    except Exception as e:
        print(f"Route ({direction}): couldn't reach OSRM, drawing straight lines instead:", e)
        return Route([list(p) for p in pts], list(range(len(route))), "straight")


ROUTE_LINES = {}   # "forward" (morning) and "reverse" (afternoon)

# ----------------------------------------------------------------- feeds ---


class SamsaraFeed:
    def __init__(self):
        self.s = requests.Session()
        self.s.headers.update({
            "User-Agent": "Mozilla/5.0 (LuckyBusTracker)",
            "Origin": "https://cloud.samsara.com",
            "Referer": SHARE_URL,
            "Accept": "application/json",
        })
        self.csrf = None

    def _refresh_csrf(self):
        r = self.s.get(f"{SAMSARA_API}/auth/csrf", timeout=10)
        r.raise_for_status()
        self.csrf = r.json()["csrf_token"]

    def fetch(self):
        if not self.csrf:
            self._refresh_csrf()
        body = {"query": GRAPHQL_QUERY, "variables": {"token": SHARE_TOKEN, "duration": 30000}}
        for attempt in range(2):
            r = self.s.post(f"{SAMSARA_API}/graphql?q=FleetViewer", json=body,
                            headers={"X-Csrf-Token": self.csrf}, timeout=10)
            if r.status_code == 401 and attempt == 0:
                self._refresh_csrf()
                continue
            r.raise_for_status()
            break
        data = r.json()
        tok = (data.get("output") or data.get("data") or {}).get("fleetViewerToken")
        if not tok or not tok.get("devices"):
            raise RuntimeError("Share link returned no vehicles (expired?)")
        dev = tok["devices"][0]
        loc = dev["location"][-1]
        return {"name": dev.get("name", "Lucky Bus"),
                "lat": loc["latitude"], "lon": loc["longitude"],
                "heading": loc.get("heading", 0), "speed": loc.get("speed", 0),
                "address": loc.get("formatted", ""), "t": loc["time"] / 1000.0}


# ----------------------------------------------------------------- state ---


state_lock = threading.Lock()
state = {"status": "starting", "bus": None, "stops": [], "trail": [], "error": None,
         "updated": None}
events = deque(maxlen=3)      # recent movement events in the current run
run_key = None                # (date, Route_Window): history resets like the notebook's groups
trail = deque(maxlen=40)


def visit_etas(preds, s, line, route):
    """ETA for every visit on the loop, given the bus's position s along it."""
    ahead = [line.ahead(s, v) for v in range(len(route))]
    order = sorted(range(len(route)), key=lambda v: ahead[v])

    eta, lo, hi, approx = {}, {}, {}, {}
    names = [n for n, _ in route]
    # Stops visited once: the model's ETA belongs to that visit
    for v in order:
        n = names[v]
        if n in preds and names.count(n) == 1:
            eta[v] = preds[n]["eta"]
            lo[v], hi[v] = preds[n].get("lo"), preds[n].get("hi")
    # Stops visited twice (Main Circle): give the ETA to the visit where it fits in
    # sequence with the stops before and after it
    for n in {n for n in names if names.count(n) > 1 and n in preds}:
        e = preds[n]["eta"]

        def misfit(v):
            before = [eta[u] for u in order if u in eta and ahead[u] < ahead[v]]
            after = [eta[u] for u in order if u in eta and ahead[u] > ahead[v]]
            return (max(0, max(before, default=0) - e) + max(0, e - min(after, default=1e9)))

        best = min((v for v in order if names[v] == n), key=lambda v: (misfit(v), ahead[v]))
        eta[best] = e
        lo[best], hi[best] = preds[n].get("lo"), preds[n].get("hi")

    # Other visits: interpolate along the road between known points (bus = 0 min)
    known, run = [(0.0, 0.0)], 0.0
    for v in order:
        if v in eta:
            run = max(run, eta[v])
            known.append((ahead[v], run))
    for v in order:
        if v in eta:
            continue
        a = ahead[v]
        for (a0, e0), (a1, e1) in zip(known, known[1:]):
            if a0 <= a <= a1:
                eta[v] = e0 + (e1 - e0) * ((a - a0) / ((a1 - a0) or 1))
                approx[v] = True
                break
    return ahead, order, eta, lo, hi, approx


def poll_loop(feed):
    global run_key
    last_t = None
    while True:
        try:
            fix = feed.fetch()
            mnow = datetime.now(TZ)
            key = (mnow.date(), route_window(mnow.hour))
            if key != run_key:
                events.clear()
                trail.clear()
                run_key = key
            if fix["t"] != last_t:
                last_t = fix["t"]
                trail.append([fix["lat"], fix["lon"]])
                if not events or flat_distance_m(fix["lat"], fix["lon"],
                                                 events[-1]["lat"], events[-1]["lon"]) >= EVENT_MIN_MOVE_M:
                    events.append(fix)
            past = [e for e in events if e is not fix]
            now = datetime.now(TZ)
            age = time.time() - fix["t"]
            live_dir = direction_for(mnow.hour)          # posted order AM, reversed PM
            line = ROUTE_LINES[live_dir]
            s, off = line.locate(fix["lat"], fix["lon"], fix["heading"], fix["speed"] > 2)

            if not in_service_window(now):
                # Outside posted hours the bus is off duty, even if it's parked near a
                # stop (the Irish Way depot is ~100 m from The Bend).
                status = "off_hours"
            elif age > STALE_AFTER_SECONDS:
                status = "stale"
            elif off > OFF_ROUTE_METERS:
                status = "off_route"
            else:
                status = "live"

            nts = next_trip_start(now)
            # Show the direction the bus is driving now, or the one its next trip will use
            show_dir = live_dir if status == "live" or in_service_window(now) or not nts \
                else direction_for(nts.hour)
            route = ROUTES[show_dir]

            stops = []
            next_visit = None
            if status == "live":
                preds = predict_live(fix, past)
                ahead, order, eta, lo, hi, approx = visit_etas(preds, s, line, route)
                next_visit = order[0]
            for v, (name, col) in enumerate(route):
                lat, lon = STOPS[name]
                row = {"visit": v, "name": name, "label": LABELS[show_dir][v],
                       "lat": lat, "lon": lon, "on_timetable": col is not None}
                if status == "live":
                    e = eta.get(v)
                    far = e is None or e >= FAR_MINUTES
                    row.update(eta_min=None if far else round(e, 1), far=far,
                               approx=bool(approx.get(v)), distance_m=round(ahead[v]),
                               eta_lo=None if far or lo.get(v) is None else round(lo[v], 1),
                               eta_hi=None if far or hi.get(v) is None else round(hi[v], 1))
                else:
                    nxt = next_scheduled_for(name, col, now) if col is not None else []
                    row["next_scheduled"] = nxt[0][1].isoformat() if nxt else None
                stops.append(row)

            with state_lock:
                state.update(status=status, error=None,
                             bus={**fix, "age_s": round(age), "off_route_m": round(off)},
                             trail=list(trail), stops=stops, next_visit=next_visit,
                             direction=show_dir, hours=HOURS_TEXT,
                             in_service=in_service_window(now),
                             next_trip=nts.isoformat() if nts else None,
                             holiday_today=holiday_info(now.date()),
                             holiday_next_trip=holiday_info(nts.date()) if nts else None,
                             live_interval=live_iv.summary() if live_iv else None,
                             updated=time.time())
        except Exception as e:
            with state_lock:
                state.update(error=str(e), status=state["status"] if state["bus"] else "error")
            print("poll error:", e)
        time.sleep(POLL_SECONDS)

# ------------------------------------------------------------------- web ---


app = Flask(__name__, static_folder="static", static_url_path="")


@app.get("/")
def index():
    return send_from_directory("static", "index.html")


def _find_image(name):
    """Look for an image in the repo's images/ folder (next to app/) or inside app/."""
    for folder in (os.path.join("..", "images"), "images", "static"):
        if os.path.isfile(os.path.join(folder, name)):
            return folder
    return None


@app.get("/favicon.ico")
@app.get("/apple-touch-icon.png")
@app.get("/images/<path:name>")
def images(name=None):
    name = name or request.path.lstrip("/")
    folder = _find_image(name)
    if not folder:
        return ("", 404)
    resp = send_from_directory(folder, name)
    resp.headers["Cache-Control"] = "public, max-age=86400"
    return resp


@app.get("/config.js")
def config_js():
    """Front-end settings. The CARTO key comes from the CARTO_KEY environment variable
    (or a local .env file), so it never lives in the code or on GitHub."""
    key = os.environ.get("CARTO_KEY", "")
    body = "window.LUCKY_CONFIG = " + json.dumps({"cartoKey": key}) + ";"
    return app.response_class(body, mimetype="application/javascript")


@app.get("/api/state")
def api_state():
    with state_lock:
        return jsonify(state)


@app.get("/api/route")
def api_route():
    return jsonify({"routes": {d: {"coords": r.coords, "source": r.source}
                               for d, r in ROUTE_LINES.items()},
                    "planner_stops": planner.TIMETABLE_STOPS})


@app.get("/api/calendar")
def api_calendar():
    return jsonify(calendar(datetime.now(TZ).date(), days=21))


@app.get("/api/plan")
def api_plan():
    stop = request.args.get("stop", "")
    when = request.args.get("when")
    try:
        start = datetime.fromisoformat(when).replace(tzinfo=TZ) if when else datetime.now(TZ)
    except ValueError:
        return jsonify({"error": "bad time"}), 400
    if stop not in planner.TIMETABLE_STOPS:
        return jsonify({"error": "unknown stop"}), 400
    return jsonify(planner.plan(stop, start, plan_model, limit=5))


def start():
    """Load the routes and start polling the bus in the background."""
    for d in ROUTES:
        ROUTE_LINES[d] = load_route(d)
    print("CARTO key:", "set" if os.environ.get("CARTO_KEY") else "not set (using CARTO's public tiles)")
    print("Live intervals:", "on" if live_iv else "off (run train_live_intervals.py)")
    print("Planner ranges:", "on" if plan_model else "off (run train_planner.py)")
    threading.Thread(target=poll_loop, args=(SamsaraFeed(),), daemon=True).start()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", 8000)))
    args = ap.parse_args()
    start()
    print(f"Lucky Bus tracker on http://localhost:{args.port}")
    app.run(host="127.0.0.1", port=args.port)
