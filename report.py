"""Renders the static dashboard (docs/index.html)."""
from datetime import datetime, timezone
from html import escape

from weather import AVG, LEADS, MODELS, RAIN_THRESHOLD_MM

MODEL_ORDER = list(MODELS.values()) + [AVG]
METRICS = [  # key, label, unit, better ("min", "max" or None = no highlight)
    ("temp_mae", "Temp MAE", "°C", "min"),
    ("temp_bias", "Temp bias", "°C", None),
    ("wind_mae", "Wind MAE", "kn", "min"),
    ("wind_bias", "Wind bias", "kn", None),
    ("rain_acc", "Rain yes/no hit", "%", "max"),
]

CSS = """
:root{--bg:#fafaf9;--fg:#1c1917;--muted:#78716c;--line:#e7e5e4;--card:#fff;--best:#dcfce7;--bestfg:#14532d}
@media (prefers-color-scheme:dark){:root{--bg:#1c1917;--fg:#f5f5f4;--muted:#a8a29e;--line:#44403c;--card:#292524;--best:#14532d;--bestfg:#dcfce7}}
body{margin:0;background:var(--bg);color:var(--fg);font:14px/1.45 -apple-system,system-ui,sans-serif}
main{max-width:1000px;margin:0 auto;padding:24px 16px}
h1{font-size:22px;margin:0 0 4px}h2{font-size:18px;margin:32px 0 8px}h3{font-size:15px;margin:20px 0 6px}
.muted{color:var(--muted)}.small{font-size:12px}
.wrap{overflow-x:auto}
table{border-collapse:collapse;width:100%;background:var(--card);margin:4px 0 12px}
th,td{border-bottom:1px solid var(--line);padding:5px 8px;text-align:right;white-space:nowrap}
th:first-child,td:first-child{text-align:left}
th{font-weight:600;font-size:12px;color:var(--muted)}
td.best{background:var(--best);color:var(--bestfg);font-weight:600}
details{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:8px 14px;margin:10px 0}
summary{cursor:pointer;font-weight:600;font-size:16px}
.pill{display:inline-block;border:1px solid var(--line);border-radius:999px;padding:1px 8px;margin:2px 4px 2px 0;font-size:12px}
"""


def fmt(v, digits=1):
    return f"{v:.{digits}f}"


def accuracy_tables(stats, spot):
    html = []
    for lead in LEADS:
        rows = {m: stats.get((spot, lead, m)) for m in MODEL_ORDER}
        rows = {m: s for m, s in rows.items() if s}
        if not rows:
            continue
        best = {}
        for key, _, _, better in METRICS:
            if better:
                pick = min if better == "min" else max
                best[key] = pick(s[key] for s in rows.values())
        n = max(s["n"] for s in rows.values())
        html.append(f"<h3>Forecast made ~{24 * lead} h ahead <span class='muted small'>({n} three-hour blocks)</span></h3>")
        html.append("<div class='wrap'><table><tr><th>Model</th>" +
                    "".join(f"<th>{l} ({u})</th>" for _, l, u, _ in METRICS) + "</tr>")
        for m, s in rows.items():
            cells = "".join(
                f"<td class='{'best' if k in best and abs(s[k] - best[k]) < 1e-9 else ''}'>{fmt(s[k])}</td>"
                for k, _, _, _ in METRICS)
            html.append(f"<tr><td>{escape(m)}</td>{cells}</tr>")
        html.append("</table></div>")
    return "".join(html) or "<p class='muted'>No verified data yet.</p>"


def best_fit_pills(stats, spot):
    s1 = {m: stats.get((spot, 1, m)) for m in MODEL_ORDER}
    s1 = {m: s for m, s in s1.items() if s}
    if not s1:
        return ""
    t = min(s1, key=lambda m: s1[m]["temp_mae"])
    w = min(s1, key=lambda m: s1[m]["wind_mae"])
    r = max(s1, key=lambda m: s1[m]["rain_acc"])
    return (f"<p><span class='pill'>Temp: <b>{t}</b></span><span class='pill'>Wind: <b>{w}</b></span>"
            f"<span class='pill'>Rain: <b>{r}</b></span><span class='muted small'>best fit, ~24 h ahead</span></p>")


