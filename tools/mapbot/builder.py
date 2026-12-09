"""PBF -> mbtiles (OpenMapTiles şeması, Planetiler). İl/ızgara kesimleri osmium ile tek geçişte yapılır."""
import json
import os
import resource
import shutil
import sqlite3
import subprocess
from dataclasses import dataclass

from .util import log, rm, sha256_file


class BuildError(Exception):
    pass


@dataclass
class BuildResult:
    path: str
    size: int
    sha256: str
    minzoom: int
    maxzoom: int
    bounds: list


def validate_mbtiles(path):
    """Geçerli bir mbtiles mi? (minzoom, maxzoom) döner."""
    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            n = con.execute("SELECT count(*) FROM tiles").fetchone()[0]
            if n <= 0:
                raise BuildError("mbtiles boş")
            lo, hi = con.execute("SELECT min(zoom_level), max(zoom_level) FROM tiles").fetchone()
            return int(lo), int(hi)
        finally:
            con.close()
    except sqlite3.Error as e:
        raise BuildError(f"mbtiles okunamadı: {e}")


def _mem_avail():
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemAvailable"):
                    return f"{int(line.split()[1]) / 1048576:.1f} GB"
    except OSError:
        pass
    return "?"


class Builder:
    def __init__(self, cfg, work, jar=None, runner=None):
        self.cfg = cfg
        self.work = work
        self.jar = jar or os.environ.get("PLANETILER_JAR") or os.path.join(work, "planetiler.jar")
        self.pt_dir = os.path.join(work, "planetiler")  # data/sources burada önbelleğe alınır
        self._run = runner or self._subprocess
        self.have_osmium = shutil.which("osmium") is not None

    # ----- yardımcı -----
    def _subprocess(self, cmd, cwd=None, timeout=None):
        log.info("$ %s", " ".join(cmd))
        pre = None
        if cmd[0] == "osmium":  # bellek tavanı: runner'ı çökertmek yerine osmium hata versin
            cap = int(float(self.cfg["limits"].get("osmium_mem_gb", 4)) * 1024 ** 3)
            pre = lambda: resource.setrlimit(resource.RLIMIT_AS, (cap, cap))  # noqa: E731
        try:
            p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout, preexec_fn=pre)
        except subprocess.TimeoutExpired:
            raise BuildError(f"zaman aşımı: {cmd[0]}")
        except FileNotFoundError:
            raise BuildError(f"komut bulunamadı: {cmd[0]}")
        if p.returncode != 0:
            tail = "\n".join((p.stdout + "\n" + p.stderr).strip().splitlines()[-15:])
            raise BuildError(f"{cmd[0]} hata kodu {p.returncode}:\n{tail}")
        return p

    def preflight(self):
        """Uzun işlere başlamadan Java/Planetiler uyumunu denetler (ör. 'Java 25 gerekli')."""
        if not os.path.exists(self.jar):
            raise BuildError(f"planetiler.jar bulunamadı: {self.jar}")
        try:
            self._run(["java", "-jar", self.jar, "--help"], cwd=self.work, timeout=180)
        except BuildError as e:
            msg = str(e)
            if "Java" in msg and ("newer" in msg or "requires" in msg or "UnsupportedClassVersion" in msg):
                raise BuildError("Java sürümü Planetiler için yetersiz: " + msg.replace("\n", " ")[:300])
            log.warning("planetiler ön kontrol uyarısı: %s", msg.splitlines()[0] if msg else "?")

    # ----- kesim -----
    def clip(self, src_pbf, parts):
        """{part_id: pbf_yolu}. osmium yoksa {} (Planetiler --bounds ile kendisi süzer)."""
        todo = [p for p in parts if p.clip]
        if not todo or not self.have_osmium:
            return {}
        log.info("kesim: %s (bellek boş: %s)", ",".join(p.id for p in todo), _mem_avail())
        out_dir = os.path.join(self.work, "clips")
        shutil.rmtree(out_dir, ignore_errors=True)
        os.makedirs(out_dir)
        conf = {"directory": out_dir, "extracts": [
            {"output": f"{p.id}.osm.pbf", "output_format": "pbf", "bbox": list(p.clip)} for p in todo]}
        cfg_path = os.path.join(self.work, "clips.json")
        with open(cfg_path, "w") as f:
            json.dump(conf, f)
        self._run(["osmium", "extract", "--overwrite", "-s", "complete_ways", "-c", cfg_path, src_pbf],
                  timeout=3 * 3600)
        res = {}
        for p in todo:
            fp = os.path.join(out_dir, f"{p.id}.osm.pbf")
            if os.path.exists(fp):
                res[p.id] = fp
        return res

    # ----- derleme -----
    def build(self, part, src_pbf, bounds, maxzoom, out_path):
        if not bounds or len(bounds) != 4 or (bounds[2] - bounds[0]) >= 359 or (bounds[3] - bounds[1]) >= 169:
            raise BuildError(f"{part.id}: güvenli sınır kutusu yok ({bounds}); tüm dünya üretilmez")
        if not os.path.exists(self.jar):
            raise BuildError(f"planetiler.jar bulunamadı: {self.jar}")
        os.makedirs(os.path.join(self.pt_dir, "data", "sources"), exist_ok=True)
        tmp = os.path.join(self.pt_dir, "data", "tmp")
        shutil.rmtree(tmp, ignore_errors=True)
        rm(out_path)
        heap = int(self.cfg["planetiler"]["heap_gb"])
        cmd = [
            "java", f"-Xmx{heap}g", "-jar", self.jar,
            f"--osm-path={src_pbf}", f"--output={out_path}", "--force",
            "--download", "--download-threads=1",
            f"--minzoom={self.cfg.zmin}", f"--maxzoom={maxzoom}",
            "--bounds=" + ",".join(f"{b:.5f}" for b in bounds),
        ]
        try:
            self._run(cmd, cwd=self.pt_dir, timeout=int(self.cfg["planetiler"]["timeout_minutes"]) * 60)
            lo, hi = validate_mbtiles(out_path)
        except BuildError:
            rm(out_path)
            raise
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        size = os.path.getsize(out_path)
        return BuildResult(out_path, size, sha256_file(out_path), lo, hi, [round(b, 5) for b in bounds])
