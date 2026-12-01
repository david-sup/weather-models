"""Renders the static dashboard (docs/index.html): verdict, charts and tables."""
import json
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from html import escape

from weather import AVG, LEADS, MODELS, RAIN_THRESHOLD_MM

SINGLE = list(MODELS.values())
MODEL_ORDER = SINGLE + [AVG]
SERIES_DAYS = 14  # how many past days to show in the forecast-vs-reality charts
METRICS = [  # key, label, unit, better ("min", "max" or None = no highlight)
    ("temp_mae", "Temp MAE", "°C", "min"),
    ("temp_bias", "Temp bias", "°C", None),
    ("wind_mae", "Wind MAE", "kn", "min"),
    ("wind_bias", "Wind bias", "kn", None),
    ("rain_acc", "Rain yes/no hit", "%", "max"),
    ("precip_mae", "Rain amount MAE", "mm", "min"),
]
VERDICT_VARS = [("temp_mae", "Temperature", "°C", "min"), ("wind_mae", "Wind", "kn", "min"),
                ("rain_acc", "Rain yes/no", "%", "max")]

CSS = """
:root{--bg:#fafaf9;--fg:#1c1917;--muted:#78716c;--line:#e7e5e4;--card:#fff;--best:#dcfce7;--bestfg:#14532d;
--s1:#2a78d6;--s2:#eb6834;--s3:#1baf7a;--s4:#eda100;--obs:#1c1917}
@media (prefers-color-scheme:dark){:root{--bg:#1c1917;--fg:#f5f5f4;--muted:#a8a29e;--line:#44403c;--card:#292524;
--best:#14532d;--bestfg:#dcfce7;--s1:#3987e5;--s2:#d95926;--s3:#199e70;--s4:#c98500;--obs:#f5f5f4}}
body{margin:0;background:var(--bg);color:var(--fg);font:14px/1.45 -apple-system,system-ui,sans-serif}
main{max-width:1100px;margin:0 auto;padding:24px 16px}
h1{font-size:22px;margin:0 0 4px}h2{font-size:18px;margin:36px 0 8px}h3{font-size:15px;margin:20px 0 6px}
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
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:12px}
.grid>*{min-width:0}
.card{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:12px 14px}
.card h3{margin:0 0 2px}
.chart{position:relative;height:240px}
.chart.tall{height:300px}
.verdict p{margin:4px 0}
"""

