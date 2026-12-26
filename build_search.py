"""Builds Ridetune's offline search database from an OpenStreetMap extract.

    python build_search.py malaysia.osm.pbf search.db

One row per findable thing: named places (towns, areas), points of interest (shops, petrol stations, food, ...),
streets (one row per street name per ~2 km stretch) and house addresses. Text goes in an FTS4 table (Android's
SQLite always has FTS4), coordinates in a plain table with the same rowid.
"""
import math
import sqlite3
import sys

import osmium

PLACE = {"city": "City", "town": "Town", "village": "Village", "suburb": "Area", "neighbourhood": "Area",
         "quarter": "Area", "hamlet": "Village", "island": "Island", "locality": "Area"}
KEYS = ["amenity", "shop", "tourism", "leisure", "office", "healthcare", "craft", "man_made", "railway",
        "aeroway", "public_transport", "historic", "natural", "building"]
NICE = {
    "fuel": "Petrol station", "restaurant": "Restaurant", "fast_food": "Fast food", "cafe": "Cafe", "bank": "Bank",
    "atm": "ATM", "hospital": "Hospital", "clinic": "Clinic", "pharmacy": "Pharmacy", "school": "School",
    "university": "University", "college": "College", "place_of_worship": "Place of worship", "mosque": "Mosque",
    "police": "Police", "parking": "Parking", "motorcycle_parking": "Motorcycle parking", "toilets": "Toilets",
    "mall": "Mall", "supermarket": "Supermarket", "convenience": "Convenience store", "motorcycle": "Motorcycle shop",
    "car_repair": "Car repair", "hotel": "Hotel", "station": "Station", "aerodrome": "Airport", "park": "Park",
    "charging_station": "Charging station", "post_office": "Post office", "marketplace": "Market",
}
HIGHWAY_OK = {"motorway", "trunk", "primary", "secondary", "tertiary", "unclassified", "residential",
              "living_street", "service", "motorway_link", "trunk_link", "primary_link", "secondary_link",
              "tertiary_link", "road"}


# Parts of other things (a petrol station's roof, a mall's car park building): never what you search for.
SKIP = {("building", "roof"), ("building", "canopy"), ("building", "carport"), ("building", "garage"),
        ("building", "garages"), ("building", "shed"), ("building", "construction"), ("building", "ruins")}


def label(tags):
    for k in KEYS:
        v = tags.get(k)
        if (k, v) in SKIP:
            return None
        if v and v not in ("yes", "no"):
            return NICE.get(v, v.replace("_", " ").capitalize())
    return None


