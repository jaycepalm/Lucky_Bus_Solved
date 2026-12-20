'''
Before starting, install these to the machine:

python3 -m venv .venv
source .venv/bin/activate
python -m pip install requests playwright python-dotenv
python -m playwright install --with-deps --only-shell chromium
'''

import csv
import os
import re
import signal
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path
from threading import Event
from tempfile import NamedTemporaryFile
from zoneinfo import ZoneInfo
from dotenv import load_dotenv
import requests
from playwright.sync_api import Error as PlaywrightError, sync_playwright


LOCAL_TZ = ZoneInfo("America/Indiana/Indianapolis")
ROUTE_WINDOWS = (
    ("Morning", 6 * 60 + 50, 11 * 60 + 10),
    ("Afternoon", 14 * 60 + 50, 19 * 60 + 10),
)
ADDRESS_SELECTOR = 'span[data-notranslate="true"]'
ADDRESS_PATTERN = re.compile(r"\b(?:46556|46601|46615|46617|46637)\b")
GEOCODE_URL = "https://api.mapbox.com/search/geocode/v6/forward"
CSV_HEADERS = (
    "Time", "Location Address", "Latitude", "Longitude", "Weekday",
    "Route Window", "Geocode Accuracy", "Match Confidence", "Event",
)


def route_window(now):
    if now.weekday() < 5:
        minute = now.hour * 60 + now.minute
        for name, start, end in ROUTE_WINDOWS:
            if start <= minute <= end:
                return name
    return None


def seconds_until_next_window(now):
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    for days_ahead in range(8):
        day = midnight + timedelta(days=days_ahead)
        if day.weekday() < 5:
            for _, start, _ in ROUTE_WINDOWS:
                opens_at = day + timedelta(minutes=start)
                if opens_at > now:
                    return opens_at.timestamp() - now.timestamp()


@lru_cache(maxsize=2048)
def geocode_address(session, token, address):
    try:
        response = session.get(GEOCODE_URL, params={
            "q": address,
            "access_token": token,
            "limit": 1,
            "country": "us",
            "autocomplete": "false",
            "permanent": "true",
            "proximity": "-86.24,41.69",
        }, timeout=10)
    except requests.RequestException as error:
        raise ValueError(f"Mapbox request failed ({type(error).__name__})") from None

    if not response.ok:
        raise ValueError(f"Mapbox returned HTTP {response.status_code}.")

    features = response.json().get("features")
    if not features:
        raise ValueError("Mapbox returned no matching address.")
    feature = features[0]
    longitude, latitude = feature["geometry"]["coordinates"][:2]
    properties = feature.get("properties") or {}
    accuracy = (properties.get("coordinates") or {}).get("accuracy")
    confidence = (properties.get("match_code") or {}).get("confidence")
    return latitude, longitude, accuracy, confidence


TAKE_ADDRESS_CHANGES = "(ms) => window.takeAddressChanges(ms)"
WATCH_ADDRESS = """({selector, pattern}) => {
    const zip = new RegExp(pattern);
    let previous;
    let pending = [];
    let wake;

    function read() {
        for (const element of document.querySelectorAll(selector)) {
            const address = element.innerText.trim();
            if (!zip.test(address)) continue;
            if (address !== previous) {
                previous = address;
                pending.push([address, Date.now()]);
                if (wake) wake();
            }
            break;
        }
    }

    new MutationObserver(read).observe(document, {
        subtree: true, childList: true, characterData: true,
    });
    read();

    window.takeAddressChanges = async (waitMs) => {
        if (!pending.length) {
            await new Promise(resolve => {
                const timer = setTimeout(resolve, waitMs);
                wake = () => { clearTimeout(timer); resolve(); };
            });
            wake = undefined;
        }
        const changes = pending;
        pending = [];
        return changes;
    };
}"""


