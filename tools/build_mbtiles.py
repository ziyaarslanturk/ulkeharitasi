import os
import sys
import yaml
import subprocess

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python build_mbtiles.py <country_code>")
        sys.exit(1)
        
    code = sys.argv[1]
    
    with open('tools/config.yaml', 'r') as f:
        config = yaml.safe_load(f)
        
    # YAML inputlarından gelirse onları al, yoksa config.yaml'dakini kullan
    minzoom = os.environ.get('MIN_ZOOM') or config['zoom']['min']
    maxzoom = os.environ.get('MAX_ZOOM') or config['zoom']['max']
    
    pbf_path = f"work/{code}.osm.pbf"
    mbtiles_path = f"work/{code}.mbtiles"
    
    if not os.path.exists(pbf_path):
        print(f"File {pbf_path} not found.")
        sys.exit(1)
        
    # Download planetiler if not exists
    if not os.path.exists("planetiler.jar"):
        print("Downloading Planetiler...")
        urllib_req = "wget -q https://github.com/onthegomap/planetiler/releases/latest/download/planetiler.jar"
        subprocess.run(urllib_req, shell=True, check=True)

    # GitHub Actions (7GB RAM) için güvenli bellek ve disk ayarları
    cmd = [
        "java", "-Xmx5g", "-jar", "planetiler.jar",
        f"--osm-path={pbf_path}",
        f"--output={mbtiles_path}",
        "--force",
        "--nodemap-type=sortedtable",
        "--nodemap-storage=mmap",
        f"--minzoom={minzoom}",
        f"--maxzoom={maxzoom}"
    ]
    
    print(f"Running planetiler: {' '.join(cmd)}")
    try:
        subprocess.run(cmd, check=True)
    except subprocess.CalledProcessError as e:
        print(f"Planetiler failed with exit code {e.returncode}")
        sys.exit(1)
    
    # Check size
    size_mb = os.path.getsize(mbtiles_path) / (1024 * 1024)
    print(f"Output size: {size_mb:.2f} MB")
    if size_mb > config['file_size_limit_mb']:
        print(f"WARNING: File size exceeds limit ({config['file_size_limit_mb']} MB)")
