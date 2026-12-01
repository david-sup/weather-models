"""Main page (docs/index.html): for each spot, the forecast of the model that has been most accurate there."""
import json
from collections import defaultdict
from datetime import datetime, timezone
from html import escape

from weather import AVG, LEADS, MODELS

CANDIDATES = list(MODELS.values()) + [AVG]
WIND_BINS = [(30, "w5"), (25, "w4"), (20, "w3"), (15, "w2"), (10, "w1")]  # knots -> tint class

CSS = """
:root{--bg:#fafaf9;--fg:#1c1917;--muted:#6b6560;--line:#e7e5e4;--card:#fff;
--w1:#cde2fb;--w2:#9ec5f4;--w3:#6da7ec;--w4:#2a78d6;--w5:#184f95;
--c-wind:#2a78d6;--c-temp:#eb6834;--c-rain:#1baf7a}
@media (prefers-color-scheme:dark){:root{--bg:#1c1917;--fg:#f5f5f4;--muted:#a8a29e;--line:#3a3532;--card:#262220;
--w1:#1f3a5c;--w2:#245089;--w3:#2a69b8;--w4:#3987e5;--w5:#86b6ef;
--c-wind:#3987e5;--c-temp:#d95926;--c-rain:#199e70}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.4 -apple-system,system-ui,sans-serif}
main{max-width:760px;margin:0 auto;padding:20px 16px 40px}
h1{font-size:22px;margin:0 0 4px}
a{color:inherit}
.muted{color:var(--muted)}.small{font-size:12.5px}
.legend{display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin:10px 0 4px;font-size:12px}
.legend span{padding:2px 7px;border-radius:4px}
nav{display:flex;flex-wrap:wrap;gap:6px;margin:12px 0}
nav a{text-decoration:none;border:1px solid var(--line);border-radius:999px;padding:3px 10px;font-size:13px;background:var(--card)}
.spot{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px;margin:16px 0;scroll-margin-top:10px}
.spot h2{font-size:19px;margin:0}
.model{margin:4px 0 2px}
.model b{font-size:15px}
.day{margin-top:12px}
.day h3{font-size:13px;margin:0 0 4px;color:var(--muted);font-weight:600}
.row{display:grid;grid-template-columns:repeat(8,1fr);gap:3px}
.cell{border-radius:6px;padding:4px 0 5px;text-align:center;border:1px solid var(--line);min-width:0}
.cell.empty{border-style:dashed;opacity:.35}
.t{font-size:11px;color:var(--muted)}
.w{font-size:19px;font-weight:700;line-height:1.2}
.k{font-size:10px;color:var(--muted);margin-top:-2px}
.tmp{font-size:12px}
.r{font-size:11px;min-height:14px;color:var(--muted)}
.r.on{color:var(--fg);font-weight:600}
.w1{background:var(--w1)}.w2{background:var(--w2)}.w3{background:var(--w3)}.w4{background:var(--w4)}.w5{background:var(--w5)}
.w4,.w5{color:#fff}.w4 .t,.w4 .k,.w4 .r,.w5 .t,.w5 .k,.w5 .r{color:#e8f0fb}
@media (prefers-color-scheme:dark){.w1,.w2,.w3{color:#f5f5f4}.w5{color:#0b0b0b}.w5 .t,.w5 .k,.w5 .r{color:#1c1917}}
.cell{border-color:transparent}.cell:not([class*=" w"]){border-color:var(--line)}
table.ov{border-collapse:collapse;width:100%;background:var(--card);font-size:13.5px}
table.ov th,table.ov td{border-bottom:1px solid var(--line);padding:6px 8px;text-align:left;white-space:nowrap}
table.ov th{font-size:12px;color:var(--muted);font-weight:600}
.wrap{overflow-x:auto}
.charts{margin:12px 0 4px}
.lbl{font-size:12px;color:var(--muted);display:flex;flex-wrap:wrap;align-items:center;gap:4px 14px}
.lbl>span{display:inline-flex;align-items:center;gap:6px}
.key{display:inline-block;width:14px;height:3px;border-radius:2px}
.cv{position:relative;height:330px;margin-top:6px}
footer{margin-top:28px;font-size:12.5px;color:var(--muted)}
"""


