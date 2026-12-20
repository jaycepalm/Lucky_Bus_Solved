// Lucky Bus, Solved. — front end
// Polls /api/state (served by server.py) and draws the bus, route, stops and ETAs.

const POLL_MS = 4000;
const ET = "America/Indiana/Indianapolis";   // the bus runs on South Bend time
const ACCENT = "#22B8F0", LIVE = "#81C995", ROUTE_EDGE = "#0B1A26", PANEL = "#181818";
const BUS_SVG = '<svg viewBox="0 0 24 24"><path d="M4 16c0 .88.39 1.67 1 2.22V20c0 .55.45 1 1 1h1c.55 0 1-.45 1-1v-1h8v1c0 .55.45 1 1 1h1c.55 0 1-.45 1-1v-1.78c.61-.55 1-1.34 1-2.22V6c0-3.5-3.58-4-8-4s-8 .5-8 4v10zm3.5 1c-.83 0-1.5-.67-1.5-1.5S6.67 14 7.5 14s1.5.67 1.5 1.5S8.33 17 7.5 17zm9 0c-.83 0-1.5-.67-1.5-1.5s.67-1.5 1.5-1.5 1.5.67 1.5 1.5-.67 1.5-1.5 1.5zm1.5-6H6V6h12v5z"/></svg>';

const $ = id => document.getElementById(id);
const phone = window.matchMedia("(max-width: 760px)");

// ================================================================== map ===

const map = L.map("map", { zoomControl: false, zoomSnap: 0.25 }).setView([41.694, -86.239], 14);
map.attributionControl.setPrefix(false);
L.control.zoom({ position: "bottomright" }).addTo(map);

// Night basemap: CARTO's dark tiles without labels, recolored to navy by an SVG
// filter (see index.html), with the labels on their own brighter layer above the route.
const CARTO_KEY = (window.LUCKY_CONFIG || {}).cartoKey;
const tileUrl = style => CARTO_KEY
    ? `https://basemaps.cartocdn.com/rastertiles/${style}/{z}/{x}/{y}{r}.png?key=${CARTO_KEY}`
    : `https://{s}.basemaps.cartocdn.com/${style}/{z}/{x}/{y}{r}.png`;
L.tileLayer(tileUrl("dark_nolabels"), {
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> &copy; <a href="https://carto.com/attributions">CARTO</a>',
    subdomains: "abcd", maxZoom: 20, className: "tiles-base"
}).addTo(map);
map.createPane("labelPane");
map.getPane("labelPane").style.zIndex = 420;
map.getPane("labelPane").style.pointerEvents = "none";
L.tileLayer(tileUrl("dark_only_labels"), {
    subdomains: "abcd", maxZoom: 20, className: "tiles-labels", pane: "labelPane"
}).addTo(map);

map.createPane("routePane").style.zIndex = 390;
map.createPane("chevPane").style.zIndex = 395;

let routeCoords = [];
let routeBounds = null;
const chevrons = L.layerGroup().addTo(map);
const trailLine = L.polyline([], {
    color: LIVE, weight: 3, opacity: 0.6, dashArray: "1 7", lineCap: "round", pane: "routePane"
}).addTo(map);

const stopMarkers = {};
let busMarker = null;
let following = false;
let selectedStop = null;
let lastData = null;

// The map runs under the desktop sidebar and the phone's bottom sheet, so keep
// routes and stops in the part of the map you can actually see.
function sidebarWidth() {
    return phone.matches ? 0 : $("panel").offsetWidth;
}

function mapPadding() {
    return phone.matches
        ? { paddingTopLeft: [24, 70], paddingBottomRight: [24, sheetOffset + 24] }
        : { paddingTopLeft: [sidebarWidth() + 40, 40], paddingBottomRight: [80, 40] };
}

// Center a point in the visible part of the map
function panToVisible(latlng, zoom) {
    const z = zoom ?? map.getZoom();
    const shift = phone.matches ? [0, sheetOffset / 2] : [-sidebarWidth() / 2, 0];
    const p = map.project(latlng, z).add(shift);
    map.flyTo(map.unproject(p, z), z, { duration: 0.6 });
}

function fitRoute() {
    if (routeBounds) map.flyToBounds(routeBounds, { ...mapPadding(), duration: 0.6 });
}

