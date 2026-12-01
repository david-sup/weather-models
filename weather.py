"""Multi-model 3-hour forecast (GFS, ECMWF, ICON + their average) verified against measured data
(per-spot station sources, see spots.json and obs_sources.py).

Usage:
    python3 weather.py            # daily update: last 5 days of history + upcoming forecast + dashboard
    python3 weather.py --days 60  # backfill 60 days
"""
import argparse
import csv
import json
import math
import os
import time
import urllib.parse
import urllib.request

import obs_sources
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(ROOT, "data")
DOCS = os.path.join(ROOT, "docs")

MODELS = {"gfs_global": "GFS", "ecmwf_ifs": "ECMWF", "icon_global": "ICON"}
AVG = "Average"
LEADS = [1, 2, 3]  # forecast made ~24h / 48h / 72h before the valid time
VARS = ["temp", "precip", "wind"]
OM_VARS = {"temp": "temperature_2m", "precip": "precipitation", "wind": "wind_speed_10m"}
RAIN_THRESHOLD_MM = 0.2  # forecast block counts as "rain" at or above this 3h sum
WIND_WINDOW_DAYS = 60  # wind correction is fitted on the previous 60 days ...
WIND_MIN_BLOCKS = 100  # ... and only used when at least this many forecast/measurement pairs exist
MIN_DAYS_BLOCKS = 6  # a source with "min_days" needs >= min_days * this many blocks before it is used
MAX_STATION_KM = 8  # farther than this, the station cannot judge the models at the spot: show the plain Average

FC_FIELDS = ["spot", "time", "lead", "model", "temp", "precip", "wind"]
OBS_FIELDS = ["spot", "source", "time", "temp", "wind", "rain", "precip"]


def get(url, params, as_json=True):
    full = url + "?" + urllib.parse.urlencode(params, doseq=True)
    for attempt in range(4):
        try:
            with urllib.request.urlopen(full, timeout=90) as r:
                body = r.read().decode()
            return json.loads(body) if as_json else body
        except Exception:
            if attempt == 3:
                raise
            time.sleep(5 * (attempt + 1))


def block_start(dt):
    return dt.replace(hour=dt.hour - dt.hour % 3, minute=0, second=0, microsecond=0)


def to_blocks(times, values, how):
    """Aggregate hourly values into 3h blocks (UTC, starting 00/03/.../21). Hourly value at HH:00
    for precipitation is the sum of the preceding hour, so it belongs to the block containing HH-1."""
    groups = defaultdict(list)
    for t, v in zip(times, values):
        if v is None:
            continue
        dt = datetime.fromisoformat(t)
        if how == "sum":
            dt -= timedelta(hours=1)
        groups[block_start(dt)].append(v)
    out = {}
    for b, vs in groups.items():
        if len(vs) == 3:
            out[b] = round(sum(vs), 2) if how == "sum" else round(sum(vs) / 3, 2)
    return out


def add_average(rows):
    """rows: {(time, lead): {model: {var: value}}} -> adds AVG model where all three models exist."""
    for key, by_model in rows.items():
        if all(m in by_model for m in MODELS.values()):
            by_model[AVG] = {
                v: round(sum(by_model[m][v] for m in MODELS.values()) / len(MODELS), 2) for v in VARS
            }


