"""Kalıcı durum: bot-state sürümündeki state.json (depo geçmişini büyütmez)."""
import json
import time

STATE_TAG = "bot-state"
STATE_NAME = "state.json"


def new_state():
    return {"v": 1, "cycle": 0, "last_full_pass": None, "countries": {}, "sizes": {}, "traffic": {}}


class State:
    def __init__(self, data=None):
        self.d = data or new_state()
        for k, v in new_state().items():
            self.d.setdefault(k, v)

    @classmethod
    def load(cls, pub):
        text = pub.read_asset_text(STATE_TAG, STATE_NAME)
        if not text:
            return cls()
        try:
            return cls(json.loads(text))
        except ValueError:
            return cls()

    def dumps(self):
        return json.dumps(self.d, ensure_ascii=False, indent=1, sort_keys=True)

    def save(self, pub, tmp_path):
        with open(tmp_path, "w", encoding="utf-8") as f:
            f.write(self.dumps())
        pub.ensure_release(STATE_TAG, "Bot durumu", "Bot durum dosyası (otomatik). Silmeyin.")
        pub.put_asset(STATE_TAG, STATE_NAME, tmp_path)

    # ----- ülke / parça -----
    def country(self, cc):
        return self.d["countries"].setdefault(cc, {"status": "new", "parts": {}, "checked_at": 0, "next_try": 0})

    def total_bytes(self):
        return sum(p.get("size", 0) for c in self.d["countries"].values()
                   for p in c["parts"].values() if p.get("sha256"))

    def add_traffic(self, day, nbytes):
        t = self.d["traffic"]
        t[day] = t.get(day, 0) + int(nbytes)
        for k in sorted(t)[:-7]:  # yalnızca son 7 gün
            del t[k]

    def traffic(self, day):
        return self.d["traffic"].get(day, 0)

    def size_cache(self, ex_id, max_age_days=30, now=None):
        e = self.d["sizes"].get(ex_id)
        now = now if now is not None else time.time()
        if e and now - e["at"] < max_age_days * 86400:
            return e["mb"]
        return None

    def set_size(self, ex_id, mb, now=None):
        self.d["sizes"][ex_id] = {"mb": mb, "at": now if now is not None else time.time()}
