import os
import sys
import socket
import yaml
import urllib.request
import hashlib
import time

# --- IPv6'yi devre disi birak, sadece IPv4 kullan (GitHub runner Errno 101 fix) ---
_orig_getaddrinfo = socket.getaddrinfo


def _ipv4_only(host, port, family=0, type=0, proto=0, flags=0):
    return _orig_getaddrinfo(host, port, socket.AF_INET, type, proto, flags)


socket.getaddrinfo = _ipv4_only

TIMEOUT = 60
MD5_RETRIES = 5
DOWNLOAD_RETRIES = 5


def get_md5(url, headers):
    for attempt in range(1, MD5_RETRIES + 1):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=TIMEOUT) as response:
                return response.read().decode('utf-8').strip().split()[0]
        except Exception as e:
            print(f"Failed to get md5 from {url} (attempt {attempt}/{MD5_RETRIES}): {e}")
            if attempt < MD5_RETRIES:
                wait = 10 * attempt
                print(f"Waiting {wait} seconds before retry...")
                time.sleep(wait)
    return None


def download_file(url, out_path, expected_md5, headers):
    print(f"Downloading {url} to {out_path}...")
    tmp_path = out_path + ".part"

    for attempt in range(1, DOWNLOAD_RETRIES + 1):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=TIMEOUT) as response, open(tmp_path, 'wb') as out_file:
                total = int(response.headers.get('Content-Length') or 0)
                done = 0
                chunk_size = 1024 * 1024
                while True:
                    chunk = response.read(chunk_size)
                    if not chunk:
                        break
                    out_file.write(chunk)
                    done += len(chunk)

            if total and done != total:
                raise IOError(f"Incomplete download: {done} / {total} bytes")

            # verify md5
            file_hash = hashlib.md5()
            with open(tmp_path, 'rb') as f:
                while chunk := f.read(1024 * 1024):
                    file_hash.update(chunk)

            if file_hash.hexdigest() == expected_md5:
                os.replace(tmp_path, out_path)
                print("Download successful and verified.")
                return True
            else:
                print(f"MD5 mismatch! Expected {expected_md5}, got {file_hash.hexdigest()}")
        except Exception as e:
            print(f"Download failed on attempt {attempt}/{DOWNLOAD_RETRIES}: {e}")

        if os.path.exists(tmp_path):
            os.remove(tmp_path)

        if attempt < DOWNLOAD_RETRIES:
            wait = 30 * attempt
            print(f"Waiting {wait} seconds before retry...")
            time.sleep(wait)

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