PARAMS = [  # forecast var, metric, better, label
    ("wind", "wind_mae", "min", "Wind"),
    ("temp", "temp_mae", "min", "Temperature"),
    ("precip", "rain_acc", "max", "Rain"),
]


JS = r"""
const css = n => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
const VARS = [  // top to bottom
  {v: 'wind', axis: 'yw', color: css('--c-wind'), unit: 'kn', label: 'Wind'},
  {v: 'temp', axis: 'yt', color: css('--c-temp'), unit: '°C', label: 'Temp'},
  {v: 'precip', axis: 'yr', color: css('--c-rain'), unit: 'mm', label: 'Rain'}];
function draw(box) {
  if (box.dataset.done || typeof Chart === 'undefined') return;
  box.dataset.done = 1;
  const d = JSON.parse(box.dataset.s);
  // one chart, three stacked panels sharing one time axis, so the day lines line up exactly
  const y = (o, extra) => Object.assign({stack: 'p', stackWeight: 1, offset: true, position: 'left',
    title: {display: true, text: o.unit, color: css('--muted')},
    grid: {color: css('--line')}, ticks: {color: css('--muted'), maxTicksLimit: 4},
    afterFit: axis => { axis.width = 44; }}, extra);
  new Chart(box.querySelector('canvas'), {type: 'line',
    data: {labels: d.t, datasets: VARS.map(o => ({label: o.label, data: d[o.v], yAxisID: o.axis,
      borderColor: o.color, backgroundColor: o.color, borderWidth: 2, pointRadius: 0, pointHoverRadius: 4, tension: 0.25}))},
    options: {responsive: true, maintainAspectRatio: false, animation: false,
      interaction: {mode: 'index', intersect: false},
      plugins: {legend: {display: false},
        tooltip: {callbacks: {label: c => ` ${c.dataset.label}: ${c.parsed.y.toFixed(1)} ${VARS[c.datasetIndex].unit}`}}},
      scales: {
        x: {grid: {drawTicks: false,  // strong line at each midnight, faint line at noon
              color: c => d.hr[c.index] === 0 ? css('--muted') : d.hr[c.index] === 12 ? css('--line') : 'transparent'},
            ticks: {autoSkip: false, maxRotation: 0, color: css('--muted'), padding: 6,
              callback: (val, i) => d.hr[i] === 0 ? d.dn[i] : d.hr[i] === 12 ? '12h' : ''}},
        yr: y(VARS[2], {beginAtZero: true, suggestedMax: 1}),
        yt: y(VARS[1], {}),
        yw: y(VARS[0], {beginAtZero: true})}}});
}
const io = 'IntersectionObserver' in window ? new IntersectionObserver(es => es.forEach(e => {
  if (e.isIntersecting) { draw(e.target); io.unobserve(e.target); } }), {rootMargin: '300px'}) : null;
document.querySelectorAll('.charts').forEach(b => io ? io.observe(b) : draw(b));
"""


def best_per_param(stats, spot, far=False):
    """For each parameter separately: the candidate with the best metric averaged over the ~24/48/72 h leads.
    Returns {var: (model, metric at ~24 h ahead)}; falls back to the Average when there is no verified data.
    far=True (station too far away to judge the models): always the Average."""
    if far:
        return {var: (AVG, (stats.get((spot, 1, AVG)) or {}).get(key)) for var, key, _, _ in PARAMS}
    out = {}
    for var, key, better, _ in PARAMS:
        vals = defaultdict(list)
        for lead in LEADS:
            s = {m: stats.get((spot, lead, m)) for m in CANDIDATES}
            if all(s.values()) and all(v[key] is not None for v in s.values()):
                for m, v in s.items():
                    vals[m].append(v[key])
        if not vals:
            out[var] = (AVG, None)
            continue
        mean = {m: sum(v) / len(v) for m, v in vals.items()}
        best = (min if better == "min" else max)(mean, key=mean.get)
        out[var] = (best, stats[(spot, 1, best)][key])
    return out


