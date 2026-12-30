"""Writes manifest.json for the app's updater: every file in <out dir> with its size and SHA-256.

Usage: python make_manifest.py <out dir> <map date YYYY-MM-DD>
"""
import hashlib, json, os, sys

out, date = sys.argv[1], sys.argv[2]
files = []
for name in sorted(os.listdir(out)):
    path = os.path.join(out, name)
    if name == "manifest.json" or not os.path.isfile(path):
        continue
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    files.append({"name": name, "size": os.path.getsize(path), "sha256": h.hexdigest()})
manifest = {"name": "Malaysia", "date": date, "source": "OpenStreetMap (Protomaps, Geofabrik), Overture Maps", "files": files}
with open(os.path.join(out, "manifest.json"), "w") as f:
    json.dump(manifest, f, indent=1)
print(json.dumps(manifest, indent=1))
