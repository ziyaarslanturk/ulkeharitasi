#!/bin/bash
# Runs the overv/openstreetmap-tile-server Docker image to render tiles locally.
PBF_FILE=$1
if [ -z "$PBF_FILE" ]; then
    echo "Usage: ./02_render.sh <path_to_pbf>"
    exit 1
fi

echo "Importing $PBF_FILE into local PostgreSQL via Docker..."
docker volume create osm-data
docker run \
    -v $(pwd)/$PBF_FILE:/data/region.osm.pbf \
    -v osm-data:/var/lib/postgresql/14/main \
    -e UPDATES=disabled \
    overv/openstreetmap-tile-server \
    import

echo "Starting tile server to generate tiles..."
docker run \
    -p 8080:80 \
    -v osm-data:/var/lib/postgresql/14/main \
    -d --name osm-render \
    overv/openstreetmap-tile-server \
    run

echo "Server is running at http://localhost:8080. You can now use a local script to pre-render the required tiles to disk."
