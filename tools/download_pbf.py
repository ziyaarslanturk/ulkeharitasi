import os
import sys
import yaml
import urllib.request
import hashlib
import time

def get_md5(url, headers):
    try:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req) as response:
            return response.read().decode('utf-8').strip().split()[0]
    except Exception as e:
        print(f"Failed to get md5 from {url}: {e}")
        return None

def download_file(url, out_path, expected_md5, headers):
    print(f"Downloading {url} to {out_path}...")
    req = urllib.request.Request(url, headers=headers)
    retries = 3
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(req) as response, open(out_path, 'wb') as out_file:
                chunk_size = 8192
                while True:
                    chunk = response.read(chunk_size)
                    if not chunk:
                        break
                    out_file.write(chunk)
            
            # verify md5
            with open(out_path, 'rb') as f:
                file_hash = hashlib.md5()
                while chunk := f.read(8192):
                    file_hash.update(chunk)
            
            if file_hash.hexdigest() == expected_md5:
                print("Download successful and verified.")
                return True
            else:
                print(f"MD5 mismatch! Expected {expected_md5}, got {file_hash.hexdigest()}")
        except Exception as e:
            print(f"Download failed on attempt {attempt+1}: {e}")
        
        if attempt < retries - 1:
            print("Waiting 60 seconds before retry...")
            time.sleep(60)
            
    return False

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python download_pbf.py <country_code>")
        sys.exit(1)
        
    code = sys.argv[1]
    
    with open('tools/config.yaml', 'r') as f:
        config = yaml.safe_load(f)
        
    if code not in config['countries']:
        print(f"Country {code} not found in config.")
        sys.exit(1)
        
    region = config['countries'][code]
    base_url = f"https://download.geofabrik.de/{region}"
    pbf_url = f"{base_url}-latest.osm.pbf"
    md5_url = f"{base_url}-latest.osm.pbf.md5"
    
    headers = {'User-Agent': 'TrailoPRO-OfflineMaps/1.0 (ziyaarslanturk@gmail.com)'}
    
    expected_md5 = get_md5(md5_url, headers)
    if not expected_md5:
        sys.exit(1)
        
    os.makedirs('work', exist_ok=True)
    out_path = f"work/{code}.osm.pbf"
    
    if not download_file(pbf_url, out_path, expected_md5, headers):
        sys.exit(1)
