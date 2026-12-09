"""maps.json üretimi (uygulamanın MapPackCatalog.parse biçimi + ek alanlar)."""
import json
import os

from .util import log


def build_catalog(state, cfg, pub, order):
    entries = []
    seen = set()
    for cc in list(order) + sorted(set(state.d["countries"]) - set(order)):
        cs = state.d["countries"].get(cc)
        if not cs:
            continue
        for pid, p in sorted(cs["parts"].items()):
            if not p.get("sha256") or not p.get("asset") or pid in seen:
                continue
            seen.add(pid)
            entries.append({
                "id": pid,
                "name": p["name"],
                "country": cc,
                "bbox": p.get("bounds"),
                "minzoom": p.get("minzoom", cfg.zmin),
                "maxzoom": p["maxzoom"],
                "size": p["size"],
                "sha256": p["sha256"],
                "url": pub.asset_url(f"maps-{cc}", p["asset"]),
                "version": p["version"],
                "license": cfg["license"],
            })
    return entries


def write_catalog(path, entries):
    """Her kayıt tek satır: git farkları küçük kalır. Değişmediyse False döner."""
    text = "[\n" + ",\n".join(json.dumps(e, ensure_ascii=False, separators=(",", ":")) for e in entries) + "\n]\n"
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            if f.read() == text:
                return False
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)
    log.info("maps.json güncellendi: %d paket", len(entries))
    return True