def fetch_past_forecasts(spot, start, end):
    hourly = [f"{OM_VARS[v]}_previous_day{l}" for v in VARS for l in LEADS]
    d = get("https://previous-runs-api.open-meteo.com/v1/forecast", {
        "latitude": spot["lat"], "longitude": spot["lon"], "hourly": ",".join(hourly),
        "models": ",".join(MODELS), "wind_speed_unit": "kn", "timezone": "GMT",
        "start_date": start.isoformat(), "end_date": end.isoformat(),
    })
    h = d["hourly"]
    rows = defaultdict(dict)
    for mid, mname in MODELS.items():
        for lead in LEADS:
            blocks = {}
            for v in VARS:
                key = f"{OM_VARS[v]}_previous_day{lead}_{mid}"
                blocks[v] = to_blocks(h["time"], h.get(key, []), "sum" if v == "precip" else "mean")
            for b in set(blocks["temp"]) & set(blocks["precip"]) & set(blocks["wind"]):
                rows[(b, lead)][mname] = {v: blocks[v][b] for v in VARS}
    add_average(rows)
    out = []
    for (b, lead), by_model in rows.items():
        for m, vals in by_model.items():
            out.append({"spot": spot["name"], "time": b.strftime("%Y-%m-%dT%H:%M"), "lead": lead,
                        "model": m, **vals})
    return out


def fetch_upcoming(spot):
    """Upcoming forecast in 3h blocks aligned to the spot's LOCAL time (display only, not scored)."""
    d = get("https://api.open-meteo.com/v1/forecast", {
        "latitude": spot["lat"], "longitude": spot["lon"],
        "hourly": ",".join(OM_VARS.values()), "models": ",".join(MODELS),
        "wind_speed_unit": "kn", "timezone": "auto", "forecast_days": 5,
    })
    h = d["hourly"]
    rows = defaultdict(dict)
    for mid, mname in MODELS.items():
        blocks = {v: to_blocks(h["time"], h.get(f"{OM_VARS[v]}_{mid}", []), "sum" if v == "precip" else "mean")
                  for v in VARS}
        for b in set(blocks["temp"]) & set(blocks["precip"]) & set(blocks["wind"]):
            rows[(b, 0)][mname] = {v: blocks[v][b] for v in VARS}
    add_average(rows)
    now_local = datetime.utcnow() + timedelta(seconds=d["utc_offset_seconds"])
    return {"tz": d.get("timezone_abbreviation", ""), "utc_offset": d["utc_offset_seconds"],
            "rows": [{"time": b.strftime("%Y-%m-%dT%H:%M"), "models": rows[(b, 0)]}
                     for (b, _) in sorted(rows) if b + timedelta(hours=3) > now_local]}


def upsert(path, fields, key_fields, new_rows):
    rows = {}
    if os.path.exists(path):
        with open(path, newline="") as f:
            for r in csv.DictReader(f):
                rows[tuple(r[k] for k in key_fields)] = r
    for r in new_rows:
        rows[tuple(str(r[k]) for k in key_fields)] = r
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for k in sorted(rows):
            w.writerow(rows[k])


def read_csv(path):
    if not os.path.exists(path):
        return []
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def source_key(src):
    return f"{src['type']}:{src['id']}"


def active_sources(spot, observations):
    """The spot's sources in priority order; a source with min_days is skipped until it has enough history."""
    counts = defaultdict(int)
    for o in observations:
        if o["spot"] == spot["name"]:
            counts[o["source"]] += 1
    return [src for src in spot["obs"]
            if counts[source_key(src)] >= src.get("min_days", 0) * MIN_DAYS_BLOCKS]


def merge_observations(spots, observations):
    """One observed block per spot and time: each variable comes from the first active source that has it."""
    by_key = defaultdict(dict)
    for o in observations:
        by_key[(o["spot"], o["time"])][o["source"]] = o
    merged = []
    for spot in spots:
        order = [source_key(s) for s in active_sources(spot, observations)]
        for (name, t), per_src in by_key.items():
            if name != spot["name"]:
                continue
            row = {"spot": name, "time": t}
            for var in ("temp", "wind", "rain", "precip"):
                row[var] = next((float(per_src[k][var]) for k in order
                                 if k in per_src and per_src[k][var] not in ("", None)), None)
            if any(row[v] is not None for v in ("temp", "wind", "rain")):
                merged.append(row)
    return merged