def initialize_csv(path):
    with path.open("a+", newline="", encoding="utf-8") as file:
        file.seek(0)
        header = next(csv.reader(file), [])
        if not header:
            csv.writer(file).writerow(CSV_HEADERS)
            return
    if tuple(header) == CSV_HEADERS:
        return
    if tuple(header) != CSV_HEADERS[:-1]:
        raise ValueError(f"Unexpected CSV columns in {path}")

    temporary = None
    try:
        with (
            path.open(newline="", encoding="utf-8") as source,
            NamedTemporaryFile(mode="w", newline="", encoding="utf-8", dir=path.parent,
                               delete=False) as target,
        ):
            temporary = Path(target.name)
            reader = csv.reader(source)
            next(reader)
            writer = csv.writer(target)
            writer.writerow(CSV_HEADERS)
            writer.writerows([*row, ""] for row in reader)
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def record_changes(changes, current, session, token, csv_path):
    for address, timestamp_ms in changes:
        observed = datetime.fromtimestamp(timestamp_ms / 1000, LOCAL_TZ)
        window = route_window(observed)
        if window is None:
            continue
        route = (observed.date(), window)
        previous = current if current and current[0] == route else None
        if previous and previous[1] == address:
            continue

        try:
            geocode = geocode_address(session, token, address)
        except (ValueError, KeyError, TypeError, IndexError, AttributeError):
            print("Mapbox lookup failed. Saving the address event without geocode fields.", flush=True)
            geocode = (None, None, None, None)

        timestamp = observed.isoformat(timespec="milliseconds")
        weekday = observed.strftime("%A")
        rows = []
        if previous:
            _, old_address, (lat, lon, accuracy, confidence) = previous
            rows.append((timestamp, old_address, lat, lon, weekday, window,
                         accuracy, confidence, "Left"))
        lat, lon, accuracy, confidence = geocode
        rows.append((timestamp, address, lat, lon, weekday, window,
                     accuracy, confidence, "Entered"))
        with csv_path.open("a", newline="", encoding="utf-8") as file:
            csv.writer(file).writerows(rows)
        current = (route, address, geocode)
        print(f"{timestamp} | {window} | Entered | {address}", flush=True)

    return current


def close_browser(browser):
    if browser is not None:
        try:
            browser.close()
        except PlaywrightError as error:
            print(f"Chromium close failed ({type(error).__name__}).", flush=True)


def collect(playwright, session, samsara_url, mapbox_token, csv_path, stop):
    browser = page = current = None
    active_route = None
    try:
        while not stop.is_set():
            now = datetime.now(LOCAL_TZ)
            window = route_window(now)
            route = (now.date(), window) if window else None
            if active_route != route:
                if page is not None:
                    try:
                        pending = page.evaluate(TAKE_ADDRESS_CHANGES, 0)
                    except PlaywrightError:
                        pending = []
                    record_changes(pending, current, session, mapbox_token, csv_path)
                close_browser(browser)
                browser = page = current = None
                active_route = route

            if route is None:
                print("Waiting for the next route window.", flush=True)
                stop.wait(seconds_until_next_window(now))
                continue

            try:
                if browser is None:
                    browser = playwright.chromium.launch(headless=True)
                    page = browser.new_page()
                    page.goto(samsara_url, wait_until="domcontentloaded", timeout=30_000)
                    page.evaluate(WATCH_ADDRESS, {"selector": ADDRESS_SELECTOR,
                                                  "pattern": ADDRESS_PATTERN.pattern})
                now = datetime.now(LOCAL_TZ)
                if (now.date(), route_window(now)) != route:
                    continue
                end = next(end for name, _, end in ROUTE_WINDOWS if name == window)
                closes_at = now.replace(hour=0, minute=0, second=0, microsecond=0)
                closes_at += timedelta(minutes=end + 1)
                wait_ms = min(30_000, max(1, int((closes_at - now).total_seconds() * 1000)))
                changes = page.evaluate(TAKE_ADDRESS_CHANGES, wait_ms)
            except PlaywrightError as error:
                print(f"Samsara watch interrupted ({type(error).__name__}). Reconnecting.", flush=True)
                close_browser(browser)
                browser = page = None
                stop.wait(5)
            else:
                current = record_changes(changes, current, session, mapbox_token, csv_path)
    finally:
        close_browser(browser)


def main():
    load_dotenv(Path(__file__).with_name(".env"))
    samsara_url = os.getenv("SAMSARA_URL", "").strip()
    mapbox_token = os.getenv("MAPBOX_TOKEN", "").strip()
    if not samsara_url or not mapbox_token:
        raise SystemExit("Set SAMSARA_URL and MAPBOX_TOKEN before starting the collector.")

    default_path = Path(__file__).resolve().with_name("location_data.csv")
    csv_path = Path(os.getenv("LOCATION_DATA_PATH") or default_path)
    initialize_csv(csv_path)

    stop = Event()

    def request_stop(_signum, _frame):
        stop.set()

    signal.signal(signal.SIGINT, request_stop)
    signal.signal(signal.SIGTERM, request_stop)
    print(f"Writing to {csv_path}", flush=True)
    with requests.Session() as session, sync_playwright() as playwright:
        collect(playwright, session, samsara_url, mapbox_token, csv_path, stop)


if __name__ == "__main__":
    main()