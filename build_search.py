"""Builds Ridetune's offline search database from an OpenStreetMap extract.

    python build_search.py malaysia.osm.pbf search.db

One row per findable thing: named places (towns, areas), points of interest (shops, petrol stations, food, ...),
streets (one row per street name per ~2 km stretch) and house addresses. Text goes in an FTS4 table (Android's
SQLite always has FTS4), coordinates in a plain table with the same rowid.

Each place may also get an arrival point (alat, alon): where to ride to, when that isn't the place's middle.
  1. an entrance mapped on the building's outline (entrance=main first), else
  2. the nearest point on the street named in its address (addr:street), within ARRIVE_M,
so a building is reached from its own street, not from whichever back lane is nearest its middle.
Older apps read only lat/lon and ignore the extra columns.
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


ARRIVE_M = 250          # an address street further than this from the place is probably a different one
ENTRANCE_RANK = {"main": 0, "yes": 1, "home": 1, "staff_entrance": 2, "service": 3}  # others (emergency, exit) unused


def norm_street(s):
    """'Jalan Sungai Buloh 27/101A, Taman Bunga Negara' -> 'jalan sungai buloh 27/101a' (the part before a comma)."""
    return s.split(",")[0].split(";")[0].strip().lower()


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
        self.entrances = {}     # node id -> (rank, lat, lon)
        self.arrive = {}        # row index -> (entrance (lat, lon) or None, street key or None, outline points)

    def add(self, tags, lat, lon, pts=None, entrance=None):
        name = tags.get("name") or tags.get("name:en") or tags.get("brand")
        extra = " ".join(sorted({t.v for t in tags if t.k in ("name:en", "name:ms", "name:zh", "alt_name",
                                                                "old_name", "short_name", "brand", "operator")
                                 and t.v and t.v != name}))
        place = tags.get("place")
        if name and place in PLACE:
            self.rows.append((name, extra, PLACE[place], tags.get("is_in", ""), lat, lon))
            return
        kind = label(tags)
        st = tags.get("addr:street")
        if name and kind and kind != "Yes":
            detail = ", ".join(x for x in (st, tags.get("addr:city")) if x)
            self.rows.append((name, extra, kind, detail, lat, lon))
            self.note_arrival(st, pts or [(lat, lon)], entrance)
            return
        hn = tags.get("addr:housenumber")
        if hn and st:
            self.rows.append((f"{hn} {st}", tags.get("addr:postcode", ""), "Address",
                              ", ".join(x for x in (tags.get("addr:postcode"), tags.get("addr:city")) if x), lat, lon))
            self.note_arrival(st, pts or [(lat, lon)], entrance)

    def note_arrival(self, street, pts, entrance):
        """Remembers what the last row's arrival point can be worked out from (streets come later, in pass 2)."""
        key = norm_street(street) if street else None
        if entrance or key:
            self.arrive[len(self.rows) - 1] = (entrance, key, pts if key and not entrance else None)

    def node(self, n):
        if len(n.tags) and n.location.valid():
            e = n.tags.get("entrance")
            if e and e in ENTRANCE_RANK:
                self.entrances[n.id] = (ENTRANCE_RANK[e], n.location.lat, n.location.lon)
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
        # Nodes come before ways in a .pbf, so the outline's entrances are known by now.
        ents = sorted(self.entrances[nd.ref] for nd in w.nodes if nd.ref in self.entrances)
        self.add(tags, lat, lon, pts, (ents[0][1], ents[0][2]) if ents else None)


class StreetShapes(osmium.SimpleHandler):
    """Pass 2: the shapes of only the streets named in addresses, in ~1 km grid cells per name."""
    CELL = 0.01

    def __init__(self, wanted):
        super().__init__()
        self.wanted = wanted
        self.segs = {}          # (name key, cell y, cell x) -> list of ((lat, lon), (lat, lon))

    def way(self, w):
        name = w.tags.get("name")
        if not name or w.tags.get("highway") not in HIGHWAY_OK:
            return
        key = norm_street(name)
        if key not in self.wanted:
            return
        try:
            pts = [(nd.location.lat, nd.location.lon) for nd in w.nodes if nd.location.valid()]
        except osmium.InvalidLocationError:
            return
        for a, b in zip(pts, pts[1:]):
            cells = {(int(a[0] / self.CELL), int(a[1] / self.CELL)), (int(b[0] / self.CELL), int(b[1] / self.CELL))}
            for cy, cx in cells:
                self.segs.setdefault((key, cy, cx), []).append((a, b))

    def nearest(self, key, pts):
        """The point on street [key] nearest any of [pts] (a building's outline), and how far, in metres."""
        best, best_d = None, 1e18
        cos = math.cos(math.radians(pts[0][0]))
        cells = {(int(p[0] / self.CELL) + dy, int(p[1] / self.CELL) + dx) for p in pts for dy in (-1, 0, 1) for dx in (-1, 0, 1)}
        for cy, cx in cells:
            for a, b in self.segs.get((key, cy, cx), ()):
                ax, ay = a[1] * cos, a[0]
                bx, by = b[1] * cos, b[0]
                vx, vy = bx - ax, by - ay
                ll = vx * vx + vy * vy
                for p in pts:
                    px, py = p[1] * cos, p[0]
                    t = 0.0 if ll == 0 else max(0.0, min(1.0, ((px - ax) * vx + (py - ay) * vy) / ll))
                    qx, qy = ax + t * vx, ay + t * vy
                    d = (px - qx) ** 2 + (py - qy) ** 2
                    if d < best_d:
                        best, best_d = (qy, qx / cos), d
        return best, math.sqrt(best_d) * 111320 if best else None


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


def arrivals(src, c):
    """Row index -> (lat, lon) to ride to, from entrances and address streets."""
    out = {i: e for i, (e, _, _) in c.arrive.items() if e}
    wanted = {k for e, k, _ in c.arrive.values() if k and not e}
    shapes = StreetShapes(wanted)
    shapes.apply_file(src, locations=True)
    near = far = 0
    for i, (e, key, pts) in c.arrive.items():
        if e or not key:
            continue
        p, d = shapes.nearest(key, pts)
        if p and d <= ARRIVE_M:
            out[i] = p; near += 1
        else:
            far += 1
    print(f"arrival points: {len(out) - near} entrances, {near} address streets ({far} streets not found nearby)")
    return out


def main(src, dst):
    c = Collector()
    c.apply_file(src, locations=True)
    arrive = arrivals(src, c)
    for name, pts in c.streets.items():
        for lat, lon in cluster(pts):
            c.rows.append((name, "", "Street", "", lat, lon))
    add_areas(c.rows)
    db = sqlite3.connect(dst)
    db.executescript("""
        DROP TABLE IF EXISTS place; DROP TABLE IF EXISTS place_text;
        CREATE TABLE place (id INTEGER PRIMARY KEY, kind TEXT, detail TEXT, lat REAL, lon REAL, alat REAL, alon REAL);
        CREATE VIRTUAL TABLE place_text USING fts4 (name, extra);  -- default tokenizer: every Android has it
    """)
    for i, (name, extra, kind, detail, lat, lon) in enumerate(c.rows, 1):
        a = arrive.get(i - 1)
        db.execute("INSERT INTO place VALUES (?,?,?,?,?,?,?)", (i, kind, detail, round(lat, 6), round(lon, 6),
                                                                round(a[0], 6) if a else None, round(a[1], 6) if a else None))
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