def score(forecasts, observations):
    """Returns {(spot|'All spots', lead, model): stats}, comparing each forecast block with the merged observed block.
    Every variable is counted separately, because sources do not always have all of them."""
    obs = {(o["spot"], o["time"]): o for o in observations}
    acc = defaultdict(lambda: defaultdict(float))
    for f in forecasts:
        o = obs.get((f["spot"], f["time"]))
        if not o:
            continue
        fp = float(f["precip"])
        for spot in (f["spot"], "All spots"):
            a = acc[(spot, int(f["lead"]), f["model"])]
            if o["temp"] is not None:
                d = float(f["temp"]) - o["temp"]
                a["n_t"] += 1; a["t_abs"] += abs(d); a["t_bias"] += d
            if o["wind"] is not None:
                d = float(f["wind"]) - o["wind"]
                a["n_w"] += 1; a["w_abs"] += abs(d); a["w_bias"] += d
            if o["rain"] is not None:
                a["n_r"] += 1; a["r_ok"] += (fp >= RAIN_THRESHOLD_MM) == (o["rain"] == 1)
            if o["precip"] is not None:
                a["n_p"] += 1; a["p_abs"] += abs(fp - o["precip"])
    div = lambda x, n: x / n if n else None
    return {k: {"n": int(max(a["n_t"], a["n_w"], a["n_r"])), "n_precip": int(a["n_p"]),
                "temp_mae": div(a["t_abs"], a["n_t"]), "temp_bias": div(a["t_bias"], a["n_t"]),
                "wind_mae": div(a["w_abs"], a["n_w"]), "wind_bias": div(a["w_bias"], a["n_w"]),
                "rain_acc": div(100 * a["r_ok"], a["n_r"]), "precip_mae": div(a["p_abs"], a["n_p"])}
            for k, a in acc.items()}


def distance_km(lat1, lon1, lat2, lon2):
    p = math.pi / 180
    a = math.sin((lat2 - lat1) * p / 2) ** 2 + math.cos(lat1 * p) * math.cos(lat2 * p) * math.sin((lon2 - lon1) * p / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(a))


def wind_correction(forecasts, observations, today, skip_spots=()):
    """Per spot and model, fits measured = a + b * forecast (least squares) on the previous WIND_WINDOW_DAYS.
    Each past forecast is corrected only with data that existed when it was issued (valid date - lead days),
    so the scores of corrected forecasts are honest. Returns (corrected forecasts, current {(spot, model): (a, b)})."""
    obs = {(o["spot"], o["time"]): o["wind"] for o in observations
           if o["wind"] is not None and o["spot"] not in skip_spots}
    daily = defaultdict(lambda: defaultdict(lambda: [0.0] * 5))  # (spot, model) -> valid date -> n, Sx, Sy, Sxx, Sxy
    for f in forecasts:
        y = obs.get((f["spot"], f["time"]))
        if y is None:
            continue
        x = float(f["wind"])
        acc = daily[(f["spot"], f["model"])][date.fromisoformat(f["time"][:10])]
        for i, v in enumerate((1, x, y, x * x, x * y)):
            acc[i] += v
    cache = {}

    def coef(key, issue):
        if (key, issue) not in cache:
            n, sx, sy, sxx, sxy = (sum(v[i] for d, v in daily[key].items()
                                       if issue - timedelta(days=WIND_WINDOW_DAYS) <= d < issue) for i in range(5))
            fit = None
            if n >= WIND_MIN_BLOCKS:
                mx, my = sx / n, sy / n
                var = sxx / n - mx * mx
                b = (sxy / n - mx * my) / var if var > 1e-6 else 1.0
                fit = (my - b * mx, b)
            cache[(key, issue)] = fit
        return cache[(key, issue)]

    corrected = []
    for f in forecasts:
        issue = date.fromisoformat(f["time"][:10]) - timedelta(days=int(f["lead"]))
        fit = coef((f["spot"], f["model"]), issue)
        if fit:
            f = dict(f, wind=str(round(max(fit[0] + fit[1] * float(f["wind"]), 0.0), 2)))
        corrected.append(f)
    current = {key: coef(key, today + timedelta(days=1)) for key in daily}
    return corrected, {k: v for k, v in current.items() if v}