class Collector(osmium.SimpleHandler):
    def __init__(self):
        super().__init__()
        self.rows = []          # (name, extra, kind, detail, lat, lon)
        self.streets = {}       # name -> list of (lat, lon) way midpoints

    def add(self, tags, lat, lon):
        name = tags.get("name") or tags.get("name:en") or tags.get("brand")
        extra = " ".join(sorted({t.v for t in tags if t.k in ("name:en", "name:ms", "name:zh", "alt_name",
                                                                "old_name", "short_name", "brand", "operator")
                                 and t.v and t.v != name}))
        place = tags.get("place")
        if name and place in PLACE:
            self.rows.append((name, extra, PLACE[place], tags.get("is_in", ""), lat, lon))
            return
        kind = label(tags)
        if name and kind and kind != "Yes":
            detail = ", ".join(x for x in (tags.get("addr:street"), tags.get("addr:city")) if x)
            self.rows.append((name, extra, kind, detail, lat, lon))
            return
        hn, st = tags.get("addr:housenumber"), tags.get("addr:street")
        if hn and st:
            self.rows.append((f"{hn} {st}", tags.get("addr:postcode", ""), "Address",
                              ", ".join(x for x in (tags.get("addr:postcode"), tags.get("addr:city")) if x), lat, lon))

    def node(self, n):
        if len(n.tags) and n.location.valid():
            self.add(n.tags, n.location.lat, n.location.lon)

    def way(self, w):
        tags = w.tags
        if not len(tags):
            return
        try:
            pts = [(nd.location.lat, nd.location.lon) for nd in w.nodes if nd.location.valid()]
        except osmium.InvalidLocationError:
            return
        if not pts:
            return
        hw = tags.get("highway")
        if hw in HIGHWAY_OK and tags.get("name"):
            mid = pts[len(pts) // 2]
            self.streets.setdefault(tags.get("name"), []).append(mid)
            return
        lat = sum(p[0] for p in pts) / len(pts)
        lon = sum(p[1] for p in pts) / len(pts)
        self.add(tags, lat, lon)


def cluster(points, km=2.0):
    """Groups a street name's segments that lie within ~km of each other; one point per group."""
    groups = []
    for lat, lon in points:
        for g in groups:
            glat, glon = g[0] / g[2], g[1] / g[2]
            dy = (lat - glat) * 111.0
            dx = (lon - glon) * 111.0 * math.cos(math.radians(lat))
            if dx * dx + dy * dy < km * km:
                g[0] += lat; g[1] += lon; g[2] += 1
                break
        else:
            groups.append([lat, lon, 1])
    return [(g[0] / g[2], g[1] / g[2]) for g in groups]


def add_areas(rows):
    """Gives places with no address the name of the nearest town or area ("Petrol station · Kajang"), so the many
    places that share a name can be told apart."""
    cell = 0.05  # degrees, ~5.5 km
    grid = {}
    for name, _, kind, _, lat, lon in rows:
        if kind in ("City", "Town", "Area", "Village"):
            grid.setdefault((int(lat / cell), int(lon / cell)), []).append((name, lat, lon, kind))
    for i, (name, extra, kind, detail, lat, lon) in enumerate(rows):
        if detail or kind in ("City", "Town"):
            continue
        gy, gx = int(lat / cell), int(lon / cell)
        best, best_d = None, 1e9
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                for pname, plat, plon, pkind in grid.get((gy + dy, gx + dx), ()):
                    if pname == name:
                        continue
                    d = (plat - lat) ** 2 + ((plon - lon) * math.cos(math.radians(lat))) ** 2
                    if pkind in ("City", "Town"):
                        d *= 0.5  # prefer a town's name over a tiny area's when they are similarly close
                    if d < best_d:
                        best, best_d = pname, d
        if best:
            rows[i] = (name, extra, kind, best, lat, lon)


def main(src, dst):
    c = Collector()
    c.apply_file(src, locations=True)
    for name, pts in c.streets.items():
        for lat, lon in cluster(pts):
            c.rows.append((name, "", "Street", "", lat, lon))
    add_areas(c.rows)
    db = sqlite3.connect(dst)
    db.executescript("""
        DROP TABLE IF EXISTS place; DROP TABLE IF EXISTS place_text;
        CREATE TABLE place (id INTEGER PRIMARY KEY, kind TEXT, detail TEXT, lat REAL, lon REAL);
        CREATE VIRTUAL TABLE place_text USING fts4 (name, extra);  -- default tokenizer: every Android has it
    """)
    for i, (name, extra, kind, detail, lat, lon) in enumerate(c.rows, 1):
        db.execute("INSERT INTO place VALUES (?,?,?,?,?)", (i, kind, detail, round(lat, 6), round(lon, 6)))
        db.execute("INSERT INTO place_text (docid, name, extra) VALUES (?,?,?)", (i, name, extra))
    db.execute("INSERT INTO place_text (place_text) VALUES ('optimize')")
    db.commit()
    db.execute("VACUUM")
    db.close()
    kinds = {}
    for r in c.rows:
        kinds[r[2]] = kinds.get(r[2], 0) + 1
    top = sorted(kinds.items(), key=lambda kv: -kv[1])[:12]
    print(len(c.rows), "rows;", ", ".join(f"{k} {v}" for k, v in top))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