def upcoming_table(rows):
    if not rows:
        return "<p class='muted'>No forecast available.</p>"
    short = {"GFS": "G", "ECMWF": "E", "ICON": "I"}
    html = ["<div class='wrap'><table><tr><th>Time (UTC)</th><th>Temp °C</th><th>Rain mm / 3h</th>"
            "<th>Wind kn</th></tr>"]
    for r in rows:
        ms = r["models"]
        avg = ms.get(AVG)
        dt = datetime.strptime(r["time"], "%Y-%m-%dT%H:%M")
        cells = []
        for var, d in (("temp", 1), ("precip", 1), ("wind", 0)):
            detail = " · ".join(f"{short[m]} {fmt(ms[m][var], d)}" for m in MODELS.values() if m in ms)
            main = f"<b>{fmt(avg[var], d)}</b> " if avg else ""
            cells.append(f"<td>{main}<span class='muted small'>{detail}</span></td>")
        html.append(f"<tr><td>{dt:%a %d.%m. %H:%M}</td>{''.join(cells)}</tr>")
    html.append("</table></div>")
    return "".join(html)


def render(spots, upcoming, stats, observations):
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    times = sorted(o["time"] for o in observations)
    period = f"{times[0][:10]} to {times[-1][:10]}" if times else "no data yet"
    parts = [f"<!doctype html><html><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
             f"<title>Forecast Model Check</title><style>{CSS}</style></head><body><main>",
             "<h1>Forecast Model Check</h1>",
             f"<p class='muted'>GFS, ECMWF IFS and ICON in 3-hour blocks, plus their average, compared with airport METAR "
             f"measurements. Updated {now}. Verified period: {period}.</p>",
             "<h2>All spots combined</h2>", best_fit_pills(stats, "All spots"), accuracy_tables(stats, "All spots"),
             "<h2>Spots</h2>"]
    for s in spots:
        parts.append(f"<details><summary>{escape(s['name'])} <span class='muted small'>"
                     f"({s['lat']}, {s['lon']}, verified against {escape(s['icao'])})</span></summary>")
        parts.append(best_fit_pills(stats, s["name"]))
        parts.append("<h3>Upcoming forecast</h3><p class='muted small'>Bold = average of the three models; "
                     "G/E/I = GFS / ECMWF / ICON.</p>")
        parts.append(upcoming_table(upcoming.get(s["name"], [])))
        parts.append(accuracy_tables(stats, s["name"]))
        parts.append("</details>")
    parts.append(
        "<h2>Method</h2><ul class='small muted'>"
        "<li>Forecasts: Open-Meteo (Forecast API for upcoming, Previous Runs API for history). Models: GFS global, "
        "ECMWF IFS HRES, DWD ICON global. Average = plain mean of the three.</li>"
        "<li>3-hour blocks start at 00, 03, ... 21 UTC. Temperature and wind are block means, precipitation is the block sum. "
        "Wind is 10 m wind in knots.</li>"
        "<li>'~24/48/72 h ahead' = value from the model run made 1/2/3 days before the valid time.</li>"
        "<li>Reality: METAR reports of the nearest airport via the Iowa Environmental Mesonet archive (block means of all "
        "routine and special reports). METAR temperature is reported in whole °C.</li>"
        f"<li>Rain: METAR has no amounts outside the US, so rain is scored yes/no. Forecast = rain if the block sum is "
        f"&ge; {RAIN_THRESHOLD_MM} mm; observed = rain if any report in the block has a precipitation code (RA, DZ, SN, ...), "
        "excluding 'in the vicinity'.</li>"
        "<li>MAE = mean absolute error (lower is better). Bias = mean of forecast minus observed (positive = forecast too high). "
        "Green = best in column.</li></ul>")
    parts.append("</main></body></html>")
    return "".join(parts)
