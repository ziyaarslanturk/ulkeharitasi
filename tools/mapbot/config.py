import copy
import math
import os

import yaml

DEFAULTS = {
    "repo": "ziyaarslanturk/ulkeharitasi",
    "license": "© OpenStreetMap contributors (ODbL), © OpenMapTiles",
    "zoom": {"min": 0, "max": 14, "floor": 12, "size_ratio": {14: 1.2, 13: 0.65, 12: 0.35}},
    "limits": {
        "file_size_limit_mb": 1500,
        "part_target_mb": 1100,
        "max_pbf_mb": 1800,
        "max_total_gb": 150,
        "max_parts_per_country": 150,
        "disk_factor": 6,
        "clip_batch": 1,
        "osmium_mem_gb": 4,
    },
    "download": {
        "max_mbps": 24,
        "min_gap_seconds": 20,
        "head_gap_seconds": 1.5,
        "daily_cap_gb": 60,
        "retries": 5,
        "backoff_base_seconds": 10,
        "max_wait_seconds": 900,
        "force_ipv4": True,
        "user_agent": "ulkeharitasi-mapbot/1.0",
        "index_url": "https://download.geofabrik.de/index-v1-nogeom.json",
        "mirrors": [],
    },
    "schedule": {
        "run_minutes": 330,
        "recheck_days": 7,
        "min_rebuild_days": 45,
        "fail_backoff_hours": [1, 6, 24, 72],
        "commit_every_parts": 15,
    },
    "planetiler": {"heap_gb": 6, "timeout_minutes": 240},
    "countries": ["TR"],
    "country_options": {},
}

GITHUB_ASSET_HARD_LIMIT_MB = 1900  # 2 GiB altında kal


class ConfigError(Exception):
    pass


def _merge(base, over):
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


class Config:
    def __init__(self, data):
        self.d = _merge(DEFAULTS, data)
        env_repo = os.environ.get("GITHUB_REPOSITORY")
        if env_repo:
            self.d["repo"] = env_repo
        self.d["zoom"]["size_ratio"] = {int(k): float(v) for k, v in self.d["zoom"]["size_ratio"].items()}
        self.validate()

    @classmethod
    def load(cls, path):
        with open(path, "r", encoding="utf-8") as f:
            return cls(yaml.safe_load(f) or {})

    def validate(self):
        lim = self.d["limits"]
        if not (0 < lim["file_size_limit_mb"] <= GITHUB_ASSET_HARD_LIMIT_MB):
            raise ConfigError(f"file_size_limit_mb 1..{GITHUB_ASSET_HARD_LIMIT_MB} olmalı (GitHub dosya sınırı 2 GiB)")
        if lim["part_target_mb"] > lim["file_size_limit_mb"]:
            raise ConfigError("part_target_mb, file_size_limit_mb'den büyük olamaz")
        z = self.d["zoom"]
        if not (0 <= z["min"] <= z["floor"] <= z["max"] <= 15):
            raise ConfigError("zoom: 0 <= min <= floor <= max <= 15 olmalı")
        if self.d["download"]["max_mbps"] <= 0:
            raise ConfigError("download.max_mbps > 0 olmalı")
        cs = self.d["countries"]
        if not cs or not all(isinstance(c, str) and len(c) == 2 for c in cs):
            raise ConfigError("countries: iki harfli ülke kodları listesi olmalı")
        self.d["countries"] = [c.upper() for c in cs]

    def __getitem__(self, k):
        return self.d[k]

    @property
    def repo(self):
        return self.d["repo"]

    @property
    def countries(self):
        return self.d["countries"]

    @property
    def zmin(self):
        return self.d["zoom"]["min"]

    @property
    def zmax(self):
        return self.d["zoom"]["max"]

    @property
    def zfloor(self):
        return self.d["zoom"]["floor"]

    @property
    def limit_bytes(self):
        return int(self.d["limits"]["file_size_limit_mb"] * 1024 * 1024)

    @property
    def target_mb(self):
        return float(self.d["limits"]["part_target_mb"])

    @property
    def max_pbf_mb(self):
        return float(self.d["limits"]["max_pbf_mb"])

    @property
    def max_total_bytes(self):
        return int(self.d["limits"]["max_total_gb"] * 1024 ** 3)

    @property
    def bytes_per_sec(self):
        return self.d["download"]["max_mbps"] * 1_000_000 / 8

    def ratio(self, z):
        r = self.d["zoom"]["size_ratio"]
        if z in r:
            return r[z]
        lo = min(r)
        hi = max(r)
        if z > hi:
            return r[hi] * 1.8 ** (z - hi)
        return r[lo] * 0.55 ** (lo - z)

    def country_opt(self, cc):
        return (self.d.get("country_options") or {}).get(cc, {}) or {}

    def backoff_seconds(self, fails):
        arr = self.d["schedule"]["fail_backoff_hours"]
        return arr[min(max(fails, 1), len(arr)) - 1] * 3600

    def grid_dims(self, n, w, h):
        """n hücre için, bbox en/boy oranına uygun satır x sütun."""
        n = max(1, int(n))
        aspect = max(w, 0.01) / max(h, 0.01)
        cols = max(1, min(n, round(math.sqrt(n * aspect))))
        rows = math.ceil(n / cols)
        return rows, cols
