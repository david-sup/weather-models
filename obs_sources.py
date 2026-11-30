"""Measured-weather sources. Every fetcher returns 3-hour UTC block rows:
{"time": "YYYY-MM-DDTHH:MM", "temp": °C|None, "wind": kn|None, "rain": 0/1|None, "precip": mm|None}
Blocks start at 00, 03, ... 21 UTC. Temperature and wind are block means; precipitation is the amount
that fell in the block (end-of-period values are assigned to the block they close)."""
import csv
import io
import json
import tarfile
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import datetime, timedelta

MS_TO_KN = 1.943844
KMH_TO_KN = 1 / 1.852
H = timedelta(hours=1)


def http(url, params=None, retries=4):
    """GET with retries; returns bytes, or None on 404."""
    if params:
        url += "?" + urllib.parse.urlencode(params, doseq=True)
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(url, timeout=120) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            if attempt == retries - 1:
                raise
        except Exception:
            if attempt == retries - 1:
                raise
        time.sleep(10 * (attempt + 1))


def block_start(dt):
    return dt.replace(hour=dt.hour - dt.hour % 3, minute=0, second=0, microsecond=0)


def fmt_t(dt):
    return dt.strftime("%Y-%m-%dT%H:%M")


def finished(b):
    return b + 3 * H <= datetime.utcnow()


def mean(xs):
    return round(sum(xs) / len(xs), 2) if xs else None


# ---------------------------------------------------------------- METAR (Iowa Environmental Mesonet archive)

PRECIP_CODES = {"DZ", "RA", "SN", "SG", "PL", "GR", "GS", "UP"}
WX_DESCRIPTORS = ("MI", "PR", "BC", "DR", "BL", "SH", "TS", "FZ")


def metar_precip(wxcodes):
    for tok in (wxcodes or "").split():
        tok = tok.lstrip("+-")
        if tok.startswith("VC"):
            continue
        while tok[:2] in WX_DESCRIPTORS:
            tok = tok[2:]
        if any(tok[i:i + 2] in PRECIP_CODES for i in range(0, len(tok), 2)):
            return True
    return False


def fetch_metar(icao, start, end):
    end = end + timedelta(days=1)
    params = {"station": icao, "data": ["tmpf", "sknt", "wxcodes"],
              "year1": start.year, "month1": start.month, "day1": start.day,
              "year2": end.year, "month2": end.month, "day2": end.day,
              "tz": "Etc/UTC", "format": "onlycomma", "latlon": "no", "missing": "M", "report_type": ["3", "4"]}
    for attempt in range(4):  # IEM answers with a bare header when it throttles
        text = http("https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py", params).decode()
        if len(text.splitlines()) > 1:
            break
        time.sleep(15 * (attempt + 1))
    groups = defaultdict(list)
    for r in csv.DictReader(text.splitlines()):
        groups[block_start(datetime.strptime(r["valid"], "%Y-%m-%d %H:%M"))].append(r)
    out = []
    for b, reports in groups.items():
        if not finished(b):
            continue
        temps = [(float(r["tmpf"]) - 32) / 1.8 for r in reports if r["tmpf"] != "M"]
        winds = [float(r["sknt"]) for r in reports if r["sknt"] != "M"]
        if len(temps) < 2 or len(winds) < 2:
            continue
        out.append({"time": fmt_t(b), "temp": mean(temps), "wind": mean(winds),
                    "rain": int(any(metar_precip(r["wxcodes"]) for r in reports)), "precip": None})
    return out


# ---------------------------------------------------------------- SYNOP (Ogimet)

TR_HOURS = {"1": 6, "2": 12, "3": 18, "4": 24, "5": 1, "6": 2, "7": 3, "8": 9, "9": 15}


def decode_rrr(rrr):
    """Returns (mm, trace) or None."""
    if not rrr.isdigit():
        return None
    v = int(rrr)
    if v == 990:
        return 0.0, True
    if v > 990:
        return (v - 990) / 10, False
    return float(v), False


