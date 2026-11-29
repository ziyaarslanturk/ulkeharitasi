import os
import sys
import json
import hashlib
import time

def get_sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        while chunk := f.read(8192):
            h.update(chunk)
    return h.hexdigest()

names = {
    'TR': {'tr': 'Türkiye', 'en': 'Turkey', 'de': 'Türkei', 'ru': 'Турция', 'ar': 'تركيا'},
    'DE': {'tr': 'Almanya', 'en': 'Germany', 'de': 'Deutschland', 'ru': 'Германия', 'ar': 'ألمانيا'},
    'US': {'tr': 'ABD', 'en': 'USA', 'de': 'USA', 'ru': 'США', 'ar': 'الولايات المتحدة'},
    'RU': {'tr': 'Rusya', 'en': 'Russia', 'de': 'Russland', 'ru': 'Россия', 'ar': 'روسيا'}
}

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python make_catalog.py <country_code>")
        sys.exit(1)
        
    code = sys.argv[1]
    mbtiles_path = f"work/{code}.mbtiles"
    
    if not os.path.exists(mbtiles_path):
        print(f"File {mbtiles_path} not found.")
        sys.exit(1)
        
    size = os.path.getsize(mbtiles_path)
    sha256 = get_sha256(mbtiles_path)
    version = int(time.time())
    
    # Load existing maps.json if exists
    catalog = []
    if os.path.exists('maps.json'):
        with open('maps.json', 'r') as f:
            try:
                catalog = json.load(f)
            except:
                pass
                
    # Update or add
    found = False
    
    entry = {
        "id": code,
        "name": names.get(code, {'tr': code, 'en': code}),
        "bbox": [-180, -90, 180, 90], # We can extract this from mbtiles if needed, but planetiler bounds will cover the country.
        "minzoom": 0,
        "maxzoom": 14,
        "size": size,
        "sha256": sha256,
        "url": f"https://github.com/ziyaarslanturk/ulkeharitasi/releases/download/maps-{code.lower()}-v1/{code}.mbtiles",
        "version": version,
        "license": "© OpenStreetMap contributors (ODbL), © OpenMapTiles"
    }
    
    for i, e in enumerate(catalog):
        if e['id'] == code:
            catalog[i] = entry
            found = True
            break
            
    if not found:
        catalog.append(entry)
        
    with open('maps.json', 'w', encoding='utf-8') as f:
        json.dump(catalog, f, ensure_ascii=False, indent=2)
        
    print(f"Updated maps.json for {code}")
