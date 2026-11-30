"""Multi-model 3-hour forecast (GFS, ECMWF, ICON + their average) verified against airport METAR.

Usage:
    python3 weather.py            # daily update: last 5 days of history + upcoming forecast + dashboard
    python3 weather.py --days 60  # backfill 60 days
"""
import argparse
import csv
import json
import os
import time
import urllib.parse
import urllib.request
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
PRECIP_CODES = {"DZ", "RA", "SN", "SG", "PL", "GR", "GS", "UP"}
WX_DESCRIPTORS = ("MI", "PR", "BC", "DR", "BL", "SH", "TS", "FZ")

FC_FIELDS = ["spot", "time", "lead", "model", "temp", "precip", "wind"]
OBS_FIELDS = ["spot", "time", "temp", "wind", "rain", "reports"]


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


def is_precip(wxcodes):
    for tok in (wxcodes or "").split():
        tok = tok.lstrip("+-")
        if tok.startswith("VC"):
            continue
        while tok[:2] in WX_DESCRIPTORS:
            tok = tok[2:]
        if any(tok[i:i + 2] in PRECIP_CODES for i in range(0, len(tok), 2)):
            return True
    return False


def fetch_observations(spot, start, end):
    end = end + timedelta(days=1)
    for attempt in range(4):  # IEM answers with a bare header when it throttles
        text = get("https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py", {
            "station": spot["icao"], "data": ["tmpf", "sknt", "wxcodes"],
            "year1": start.year, "month1": start.month, "day1": start.day,
            "year2": end.year, "month2": end.month, "day2": end.day,
            "tz": "Etc/UTC", "format": "onlycomma", "latlon": "no", "missing": "M",
            "report_type": ["3", "4"],
        }, as_json=False)
        if len(text.splitlines()) > 1:
            break
        time.sleep(15 * (attempt + 1))
    groups = defaultdict(list)
    for r in csv.DictReader(text.splitlines()):
        dt = datetime.strptime(r["valid"], "%Y-%m-%d %H:%M")
        groups[block_start(dt)].append(r)
    out = []
    now = datetime.utcnow()
    for b, reports in groups.items():
        if b + timedelta(hours=3) > now:
            continue  # block not finished yet
        temps = [(float(r["tmpf"]) - 32) / 1.8 for r in reports if r["tmpf"] != "M"]
        winds = [float(r["sknt"]) for r in reports if r["sknt"] != "M"]
        if len(temps) < 2 or len(winds) < 2:
            continue
        out.append({"spot": spot["name"], "time": b.strftime("%Y-%m-%dT%H:%M"),
                    "temp": round(sum(temps) / len(temps), 2), "wind": round(sum(winds) / len(winds), 2),
                    "rain": int(any(is_precip(r["wxcodes"]) for r in reports)), "reports": len(reports)})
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


def score(forecasts, observations):
    """Returns {(spot|'All spots', lead, model): stats} comparing each forecast block to the observed block."""
    obs = {(o["spot"], o["time"]): o for o in observations}
    acc = defaultdict(lambda: defaultdict(float))
    for f in forecasts:
        o = obs.get((f["spot"], f["time"]))
        if not o:
            continue
        dt = float(f["temp"]) - float(o["temp"])
        dw = float(f["wind"]) - float(o["wind"])
        rain_ok = (float(f["precip"]) >= RAIN_THRESHOLD_MM) == (o["rain"] == "1")
        for spot in (f["spot"], "All spots"):
            a = acc[(spot, int(f["lead"]), f["model"])]
            a["n"] += 1
            a["t_abs"] += abs(dt); a["t_bias"] += dt
            a["w_abs"] += abs(dw); a["w_bias"] += dw
            a["r_ok"] += rain_ok
    return {k: {"n": int(a["n"]), "temp_mae": a["t_abs"] / a["n"], "temp_bias": a["t_bias"] / a["n"],
                "wind_mae": a["w_abs"] / a["n"], "wind_bias": a["w_bias"] / a["n"],
                "rain_acc": 100 * a["r_ok"] / a["n"]} for k, a in acc.items()}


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
        print(f"{spot['name']}: past forecasts, observations ({spot['icao']}), upcoming forecast")
        fc_rows += fetch_past_forecasts(spot, start, today)
        obs_rows += fetch_observations(spot, start, today)
        upcoming[spot["name"]] = fetch_upcoming(spot)
        time.sleep(3)

    upsert(os.path.join(DATA, "forecasts.csv"), FC_FIELDS, ["spot", "time", "lead", "model"], fc_rows)
    upsert(os.path.join(DATA, "observations.csv"), OBS_FIELDS, ["spot", "time"], obs_rows)
    with open(os.path.join(DATA, "upcoming.json"), "w") as f:
        json.dump(upcoming, f, indent=1)

    forecasts = read_csv(os.path.join(DATA, "forecasts.csv"))
    observations = read_csv(os.path.join(DATA, "observations.csv"))
    stats = score(forecasts, observations)

    import report
    import site_page
    os.makedirs(DOCS, exist_ok=True)
    with open(os.path.join(DOCS, "index.html"), "w") as f:
        f.write(site_page.render(spots, upcoming, stats))
    with open(os.path.join(DOCS, "accuracy.html"), "w") as f:
        f.write(report.render(spots, upcoming, stats, observations, forecasts))
    print(f"Done: {len(forecasts)} forecast rows, {len(observations)} observed blocks -> docs/")

if __name__ == "__main__":
    main()
