"""Uygulamadaki assets/regions.json'un kopyası (data/regions.json): il/eyalet kutuları."""
import json
from dataclasses import dataclass

LANGS = ["tr", "en", "de", "ru", "ar"]


@dataclass
class Area:
    id: str
    tr: str
    en: str
    boxes: list


def pad_box(b, ratio=0.02):
    w, s, e, n = b
    dw, dh = (e - w) * ratio, (n - s) * ratio
    return [round(max(-180.0, w - dw), 4), round(max(-85.0, s - dh), 4),
            round(min(180.0, e + dw), 4), round(min(85.0, n + dh), 4)]


def union_box(boxes):
    """Birden çok kutu varsa birleşim; 180 dereceden genişse (tarih çizgisi) en büyük kutu."""
    if len(boxes) == 1:
        return list(boxes[0])
    u = [min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)]
    if u[2] - u[0] > 180:
        return list(max(boxes, key=lambda b: (b[2] - b[0]) * (b[3] - b[1])))
    return u


class Regions:
    def __init__(self, data):
        self.by_cc = {c["k"]: c for c in data.get("c", [])}

    @classmethod
    def load(cls, path):
        with open(path, "r", encoding="utf-8") as f:
            return cls(json.load(f))

    def areas(self, cc):
        c = self.by_cc.get(cc)
        if not c or "r" not in c:
            return []
        out = []
        for r in c["r"]:
            for p in r.get("p", []):
                out.append(Area(p["id"], p.get("tr", p["id"]), p.get("en", p.get("tr", p["id"])), p["b"]))
        return out

    def country_bbox(self, cc):
        c = self.by_cc.get(cc)
        if not c:
            return None
        if "b" in c and c["b"]:
            b = c["b"]
            return list(b[0]) if isinstance(b[0], list) else list(b)
        boxes = [bx for a in self.areas(cc) for bx in a.boxes]
        return union_box(boxes) if boxes else None
