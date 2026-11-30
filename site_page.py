"""Main page (docs/index.html): for each spot, the forecast of the model that has been most accurate there."""
from collections import defaultdict
from datetime import datetime, timezone
from html import escape

from weather import AVG, LEADS, MODELS

CANDIDATES = list(MODELS.values()) + [AVG]
WIND_BINS = [(30, "w5"), (25, "w4"), (20, "w3"), (15, "w2"), (10, "w1")]  # knots -> tint class

CSS = """
:root{--bg:#fafaf9;--fg:#1c1917;--muted:#6b6560;--line:#e7e5e4;--card:#fff;
--w1:#cde2fb;--w2:#9ec5f4;--w3:#6da7ec;--w4:#2a78d6;--w5:#184f95}
@media (prefers-color-scheme:dark){:root{--bg:#1c1917;--fg:#f5f5f4;--muted:#a8a29e;--line:#3a3532;--card:#262220;
--w1:#1f3a5c;--w2:#245089;--w3:#2a69b8;--w4:#3987e5;--w5:#86b6ef}}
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
footer{margin-top:28px;font-size:12.5px;color:var(--muted)}
"""


def pick_best(stats, spot):
    """Equal-weight combined score. For each variable and lead, a model's error is divided by the best
    error at this spot (1.0 = best). Rain uses the miss rate (100 - hit %). Lowest mean ratio wins."""
    ratios = defaultdict(list)
    for lead in LEADS:
        s = {m: stats.get((spot, lead, m)) for m in CANDIDATES}
        s = {m: v for m, v in s.items() if v}
        if len(s) < len(CANDIDATES):
            continue
        for key in ("temp_mae", "wind_mae"):
            best = max(min(v[key] for v in s.values()), 0.01)
            for m, v in s.items():
                ratios[m].append(v[key] / best)
        best_miss = max(min(100 - v["rain_acc"] for v in s.values()), 0.5)
        for m, v in s.items():
            ratios[m].append(max(100 - v["rain_acc"], 0.5) / best_miss)
    if not ratios:
        return AVG, {}
    score = {m: sum(r) / len(r) for m, r in ratios.items()}
    return min(score, key=score.get), score


def wind_class(kn):
    for limit, cls in WIND_BINS:
        if kn >= limit:
            return cls
    return ""


def spot_card(i, spot, up, stats):
    best, score = pick_best(stats, spot["name"])
    s1 = stats.get((spot["name"], 1, best))
    ranking = " · ".join(f"{m} {score[m]:.2f}" for m in sorted(score, key=score.get)) if score else ""
    conf = (f"Typical error here, ~24 h ahead: wind ±{s1['wind_mae']:.1f} kn · temp ±{s1['temp_mae']:.1f} °C · "
            f"rain yes/no right {s1['rain_acc']:.0f}% of the time" if s1 else "Not enough verified data yet.")
    off = up.get("utc_offset", 0) / 3600
    tz = f"UTC{off:+g}" if off else "UTC"
    html = [f"<section class='spot' id='s{i}'><h2>{escape(spot['name'])}</h2>",
            f"<p class='model'>Forecast from <b>{best}</b> <span class='muted small'>"
            f"(most accurate here of GFS, ECMWF, ICON and their Average)</span></p>",
            f"<p class='muted small' style='margin:0'>{conf}</p>",
            f"<p class='muted small' style='margin:2px 0 0'>Score (1.00 = best possible): {ranking}. "
            f"Times: local ({tz}).</p>"]
    days = defaultdict(dict)
    for r in up.get("rows", []):
        if best in r["models"]:
            dt = datetime.strptime(r["time"], "%Y-%m-%dT%H:%M")
            days[dt.date()][dt.hour] = r["models"][best]
    for day in sorted(days)[:4]:
        html.append(f"<div class='day'><h3>{day:%A %d.%m.}</h3><div class='row'>")
        for hour in range(0, 24, 3):
            v = days[day].get(hour)
            if not v:
                html.append(f"<div class='cell empty'><div class='t'>{hour:02d}</div></div>")
                continue
            rain = f"{v['precip']:.1f} mm" if v["precip"] >= 0.1 else ""
            html.append(
                f"<div class='cell {wind_class(v['wind'])}' title='{hour:02d}:00–{hour + 3:02d}:00: wind {v['wind']:.1f} kn, "
                f"{v['temp']:.1f} °C, rain {v['precip']:.1f} mm'>"
                f"<div class='t'>{hour:02d}</div><div class='w'>{v['wind']:.0f}</div><div class='k'>kn</div>"
                f"<div class='tmp'>{v['temp']:.0f}°</div><div class='r{' on' if rain else ''}'>{rain}</div></div>")
        html.append("</div></div>")
    if not days:
        html.append("<p class='muted'>No forecast available.</p>")
    html.append("</section>")
    return "".join(html)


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
        f"<title>Spot Forecast</title><style>{CSS}</style></head><body><main>"
        "<h1>Spot Forecast</h1>"
        "<p class='muted small'>Each spot shows the forecast of the weather model that has been the most accurate "
        "there so far, checked every day against measured data. Wind is the mean 10 m wind per 3-hour block "
        f"(no gusts), rain is the 3-hour total. Updated {now}. "
        "<a href='accuracy.html'>How the models compare &rarr;</a></p>"
        f"<nav>{nav}</nav>{legend}{cards}"
        "<footer>Forecast data: Open-Meteo (GFS, ECMWF IFS, DWD ICON). Measured data used to rank the models: "
        "see the <a href='accuracy.html'>accuracy page</a>. The ranking updates daily as new data comes in.</footer>"
        "</main></body></html>")
