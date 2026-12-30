"""Makes the routing-only copy of an OpenStreetMap extract: same data, with motorcycle lanes treated as real roads.

    python routing_tags.py malaysia.osm.pbf routing.osm.pbf

Malaysia's motorcycle lanes (the Federal Highway's Lorong Motosikal and others) are mapped as separate one-way roads,
usually highway=service (some highway=path) with motorcycle=designated and motor_vehicle=no. Valhalla takes a service
road for a car park aisle or a petrol station lane: it guesses a crawling speed and may add a service-road penalty, so
a lane looks much slower than it is, ETAs along it run long, and where the main road allows motorcycles the lane is
never chosen.

Here such a lane becomes highway=tertiary, which Valhalla gives an ordinary road speed. Nothing else changes: access
(motorcycles only), oneway and names stay as mapped. No maxspeed is added, since the app shows the routing data's
speed limits to the rider and a lane has no posted limit to invent. Only the routing tiles are built from this copy;
search and the map's look come from the original data.
"""
import sys

import osmium

LANE_HIGHWAYS = {"service", "path"}           # some lanes (Penang Bridge, Guthrie Corridor) are mapped as paths
NOT_LANES = {"parking_aisle", "driveway", "alley", "drive-through"}  # motorcycle parking and the like
CARS_BANNED = ("motor_vehicle", "motorcar", "vehicle", "access")


def is_motorcycle_lane(tags) -> bool:
    """A motorcycle-only, one-way road: how a lane beside a main road is mapped. Two-way motorcycle-only paths are
    mostly short village lanes and stay as they are."""
    return (tags.get("highway") in LANE_HIGHWAYS and tags.get("motorcycle") == "designated"
            and tags.get("oneway") == "yes" and tags.get("service") not in NOT_LANES
            and any(tags.get(k) == "no" for k in CARS_BANNED))


def main(src: str, dst: str) -> None:
    changed = 0
    with osmium.SimpleWriter(dst, overwrite=True) as out:
        for o in osmium.FileProcessor(src):
            if o.is_way() and is_motorcycle_lane(o.tags):
                tags = {t.k: t.v for t in o.tags if t.k != "service"}
                tags["highway"] = "tertiary"
                out.add(o.replace(tags=tags))
                changed += 1
            else:
                out.add(o)
    print(f"motorcycle lanes as roads: {changed} ways")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
