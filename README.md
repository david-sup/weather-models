# Forecast Model Check

Daily 3-hour forecasts from GFS, ECMWF IFS and ICON (plus their average) for the spots in `spots.json`,
verified against airport METAR measurements. Output: `docs/index.html` (GitHub Pages), raw data in `data/`.

- Daily run: GitHub Actions (`.github/workflows/daily.yml`), 06:30 UTC.
- Backfill / manual run: Actions → Daily update → Run workflow (set `days`), or locally `python3 weather.py --days 60`.
- Spots: edit `spots.json` (`name`, `lat`, `lon`, `icao` = verifying airport).

Data: `data/forecasts.csv` (spot, 3h block start UTC, lead day 1–3, model, temp °C, precip mm, wind kn),
`data/observations.csv` (block means from METAR, rain yes/no), `data/upcoming.json` (current forecast).
