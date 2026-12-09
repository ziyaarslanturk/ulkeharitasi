"""Ana döngü.

Her çalışma ülkeleri config sırasıyla (TR önce) gezer:
  planla -> (bitmişse) değişiklik kontrolü -> bekleyen parçaları indir/kes/derle/yayınla.
Süre dolunca temiz durur; durum bot-state sürümünde saklanır, sonraki çalışma kaldığı yerden sürer.
Tüm ülkeler bitince bir sonraki çalışma yine baştan (TR) başlar ve yalnızca değişenleri günceller.
"""
import os
import shutil
import time
from types import SimpleNamespace

from .builder import BuildError
from .catalog import build_catalog, write_catalog
from .geofabrik import load_index
from .net import DownloadError
from .pbf import read_header
from .planner import Planner, PlanError, SizeUnknown, Unresolved
from .publish import PublishError
from .state import State
from .util import log, rm, today, to_mb

GARBAGE_GRACE_SECONDS = 3600  # eski paketler katalog güncellendikten bir saat sonra silinir
TIME_MARGIN = 600  # yeni parçaya başlamak için kalması gereken en az süre (sn)


class StopRun(Exception):
    pass


class Runner:
    def __init__(self, cfg, http, pub, builder, regions, work, committer, catalog_path,
                 clock=time.time, only=None, dry_run=False):
        self.cfg = cfg
        self.http = http
        self.pub = pub
        self.builder = builder
        self.regions = regions
        self.work = work
        self.committer = committer
        self.catalog_path = catalog_path
        self.clock = clock
        self.only = set(only) if only else None
        self.dry_run = dry_run
        self.state = None
        self.idx = None
        self.planner = None
        self.deadline = 0
        self.parts_done = 0
        self.parts_since_flush = 0
        self.errors = []
        self._last_save = 0
        os.makedirs(work, exist_ok=True)

    # ------------------------------------------------------------------ giriş
    def run(self):
        sched = self.cfg["schedule"]
        t0 = self.clock()
        self.deadline = t0 + sched["run_minutes"] * 60
        self.state = State.load(self.pub)
        try:
            self.idx = load_index(self.http, self.cfg, self.work)
        except DownloadError as e:
            self.errors.append(str(e))
            log.error("%s", e)
            return self._summary("dizin alınamadı")
        self.planner = Planner(self.cfg, self.idx, self.regions, self._size_mb)
        if not self.dry_run:
            try:
                self.builder.preflight()
            except BuildError as e:
                self.errors.append(str(e))
                log.error("%s", e)
                return self._summary("ön kontrol başarısız (indirme yapılmadı)")

        order = [c for c in self.cfg.countries if not self.only or c in self.only]
        handled = set()
        stop = None
        for cc in order:
            if cc in handled:
                continue
            if self.clock() >= self.deadline - TIME_MARGIN:
                stop = "süre doldu"
                break
            try:
                self._country(cc, order, handled)
            except StopRun as e:
                stop = str(e)
                break
            except Exception as e:  # tek ülke tüm koşuyu düşürmesin
                log.exception("%s: beklenmeyen hata", cc)
                self._country_error(cc, e)
        if not self.dry_run:
            self._finish(order, stop)
        return self._summary(stop)

    def plan_only(self):
        """Planı yazdırır (indirme yok; yalnızca dizin + boyut sorguları)."""
        self.idx = load_index(self.http, self.cfg, self.work)
        self.state = State()
        self.planner = Planner(self.cfg, self.idx, self.regions, self._size_mb)
        rows = []
        for cc in self.cfg.countries:
            if self.only and cc not in self.only:
                continue
            try:
                parts = self.planner.plan(cc)
                rows.append((cc, parts, list(self.planner.notes), None))
            except (PlanError, DownloadError) as e:
                rows.append((cc, [], [], str(e)))
        return rows

    # ------------------------------------------------------------------ boyut
    def _size_mb(self, e):
        c = self.state.size_cache(e.id, now=self.clock())
        if c is not None:
            return c
        for url in self.idx.candidates(e, self.cfg["download"]["mirrors"]):
            try:
                _, size, _ = self.http.resolve(url)
            except DownloadError:
                continue
            if size:
                mb = round(to_mb(size), 1)
                self.state.set_size(e.id, mb, now=self.clock())
                return mb
        return None

    # ------------------------------------------------------------------ ülke
    def _country_error(self, cc, e):
        cs = self.state.country(cc)
        cs["status"] = "error"
        cs["error"] = str(e)[:300]
        cs["fail"] = cs.get("fail", 0) + 1
        cs["next_try"] = self.clock() + self.cfg.backoff_seconds(cs["fail"])
        self.errors.append(f"{cc}: {cs['error']}")

    def _prepare(self, cc):
        """Planlar, güncelleme kontrolü yapar; bu koşuda işlenecek parça kimliklerini döndürür."""
        cs = self.state.country(cc)
        now = self.clock()
        if cs.get("status") in ("unresolved", "error") and now < cs.get("next_try", 0):
            return []
        if not cs["parts"] or cs.get("replan"):
            try:
                parts = self.planner.plan(cc)
            except Unresolved as e:
                cs.update(status="unresolved", error=str(e), next_try=now + self.cfg["schedule"]["recheck_days"] * 86400)
                self.errors.append(str(e))
                log.warning("%s", e)
                return []
            except (PlanError, DownloadError) as e:
                self._country_error(cc, e)
                log.warning("%s: planlanamadı: %s", cc, e)
                return []
            self._merge_plan(cs, parts)
            for n in self.planner.notes:
                log.warning("%s", n)
                self.errors.append(n)
            cs.update(status="planned", error="", fail=0, replan=False, planned_at=now)
            log.info("%s: %d parça planlandı", cc, len(parts))
        recheck = self.cfg["schedule"]["recheck_days"] * 86400
        if all(p.get("status") == "done" for p in cs["parts"].values()) and now - cs.get("checked_at", 0) >= recheck:
            self._check_updates(cc, cs)
        return self._pending(cs)

    def _pending(self, cs):
        now = self.clock()
        retry = bool(os.environ.get("MAPBOT_RETRY"))
        return [pid for pid, p in sorted(cs["parts"].items())
                if p.get("status") == "pending" or (p.get("status") == "failed" and (retry or now >= p.get("next_try", 0)))]

    def _merge_plan(self, cs, parts):
        old = cs["parts"]
        new = {}
        for p in parts:
            d = p.to_dict()
            prev = old.get(p.id)
            if prev and prev.get("sha256"):
                keep = {k: prev[k] for k in ("sha256", "size", "asset", "version", "built_at", "src_md5", "bounds",
                                             "minzoom") if k in prev}
                d.update(keep)
                d["status"] = prev.get("status", "pending")
                d["fail"] = prev.get("fail", 0)
                d["next_try"] = prev.get("next_try", 0)
                if prev.get("maxzoom"):
                    d["maxzoom"] = min(d["maxzoom"], prev["maxzoom"]) if prev.get("status") != "done" else prev["maxzoom"]
            else:
                d["status"] = "pending"
                d["fail"] = 0
                d["next_try"] = 0
            new[p.id] = d
        for pid, prev in old.items():  # artık planda olmayan, yayınlanmış parçalar -> temizlenecek
            if pid not in new and prev.get("asset"):
                cs.setdefault("garbage", []).append({"name": prev["asset"], "at": 0})
        cs["parts"] = new

    def _check_updates(self, cc, cs):
        """Kaynağın md5'ini (çok küçük istek) karşılaştırır; değişen ve yeterince eski parçaları yenilemeye alır."""
        now = self.clock()
        min_age = self.cfg["schedule"]["min_rebuild_days"] * 86400
        for ex_id in sorted({p["extract"] for p in cs["parts"].values()}):
            e = self.idx.get(ex_id)
            if e is None:
                continue
            tag = None
            for url in self.idx.candidates(e, self.cfg["download"]["mirrors"]):
                try:
                    tag = self.http.remote_tag(url)
                    break
                except DownloadError:
                    continue
            if not tag:
                continue
            changed = 0
            for p in cs["parts"].values():
                if (p["extract"] == ex_id and p.get("status") == "done" and p.get("src_md5")
                        and p["src_md5"] != tag and now - p.get("built_at", 0) >= min_age):
                    p["status"] = "pending"
                    changed += 1
            if changed:
                log.info("%s: %s kaynağı değişmiş, %d parça yenilenecek", cc, ex_id, changed)
        cs["checked_at"] = now

    def _country(self, cc, order, handled):
        handled.add(cc)
        work = {}
        pend = self._prepare(cc)
        if pend:
            work[cc] = pend
        # Ortak kaynak (örn. Körfez ülkeleri): bir kez indirip hepsini işle
        cs = self.state.country(cc)
        ex_ids = {p["extract"] for p in cs["parts"].values()}
        for ex_id in ex_ids:
            e = self.idx.get(ex_id)
            if e is not None and len(e.codes1) > 1:
                for cc2 in e.codes1:
                    if cc2 != cc and cc2 in order and cc2 not in handled:
                        handled.add(cc2)
                        pend2 = self._prepare(cc2)
                        if pend2:
                            work[cc2] = pend2
        units = {}
        for c, pids in work.items():
            for pid in pids:
                units.setdefault(self.state.country(c)["parts"][pid]["extract"], []).append((c, pid))
        for ex_id, items in units.items():
            self._unit(ex_id, items)
        for c in list(work) + [cc]:
            self._finalize_country(c)

    def _finalize_country(self, cc):
        cs = self.state.country(cc)
        parts = cs["parts"].values()
        if parts and all(p.get("status") == "done" for p in parts):
            cs["status"] = "ok"
            cs["fail"] = 0
        elif any(p.get("status") == "done" or p.get("sha256") for p in parts):
            cs["status"] = "partial"

    # ------------------------------------------------------------------ iş birimi (tek kaynak dosyası)
    def _fail_items(self, items, err):
        now = self.clock()
        for c, pid in items:
            p = self.state.country(c)["parts"][pid]
            p["fail"] = p.get("fail", 0) + 1
            p["status"] = "failed"
            p["error"] = str(err)[:300]
            p["next_try"] = now + self.cfg.backoff_seconds(p["fail"])
        self.errors.append(f"{items[0][0]}: {str(err)[:200]}")

    def _unit(self, ex_id, items):
        e = self.idx.get(ex_id)
        size_mb = self._size_mb(e) or 0.0
        day = today(self.clock())
        cap = self.cfg["download"]["daily_cap_gb"] * 1024 ** 3
        used = self.state.traffic(day)
        if used > 0 and used + size_mb * 1024 * 1024 > cap:
            raise StopRun("günlük indirme tavanı doldu (yarın devam)")
        need_gb = size_mb * self.cfg["limits"]["disk_factor"] / 1024 + 2
        free_gb = shutil.disk_usage(self.work).free / 1024 ** 3
        if free_gb < need_gb:
            self._fail_items(items, f"disk yetersiz: {free_gb:.1f} GB boş, {need_gb:.1f} GB gerek")
            return
        log.info("== %s (%.0f MB): %d parça", ex_id, size_mb, len(items))
        if self.dry_run:
            return
        src = os.path.join(self.work, "src", f"{ex_id}.osm.pbf")
        try:
            url, tag, nbytes = self.http.fetch_first(self.idx.candidates(e, self.cfg["download"]["mirrors"]), src)
        except DownloadError as err:
            self._fail_items(items, err)
            rm(src + ".part")
            return
        self.state.add_traffic(day, nbytes)
        try:
            hdr = None
            try:
                hdr = read_header(src)
            except Exception as err:
                log.warning("%s: PBF başlığı okunamadı: %s", ex_id, err)
            ordered = sorted(items, key=lambda x: x[1])
            batch_n = max(1, int(self.cfg["limits"].get("clip_batch", 6)))
            for i in range(0, len(ordered), batch_n):
                if self.clock() > self.deadline - TIME_MARGIN:
                    log.info("süre dolmak üzere, kalan parçalar sonraki çalışmaya bırakıldı")
                    break
                batch = ordered[i:i + batch_n]
                objs = [SimpleNamespace(id=pid, clip=self.state.country(c)["parts"][pid].get("clip"))
                        for c, pid in batch]
                try:
                    clips = self.builder.clip(src, objs)
                except BuildError as err:
                    # osmium başarısız (bellek vb.): Planetiler tam dosyadan --bounds ile süzsün
                    log.warning("osmium kesimi başarısız, doğrudan Planetiler kullanılacak: %s", str(err)[:200])
                    clips = {}
                for c, pid in batch:
                    if self.clock() > self.deadline - TIME_MARGIN:
                        break
                    self._build_one(c, pid, src, clips.get(pid), hdr, tag)
                shutil.rmtree(os.path.join(self.work, "clips"), ignore_errors=True)
        finally:
            rm(src)
            shutil.rmtree(os.path.join(self.work, "clips"), ignore_errors=True)
            self._checkpoint(force=True)

    def _build_one(self, cc, pid, src, clip_path, hdr, tag):
        cs = self.state.country(cc)
        p = cs["parts"][pid]
        now = self.clock()
        bounds = p.get("clip") or (hdr or {}).get("bbox") or self.regions.country_bbox(cc)
        part = SimpleNamespace(id=pid, clip=p.get("clip"))
        out = os.path.join(self.work, "out", f"{pid}.mbtiles")
        os.makedirs(os.path.dirname(out), exist_ok=True)
        z = int(p["maxzoom"])
        try:
            while True:
                res = self.builder.build(part, clip_path or src, bounds, z, out)
                if res.size <= self.cfg.limit_bytes:
                    break
                log.warning("%s: %.0f MB sınırı aşıyor (z%d)", pid, to_mb(res.size), z)
                rm(out)
                if z <= self.cfg.zfloor:
                    raise BuildError(f"{pid}: en düşük zoomda bile {to_mb(res.size):.0f} MB (sınır "
                                     f"{to_mb(self.cfg.limit_bytes):.0f} MB)")
                z -= 1
            old_size = p.get("size", 0) if p.get("sha256") else 0
            if self.state.total_bytes() - old_size + res.size > self.cfg.max_total_bytes:
                p["status"] = "failed"
                p["error"] = "toplam bütçe (max_total_gb) dolu"
                p["next_try"] = now + self.cfg["schedule"]["recheck_days"] * 86400
                self.errors.append(f"{pid}: bütçe dolu")
                log.warning("%s: bütçe dolu, atlandı", pid)
                return
            version = int(self.clock())
            asset = f"{pid}-{version}.mbtiles"
            tmp_named = os.path.join(os.path.dirname(out), asset)
            os.replace(out, tmp_named)
            try:
                self.pub.ensure_release(f"maps-{cc}", f"Haritalar {cc}", "Otomatik üretilen çevrimdışı harita paketleri.")
                self.pub.put_asset(f"maps-{cc}", asset, tmp_named)
            finally:
                rm(tmp_named)
            if p.get("asset") and p["asset"] != asset:
                cs.setdefault("garbage", []).append({"name": p["asset"], "at": 0})
            p.update(status="done", size=res.size, sha256=res.sha256, minzoom=res.minzoom, maxzoom=res.maxzoom,
                     bounds=res.bounds, src_md5=tag, built_at=now, version=version, asset=asset, fail=0, error="")
            self.parts_done += 1
            self.parts_since_flush += 1
            log.info("%s: tamam (%.1f MB, z%d-%d)", pid, to_mb(res.size), res.minzoom, res.maxzoom)
        except (BuildError, PublishError, DownloadError, OSError) as err:
            log.warning("%s: başarısız: %s", pid, str(err).splitlines()[0] if str(err) else err)
            p["fail"] = p.get("fail", 0) + 1
            p["status"] = "failed"
            p["error"] = str(err)[:300]
            p["next_try"] = now + self.cfg.backoff_seconds(p["fail"])
            self.errors.append(f"{pid}: {str(err)[:160]}")
        finally:
            rm(out)
        self._checkpoint()

    # ------------------------------------------------------------------ kayıt / katalog
    def _checkpoint(self, force=False):
        now = self.clock()
        if force or now - self._last_save > 120:
            self._save_state()
            self._last_save = now
        if self.parts_since_flush >= self.cfg["schedule"]["commit_every_parts"]:
            self._flush_catalog()

    def _save_state(self):
        try:
            self.state.save(self.pub, os.path.join(self.work, "state.json"))
        except Exception as e:
            log.warning("durum kaydedilemedi: %s", e)

    def _flush_catalog(self):
        entries = build_catalog(self.state, self.cfg, self.pub, self.cfg.countries)
        write_catalog(self.catalog_path, entries)
        ok = self.committer.commit([os.path.relpath(self.catalog_path, self.committer.dir)
                                    if self.committer.dir else self.catalog_path],
                                   f"maps.json: {len(entries)} paket")
        self.parts_since_flush = 0
        if ok:
            self._collect_garbage()
        return ok

    def _collect_garbage(self):
        """Katalogdan çıkmış eski paketleri, bir saatlik süre tanıyarak siler."""
        now = self.clock()
        for cc, cs in self.state.d["countries"].items():
            keep = []
            for g in cs.get("garbage", []):
                if not g.get("at"):
                    g["at"] = now  # katalog yayınlandı: bekleme süresi şimdi başlar
                    keep.append(g)
                elif now - g["at"] >= GARBAGE_GRACE_SECONDS:
                    try:
                        self.pub.delete_asset(f"maps-{cc}", g["name"])
                    except Exception as e:
                        log.warning("silinemedi %s: %s", g["name"], e)
                        keep.append(g)
                else:
                    keep.append(g)
            cs["garbage"] = keep

    def _finish(self, order, stop):
        now = self.clock()
        for cc in order:
            cs = self.state.d["countries"].get(cc)
            if cs:
                self._finalize_country(cc)
        settled = all(
            (self.state.d["countries"].get(cc, {}).get("status") in ("ok", "unresolved"))
            for cc in order
        )
        if settled and not self.only:
            self.state.d["last_full_pass"] = now
            self.state.d["cycle"] = self.state.d.get("cycle", 0) + 1
        self._flush_catalog()
        self._save_state()

    # ------------------------------------------------------------------ özet
    def _summary(self, stop):
        lines = []
        done_total = sum(1 for c in (self.state.d["countries"].values() if self.state else [])
                         for p in c["parts"].values() if p.get("sha256"))
        lines.append(f"Bu çalışmada tamamlanan parça: {self.parts_done}")
        lines.append(f"Toplam yayınlı paket: {done_total}")
        if self.state:
            lines.append(f"Toplam boyut: {to_mb(self.state.total_bytes()) / 1024:.2f} GB")
            lines.append(f"Bugünkü indirme: {to_mb(self.state.traffic(today(self.clock()))) / 1024:.2f} GB")
        if stop:
            lines.append(f"Duruş nedeni: {stop}")
        if self.errors:
            lines.append(f"Uyarı/hata ({len(self.errors)}):")
            lines.extend(f"  - {e}" for e in self.errors[:40])
        text = "\n".join(lines)
        log.info("\n%s", text)
        path = os.environ.get("GITHUB_STEP_SUMMARY")
        if path:
            try:
                with open(path, "a", encoding="utf-8") as f:
                    f.write("### Harita botu özeti\n```\n" + text + "\n```\n")
            except OSError:
                pass
        return text