function bearing(a, b) {
    const r = d => d * Math.PI / 180;
    const y = Math.sin(r(b[1] - a[1])) * Math.cos(r(b[0]));
    const x = Math.cos(r(a[0])) * Math.sin(r(b[0])) - Math.sin(r(a[0])) * Math.cos(r(b[0])) * Math.cos(r(b[1] - a[1]));
    return (Math.atan2(y, x) * 180 / Math.PI + 360) % 360;
}

function drawChevrons() {
    chevrons.clearLayers();
    if (routeCoords.length < 2 || map.getZoom() < 14.5) return;
    const every = map.getZoom() >= 16 ? 140 : 320;
    let carry = every / 2;
    for (let i = 0; i < routeCoords.length - 1; i++) {
        const a = L.latLng(routeCoords[i]), b = L.latLng(routeCoords[i + 1]);
        const seg = a.distanceTo(b);
        const hdg = bearing(routeCoords[i], routeCoords[i + 1]);
        let d = carry;
        while (d < seg) {
            const f = d / seg;
            L.marker([a.lat + (b.lat - a.lat) * f, a.lng + (b.lng - a.lng) * f], {
                pane: "chevPane", interactive: false, keyboard: false,
                icon: L.divIcon({
                    className: "", iconSize: [10, 10], iconAnchor: [5, 5],
                    html: `<svg width="10" height="10" viewBox="0 0 10 10" style="display:block;transform:rotate(${hdg}deg)"><path d="M2 6.5 L5 3.5 L8 6.5" fill="none" stroke="#0B1A26" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>`
                })
            }).addTo(chevrons);
            d += every;
        }
        carry = d - seg;
    }
}
map.on("zoomend", drawChevrons);

// The bus runs the posted order in the morning and the reverse in the afternoon,
// so the server sends both lines and we draw whichever one is active.
let routes = {};
let routeDir = null;
const routeLayer = L.layerGroup().addTo(map);

function showRoute(dir) {
    if (!routes[dir] || dir === routeDir) return;
    routeDir = dir;
    routeCoords = routes[dir].coords;
    routeLayer.clearLayers();
    L.polyline(routeCoords, { color: ROUTE_EDGE, weight: 9, opacity: 0.9, pane: "routePane", lineJoin: "round", lineCap: "round" }).addTo(routeLayer);
    L.polyline(routeCoords, { color: ACCENT, weight: 5, opacity: 1, pane: "routePane", lineJoin: "round", lineCap: "round" }).addTo(routeLayer);
    routeBounds = L.latLngBounds(routeCoords);
    $("route-note").hidden = routes[dir].source !== "straight";
    drawChevrons();
}

async function loadRoute() {
    const r = await (await fetch("/api/route")).json();
    routes = r.routes;
    showRoute("forward");
    map.fitBounds(routeBounds, mapPadding());
    setupPlanner(r.planner_stops);
}

// ================================================================ utils ===

function splitLabel(label) {             // "Main Circle (to The Bend)" -> name + direction
    const m = label.match(/^(.*) \(to (.*)\)$/);
    return m ? { name: m[1], toward: `Toward ${m[2]}` } : { name: label, toward: "" };
}

function fmtEta(min) {
    if (min == null) return "";
    return min < 1 ? "Now" : `${Math.round(min)} min`;
}

function etaText(s) {
    if (s.far) return "50+ min";
    return (s.approx && s.eta_min >= 1 ? "~" : "") + fmtEta(s.eta_min);
}

function rangeText(s) {
    if (s.far || s.eta_lo == null) return "";
    return `${Math.round(s.eta_lo)}–${Math.max(1, Math.round(s.eta_hi))} min`;
}

function fmtDist(m) {
    if (m == null) return "";
    if (m < 30) return "At the stop";
    const mi = m / 1609.34;
    return mi < 0.1 ? `${Math.round(m * 3.281)} ft away` : `${mi.toFixed(1)} mi away`;
}

function fmtClock(d) {
    return new Date(d).toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit", timeZone: ET });
}

