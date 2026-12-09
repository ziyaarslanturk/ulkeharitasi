"""Geofabrik dizini: ülke kodundan çıkarım (extract) bulma, alt bölgeler, indirme adayları."""
import json
import os
import time
from dataclasses import dataclass, field
from urllib.parse import urlparse

from .net import DownloadError
from .util import log


@dataclass
class Extract:
    id: str
    name: str
    parent: str
    codes1: list = field(default_factory=list)
    codes2: list = field(default_factory=list)
    pbf: str = ""


class Index:
    def __init__(self, extracts):
        self.by_id = {e.id: e for e in extracts}
        self._children = {}
        for e in extracts:
            if e.parent:
                self._children.setdefault(e.parent, []).append(e)

    @classmethod
    def from_json(cls, text):
        data = json.loads(text)
        out = []
        for f in data.get("features", []):
            p = f.get("properties", {})
            pbf = (p.get("urls") or {}).get("pbf")
            if not p.get("id") or not pbf:
                continue
            out.append(Extract(
                id=p["id"], name=p.get("name", p["id"]), parent=p.get("parent") or "",
                codes1=[c.upper() for c in p.get("iso3166-1:alpha2", [])],
                codes2=[c.upper() for c in p.get("iso3166-2", [])],
                pbf=pbf,
            ))
        if not out:
            raise ValueError("Geofabrik dizini boş")
        return cls(out)

    def get(self, ex_id):
        return self.by_id.get(ex_id)

    def children(self, ex_id):
        return sorted(self._children.get(ex_id, []), key=lambda e: e.id)

    def depth(self, e):
        d = 0
        seen = set()
        while e.parent and e.parent in self.by_id and e.id not in seen:
            seen.add(e.id)
            e = self.by_id[e.parent]
            d += 1
        return d

    def resolve_country(self, cc):
        """ISO kodunu taşıyan en sığ (en az ata) çıkarım."""
        cands = [e for e in self.by_id.values() if cc in e.codes1]
        if not cands:
            return None
        return sorted(cands, key=lambda e: (self.depth(e), len(e.name), e.id))[0]

    @staticmethod
    def rel_path(e):
        """https://download.geofabrik.de/asia/turkey-latest.osm.pbf -> asia/turkey"""
        path = urlparse(e.pbf).path.lstrip("/")
        for suf in ("-latest.osm.pbf", ".osm.pbf"):
            if path.endswith(suf):
                return path[: -len(suf)]
        return path

    def candidates(self, e, mirrors):
        """İndirme adayları: önce Geofabrik, sonra yedek aynalar."""
        urls = [e.pbf]
        rp = self.rel_path(e)
        for m in mirrors or []:
            try:
                urls.append(m.format(path=rp))
            except (KeyError, IndexError):
                log.warning("geçersiz ayna şablonu: %s", m)
        return urls


def load_index(http, cfg, work, max_age_hours=20):
    """Dizini indirir (önbellekli). İndirilemezse eski önbellek kullanılır; hiçbiri yoksa DownloadError."""
    cache = os.path.join(work, "index-v1-nogeom.json")
    if os.path.exists(cache) and time.time() - os.path.getmtime(cache) < max_age_hours * 3600:
        try:
            with open(cache, "r", encoding="utf-8") as f:
                return Index.from_json(f.read())
        except Exception:
            pass
    try:
        text = http.get_text(cfg["download"]["index_url"])
        idx = Index.from_json(text)
        os.makedirs(work, exist_ok=True)
        with open(cache, "w", encoding="utf-8") as f:
            f.write(text)
        return idx
    except Exception as e:
        log.warning("Geofabrik dizini alınamadı: %s", e)
        if os.path.exists(cache):
            with open(cache, "r", encoding="utf-8") as f:
                return Index.from_json(f.read())
        raise DownloadError(f"Geofabrik dizini alınamadı ve önbellek yok: {e}")
