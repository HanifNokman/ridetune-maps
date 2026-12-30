"""Makes the routing-only copy of an OpenStreetMap extract: same data, with motorcycle lanes re-tagged for Ridetune.

    python routing_tags.py malaysia.osm.pbf routing.osm.pbf [lanes.json]

Malaysia's motorcycle lanes (the Federal Highway's Lorong Motosikal and others) are mapped as separate one-way roads,
usually highway=service (some highway=path) with motorcycle=designated and cars banned. The rider would rather not use
them (busy with city riders), except at a toll plaza, where the short motorcycle lane around the booths is the free way
through. So:

  * a motorcycle lane that passes within TOLL_M of a toll booth and is at most BYPASS_MAX_M long is a toll bypass: it
    becomes highway=tertiary, an ordinary road, so the route takes it instead of riding through the booths;
  * any other motorcycle lane gets surface=gravel, which Valhalla's motorcycle costing strongly avoids, so a route uses
    one only where there is no sensible other way. (Tested: highway=track instead made no difference.)

Roads closed to motorcycles (motorcycle=no) stay closed: where the main carriageway is, the route takes another legal
road rather than the lane, and only falls back to the lane when nothing else gets there.

No maxspeed is added: the app shows the routing data's speed limits to the rider. Only the routing tiles are built from
this copy; search and the map's look come from the original data. The optional lanes.json lists the way ids of each
kind, for checking routes.
"""
import json
import math
import sys

import osmium

LANE_HIGHWAYS = {"service", "path"}           # some lanes (Penang Bridge, Guthrie Corridor) are mapped as paths
NOT_LANES = {"parking_aisle", "driveway", "alley", "drive-through"}  # motorcycle parking and the like
CARS_BANNED = ("motor_vehicle", "motorcar", "vehicle", "access")
TOLL_M = 300          # a toll bypass passes this close to a booth
BYPASS_MAX_M = 2000   # and is no longer than this (a lane along a whole highway is not a bypass)


def cars_banned(tags) -> bool:
    return tags.get("motorcycle") == "designated" and any(tags.get(k) == "no" for k in CARS_BANNED)


def is_motorcycle_lane(tags) -> bool:
    """A motorcycle-only, one-way road: how a lane beside a main road is mapped. Two-way motorcycle-only paths are
    mostly short village lanes and stay as they are."""
    return (tags.get("highway") in LANE_HIGHWAYS and cars_banned(tags) and tags.get("oneway") == "yes"
            and tags.get("service") not in NOT_LANES)


def is_bypass_candidate(tags) -> bool:
    """Toll bypasses are sometimes two-way or mapped without oneway; the toll booth nearby is what identifies them."""
    return tags.get("highway") in LANE_HIGHWAYS | {"track", "unclassified"} and cars_banned(tags) \
        and tags.get("service") not in NOT_LANES


def metres(a, b) -> float:
    k = math.cos(math.radians((a[0] + b[0]) / 2))
    return 111_320 * math.hypot(a[0] - b[0], (a[1] - b[1]) * k)


class Booths:
    """Toll booths on a ~1 km grid, for 'is this point near a booth?'."""
    CELL = 0.01

    def __init__(self):
        self.cells: dict[tuple[int, int], list[tuple[float, float]]] = {}

    def add(self, lat, lon):
        self.cells.setdefault((int(lat / self.CELL), int(lon / self.CELL)), []).append((lat, lon))

    def near(self, lat, lon, m) -> bool:
        ci, cj = int(lat / self.CELL), int(lon / self.CELL)
        return any(metres((lat, lon), b) <= m
                   for di in (-1, 0, 1) for dj in (-1, 0, 1) for b in self.cells.get((ci + di, cj + dj), ()))


def classify(src: str) -> tuple[set[int], set[int]]:
    """Way ids of toll bypasses and of lanes to avoid."""
    booths, bypass, avoid = Booths(), set(), set()
    for o in osmium.FileProcessor(src).with_locations():
        if o.is_node():
            if o.tags.get("barrier") == "toll_booth":
                booths.add(o.location.lat, o.location.lon)
        elif o.is_way() and "motorcycle" in o.tags:
            lane, candidate = is_motorcycle_lane(o.tags), is_bypass_candidate(o.tags)
            if not (lane or candidate):
                continue
            pts = [(n.location.lat, n.location.lon) for n in o.nodes if n.location.valid()]
            length = sum(metres(a, b) for a, b in zip(pts, pts[1:]))
            if candidate and length <= BYPASS_MAX_M and any(booths.near(la, lo, TOLL_M) for la, lo in pts):
                bypass.add(o.id)
            elif lane:
                avoid.add(o.id)
    return bypass, avoid


def main(src: str, dst: str, report: str | None = None) -> None:
    bypass, avoid = classify(src)
    with osmium.SimpleWriter(dst, overwrite=True) as out:
        for o in osmium.FileProcessor(src):
            if o.is_way() and (o.id in bypass or o.id in avoid):
                tags = {t.k: t.v for t in o.tags if t.k != "service"}
                if o.id in bypass:
                    tags["highway"] = "tertiary"
                else:
                    tags["surface"] = "gravel"   # the motorcycle costing's rough-surface penalty keeps routes off it
                out.add(o.replace(tags=tags))
            else:
                out.add(o)
    if report:
        with open(report, "w") as f:
            json.dump({"bypass": sorted(bypass), "avoid": sorted(avoid)}, f)
    print(f"motorcycle lanes: {len(bypass)} toll bypasses as roads, {len(avoid)} avoided")


if __name__ == "__main__":
    main(*sys.argv[1:4])