function etDateKey(d) {
    return new Intl.DateTimeFormat("en-CA", { timeZone: ET, year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date(d));
}

function fmtDayShort(d) {
    const key = etDateKey(d);
    if (key === etDateKey(Date.now())) return "Today";
    if (key === etDateKey(Date.now() + 864e5)) return "Tomorrow";
    return new Date(d).toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric", timeZone: ET });
}

function fmtWhen(d) {
    const day = fmtDayShort(d);
    return day === "Today" ? fmtClock(d) : `${day} ${fmtClock(d)}`;
}

function fmtUntil(iso) {
    return new Date(iso + "T12:00:00").toLocaleDateString("en-US", { month: "short", day: "numeric" });
}

function fmtTrip(hhmm) {
    const [h, m] = hhmm.split(":").map(Number);
    return `${((h + 11) % 12) + 1}:${String(m).padStart(2, "0")} ${h < 12 ? "AM" : "PM"} trip`;
}

function busIcon(heading, off) {
    return L.divIcon({
        className: "", iconSize: [44, 44], iconAnchor: [22, 22],
        html: `<div class="bus-marker${off ? " off" : ""}">
                 <div class="bus-halo"></div>
                 <div class="bus-heading" style="transform:rotate(${heading || 0}deg)"></div>
                 <div class="bus-dot">${BUS_SVG}</div>
               </div>`
    });
}

function animateTo(marker, to, ms = 1500) {
    const from = marker.getLatLng();
    const start = performance.now();
    (function step(now) {
        const t = Math.min(1, (now - start) / ms);
        const e = t < 0.5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2;
        marker.setLatLng([from.lat + (to[0] - from.lat) * e, from.lng + (to[1] - from.lng) * e]);
        if (t < 1) requestAnimationFrame(step);
    })(start);
}

// ======================================================== bottom sheet ===
// Google-Maps-style sheet: drag anywhere on it, flick to jump a size, rubber-band
// at the ends. The list only scrolls when the sheet is fully open; pulling down
// from the top of the list collapses it. The page itself never scrolls, so iOS
// Safari doesn't turn our drags into its own swipe gestures.

let sheetState = "peek";
let sheetOffset = 0;

function sheetHeights() {
    const panel = $("panel");
    const full = panel.offsetHeight;
    const live = !$("tab-live").hidden;
    const anchor = live ? $("next") : document.querySelector(".segmented");
    const peek = anchor.offsetTop + anchor.offsetHeight + 8;
    return {
        peek: Math.min(peek, full),
        half: Math.min(Math.max(Math.round(window.innerHeight * 0.52), peek + 120), full),
        full
    };
}

function setSheetOffset(px) {
    sheetOffset = px;
    document.documentElement.style.setProperty("--sheet-offset", `${px}px`);
}

function setSheet(state) {
    if (!phone.matches) { setSheetOffset(0); return; }
    sheetState = state;
    $("panel").classList.toggle("sheet-full", state === "full");
    setSheetOffset(sheetHeights()[state]);
    if (state !== "full") $("panel-body").scrollTop = 0;
}

(function setupSheet() {
    const panel = $("panel");
    const body = $("panel-body");
    const ORDER = ["peek", "half", "full"];
    let drag = null;   // {y0, x0, off0, mode, samples, fromHandle}
    let lastTouch = 0; // phones fire a fake mouse click after a tap; ignore it

    function rubber(off, h) {          // resist past the ends instead of stopping dead
        if (off < h.peek) return h.peek - (h.peek - off) * 0.3;
        if (off > h.full) return h.full + (off - h.full) * 0.3;
        return off;
    }

    function start(x, y, target) {
        if (!phone.matches) return;
        drag = { x0: x, y0: y, off0: sheetOffset, mode: null, samples: [[performance.now(), y]],
                 fromHandle: !!target.closest("#sheet-handle") };
    }

    // returns true when we're moving the sheet (caller then blocks the browser's own scroll)
    function move(x, y) {
        if (!drag) return false;
        const dy = drag.y0 - y, dx = drag.x0 - x;
        if (!drag.mode) {
            // Claim a pull-down at the top of an open list right away, before the
            // browser decides it's a scroll (otherwise iOS keeps the gesture).
            const pullingDownAtTop = sheetState === "full" && body.scrollTop <= 0 && dy < 0;
            if (Math.abs(dy) < 6 && Math.abs(dx) < 6) return pullingDownAtTop;
            if (Math.abs(dx) > Math.abs(dy)) { drag.mode = "ignore"; return false; }   // e.g. day chips
            const listAtTop = body.scrollTop <= 0;
            // Full sheet: the list scrolls, unless you pull down from its very top
            drag.mode = (sheetState === "full" && !(dy < 0 && listAtTop) && !drag.fromHandle)
                ? "scroll" : "sheet";
            if (drag.mode === "sheet") {
                panel.classList.add("dragging");
                drag.y0 = y; drag.off0 = sheetOffset;
            }
        }
        if (drag.mode !== "sheet") return false;
        const h = sheetHeights();
        setSheetOffset(rubber(drag.off0 + (drag.y0 - y), h));
        drag.samples.push([performance.now(), y]);
        if (drag.samples.length > 12) drag.samples.shift();
        return true;
    }

    function end() {
        if (!drag) return;
        const d = drag; drag = null;
        if (d.mode !== "sheet") {
            if (!d.mode && d.fromHandle) setSheet(ORDER[(ORDER.indexOf(sheetState) + 1) % 3]);   // tap handle
            return;
        }
        panel.classList.remove("dragging");
        // velocity over the last 100 ms (px/ms, positive = finger moving up)
        const now = performance.now();
        const recent = d.samples.filter(([t]) => now - t < 100);
        const pts = recent.length >= 2 ? recent : d.samples.slice(-2);
        const [t0, y0] = pts[0], [t1, y1] = pts[pts.length - 1];
        const v = pts.length >= 2 ? (y0 - y1) / Math.max(1, t1 - t0) : 0;
        const h = sheetHeights();
        let target;
        if (Math.abs(v) > 0.35) {      // flick: next size in the direction of the flick
            target = v > 0
                ? (ORDER.find(s => h[s] > sheetOffset + 8) || "full")
                : ([...ORDER].reverse().find(s => h[s] < sheetOffset - 8) || "peek");
        } else {                       // slow drag: nearest size
            target = ORDER.reduce((best, s) =>
                Math.abs(h[s] - sheetOffset) < Math.abs(h[best] - sheetOffset) ? s : best, "peek");
        }
        setSheet(target);
    }

    // Touch (iPhone/Android). The stop list re-renders every few seconds, which can
    // remove the element under the finger mid-drag; events then stop bubbling to the
    // panel. So follow the finger on the exact element it touched (that keeps working
    // even after it's detached). passive:false lets us stop the page from scrolling.
    panel.addEventListener("touchstart", e => {
        lastTouch = performance.now();
        if (e.touches.length !== 1) return;
        const t = e.target;
        start(e.touches[0].clientX, e.touches[0].clientY, t);
        const onMove = ev => {
            if (ev.touches.length !== 1) return;
            if (move(ev.touches[0].clientX, ev.touches[0].clientY) && ev.cancelable) ev.preventDefault();
        };
        const onEnd = () => {
            lastTouch = performance.now();
            t.removeEventListener("touchmove", onMove);
            t.removeEventListener("touchend", onEnd);
            t.removeEventListener("touchcancel", onEnd);
            end();
        };
        t.addEventListener("touchmove", onMove, { passive: false });
        t.addEventListener("touchend", onEnd);
        t.addEventListener("touchcancel", onEnd);
    }, { passive: true });

    // Mouse (narrow desktop windows)
    const realMouse = () => performance.now() - lastTouch > 800;
    panel.addEventListener("mousedown", e => { if (realMouse()) start(e.clientX, e.clientY, e.target); });
    window.addEventListener("mousemove", e => { if (drag && realMouse() && move(e.clientX, e.clientY)) e.preventDefault(); });
    window.addEventListener("mouseup", () => { if (realMouse()) end(); });

    // Keyboard / screen readers: the handle button cycles sizes
    $("sheet-handle").addEventListener("keydown", e => {
        if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            setSheet(ORDER[(ORDER.indexOf(sheetState) + 1) % 3]);
        }
    });
})();