def describe(var, value):
    if value is None:
        return "no verified data yet"
    return {"wind": f"±{value:.1f} kn", "temp": f"±{value:.1f} °C", "precip": f"{value:.0f}% right"}[var]


def wind_class(kn):
    for limit, cls in WIND_BINS:
        if kn >= limit:
            return cls
    return ""


def spot_card(i, spot, up, stats):
    far = spot.get("far")
    best = best_per_param(stats, spot["name"], far)
    off = up.get("utc_offset", 0) / 3600
    tz = f"UTC{off:+g}" if off else "UTC"
    src = " · ".join(f"{label}: <b>{best[var][0]}</b> <span class='muted'>({describe(var, best[var][1])})</span>"
                     for var, _, _, label in PARAMS)
    html = [f"<section class='spot' id='s{i}'><h2>{escape(spot['name'])}</h2>",
            f"<p class='model small'>{src}</p>",
            (f"<p class='muted small' style='margin:0'>The measuring station is {spot['station_km']:.0f} km away, too far "
             "to tell which model fits this spot best. All values are the plain Average of GFS, ECMWF and ICON, "
             "without wind correction. In brackets: the Average's error against that station ~24 h ahead "
             f"(indicative only). Times: local ({tz}).</p>" if far else
             "<p class='muted small' style='margin:0'>Each value comes from the model that has been most accurate here "
             f"for that parameter. In brackets: its typical error ~24 h ahead. Times: local ({tz}).</p>"),
            f"<p class='muted small' style='margin:2px 0 0'>Checked against: {escape(' + '.join(spot.get('active_labels', [])))}</p>"]
    days = defaultdict(dict)
    for r in up.get("rows", []):
        ms = r["models"]
        if all(best[var][0] in ms for var in best):
            dt = datetime.strptime(r["time"], "%Y-%m-%dT%H:%M")
            days[dt.date()][dt.hour] = {var: ms[best[var][0]][var] for var in best}
    series = [(datetime.combine(d, datetime.min.time()).replace(hour=h), days[d][h])
              for d in sorted(days) for h in sorted(days[d])][:24]  # next 3 days = 24 three-hour blocks
    if series:
        data = {"t": [f"{dt:%a %H}h" for dt, _ in series],
                "hr": [dt.hour for dt, _ in series],
                "dn": [f"{dt:%a %d.%m.}" for dt, _ in series],
                "wind": [round(v["wind"], 1) for _, v in series],
                "temp": [round(v["temp"], 1) for _, v in series],
                "precip": [round(v["precip"], 1) for _, v in series]}
        keys = "".join(
            f"<span><span class='key' style='background:var(--c-{c})'></span>{t} ({best[v][0]})</span>"
            for v, c, t in (("wind", "wind", "Wind, kn"), ("temp", "temp", "Temperature, °C"),
                            ("precip", "rain", "Rain, mm per 3 h")))
        html.append(f"<div class='charts' data-s='{escape(json.dumps(data), quote=True)}'>"
                    f"<h3 class='muted small' style='margin:0 0 4px'>Next 3 days</h3><div class='lbl'>{keys}</div>"
                    "<div class='cv'><canvas></canvas></div></div>")
    for day in sorted(days)[:4]:
        html.append(f"<div class='day'><h3>{day:%A %d.%m.}</h3><div class='row'>")
        for hour in range(0, 24, 3):
            v = days[day].get(hour)
            if not v:
                html.append(f"<div class='cell empty'><div class='t'>{hour:02d}</div></div>")
                continue
            rain = f"{v['precip']:.1f} mm" if v["precip"] >= 0.1 else ""
            html.append(
                f"<div class='cell {wind_class(v['wind'])}' title='{hour:02d}:00–{hour + 3:02d}:00: "
                f"wind {v['wind']:.1f} kn ({best['wind'][0]}), {v['temp']:.1f} °C ({best['temp'][0]}), "
                f"rain {v['precip']:.1f} mm ({best['precip'][0]})'>"
                f"<div class='t'>{hour:02d}</div><div class='w'>{v['wind']:.0f}</div><div class='k'>kn</div>"
                f"<div class='tmp'>{round(v['temp']) + 0}°</div><div class='r{' on' if rain else ''}'>{rain}</div></div>")
        html.append("</div></div>")
    if not days:
        html.append("<p class='muted'>No forecast available.</p>")
    html.append("</section>")
    return "".join(html)


