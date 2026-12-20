# Lucky Bus, Solved.

Live Lucky Bus tracker for Notre Dame: a map of where the bus is, XGBoost arrival
estimates for every stop, and a trip planner with prediction intervals.

## Run it locally

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # then paste your CARTO key into .env
python server.py              # open http://localhost:8000
```

## Deploy (GitHub + EC2)

1. Push this folder to GitHub. `.env` is git-ignored, so the key never leaves your machine.
2. Launch an **Ubuntu 24.04** EC2 instance. In its security group, open **SSH (22)**
   to your IP and **HTTP (80)** to everyone.
3. SSH in, clone the repo, and run the setup script:
   ```bash
   git clone https://github.com/YOU/lucky-bus.git
   cd lucky-bus
   bash deploy/setup.sh      # asks for the CARTO key and stores it in .env on the server
   ```
4. Open `http://<your-EC2-public-IP>/`.

To update later: push to GitHub, then on the server run `bash deploy/update.sh`.

`setup.sh` installs Python and nginx, adds swap on 1 GB instances, creates a virtual
environment, and runs the app as a systemd service (`lucky-bus`) behind nginx on port 80.
It runs gunicorn with **one worker**: the bus position lives in memory, and one
background thread polls Samsara no matter how many people are on the site.

Useful commands on the server:
`sudo systemctl status lucky-bus`, `sudo journalctl -u lucky-bus -f` (logs),
`sudo systemctl restart lucky-bus`.

## Files

| File | What it does |
|---|---|
| `server.py` | polls Samsara, places the bus on the route, runs the models, serves the UI and API |
| `wsgi.py` | production entry point (gunicorn) |
| `schedule.py` | stops, route order, posted timetable, afternoon reversal, holidays |
| `planner.py` | trip planner (scheduled time + expected time + range) |
| `intervals.py` | quantile XGBoost + cross-conformal calibration |
| `data_prep.py`, `train_planner.py`, `train_live_intervals.py` | training (needs `requirements-train.txt`) |
| `trained_model.json` | live ETA model (point estimate) |
| `planner_model.json` (+ `_meta.json`) | trip-planner model |
| `live_interval_model.json` (+ `_meta.json`) | optional live ranges; add your own (e.g. `--coverage 0.5`). The UI explains the coverage it was trained for |
| `static/` | `index.html`, `style.css`, `app.js` |
| `deploy/` | `setup.sh` (first install), `update.sh` (pull + restart) |
| `.env.example` | template for the git-ignored `.env` |

## How it works

**Live location.** The Samsara share page loads its data from a public GraphQL
endpoint, and `server.py` calls the same endpoint (CSRF token, then a `FleetViewer`
query) every 10 seconds. If LAZ issues a new share link, update `SHARE_TOKEN`.

**Route and direction.** `schedule.py` follows the posted schedule
(ndapartments.rent/lbusschedule): Mon–Fri, trips at 7–10 AM and 3–6 PM. The live
model shows the bus runs the posted order in the morning and the **reverse** in the
afternoon (`REVERSE_IN_AFTERNOON`), so afternoon times in the planner are the posted
ones mirrored. Road geometry for each direction comes from OSRM on first start and is
cached in `route_cache_*.json`.

**Live ETAs.** The bus is located along the route line to find the next stop. Your
model predicts minutes to its 9 stops, and the second Main Circle visit gets whichever
prediction fits its place in the sequence. Other stops are interpolated along the road
(shown with "~"), and anything 50+ minutes away shows as "50+ min". The live features
match `main.ipynb` (flat-earth distance, NaN history at the start of a run, movement
events every 75 m, Morning/Afternoon split at noon).

**Planner.** Predicts minutes early/late versus the schedule with a 90% range from
quantile XGBoost plus cross-conformal calibration by day. The UI shows the coverage
measured on held-out days. Train with:
```bash
pip install -r requirements-train.txt
python train_planner.py        --data ../data/location_data_wrangled.csv
python train_live_intervals.py --data ../data/location_data_wrangled.csv   # optional
```

**Holidays.** `HOLIDAYS` in `schedule.py` comes from Notre Dame's academic calendar
(2026–27 official, 2027–28 unofficial). `CLOSED` days show no trips; `REDUCED` days
show a "hours may differ" note. Add 2028–29 when it's published.

**Map.** CARTO's dark basemap, with labels on their own layer, recolored to charcoal
by the SVG filters in `static/index.html`. The CARTO key is sent to the browser via
`/config.js` from the `CARTO_KEY` environment variable, so it isn't in the code.
Anyone can see a map key in their browser, so if CARTO lets you, restrict it to
your site's domain.