phone.addEventListener("change", () => { setSheet("peek"); map.invalidateSize(); });
window.addEventListener("resize", () => { setSheet(sheetState); map.invalidateSize(); });

// ============================================================== render ===

function popupHtml(name, visits, live) {
    return `<div class="pop-title">${name}</div>` + visits.map(v => {
        const dir = splitLabel(v.label).toward;
        const big = live ? etaText(v) : (v.next_scheduled ? fmtWhen(v.next_scheduled) : "Not on timetable");
        const sub = live ? (rangeText(v) ? `Usually ${rangeText(v)}` : "") : "Next scheduled";
        return `${dir && visits.length > 1 ? `<div class="pop-sub" style="margin-top:6px">${dir}</div>` : ""}
                <div class="pop-eta">${big}</div>${sub ? `<div class="pop-sub">${sub}</div>` : ""}`;
    }).join("");
}

function selectStop(name) {
    selectedStop = name;
    following = false;
    $("btn-follow").classList.remove("active");
    if (phone.matches) setSheet("peek");
    const m = stopMarkers[name];
    panToVisible(m.getLatLng(), Math.max(map.getZoom(), 16));
    setTimeout(() => m.openPopup(), 650);
    document.querySelectorAll(".tl-item").forEach(el =>
        el.classList.toggle("selected", el.dataset.stop === name));
}