def overview(spots, stats):
    head = "".join(f"<th>{label}</th>" for _, _, _, label in PARAMS)
    rows = []
    for i, s in enumerate(spots):
        best = best_per_param(stats, s["name"], s.get("far"))
        km = s.get("station_km")
        station = (f"<td class='muted small'>{km:.1f} km{' &rarr; Average' if s.get('far') else ''}</td>"
                   if km is not None else "<td>–</td>")
        cells = station + "".join(f"<td><b>{best[var][0]}</b> <span class='muted small'>{describe(var, best[var][1])}</span></td>"
                        for var, _, _, _ in PARAMS)
        rows.append(f"<tr><td><a href='#s{i}'>{escape(s['name'].split(' (')[0])}</a></td>{cells}</tr>")
    return ("<h2 style='font-size:16px;margin:18px 0 6px'>Most reliable model per spot and parameter</h2>"
            f"<div class='wrap'><table class='ov'><tr><th>Spot</th><th>Station</th>{head}</tr>{''.join(rows)}</table></div>"
            "<p class='muted small' style='margin:4px 0 0'>Chosen by the lowest average error (rain: highest hit rate) "
            "over forecasts made ~24, 48 and 72 h ahead. Shown error is for ~24 h ahead. Where the measuring station "
            "is more than 8 km from the spot, the plain Average of the three models is shown instead.</p>")


def render(spots, upcoming, stats):
    now = datetime.now(timezone.utc).strftime("%d.%m.%Y %H:%M UTC")
    nav = "".join(f"<a href='#s{i}'>{escape(s['name'].split(' (')[0])}</a>" for i, s in enumerate(spots))
    legend = ("<div class='legend'><span class='muted'>Wind (kn):</span><span style='border:1px solid var(--line)'>&lt;10</span>"
              "<span class='w1'>10–14</span><span class='w2'>15–19</span><span class='w3'>20–24</span>"
              "<span class='w4'>25–29</span><span class='w5'>30+</span></div>")
    cards = "".join(spot_card(i, s, upcoming.get(s["name"], {}), stats) for i, s in enumerate(spots))
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>Spot Forecast</title><style>{CSS}</style>"
        "<script src='https://cdnjs.cloudflare.com/ajax/libs/Chart.js/4.4.1/chart.umd.min.js'></script></head><body><main>"
        "<h1>Spot Forecast</h1>"
        "<p class='muted small'>For each spot, wind, temperature and rain each come from the weather model that has been "
        "the most accurate for that parameter there so far, checked every day against measured data. Wind is the mean 10 m wind per 3-hour block "
        "(no gusts), corrected for that model's measured bias at the spot over the last 60 days. "
        f"Rain is the 3-hour total. Updated {now}. "
        "<a href='accuracy.html'>How the models compare &rarr;</a></p>"
        f"{overview(spots, stats)}<nav>{nav}</nav>{legend}{cards}"
        "<footer>Forecast data: Open-Meteo (GFS, ECMWF IFS, DWD ICON). Measured data used to rank the models: "
        "see the <a href='accuracy.html'>accuracy page</a>. The ranking updates daily as new data comes in.</footer>"
        f"</main><script>{JS}</script></body></html>")