def parse_synop(report):
    """Decodes the few groups we need from one AAXX report."""
    tok = report.replace("=", " ").split()
    tok = tok[:3] + [t for t in tok[3:] if not t.isalpha() or t == "NIL"]  # drop markers such as COR / CCA
    if len(tok) < 6 or tok[0] != "AAXX" or tok[3] == "NIL":
        return None
    iw = tok[1][4] if len(tok[1]) == 5 else "/"
    out = {"iR": tok[3][0], "temp": None, "wind": None, "ww": None, "precip": {}}
    if tok[4][0] == "1" and tok[5][0] == "2":
        i = 4  # malformed report without the Nddff wind group: section 1 starts right away
    else:
        ff = tok[4][3:5]
        i = 5
        if ff == "99" and i < len(tok) and tok[i].startswith("00"):
            ff, i = tok[i][2:5], i + 1
        if ff.isdigit() and iw in "0134":
            wind = int(ff) * (MS_TO_KN if iw in "01" else 1.0)
            out["wind"] = wind if wind <= 100 else None  # implausible 10-min mean: treat as missing
    section = 1
    for g in tok[i:]:
        if g == "333":
            section = 3
            continue
        if g == "555" or (section == 1 and g.startswith("222")):
            section = 0  # sections 2 and 5: nothing we use
            continue
        if section == 0 or len(g) != 5:
            continue
        if section == 1 and g[0] == "1" and g[1] in "01" and g[2:].isdigit():
            out["temp"] = int(g[2:]) / 10 * (-1 if g[1] == "1" else 1)
        elif section == 1 and g[0] == "7" and g[1:3].isdigit():
            out["ww"] = int(g[1:3])
        elif g[0] == "6" and g[4] in TR_HOURS:
            amount = decode_rrr(g[1:4])
            if amount and amount[0] < 300:
                out["precip"][TR_HOURS[g[4]]] = amount
    return out


def fetch_synop(wmo, start, end):
    reports = {}
    day = start
    while day <= end:  # one request per month at most
        chunk_end = min(day + timedelta(days=30), end + timedelta(days=1))
        text = http("https://www.ogimet.com/cgi-bin/getsynop",
                    {"block": wmo, "begin": day.strftime("%Y%m%d0000"), "end": chunk_end.strftime("%Y%m%d0000")})
        for line in (text or b"").decode(errors="replace").splitlines():
            parts = line.split(",", 6)
            if len(parts) == 7 and parts[0] == wmo:
                dt = datetime(*map(int, parts[1:6]))
                p = parse_synop(parts[6])
                if p:
                    reports[dt] = p
        day = chunk_end + timedelta(days=1)
        time.sleep(5)

    def amount(t, hours):
        r = reports.get(t)
        return r["precip"].get(hours) if r else None

    blocks = defaultdict(lambda: {"temp": [], "wind": []})
    for dt, r in reports.items():
        b = blocks[block_start(dt)]
        if r["temp"] is not None:
            b["temp"].append(r["temp"])
        if r["wind"] is not None:
            b["wind"].append(r["wind"])
    for dt in list(reports):  # make sure blocks that only have rain info exist too
        blocks[block_start(dt - H)]
    out = []
    for b, v in blocks.items():
        if not finished(b):
            continue
        end_t = b + 3 * H
        a = amount(end_t, 3)
        if a is None and amount(end_t, 6) and amount(b, 3):
            a6, a3 = amount(end_t, 6), amount(b, 3)
            a = (max(a6[0] - a3[0], 0.0), a6[1] and a6[0] - a3[0] <= 0)
        if a is None:
            ones = [amount(b + k * H, 1) for k in (1, 2, 3)]
            if all(ones):
                a = (sum(x[0] for x in ones), any(x[1] for x in ones))
        if a is None and end_t in reports and reports[end_t]["iR"] == "3":
            a = (0.0, False)  # iR=3: no precipitation in the reporting period
        precip, rain = None, None
        if a is not None:
            precip, rain = round(a[0], 1), int(a[0] > 0 or a[1])
        else:
            ww = [reports[b + k * H]["ww"] for k in (1, 2, 3) if b + k * H in reports]
            if any(w is not None and (50 <= w <= 99 or 20 <= w <= 27) for w in ww):
                rain = 1
        row = {"time": fmt_t(b), "temp": mean(v["temp"]), "wind": mean(v["wind"]), "rain": rain, "precip": precip}
        if any(row[k] is not None for k in ("temp", "wind", "rain")):
            out.append(row)
    return out


# ---------------------------------------------------------------- CHMI open data (Czech Republic, 10-minute data)

CHMI = "https://opendata.chmi.cz/meteorology/climate/"


def chmi_values(raw):
    return json.loads(raw)["data"]["data"]["values"] if raw else []