function render(data) {
    lastData = data;
    if (data.direction) showRoute(data.direction);

    const bus = data.bus;
    const live = data.status === "live";
    const next = live && data.next_visit != null ? data.stops[data.next_visit] : null;

    // ---- map stop markers (one per stop; Main Circle has two visits)
    const byName = {};
    data.stops.forEach(s => (byName[s.name] = byName[s.name] || []).push(s));
    Object.entries(byName).forEach(([name, visits]) => {
        const isNext = next && next.name === name;
        const style = isNext
            ? { radius: 7, color: "#F5F5F5", weight: 2.5, fillColor: ACCENT, fillOpacity: 1 }
            : { radius: 4.5, color: ACCENT, weight: 2.5, fillColor: PANEL, fillOpacity: 1 };
        const soonest = live ? visits.slice().sort((a, b) =>
            (a.far ? 1e9 : a.eta_min) - (b.far ? 1e9 : b.eta_min))[0] : null;

        let m = stopMarkers[name];
        if (!m) {
            m = L.circleMarker([visits[0].lat, visits[0].lon], style).addTo(map);
            m.bindPopup("", { closeButton: false, offset: [0, -4], autoPan: false });
            m.on("click", () => selectStop(name));
            stopMarkers[name] = m;
        }
        m.setStyle(style);
        if (isNext) m.bringToFront();
        m.setPopupContent(popupHtml(name, visits, live));
        m.unbindTooltip();
        m.bindTooltip(`<b>${name}</b>${soonest ? ` · <span class="eta">${etaText(soonest)}</span>` : ""}`, {
            className: `stop-tip${isNext ? " next" : ""}`,
            direction: "top", offset: [0, -7], permanent: !!isNext
        });
    });

    // ---- stop list: upcoming order when live, route order otherwise
    let order = data.stops.slice();
    if (next) {
        const i = order.findIndex(s => s.visit === next.visit);
        order = order.slice(i).concat(order.slice(0, i));
    }
    const schedDays = new Set(data.stops.filter(s => s.next_scheduled).map(s => fmtDayShort(s.next_scheduled)));
    const oneDay = !live && schedDays.size === 1 ? [...schedDays][0] : null;
    $("list-title").textContent = live ? "Upcoming stops" : oneDay ? `Schedule · ${oneDay}` : "Next scheduled";

    const list = $("stop-list");
    list.innerHTML = "";
    if (next && bus) {
        const li = document.createElement("li");
        li.className = "tl-item tl-bus";
        li.innerHTML = `<div class="tl-rail"><div class="tl-bus-chip">${BUS_SVG}</div></div>
                        <div class="tl-body"><div class="tl-name">Lucky Bus is here</div></div>`;
        list.appendChild(li);
    }
    order.forEach(s => {
        const { name, toward } = splitLabel(s.label);
        const isNext = next && s.visit === next.visit;
        let right;
        if (live) {
            const cls = s.far ? " far" : (s.eta_min < 2 ? " soon" : "");
            const rng = rangeText(s);
            right = `<span class="tl-eta${cls}">${etaText(s)}</span>${rng ? `<span class="tl-range">${rng}</span>` : ""}`;
        } else if (s.next_scheduled) {
            right = `<span class="tl-eta sched">${oneDay ? fmtClock(s.next_scheduled) : fmtWhen(s.next_scheduled)}</span>`;
        } else {
            right = `<span class="tl-eta none">Not on timetable</span>`;
        }
        const li = document.createElement("li");
        li.className = "tl-item" + (isNext ? " is-next" : "") + (selectedStop === s.name ? " selected" : "");
        li.dataset.stop = s.name;
        li.innerHTML = `<div class="tl-rail"><div class="tl-dot"></div></div>
                        <div class="tl-body"><div class="tl-name">${name}</div>${toward ? `<div class="tl-sub">${toward}</div>` : ""}</div>
                        <div class="tl-right">${right}</div>`;
        li.addEventListener("click", () => selectStop(s.name));
        list.appendChild(li);
    });

    // ---- bus + trail (hidden outside service hours)
    if (bus && data.in_service === false) {
        if (busMarker) { map.removeLayer(busMarker); busMarker = null; }
        trailLine.setLatLngs([]);
    } else if (bus) {
        const pos = [bus.lat, bus.lon];
        const icon = busIcon(bus.heading, !live);
        if (!busMarker) {
            busMarker = L.marker(pos, { icon, zIndexOffset: 1000 }).addTo(map);
            busMarker.bindTooltip("Lucky Bus", { direction: "right", offset: [16, 0], className: "stop-tip" });
        } else {
            busMarker.setIcon(icon);
            animateTo(busMarker, pos);
        }
        trailLine.setLatLngs(live ? (data.trail || []) : []);
        if (following && live) panToVisible(L.latLng(pos));
    }

    // ---- next-stop card
    const card = $("next");
    card.classList.toggle("muted", !next);
    card.classList.toggle("off", !next && data.in_service === false);
    card.classList.toggle("nogps", !next && data.in_service === true && data.status !== "starting");
    $("next-label-r").hidden = !next;
    if (next) {
        const { name, toward } = splitLabel(next.label);
        $("next-label").textContent = "Next stop";
        $("next-name").textContent = name;
        $("next-dir").textContent = toward;
        $("next-eta").textContent = etaText(next);
        $("next-dist").textContent = [fmtDist(next.distance_m), rangeText(next) && `usually ${rangeText(next)}`].filter(Boolean).join(" · ");
    } else {
        // Not live: say whether it's outside service hours, and when it runs
        const hours = `Runs ${data.hours || "Mon–Fri, 7–11 AM and 3–7 PM"}`;
        $("next-eta").textContent = "";
        $("next-dist").textContent = "";
        if (data.status === "starting") {
            $("next-label").textContent = "Lucky Bus";
            $("next-name").textContent = "Loading…";
            $("next-dir").textContent = "";
        } else if (data.in_service === false) {
            $("next-label").textContent = "Outside service hours";
            $("next-name").textContent = data.next_trip ? `Next trip ${fmtWhen(data.next_trip)}` : "No trips scheduled";
            $("next-dir").textContent = hours;
        } else {
            $("next-label").textContent = "In service";
            $("next-name").textContent = "Live location unavailable";
            $("next-dir").textContent = `${hours}. Check the schedule below.`;
        }
    }

    renderNotice(data, live);
    renderLiveFoot(data);
    tickUpdated();
    if (phone.matches && sheetState === "peek") setSheet("peek");   // card height may change
}

