#!/bin/sh
# Builds Ridetune's offline routing tiles (valhalla_tiles.tar) from an OpenStreetMap extract.
# Usage: build_routing.sh <dir containing malaysia.osm.pbf>   (runs Valhalla 3.9.2 in Docker; the app's engine matches)
# The tiles are built on the container's own disk (thousands of small files on a shared folder broke on Windows);
# only the finished tar is copied out.
set -e
DIR=$(cd "$1" && pwd)
docker run --rm --user root -v "$DIR":/data ghcr.io/valhalla/valhalla:3.9.2 sh -c '
  set -e
  mkdir -p /build && cp /data/malaysia.osm.pbf /build/ && cd /build
  valhalla_build_config --mjolnir-tile-dir /build/tiles --mjolnir-tile-extract /build/valhalla_tiles.tar \
    --mjolnir-admin /build/admins.sqlite > valhalla.json
  valhalla_build_admins -c valhalla.json malaysia.osm.pbf > admins.log 2>&1   # country rules: drive on the left
  valhalla_build_tiles -c valhalla.json malaysia.osm.pbf > tiles.log 2>&1 || { tail -30 tiles.log; exit 1; }
  valhalla_build_extract -c valhalla.json -v
  cp valhalla_tiles.tar /data/
'
ls -l "$DIR/valhalla_tiles.tar"