def correct_upcoming(upcoming, coefs):
    out = {}
    for spot, up in upcoming.items():
        rows = []
        for r in up["rows"]:
            models = {}
            for m, v in r["models"].items():
                fit = coefs.get((spot, m))
                models[m] = dict(v, wind=round(max(fit[0] + fit[1] * v["wind"], 0.0), 2)) if fit else v
            rows.append(dict(r, models=models))
        out[spot] = dict(up, rows=rows)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=5, help="how many past days to (re)fetch")
    args = ap.parse_args()
    os.makedirs(DATA, exist_ok=True)
    with open(os.path.join(ROOT, "spots.json")) as f:
        spots = json.load(f)
    today = datetime.now(timezone.utc).date()
    start = today - timedelta(days=args.days)

    fc_rows, obs_rows, upcoming = [], [], {}
    for spot in spots:
        print(f"{spot['name']}: past forecasts, upcoming forecast, observations")
        fc_rows += fetch_past_forecasts(spot, start, today)
        for src in spot["obs"]:
            try:
                rows = obs_sources.FETCHERS[src["type"]](src["id"], start, today)
                obs_rows += [{"spot": spot["name"], "source": source_key(src), **r} for r in rows]
                print(f"  {source_key(src)}: {len(rows)} blocks")
            except Exception as e:  # one failing source must not stop the whole update
                print(f"  WARNING {source_key(src)} failed: {e}")
        upcoming[spot["name"]] = fetch_upcoming(spot)
        time.sleep(3)

    upsert(os.path.join(DATA, "forecasts.csv"), FC_FIELDS, ["spot", "time", "lead", "model"], fc_rows)
    upsert(os.path.join(DATA, "observations.csv"), OBS_FIELDS, ["spot", "time", "source"], obs_rows)
    with open(os.path.join(DATA, "upcoming.json"), "w") as f:
        json.dump(upcoming, f, indent=1)

    forecasts = read_csv(os.path.join(DATA, "forecasts.csv"))
    raw_obs = read_csv(os.path.join(DATA, "observations.csv"))
    for spot in spots:
        active = active_sources(spot, raw_obs)
        dist = [distance_km(spot["lat"], spot["lon"], src["lat"], src["lon"]) for src in active]
        spot["active_labels"] = [f"{src['label']}, {d:.1f} km" for src, d in zip(active, dist)]
        spot["station_km"] = dist[0] if dist else None
        spot["far"] = not active or (dist[0] > MAX_STATION_KM and not active[0].get("treat_as_near"))
    observations = merge_observations(spots, raw_obs)
    stats_raw = score(forecasts, observations)
    far = {s["name"] for s in spots if s["far"]}
    forecasts, coefs = wind_correction(forecasts, observations, today, skip_spots=far)
    stats = score(forecasts, observations)
    upcoming = correct_upcoming(upcoming, coefs)
    with open(os.path.join(DATA, "wind_correction.json"), "w") as f:
        json.dump({f"{s} | {m}": {"a": round(a, 3), "b": round(b, 3)} for (s, m), (a, b) in sorted(coefs.items())}, f, indent=1)

    import report
    import site_page
    os.makedirs(DOCS, exist_ok=True)
    with open(os.path.join(DOCS, "index.html"), "w") as f:
        f.write(site_page.render(spots, upcoming, stats))
    with open(os.path.join(DOCS, "accuracy.html"), "w") as f:
        f.write(report.render(spots, upcoming, stats, observations, forecasts, stats_raw))
    print(f"Done: {len(forecasts)} forecast rows, {len(observations)} observed blocks -> docs/")

if __name__ == "__main__":
    main()