// Explains the live ranges using the coverage measured when they were trained
function renderLiveFoot(data) {
    let text = 'Arrival times come from the XGBoost model and the bus\'s live GPS. "~" means estimated from nearby stops.';
    const iv = data.live_interval;
    if (iv) {
        const pct = Math.round(iv.test_coverage * 100);
        const what = pct <= 60
            ? `Ranges show what usually happens: about ${pct}% of arrivals land inside them, and the rest come earlier or later, for example after delays or a skipped stop.`
            : `About ${pct}% of arrivals land inside the ranges.`;
        text += ` ${what} Checked on ${iv.days_test} days of history the model never saw.`;
    }
    $("live-foot").textContent = text;
}

function renderNotice(data, live) {
    const el = $("notice");
    const h = data.holiday_today, nh = data.holiday_next_trip;
    let html = null, closed = false;
    if (h && h.kind === "closed") {
        closed = true;
        html = `<span><b>${h.name}</b>: no service expected today</span>`;
    } else if (h) {
        html = `<span><b>${h.name}</b> through ${fmtUntil(h.until)}: hours may differ</span>`;
    } else if (!live && nh) {
        html = `<span>Next trip is during <b>${nh.name}</b>: hours may differ</span>`;
    }
    el.hidden = !html;
    if (html) {
        el.className = "notice" + (closed ? " closed" : "");
        el.innerHTML = html;
    }
}