JS = r"""
const D = JSON.parse(document.getElementById('payload').textContent);
const css = n => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
const COLORS = {GFS: css('--s1'), ECMWF: css('--s2'), ICON: css('--s3'), Average: css('--s4'), Observed: css('--obs')};
Chart.defaults.color = css('--muted');
Chart.defaults.borderColor = css('--line');
Chart.defaults.font.family = '-apple-system,system-ui,sans-serif';

function chart(id, type, labels, series, yTitle, extra) {
  const el = document.getElementById(id);
  if (!el || el.dataset.done) return;
  el.dataset.done = 1;
  const datasets = series.map(s => {
    const c = COLORS[s.name], isLine = type === 'line';
    return {label: s.name, data: s.data, borderColor: c, backgroundColor: c,
      borderWidth: isLine ? (s.name === 'Observed' || s.name === 'Average' ? 3 : 2) : 0,
      borderRadius: 4, pointRadius: isLine && s.name === 'Observed' ? 2 : 0, pointHoverRadius: 4,
      spanGaps: false, tension: 0.2};
  });
  new Chart(el, {type, data: {labels, datasets}, options: Object.assign({
    responsive: true, maintainAspectRatio: false, animation: false,
    interaction: {mode: 'index', intersect: false},
    plugins: {legend: {position: 'top', align: 'start',
      labels: {boxWidth: 14, boxHeight: type === 'line' ? 2 : 10, usePointStyle: false}},
      tooltip: {callbacks: {label: c => ` ${c.parsed.y == null ? '–' : c.parsed.y.toFixed(1)}  ${c.dataset.label}`}}},
    scales: {x: {grid: {display: false}, ticks: {maxTicksLimit: 10, maxRotation: 0}},
             y: {title: {display: true, text: yTitle}, beginAtZero: type === 'bar'}}
  }, extra || {})});
}

function leadCharts() {
  const labels = D.leads.map(l => `~${24 * l} h ahead`);
  for (const [key, title] of [['temp_mae', '°C'], ['wind_mae', 'kn'], ['rain_acc', '%']]) {
    chart('lead_' + key, 'bar', labels,
      D.models.map(m => ({name: m, data: D.leads.map(l => (D.overall[l][m] || {})[key] ?? null)})), title,
      key === 'rain_acc' ? {scales: {y: {min: 50, max: 100, title: {display: true, text: title}}, x: {grid: {display: false}}}} : null);
  }
}

function spotCharts() {
  const labels = D.spots.map(s => s.short);
  for (const [key, title] of [['temp_mae', '°C'], ['wind_mae', 'kn'], ['rain_acc', '%']]) {
    chart('spot_' + key, 'bar', labels,
      D.models.map(m => ({name: m, data: D.spots.map(s => (D.perSpot[s.name][m] || {})[key] ?? null)})), title,
      key === 'rain_acc' ? {scales: {y: {min: 50, max: 100, title: {display: true, text: title}}, x: {grid: {display: false}}}} : null);
  }
}

function detailCharts(i) {
  const s = D.spots[i], p = D.past[s.name], u = D.upcoming[s.name];
  const pastSeries = v => D.models.map(m => ({name: m, data: p.fc[m][v]})).concat([{name: 'Observed', data: p.obs[v]}]);
  chart(`past_temp_${i}`, 'line', p.labels, pastSeries('temp'), '°C');
  chart(`past_wind_${i}`, 'line', p.labels, pastSeries('wind'), 'kn');
  const upSeries = v => D.models.map(m => ({name: m, data: u.fc[m][v]}));
  chart(`up_temp_${i}`, 'line', u.labels, upSeries('temp'), '°C');
  chart(`up_wind_${i}`, 'line', u.labels, upSeries('wind'), 'kn');
  chart(`up_precip_${i}`, 'bar', u.labels, upSeries('precip'), 'mm / 3 h');
}

leadCharts();
spotCharts();
document.querySelectorAll('details[data-i]').forEach(d =>
  d.addEventListener('toggle', () => d.open && detailCharts(+d.dataset.i)));
"""


def fmt(v, digits=1):
    return "–" if v is None else f"{v:.{digits}f}"


def accuracy_tables(stats, spot):
    html = []
    for lead in LEADS:
        rows = {m: stats.get((spot, lead, m)) for m in MODEL_ORDER}
        rows = {m: s for m, s in rows.items() if s}
        if not rows:
            continue
        metrics = [m for m in METRICS if any(s[m[0]] is not None for s in rows.values())]
        best = {}
        for key, _, _, better in metrics:
            vals = [round(s[key], 1) for s in rows.values() if s[key] is not None]
            if better and vals:
                best[key] = (min if better == "min" else max)(vals)
        n = max(s["n"] for s in rows.values())
        html.append(f"<h3>Forecast made ~{24 * lead} h ahead <span class='muted small'>({n} three-hour blocks)</span></h3>")
        html.append("<div class='wrap'><table><tr><th>Model</th>" +
                    "".join(f"<th>{l} ({u})</th>" for _, l, u, _ in metrics) + "</tr>")
        for m, s in rows.items():
            cells = "".join(
                f"<td class='{'best' if k in best and s[k] is not None and round(s[k], 1) == best[k] else ''}'>{fmt(s[k])}</td>"
                for k, _, _, _ in metrics)
            html.append(f"<tr><td>{escape(m)}</td>{cells}</tr>")
        html.append("</table></div>")
    return "".join(html) or "<p class='muted'>No verified data yet.</p>"


def best_fit_pills(stats, spot):
    s1 = {m: stats.get((spot, 1, m)) for m in MODEL_ORDER}
    s1 = {m: s for m, s in s1.items() if s and None not in (s["temp_mae"], s["wind_mae"], s["rain_acc"])}
    if not s1:
        return ""
    t = min(s1, key=lambda m: s1[m]["temp_mae"])
    w = min(s1, key=lambda m: s1[m]["wind_mae"])
    r = max(s1, key=lambda m: s1[m]["rain_acc"])
    return (f"<p><span class='pill'>Temp: <b>{t}</b></span><span class='pill'>Wind: <b>{w}</b></span>"
            f"<span class='pill'>Rain: <b>{r}</b></span><span class='muted small'>best fit, ~24 h ahead</span></p>")


