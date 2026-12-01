# Forecast Model Check

3-hour forecasts from GFS, ECMWF IFS and ICON (plus their average) for the spots in `spots.json`, checked against
measured data. For each spot and parameter (wind, temperature, rain) the site shows the model that has been most accurate there.

- Site: `docs/index.html` (spot forecasts) and `docs/accuracy.html` (model comparison), served by GitHub Pages.
- Runs every 6 hours via GitHub Actions (`.github/workflows/daily.yml`). Manual run / backfill: Actions → Update → Run workflow
  (set `days`), or locally `python3 weather.py --days 90`.

## Measured data (per spot, in `spots.json` → `obs`, priority order)
- `chmi`: CHMI open data, 10-minute station data (Czech Republic).
- `synop`: SYNOP reports via Ogimet (official WMO stations; includes precipitation amounts).
- `aemet`: AEMET website "últimos datos" bundle (last 24 h only, history is built up by the 6-hourly runs).
  A source with `min_days` is used only once it has that many days of data (Barbate → until then Rota airport).
- `metar`: airport METAR via the Iowa Environmental Mesonet archive.

Parsers: `obs_sources.py`. When a spot has two sources, each value comes from the first source that has it.
Each source has its station coordinates (`lat`, `lon`). If the active station is more than 8 km from the spot
(`MAX_STATION_KM` in `weather.py`), the site shows the plain Average of the three models there, without wind
correction. `treat_as_near: true` exempts a source from that rule (Barbate, 8.8 km).

## Data files
- `data/forecasts.csv`: spot, 3 h block start (UTC), lead day 1–3, model, temp °C, precip mm, wind kn
- `data/observations.csv`: spot, source, 3 h block start (UTC), temp, wind kn, rain yes/no, precip mm
- `data/upcoming.json`: current forecast (local time)