function tickUpdated() {
    if (!lastData || !lastData.updated) return;
    const s = Math.max(0, Math.round(Date.now() / 1000 - lastData.updated));
    $("updated").textContent = s < 5 ? "Updated just now" : `Updated ${s}s ago`;
}

// ============================================================= planner ===

const plan = { stop: null, day: null };

function nowEt() {
    return new Date().toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", timeZone: ET });
}

async function setupPlanner(stops) {
    const sel = $("plan-stop");
    sel.innerHTML = stops.map(n => `<option>${n}</option>`).join("");
    plan.stop = stops.includes("Notre Dame Apartments") ? "Notre Dame Apartments" : stops[0];
    sel.value = plan.stop;
    sel.addEventListener("change", () => { plan.stop = sel.value; runPlan(); });

    let cal = [];
    try { cal = await (await fetch("/api/calendar")).json(); } catch (e) { /* keep empty */ }
    const days = cal.filter(c => c.weekday).slice(0, 7);
    if (!days.length) return;
    plan.day = days[0].date;

    $("plan-days").innerHTML = days.map(c => {
        const h = c.holiday;
        const tag = !h ? "" : h.kind === "closed" ? "No service" : "Hours may differ";
        return `<button class="chip${h && h.kind === "closed" ? " closed" : ""}" data-day="${c.date}" title="${h ? h.name : ""}">
                    ${fmtDayShort(c.date + "T12:00:00-05:00")}${tag ? `<span class="chip-tag">${tag}</span>` : ""}
                </button>`;
    }).join("");
    $("plan-days").querySelectorAll(".chip").forEach(b => b.addEventListener("click", () => {
        plan.day = b.dataset.day;
        $("plan-time").value = plan.day === days[0].date && fmtDayShort(plan.day + "T12:00:00-05:00") === "Today"
            ? nowEt() : "06:30";
        runPlan();
    }));
    $("plan-time").value = fmtDayShort(days[0].date + "T12:00:00-05:00") === "Today" ? nowEt() : "06:30";
    $("plan-time").addEventListener("change", runPlan);
}

function minutesLabel(m) {
    const r = Math.round(m);
    if (r === 0) return "on time";
    return r > 0 ? `<span class="late">${r} min late</span>` : `<span class="early">${-r} min early</span>`;
}

