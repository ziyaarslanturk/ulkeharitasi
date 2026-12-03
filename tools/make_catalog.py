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
    
    # Mevcut maps.json dosyasını güvenli şekilde yükle
    catalog = []
    if os.path.exists('maps.json'):
        with open('maps.json', 'r', encoding='utf-8') as f:
            try:
                loaded = json.load(f)
                if isinstance(loaded, list):
                    catalog = [item for item in loaded if isinstance(item, dict)]
                elif isinstance(loaded, dict) and isinstance(loaded.get('maps'), list):
                    catalog = [item for item in loaded['maps'] if isinstance(item, dict)]
            except Exception as e:
                print(f"Warning: Could not parse existing maps.json ({e}), creating new list.")
                catalog = []
                
    entry = {
        "id": code,
        "name": names.get(code, {'tr': code, 'en': code}),
        "bbox": [-180, -90, 180, 90],
        "minzoom": 0,
        "maxzoom": 14,
        "size": size,
        "sha256": sha256,
        "url": f"https://github.com/ziyaarslanturk/ulkeharitasi/releases/download/maps-{code.lower()}-v1/{code}.mbtiles",
        "version": version,
        "license": "© OpenStreetMap contributors (ODbL), © OpenMapTiles"
    }
    
    found = False
    for i, e in enumerate(catalog):
        if e.get('id') == code:
            catalog[i] = entry
            found = True
            break
            
    if not found:
        catalog.append(entry)
        
    with open('maps.json', 'w', encoding='utf-8') as f:
        json.dump(catalog, f, ensure_ascii=False, indent=2)
        
    print(f"Updated maps.json for {code}")
