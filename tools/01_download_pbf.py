#!/usr/bin/env python3
import os
import time
import requests
import yaml

with open('config.yaml', 'r') as f:
    config = yaml.safe_load(f)

headers = {
    'User-Agent': f"TrailoPRO-MapBuilder (Contact: {config['contact_email']})"
}

work_dir = "../work"
os.makedirs(work_dir, exist_ok=True)

for region in config['regions']:
    url = region['pbf_url']
    fname = os.path.join(work_dir, url.split('/')[-1])
    
    print(f"Downloading {url} to {fname}...")
    headers_req = headers.copy()
    
    if os.path.exists(fname):
        file_size = os.path.getsize(fname)
        headers_req['Range'] = f"bytes={file_size}-"
    else:
        file_size = 0

    response = requests.get(url, headers=headers_req, stream=True)
    if response.status_code in [200, 206]:
        mode = 'ab' if response.status_code == 206 else 'wb'
        with open(fname, mode) as out_file:
            for chunk in response.iter_content(chunk_size=1024*1024):
                if chunk:
                    out_file.write(chunk)
        print(f"Download complete: {fname}")
        time.sleep(30) # Delay to respect Geofabrik rate limits
    elif response.status_code == 416:
        print(f"File already fully downloaded: {fname}")
    else:
        print(f"Failed to download {url}: {response.status_code}")