def verdict(stats, spots):
    """Plain-language answer: which single model is most reliable, and is the average worth using."""
    out = ["<div class='card verdict'>"]
    for key, label, unit, better in VERDICT_VARS:
        s = {m: stats.get(("All spots", 1, m)) for m in MODEL_ORDER}
        if not all(s.values()) or any(s[m][key] is None for m in MODEL_ORDER):
            continue
        val = {m: s[m][key] for m in MODEL_ORDER}
        pick = min if better == "min" else max
        best = pick(SINGLE, key=val.get)
        worst = (max if better == "min" else min)(SINGLE, key=val.get)
        avg = val[AVG]
        if better == "min":
            vs_best = (avg - best_v) / best_v * 100 if (best_v := val[best]) else 0
            avg_txt = (f"the Average is <b>{abs(vs_best):.0f}% more accurate</b> than the best single model"
                       if avg < best_v else f"the Average is {vs_best:.0f}% less accurate than {best}")
            gap = f"(MAE: Average {avg:.2f} {unit}, {best} {val[best]:.2f}, weakest {worst} {val[worst]:.2f})"
        else:
            diff = avg - val[best]
            avg_txt = (f"the Average hits <b>{diff:.1f} points more often</b> than the best single model"
                       if diff > 0 else f"the Average hits {-diff:.1f} points less often than {best}")
            gap = f"(hit rate: Average {avg:.1f}%, {best} {val[best]:.1f}%, weakest {worst} {val[worst]:.1f}%)"
        wins = defaultdict(int)
        for sp in spots:
            per = {m: stats.get((sp["name"], 1, m)) for m in MODEL_ORDER}
            if all(per.values()) and all(per[m][key] is not None for m in MODEL_ORDER):
                wins[pick(MODEL_ORDER, key=lambda m: per[m][key])] += 1
        wins_txt = ", ".join(f"{m} {wins[m]}" for m in MODEL_ORDER if wins[m])
        out.append(f"<p><b>{label}:</b> most accurate single model is <b>{best}</b>; {avg_txt} {gap}. "
                   f"<span class='muted'>Best per spot: {wins_txt} of {len(spots)}.</span></p>")
    out.append("<p class='muted small'>Based on forecasts made ~24 h ahead, all spots combined. "
               "The 48 h and 72 h results are in the charts and tables below.</p></div>")
    return "".join(out)


def payload(spots, upcoming, stats, observations, forecasts):
    overall = {l: {m: stats.get(("All spots", l, m)) for m in MODEL_ORDER} for l in LEADS}
    per_spot = {s["name"]: {m: stats.get((s["name"], 1, m)) for m in MODEL_ORDER} for s in spots}

    cutoff = (datetime.now(timezone.utc) - timedelta(days=SERIES_DAYS)).strftime("%Y-%m-%dT%H:%M")
    obs = defaultdict(dict)
    for o in observations:
        if o["time"] >= cutoff:
            obs[o["spot"]][o["time"]] = o
    fc = defaultdict(dict)
    for f in forecasts:
        if f["lead"] == "1" and f["time"] >= cutoff:
            fc[f["spot"]][(f["time"], f["model"])] = f
    past = {}
    for s in spots:
        times = sorted(obs[s["name"]])
        num = lambda r, v: round(float(r[v]), 1) if r and r[v] not in (None, "") else None
        past[s["name"]] = {
            "labels": [datetime.strptime(t, "%Y-%m-%dT%H:%M").strftime("%d.%m %H:%M") for t in times],
            "obs": {v: [num(obs[s["name"]][t], v) for t in times] for v in ("temp", "wind")},
            "fc": {m: {v: [num(fc[s["name"]].get((t, m)), v) for t in times] for v in ("temp", "wind")}
                   for m in MODEL_ORDER},
        }

    up = {}
    for s in spots:
        rows = upcoming.get(s["name"], {}).get("rows", [])
        up[s["name"]] = {
            "labels": [datetime.strptime(r["time"], "%Y-%m-%dT%H:%M").strftime("%a %d.%m %H:%M") for r in rows],
            "fc": {m: {v: [round(r["models"][m][v], 1) if m in r["models"] else None for r in rows]
                       for v in ("temp", "wind", "precip")} for m in MODEL_ORDER},
        }
    return {"leads": LEADS, "models": MODEL_ORDER, "overall": overall, "perSpot": per_spot,
            "spots": [{"name": s["name"], "short": s["name"].split(" (")[0]} for s in spots],
            "past": past, "upcoming": up}


