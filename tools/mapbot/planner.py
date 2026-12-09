"""Ülkeyi indirilebilir parçalara böler.

Strateji (sırayla):
 1. Birden çok ülkeyi içeren kaynak (örn. GCC): ülke kutusuyla kesilir.
 2. split=provinces ve kaynak yeterince küçükse: data/regions.json il kutularıyla kesilir (TR: 81 il).
 3. Aksi halde Geofabrik hiyerarşisi: tahmini çıktı hedefi aşıyorsa alt bölgelere (eyalet vb.) inilir.
 4. Alt bölge yoksa ülke kutusu ızgaraya bölünür; kutu bilinmiyorsa zoom düşürülür.
Her parça için, tahmini boyut hedefe sığana kadar en yüksek uygun maxzoom seçilir.
"""
import math
from dataclasses import asdict, dataclass
from typing import Optional

from .names import compose, country_names, part_label
from .regions import LANGS, pad_box, union_box
from .util import safe_id


class PlanError(Exception):
    pass


class Unresolved(PlanError):
    pass


class SizeUnknown(PlanError):
    pass


class Unprocessable(PlanError):
    pass


@dataclass
class Part:
    id: str
    country: str
    name: dict
    extract: str
    clip: Optional[list]
    est_mb: float
    maxzoom: int

    def to_dict(self):
        return asdict(self)


