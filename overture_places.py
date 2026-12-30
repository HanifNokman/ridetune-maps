"""Adds Overture Maps places (shops, food, workshops, hotels... from Meta/Microsoft and others) that OpenStreetMap
doesn't have to the search database that build_search.py made.

    overturemaps download --bbox=99.6,0.85,119.3,7.4 -f geoparquet --type=place -o places.parquet
    python overture_places.py places.parquet search.db

Only places in Malaysia, that Overture is fairly sure of (confidence >= MIN_CONF), with a name in Latin letters
(so it can be typed), and not offices, companies or homes (nobody rides to "XYZ Sdn Bhd"'s head office by
searching it, and Overture often mislabels condos). A place is skipped when the database already has one with
a similar name close by, so OpenStreetMap's (with its entrance and address street) wins.
Petrol stations matter most (the app's "nearest petrol" button), so one is skipped when OpenStreetMap already
has any petrol station within PETROL_M: Overture often names the same station differently.

Data © Overture Maps Foundation (CDLA-Permissive-2.0); the app credits it.
"""
import collections
import math
import re
import sqlite3
import sys

import duckdb

MIN_CONF = 0.8
NEAR = 2              # same-name check: this many ~110 m grid cells around the place
PETROL_M = 300
MAX_NAME = 60         # longer names are mostly adverts ("X | Cocktails, Beers, Western and Malaysian |")
LATIN = re.compile(r"[A-Za-z]{2}")
# Offices, companies, homes: what you don't ride to by searching its name.
SKIP = re.compile(r"office|b2b|corporate|business|professional_service|manufactur|industrial|wholesale|real_estate|"
                  r"property|condominium|residential|apartment|housing|agency|agent|contractor|consultant|"
                  r"engineering|advertising|marketing|financial_service|insurance|legal|lawyer|attorney|law_firm|accountant|"
                  r"supplier|distributor|media_service|technical_service|telecommunications_service|utility_provider")
KEEP = {"government_office", "post_office"}   # JPJ, immigration, post: you do ride there
# Overture category -> the kind build_search.py gives the same thing, so both look alike in the app.
NICE = {
    "gas_station": "Petrol station", "restaurant": "Restaurant", "casual_eatery": "Restaurant",
    "fast_food_restaurant": "Fast food", "cafe": "Cafe", "coffee_shop": "Cafe", "bank": "Bank", "atm": "ATM",
    "hospital": "Hospital", "clinic": "Clinic", "pharmacy": "Pharmacy", "school": "School",
    "college_university": "University", "mosque": "Mosque", "muslim_place_of_worship": "Mosque",
    "police_department": "Police", "parking": "Parking", "shopping_mall": "Mall", "supermarket": "Supermarket",
    "grocery_store": "Supermarket", "convenience_store": "Convenience store", "hotel": "Hotel",
    "lodging": "Guest house", "automotive_service": "Workshop", "automotive_repair": "Workshop",
    "motorcycle_dealer": "Motorcycle shop", "motorcycle_repair": "Motorcycle shop", "vehicle_parts_store": "Parts shop",
    "park": "Park", "post_office": "Post office", "ev_charging_station": "Charging station",
    "dental_clinic": "Dentist", "place_of_learning": "School", "preschool": "Kindergarten",
    "food_truck_stand": "Food stall", "non_alcoholic_beverage_venue": "Drinks", "personal_or_beauty_service": "Salon",
    "fashion_and_apparel_store": "Shop", "historic_site": "Historic site", "elementary_school": "School",
    "high_school": "School", "hardware_home_and_garden_store": "Hardware", "wellness_service": "Spa",
    "food_and_beverage_store": "Food shop", "electronics_store": "Electronics", "auto_dealer": "Car dealer",
    "bar": "Bar", "lounge": "Bar", "museum": "Museum", "religious_organization": "Religious centre",
    "bank_or_credit_union": "Bank", "government_office": "Government office", "shopping": "Shop",
    "travel_service": "Travel agent", "pharmacy_and_drug_store": "Pharmacy", "sporting_goods_store": "Sports shop",
    "food_and_drink": "Food", "food_service": "Food", "vision_or_eye_care_clinic": "Optician",
    "education": "School", "specialty_school": "School", "campus_building": "University",
    "sport_or_fitness_facility": "Sports centre", "gym": "Gym", "fitness_studio": "Gym",
    "private_lodging": "Guest house", "health_care": "Clinic", "medical_service": "Clinic",
    "outpatient_care_facility": "Clinic", "specialized_medical_facility": "Clinic",
    "diagnostics_imaging_or_lab_service": "Medical lab", "event_or_party_service": "Event venue",
    "social_or_community_service": "Community centre", "community_center": "Community centre",
    "community_and_government": "Community centre", "civic_organization": "Community centre",
    "personal_care_and_beauty_store": "Beauty shop", "library": "Library", "home_service": "Home services",
    "flowers_and_gifts_store": "Gift shop", "laundry_service": "Laundry", "animal_or_pet_service": "Pet services",
    "animal_and_pet_store": "Pet shop", "beach": "Beach", "specialty_store": "Shop", "bridge": "Bridge",
    "movie_theater": "Cinema", "shipping_or_delivery_service": "Courier", "books_music_and_video_store": "Bookshop",
    "complementary_and_alternative_medicine": "Traditional medicine", "market": "Market", "art_gallery": "Gallery",
    "arts_crafts_and_hobby_store": "Hobby shop", "arts_and_entertainment": "Attraction", "river": "River",
    "dance_club": "Club", "music_venue": "Music venue", "theatre_venue": "Theatre", "swimming_pool": "Swimming pool",
    "family_service": "Family services", "second_hand_store": "Second-hand shop", "stadium_arena": "Stadium",
    "sport_or_recreation_club": "Sports club", "vehicle_dealer": "Vehicle dealer", "warehouse_club_store": "Supermarket",
    "department_store": "Department store", "monument": "Monument", "police_station": "Police",
    "physical_medicine_and_rehabilitation": "Physiotherapy", "playground": "Playground", "public_plaza": "Square",
    "senior_living_facility": "Care home", "musical_instrument_and_pro_audio_store": "Music shop",
    "arcade": "Arcade", "smoothie_juice_bar": "Drinks", "toys_and_games_store": "Toy shop",
    "amusement_park": "Theme park", "lighthouse": "Lighthouse", "beauty_salon": "Salon", "hair_salon": "Salon",
    "car_wash": "Car wash", "tire_shop": "Tyre shop", "bakery": "Bakery", "hawker_center": "Hawker centre",
    "train_station": "Station", "bus_station": "Bus station", "airport": "Airport", "mosque_or_surau": "Mosque",
    "waterfall": "Waterfall", "campground": "Campsite", "resort": "Resort", "motel": "Hotel", "hostel": "Guest house",
    "veterinarian": "Vet", "dentist": "Dentist", "optician": "Optician", "furniture_store": "Furniture shop",
    "mobile_phone_store": "Phone shop", "jewelry_store": "Jewellery", "pet_store": "Pet shop",
    "christian_place_of_worship": "Church", "buddhist_place_of_worship": "Temple", "hindu_place_of_worship": "Temple",
}