def chart_card(cid, title, note="", tall=False):
    return (f"<div class='card'><h3>{title}</h3><p class='muted small'>{note}</p>"
            f"<div class='chart{' tall' if tall else ''}'><canvas id='{cid}'></canvas></div></div>")


def upcoming_table(rows):
    if not rows:
        return "<p class='muted'>No forecast available.</p>"
    short = {"GFS": "G", "ECMWF": "E", "ICON": "I"}
    html = ["<div class='wrap'><table><tr><th>Local time</th><th>Temp °C</th><th>Rain mm / 3h</th>"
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


def correction_table(spots, stats, stats_raw):
    """Wind MAE (~24 h ahead) before and after the bias correction, per spot and model."""
    head = "".join(f"<th>{m}</th>" for m in MODEL_ORDER)
    rows = []
    far = {s["name"]: s.get("station_km") for s in spots if s.get("far")}
    for name in [s["name"] for s in spots] + ["All spots"]:
        cells = []
        if name in far:
            label = escape(name.split(" (")[0])
            rows.append(f"<tr><td>{label}</td><td colspan='{len(MODEL_ORDER)}' class='muted'>off: station "
                        f"{far[name]:.0f} km away (more than 8 km)</td></tr>")
            continue
        for m in MODEL_ORDER:
            raw, cor = stats_raw.get((name, 1, m)), stats.get((name, 1, m))
            if not raw or not cor or raw["wind_mae"] is None:
                cells.append("<td>–</td>")
                continue
            cells.append(f"<td><span class='muted'>{raw['wind_mae']:.1f} &rarr;</span> <b>{cor['wind_mae']:.1f}</b></td>")
        label = f"<b>{escape(name)}</b>" if name == "All spots" else escape(name.split(" (")[0])
        rows.append(f"<tr><td>{label}</td>{''.join(cells)}</tr>")
    return ("<h2>Wind bias correction</h2><p class='muted small'>Wind error (MAE, kn, forecast made ~24 h ahead) "
            "before &rarr; after correction. For each spot and model, the wind forecast is corrected with a straight "
            "line (measured = a + b &times; forecast) fitted on the previous 60 days of that spot's data. Each past "
            "forecast was corrected only with data available at the time it was made, so these numbers are what "
            "the correction really achieves. All other numbers on this page use the corrected wind. Spots whose "
            "station is more than 8 km away are not corrected.</p>"
            f"<div class='wrap'><table><tr><th>Spot</th>{head}</tr>{''.join(rows)}</table></div>")


def render(spots, upcoming, stats, observations, forecasts, stats_raw):
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    times = sorted(o["time"] for o in observations)
    period = f"{times[0][:10]} to {times[-1][:10]}" if times else "no data yet"
    data = json.dumps(payload(spots, upcoming, stats, observations, forecasts), separators=(",", ":"))
    data = data.replace("</", "<\\/")
    parts = [
        "<!doctype html><html><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>Forecast Model Check</title><style>{CSS}</style>"
        "<script src='https://cdnjs.cloudflare.com/ajax/libs/Chart.js/4.4.1/chart.umd.min.js'></script></head><body><main>",
        "<p class='small'><a href='index.html'>&larr; Spot forecasts</a></p><h1>Forecast Model Check</h1>",
        f"<p class='muted'>GFS, ECMWF IFS and ICON in 3-hour blocks, plus their average, compared with measured "
        f"data from the station chosen for each spot. Updated {now}. Verified period: {period}.</p>",
        "<h2>Which forecast is the most reliable?</h2>", verdict(stats, spots),
        correction_table(spots, stats, stats_raw),
        "<h3>Accuracy by lead time, all spots</h3><div class='grid'>",
        chart_card("lead_temp_mae", "Temperature error", "Mean absolute error, °C. Lower is better."),
        chart_card("lead_wind_mae", "Wind error", "Mean absolute error, knots. Lower is better."),
        chart_card("lead_rain_acc", "Rain yes/no", "Share of 3 h blocks where rain / no rain was right. Higher is better."),
        "</div><h3>Accuracy per spot, ~24 h ahead</h3><div class='grid' style='grid-template-columns:1fr'>",
        chart_card("spot_temp_mae", "Temperature error per spot", "MAE °C, lower is better.", True),
        chart_card("spot_wind_mae", "Wind error per spot", "MAE knots, lower is better.", True),
        chart_card("spot_rain_acc", "Rain yes/no per spot", "Hit rate %, higher is better.", True),
        "</div>",
        "<details><summary>Accuracy tables, all spots combined</summary>",
        best_fit_pills(stats, "All spots"), accuracy_tables(stats, "All spots"), "</details>",
        "<h2>Spots</h2><p class='muted small'>Open a spot to see each model and the Average against the measured values, "
        "plus the upcoming forecast.</p>"]
    for i, s in enumerate(spots):
        parts.append(f"<details data-i='{i}'><summary>{escape(s['name'])} <span class='muted small'>"
                     f"({s['lat']}, {s['lon']}, measured: {escape(' + '.join(s.get('active_labels', [])))})</span></summary>")
        parts.append(best_fit_pills(stats, s["name"]))
        parts.append(f"<h3>Last {SERIES_DAYS} days: forecast made ~24 h ahead vs measured</h3><div class='grid'>")
        parts.append(chart_card(f"past_temp_{i}", "Temperature", "°C, 3 h block mean"))
        parts.append(chart_card(f"past_wind_{i}", "Wind", "knots, 3 h block mean"))
        parts.append("</div><h3>Upcoming forecast <span class='muted small'>(local time)</span></h3><div class='grid'>")
        parts.append(chart_card(f"up_temp_{i}", "Temperature", "°C"))
        parts.append(chart_card(f"up_wind_{i}", "Wind", "knots"))
        parts.append(chart_card(f"up_precip_{i}", "Precipitation", "mm per 3 h"))
        parts.append("</div><details><summary class='small'>Upcoming forecast table</summary>"
                     "<p class='muted small'>Bold = average of the three models; G/E/I = GFS / ECMWF / ICON.</p>")
        parts.append(upcoming_table(upcoming.get(s["name"], {}).get("rows", [])))
        parts.append("</details><details><summary class='small'>Accuracy tables</summary>")
        parts.append(accuracy_tables(stats, s["name"]))
        parts.append("</details></details>")
    parts.append(
        "<h2>Method</h2><ul class='small muted'>"
        "<li>Forecasts: Open-Meteo (Forecast API for upcoming, Previous Runs API for history). Models: GFS global, "
        "ECMWF IFS HRES, DWD ICON global. Average = plain mean of the three.</li>"
        "<li>3-hour blocks start at 00, 03, ... 21 UTC. Temperature and wind are block means, precipitation is the block sum. "
        "Wind is 10 m wind in knots.</li>"
        "<li>Wind is bias-corrected per spot and model (see 'Wind bias correction'); temperature and rain are not.</li>"
        "<li>'~24/48/72 h ahead' = value from the model run made 1/2/3 days before the valid time.</li>"
        "<li>Measured data per spot (shown next to each spot name): CHMI 10-minute station data (Czech spots), "
        "SYNOP reports via Ogimet (official WMO stations; Tarifa = the AEMET station in Tarifa), AEMET hourly data "
        "(Barbate, used once 30 days are collected; until then Rota airport), and airport METAR via the Iowa Environmental "
        "Mesonet. When a spot has two sources, each value is taken from the first source that has it.</li>"
        f"<li>Rain yes/no: forecast = rain if the block sum is &ge; {RAIN_THRESHOLD_MM} mm. Observed = measured amount "
        "&ge; 0.1 mm (or trace) where amounts exist; otherwise a precipitation code in the reports. "
        "Rain amount MAE is only computed where the station measures 3-hour amounts.</li>"
        "<li>MAE = mean absolute error (lower is better). Bias = mean of forecast minus observed (positive = forecast too high). "
        "Green = best in column.</li></ul>")
    parts.append(f"</main><script type='application/json' id='payload'>{data}</script><script>{JS}</script></body></html>")
    return "".join(parts)