class Planner:
    def __init__(self, cfg, idx, regions, size_mb):
        self.cfg = cfg
        self.idx = idx
        self.regions = regions
        self.size_mb = size_mb  # çıkarım -> MB | None
        self.notes = []  # atlanan/bölünemeyen parçalar için açıklamalar

    # ----- zoom -----
    def pick_zoom(self, size_mb, share=1.0):
        cfg = self.cfg
        for z in range(cfg.zmax, cfg.zfloor - 1, -1):
            if size_mb * share * cfg.ratio(z) <= cfg.target_mb:
                return z
        return cfg.zfloor

    def est_mb(self, size_mb, z, share=1.0):
        return round(size_mb * share * self.cfg.ratio(z), 1)

    # ----- giriş -----
    def plan(self, cc):
        cfg = self.cfg
        self.notes = []
        opt = cfg.country_opt(cc)
        if opt.get("extract"):
            e = self.idx.get(opt["extract"])
        else:
            e = self.idx.resolve_country(cc)
        if e is None:
            raise Unresolved(f"{cc}: Geofabrik'te eşleşen çıkarım yok")
        size = self.size_mb(e)
        if size is None:
            raise SizeUnknown(f"{cc}: {e.id} boyutu öğrenilemedi")
        cname = country_names(cc)
        cbox = self.regions.country_bbox(cc)
        areas = self.regions.areas(cc)

        if len(e.codes1) > 1:
            parts = self._plan_shared(cc, e, size, cname, cbox)
        elif opt.get("split") == "provinces" and areas and size <= cfg.max_pbf_mb:
            parts = self._plan_provinces(cc, e, size, cname, areas, cbox)
        else:
            parts = self._plan_tree(cc, e, size, cname, cbox, areas, top=True)

        limit = cfg["limits"]["max_parts_per_country"]
        if len(parts) > limit:
            raise Unprocessable(f"{cc}: {len(parts)} parça, sınır {limit}")
        if not parts:
            raise Unprocessable(f"{cc}: işlenebilir parça yok ({'; '.join(self.notes) or 'bilinmiyor'})")
        self._dedupe(parts)
        return parts

    # ----- stratejiler -----
    def _plan_provinces(self, cc, e, size, cname, areas, cbox):
        total_area = self._box_area(cbox) if cbox else None
        parts = []
        for a in areas:
            box = union_box(a.boxes)
            share = (self._box_area(box) / total_area) if total_area else 1.0 / len(areas)
            share = min(1.0, max(share, 0.002))
            z = self.pick_zoom(size, share)
            parts.append(Part(
                id=safe_id(a.id), country=cc,
                name=compose(cname, {"tr": a.tr, "en": a.en}, a.en),
                extract=e.id, clip=pad_box(box), est_mb=self.est_mb(size, z, share), maxzoom=z,
            ))
        return parts

    def _plan_shared(self, cc, e, size, cname, cbox):
        if not cbox:
            raise Unprocessable(f"{cc}: ortak kaynakta kesim için ülke kutusu yok")
        if size > self.cfg.max_pbf_mb:
            raise Unprocessable(f"{cc}: ortak kaynak çok büyük ({size:.0f} MB)")
        share = 1.0 / len(e.codes1)
        return self._clip_or_grid(cc, e, size, cname, cbox, share)

    def _clip_or_grid(self, cc, e, size, cname, cbox, share):
        est = self.est_mb(size, self.cfg.zmax, share)
        if est <= self.cfg.target_mb:
            z = self.pick_zoom(size, share)
            return [Part(id=cc, country=cc, name=dict(cname), extract=e.id,
                         clip=pad_box(cbox), est_mb=self.est_mb(size, z, share), maxzoom=z)]
        return self._grid(cc, e, size, cname, cbox, share, est)

    def _grid(self, cc, e, size, cname, cbox, share, est):
        n = max(2, math.ceil(est / self.cfg.target_mb))
        w, s, ee, nn = cbox
        rows, cols = self.cfg.grid_dims(n, (ee - w), (nn - s))
        total = rows * cols
        parts = []
        k = 0
        for r in range(rows):
            for c in range(cols):
                k += 1
                cell = [w + (ee - w) * c / cols, nn - (nn - s) * (r + 1) / rows,
                        w + (ee - w) * (c + 1) / cols, nn - (nn - s) * r / rows]
                sh = share / total
                z = self.pick_zoom(size, sh)
                label = {lang: part_label(lang, k, total) for lang in LANGS}
                parts.append(Part(
                    id=f"{cc}-G{r + 1}{c + 1}", country=cc,
                    name={lang: f"{cname[lang]} – {label[lang]}" for lang in LANGS},
                    extract=e.id, clip=pad_box(cell), est_mb=self.est_mb(size, z, sh), maxzoom=z,
                ))
        return parts

    def _plan_tree(self, cc, e, size, cname, cbox, areas, top):
        cfg = self.cfg
        est = self.est_mb(size, cfg.zmax)
        if est <= cfg.target_mb:
            leaf = self._leaf(cc, e, size, cname, areas, top)
            return [leaf] if leaf else []
        children = self.idx.children(e.id)
        if children:
            out = []
            for ch in children:
                sz = self.size_mb(ch)
                if sz is None:
                    raise SizeUnknown(f"{cc}: {ch.id} boyutu öğrenilemedi")
                out.extend(self._plan_tree(cc, ch, sz, cname, None, areas, top=False))
            return out
        # alt bölge yok: ızgara (kutu biliniyorsa ve kaynak işlenebilirse), değilse zoom düşür
        if cbox and top and size <= cfg.max_pbf_mb:
            return self._grid(cc, e, size, cname, cbox, 1.0, est)
        leaf = self._leaf(cc, e, size, cname, areas, top)
        return [leaf] if leaf else []

    def _leaf(self, cc, e, size, cname, areas, top):
        if size > self.cfg.max_pbf_mb:
            msg = f"{cc}: {e.id} {size:.0f} MB bölünemiyor (max_pbf_mb={self.cfg.max_pbf_mb:.0f})"
            if top:
                raise Unprocessable(msg)
            self.notes.append(msg)
            return None
        z = self.pick_zoom(size)
        if top:
            return Part(id=cc, country=cc, name=dict(cname), extract=e.id, clip=None,
                        est_mb=self.est_mb(size, z), maxzoom=z)
        pid = None
        for c2 in e.codes2:
            if c2.startswith(cc + "-"):
                pid = safe_id(c2)
                break
        pid = pid or safe_id(f"{cc}-{e.id}")
        local = {}
        for a in areas:
            if safe_id(a.id) == pid:
                local = {"tr": a.tr, "en": a.en}
        return Part(id=pid, country=cc, name=compose(cname, local, e.name), extract=e.id,
                    clip=None, est_mb=self.est_mb(size, z), maxzoom=z)

    @staticmethod
    def _box_area(b):
        return max((b[2] - b[0]) * (b[3] - b[1]), 1e-6)

    @staticmethod
    def _dedupe(parts):
        seen = {}
        for p in parts:
            if p.id in seen:
                seen[p.id] += 1
                p.id = f"{p.id}-{seen[p.id]}"
            else:
                seen[p.id] = 1
