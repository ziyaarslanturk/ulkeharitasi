#!/usr/bin/env python3
import json, os, hashlib, datetime

catalog = {
    "version": 1,
    "last_updated": datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
    "packages": []
}

pkg = {
    "id": "TR-34",
    "name": {"tr": "Istanbul", "en": "Istanbul", "de": "Istanbul", "ru": "Стамбул", "ar": "إسطنبول"},
    "bbox": [27.97, 40.80, 29.95, 41.57],
    "minzoom": 0,
    "maxzoom": 14,
    "size_bytes": 15000000,
    "sha256": "dummy_hash_here",
    "url": "https://github.com/ziyaarslanturk/ulkeharitasi/releases/download/maps-tr-v1/TR-34.mbtiles",
    "version": 1,
    "license": "ODbL"
}
catalog["packages"].append(pkg)

with open('../maps.json', 'w') as f:
    json.dump(catalog, f, indent=2)
print("Updated maps.json")