def norm(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def cell(lat, lon):
    return round(lat, 3), round(lon, 3)


def near_name(grid, n, lat, lon, r):
    """A similar name ("KFC" / "KFC Jalan Ipoh") in [grid] within [r] cells."""
    for dy in range(-r, r + 1):
        for dx in range(-r, r + 1):
            for o in grid.get((round(lat + dy / 1000, 3), round(lon + dx / 1000, 3)), ()):
                if o and (o in n or n in o):
                    return True
    return False


def main(pq, dst):
    con = duckdb.connect()
    rows = con.execute(f"""
        SELECT names.primary, basic_category, (bbox.ymin + bbox.ymax) / 2, (bbox.xmin + bbox.xmax) / 2
        FROM read_parquet('{pq}')
        WHERE addresses[1].country = 'MY' AND confidence >= {MIN_CONF}
          AND (operating_status IS NULL OR operating_status = 'open')""").fetchall()

    db = sqlite3.connect(dst)
    names, petrol, areas = collections.defaultdict(list), collections.defaultdict(list), collections.defaultdict(list)
    for n, kind, detail, lat, lon in db.execute(
            "SELECT t.name, p.kind, p.detail, p.lat, p.lon FROM place p JOIN place_text t ON t.docid = p.id "
            "WHERE p.kind NOT IN ('Street', 'Address')"):
        names[cell(lat, lon)].append(norm(n))
        if kind == "Petrol station":
            petrol[(int(lat * 100), int(lon * 100))].append((lat, lon))
        if kind in ("City", "Town", "Area", "Village"):
            areas[(int(lat / 0.05), int(lon / 0.05))].append((n, lat, lon, kind))

    def petrol_near(lat, lon):
        cy, cx = int(lat * 100), int(lon * 100)
        k = math.cos(math.radians(lat))
        return any(math.hypot(a - lat, (b - lon) * k) * 111320 < PETROL_M
                   for dy in (-1, 0, 1) for dx in (-1, 0, 1) for a, b in petrol.get((cy + dy, cx + dx), ()))

    def area(lat, lon):
        """The nearest town or area's name, as build_search.py gives its places ("Workshop · Kajang")."""
        gy, gx = int(lat / 0.05), int(lon / 0.05)
        best, best_d = "", 1e9
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                for pname, plat, plon, pkind in areas.get((gy + dy, gx + dx), ()):
                    d = (plat - lat) ** 2 + ((plon - lon) * math.cos(math.radians(lat))) ** 2
                    if pkind in ("City", "Town"):
                        d *= 0.5
                    if d < best_d:
                        best, best_d = pname, d
        return best

    dropped, kept = collections.Counter(), []
    seen = collections.defaultdict(list)
    for name, cat, lat, lon in rows:
        n = norm(name)
        if not name or not LATIN.search(name) or len(name) > MAX_NAME:
            dropped["name"] += 1
        elif not cat or (cat not in KEEP and SKIP.search(cat)):
            dropped["office/home/no category"] += 1
        elif near_name(names, n, lat, lon, NEAR) or (cat == "gas_station" and petrol_near(lat, lon)):
            dropped["already there"] += 1
        elif near_name(seen, n, lat, lon, 1):
            dropped["duplicate"] += 1
        else:
            seen[cell(lat, lon)].append(n)
            kind = NICE.get(cat) or cat.replace("_", " ").capitalize()
            kept.append((name.strip(), kind, area(lat, lon), round(lat, 6), round(lon, 6)))

    start = db.execute("SELECT COALESCE(MAX(id), 0) + 1 FROM place").fetchone()[0]
    for i, (name, kind, detail, lat, lon) in enumerate(kept, start):
        db.execute("INSERT INTO place VALUES (?,?,?,?,?,NULL,NULL)", (i, kind, detail, lat, lon))
        db.execute("INSERT INTO place_text (docid, name, extra) VALUES (?,?,'')", (i, name))
    db.execute("INSERT INTO place_text (place_text) VALUES ('optimize')")
    db.commit()
    db.execute("VACUUM")
    db.close()
    top = collections.Counter(k for _, k, _, _, _ in kept).most_common(8)
    print(f"Overture: {len(kept)} places added of {len(rows)} (dropped {dict(dropped)}); "
          + ", ".join(f"{k} {v}" for k, v in top))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
