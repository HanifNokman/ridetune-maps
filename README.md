# Ridetune map builder

Builds the offline Malaysia map that Ridetune uses, once a month, and publishes it as this repository's latest
GitHub release. Ridetune checks `releases/latest/download/manifest.json` once a day on Wi-Fi and downloads only the
files that changed.

## What it makes

| File | What it is | Size |
|---|---|---|
| `malaysia.pmtiles` | The map you see (Protomaps daily build of OpenStreetMap, cut to Malaysia, zoom 0–15) | ≈ 460 MB |
| `valhalla_tiles.tar` | Roads for route planning (Valhalla 3.9.2, matching the app's routing engine) | ≈ 300 MB |
| `search.db` | Places, shops, streets and addresses for search (SQLite, FTS4), plus Overture Maps places | ≈ 105 MB |
| `assets.zip` | Map style, fonts and icons (from `assets/`) | ≈ 3 MB |
| `manifest.json` | Date, plus size and SHA-256 of each file | tiny |

## Set up (once)

1. On GitHub, create a **public** repository (public repositories get free Actions minutes and public release
   downloads), for example `ridetune-maps`.
2. Put the contents of this folder at the root of that repository and push it.
3. In the repository's **Actions** tab, open **Monthly Malaysia map** and press **Run workflow** for the first map.
   It takes about an hour. After that it runs by itself on the 2nd of each month.
4. The app's `MapUpdater.UPDATE_BASE` points at
   `https://github.com/<your user name>/<repository>/releases/latest/download`.

## Build on a PC instead

Needs Docker, Python with `pip install osmium overturemaps duckdb`, and the `pmtiles` tool.

```sh
curl -L -o malaysia.osm.pbf https://download.geofabrik.de/asia/malaysia-singapore-brunei-latest.osm.pbf
mkdir -p routing && python routing_tags.py malaysia.osm.pbf routing/malaysia.osm.pbf
sh build_routing.sh routing                 # routing/valhalla_tiles.tar
python build_search.py malaysia.osm.pbf search.db
overturemaps download --bbox=99.6,0.85,119.3,7.4 -f geoparquet --type=place -o places.parquet
python overture_places.py places.parquet search.db
pmtiles extract https://build.protomaps.com/YYYYMMDD.pmtiles malaysia.pmtiles --bbox=99.6,0.85,119.3,7.4 --maxzoom=15
```

Routing is built from a copy of the data in which motorcycle lanes (`motorcycle=designated`, cars banned) are avoided,
except the short ones around toll booths, which count as ordinary roads so routes take the free way through; roads
closed to motorcycles stay closed. See `routing_tags.py`.

Search also gets the places OpenStreetMap lacks from Overture Maps (© Overture Maps Foundation, CDLA-Permissive-2.0):
only ones in Malaysia it is fairly sure of, with a typeable name, not offices, companies or homes, and not already in
the OpenStreetMap data close by. See `overture_places.py`.

## Changing the look

`assets/style.json` was generated from `@protomaps/basemaps` (dark flavour) with Ridetune's colours. Keep
`{MAP_DIR}` in it: the app puts the map folder's path there.

Map data © OpenStreetMap contributors, available under the Open Database License.
