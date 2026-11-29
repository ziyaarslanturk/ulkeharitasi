import os
import sys
import subprocess

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python upload_release.py <country_code>")
        sys.exit(1)
        
    code = sys.argv[1]
    mbtiles_path = f"work/{code}.mbtiles"
    
    if not os.path.exists(mbtiles_path):
        print(f"File {mbtiles_path} not found.")
        sys.exit(1)
        
    # The release tag will be based on continent or just country to avoid 1000 file limit.
    # We will use maps-<country>-v1 for simplicity and robustness.
    tag = f"maps-{code.lower()}-v1"
    
    # Check if release exists
    print(f"Checking if release {tag} exists...")
    res = subprocess.run(["gh", "release", "view", tag], capture_output=True)
    if res.returncode != 0:
        # Create release
        print(f"Creating release {tag}...")
        subprocess.run(["gh", "release", "create", tag, "--title", f"Map Pack {code}", "--notes", f"Offline map for {code}"], check=True)
        
    # Upload file
    print(f"Uploading {mbtiles_path} to {tag}...")
    subprocess.run(["gh", "release", "upload", tag, mbtiles_path, "--clobber"], check=True)
    print("Upload complete.")