async function runPlan() {
    if (!plan.day) return;
    document.querySelectorAll("#plan-days .chip").forEach(b =>
        b.classList.toggle("active", b.dataset.day === plan.day));
    const when = `${plan.day}T${$("plan-time").value || "00:00"}`;
    let r;
    try {
        r = await (await fetch(`/api/plan?stop=${encodeURIComponent(plan.stop)}&when=${when}`)).json();
    } catch (e) {
        $("plan-results").innerHTML = `<div class="plan-empty">Couldn't load the schedule.</div>`;
        return;
    }
    const box = $("plan-results");
    if (!r.arrivals || !r.arrivals.length) {
        box.innerHTML = `<div class="plan-empty">No scheduled trips in the next two weeks.</div>`;
        return;
    }
    const hasRange = r.arrivals[0].late_med != null;
    let html = hasRange
        ? `<div class="legend"><span><i class="lg-band"></i>Likely range</span><span><i class="lg-med"></i>Best estimate</span><span><i class="lg-sched"></i>Scheduled</span></div>`
        : "";

    const notes = r.day_notes || {};
    const shownClosed = new Set();
    let lastDay = null;
    r.arrivals.forEach(a => {
        const sched = new Date(a.scheduled);
        const day = fmtDayShort(sched);
        const key = etDateKey(sched);
        if (day !== lastDay) {
            Object.keys(notes).sort()
                .filter(k => k < key && notes[k].kind === "closed" && !shownClosed.has(k))
                .forEach(k => {
                    shownClosed.add(k);
                    html += `<div class="plan-day">${fmtDayShort(k + "T12:00:00-05:00")}</div>
                             <div class="plan-note closed">${notes[k].name}: no service expected</div>`;
                });
            html += `<div class="plan-day">${day}</div>`;
            if (notes[key]) html += `<div class="plan-note">${notes[key].name}: hours may differ</div>`;
            lastDay = day;
        }
        const { toward } = splitLabel(a.visit);
        const meta = [toward, fmtTrip(a.trip_start)].filter(Boolean).join(" · ");
        if (!hasRange) {
            html += `<div class="plan-card"><div class="plan-top">
                        <span class="plan-expected">${fmtClock(sched)}</span>
                        <span class="plan-sched">Scheduled</span></div>
                     <div class="plan-meta">${meta}</div></div>`;
            return;
        }
        const at = m => new Date(sched.getTime() + m * 60000);
        const lo = Math.min(a.late_lo, a.late_med), hi = Math.max(a.late_hi, a.late_med);
        const min = Math.min(lo, 0) - 2, max = Math.max(hi, 0) + 2;
        const pct = m => ((m - min) / (max - min)) * 100;
        html += `<div class="plan-card">
            <div class="plan-top">
                <span class="plan-expected">${fmtClock(at(a.late_med))}</span>
                <span class="plan-sched">Scheduled <b>${fmtClock(sched)}</b></span>
            </div>
            <div class="plan-meta">${meta} · usually ${minutesLabel(a.late_med)}</div>
            <div class="ibar">
                <div class="ibar-axis"></div>
                <div class="ibar-band" style="left:${pct(lo)}%;width:${pct(hi) - pct(lo)}%"></div>
                <div class="ibar-sched" style="left:${pct(0)}%"></div>
                <div class="ibar-med" style="left:${pct(a.late_med)}%"></div>
            </div>
            <div class="plan-range">Between <b>${fmtClock(at(lo))}</b> and <b>${fmtClock(at(hi))}</b></div>
        </div>`;
    });
    box.innerHTML = html;

    const holidayLine = " Holidays and breaks can change these hours.";
    const foot = $("plan-foot");
    if (r.source === "model" && r.model) {
        foot.textContent = `About ${Math.round(r.model.test_coverage * 100)}% of arrivals land inside these ranges. We checked that against ${r.model.days_test} days of past trips the model had never seen. Times are South Bend (ET).` + holidayLine;
    } else if (r.source === "no_history") {
        foot.textContent = "The GPS history never caught the bus within 50 m of this stop, so only the posted schedule is shown." + holidayLine;
    } else {
        foot.textContent = "Posted schedule. Train the planner (train_planner.py) to add expected times and ranges. Times are South Bend (ET)." + holidayLine;
    }
}

// ================================================================ tabs ===

document.querySelectorAll(".seg").forEach(t => t.addEventListener("click", () => {
    document.querySelectorAll(".seg").forEach(x => x.classList.toggle("active", x === t));
    const isPlan = t.dataset.tab === "plan";
    $("tab-live").hidden = isPlan;
    $("tab-plan").hidden = !isPlan;
    $("panel-body").scrollTop = 0;
    if (isPlan) { runPlan(); if (phone.matches) setSheet("full"); }
    else if (phone.matches) setSheet("peek");
}));

// ============================================================ controls ===

$("btn-follow").addEventListener("click", () => {
    following = true;
    $("btn-follow").classList.add("active");
    if (busMarker) panToVisible(busMarker.getLatLng(), Math.max(map.getZoom(), 16));
});

$("btn-route").addEventListener("click", () => {
    following = false;
    $("btn-follow").classList.remove("active");
    fitRoute();
});

map.on("dragstart", () => {
    following = false;
    $("btn-follow").classList.remove("active");
});

// ================================================================ poll ===

async function poll() {
    try {
        const r = await fetch("/api/state", { cache: "no-store" });
        render(await r.json());
    } catch (e) {
        /* network blip: keep showing the last data, try again on the next poll */
    }
}

setSheet("peek");
loadRoute().catch(e => console.warn("route failed", e)).finally(() => {
    poll().then(() => { setSheet("peek"); if (phone.matches && routeBounds) map.fitBounds(routeBounds, mapPadding()); });
    setInterval(poll, POLL_MS);
});
setInterval(tickUpdated, 1000);