def fetch_chmi(wsi, start, end):
    rows, monthly = [], {}
    day = start
    while day <= end:
        ymd = day.strftime("%Y%m%d")
        raw = http(f"{CHMI}recent/data/10min/10m-{wsi}-{ymd}.json") or http(f"{CHMI}now/data/10m-{wsi}-{ymd}.json")
        if raw:
            rows += chmi_values(raw)
        else:  # older days live in the monthly file of the rolling last-12-months folder
            ym = day.strftime("%Y%m")
            if ym not in monthly:
                monthly[ym] = chmi_values(http(f"{CHMI}recent/data/10min/{day:%m}/10m-{wsi}-{ym}.json"))
                rows += monthly[ym]
        day += timedelta(days=1)
    vals = defaultdict(lambda: {"T": [], "F": [], "SRA10M": []})
    for _, el, dt, val, *_ in rows:
        if el in ("T", "F", "SRA10M") and val is not None:
            t = datetime.strptime(dt, "%Y-%m-%dT%H:%M:%SZ")
            # 10-min precipitation stamped t fell in (t-10 min, t]: assign it to the block containing t-1 min
            b = block_start(t - timedelta(minutes=1)) if el == "SRA10M" else block_start(t)
            vals[(b, t)][el].append(val)  # dedupe by timestamp
    blocks = defaultdict(lambda: {"T": [], "F": [], "SRA10M": []})
    for (b, _), v in vals.items():
        for el in v:
            if v[el]:
                blocks[b][el].append(v[el][-1])
    out = []
    for b, v in blocks.items():
        if not finished(b):
            continue
        temp = mean(v["T"]) if len(v["T"]) >= 9 else None
        wind = round(mean(v["F"]) * MS_TO_KN, 2) if len(v["F"]) >= 9 else None
        precip = round(sum(v["SRA10M"]), 1) if len(v["SRA10M"]) >= 15 else None
        rain = None if precip is None else int(precip >= 0.1)
        if temp is not None or wind is not None or precip is not None:
            out.append({"time": fmt_t(b), "temp": temp, "wind": wind, "rain": rain, "precip": precip})
    return out


# ---------------------------------------------------------------- AEMET website "últimos datos" bundle (last 24 h)

def fetch_aemet_latest(idema, start=None, end=None):
    page = http("https://www.aemet.es/es/eltiempo/observacion/ultimosdatos").decode(errors="replace")
    marker = "/es/geojson/download/udat/udat_descarga_"
    i = page.find(marker)
    if i < 0:
        raise RuntimeError("AEMET download link not found")
    link = page[i:page.index(".tar.gz", i) + 7]
    tgz = tarfile.open(fileobj=io.BytesIO(http("https://www.aemet.es" + link)), mode="r:gz")
    hourly = defaultdict(dict)  # FINT (UTC, end of the hour) -> values
    for m in tgz.getmembers():
        if not (m.isfile() and m.name.startswith("horarios/") and "_PB_" in m.name and m.name.endswith(".geojson")):
            continue
        kind = m.name.split("/")[1]
        if kind not in ("temp", "vien", "prec"):
            continue
        for f in json.load(tgz.extractfile(m))["features"]:
            p = f["properties"]
            if p.get("IDEMA") == idema and p.get("FINT"):
                t = datetime.strptime(p["FINT"], "%Y-%m-%dT%H:%M:%S")
                if kind == "temp" and p.get("TA") is not None:
                    hourly[t]["temp"] = p["TA"]
                elif kind == "vien" and p.get("VV10m") is not None:
                    hourly[t]["wind"] = p["VV10m"] * KMH_TO_KN
                elif kind == "prec" and p.get("PREC") is not None:
                    hourly[t]["precip"] = p["PREC"]
    blocks = defaultdict(lambda: {"temp": [], "wind": [], "precip": []})
    for t, v in hourly.items():
        if "temp" in v:
            blocks[block_start(t)]["temp"].append(v["temp"])
        if "wind" in v:
            blocks[block_start(t)]["wind"].append(v["wind"])
        if "precip" in v:
            blocks[block_start(t - H)]["precip"].append(v["precip"])  # hour ending t belongs to the block before t
    out = []
    for b, v in blocks.items():
        if not finished(b):
            continue
        temp = mean(v["temp"]) if len(v["temp"]) >= 2 else None
        wind = mean(v["wind"]) if len(v["wind"]) >= 2 else None
        precip = round(sum(v["precip"]), 1) if len(v["precip"]) == 3 else None
        if temp is not None or wind is not None or precip is not None:
            out.append({"time": fmt_t(b), "temp": temp, "wind": wind,
                        "rain": None if precip is None else int(precip >= 0.1), "precip": precip})
    return out


FETCHERS = {"metar": fetch_metar, "synop": fetch_synop, "chmi": fetch_chmi, "aemet": fetch_aemet_latest}
