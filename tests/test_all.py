import json
import os
import time

import pytest

from conftest import feature, make_mbtiles
from tools.mapbot import builder as bmod
from tools.mapbot.builder import Builder, BuildError
from tools.mapbot.catalog import build_catalog
from tools.mapbot.config import Config, ConfigError
from tools.mapbot.geofabrik import Index, load_index
from tools.mapbot.net import DownloadError, Http, Throttle
from tools.mapbot.planner import Planner, Unresolved
from tools.mapbot.publish import DirPublisher, GitCommitter
from tools.mapbot.regions import Regions
from tools.mapbot.runner import Runner

ROOT = os.path.join(os.path.dirname(__file__), "..")


def cfg_for(base, **over):
    d = {
        "repo": "o/r",
        "download": {"max_mbps": 800, "min_gap_seconds": 0, "head_gap_seconds": 0, "backoff_base_seconds": 0.01,
                     "retries": 3, "index_url": base + "/index-v1-nogeom.json", "mirrors": [],
                     "daily_cap_gb": 5},
        "limits": {"file_size_limit_mb": 1, "part_target_mb": 0.5, "max_pbf_mb": 3, "disk_factor": 1},
        "schedule": {"min_rebuild_days": 0, "recheck_days": 0, "commit_every_parts": 1},
        "countries": ["TR", "DE"],
        "country_options": {"TR": {"split": "provinces"}, "DE": {"split": "provinces"}},
    }
    for k, v in over.items():
        d[k] = {**d.get(k, {}), **v} if isinstance(v, dict) else v
    return Config(d)


def populate(fake):
    b = fake.base
    fake.index = {"features": [
        feature(b, "turkey", "asia", "asia/turkey", ["TR"]),
        feature(b, "germany", "europe", "europe/germany", ["DE"]),
        feature(b, "bayern", "germany", "europe/germany/bayern", None, ["DE-BY"], "Bayern"),
        feature(b, "berlin", "germany", "europe/germany/berlin", None, ["DE-BE"], "Berlin"),
        feature(b, "gcc", "asia", "asia/gcc-states", ["QA", "KW"]),
    ]}
    fake.add("/asia/turkey-latest.osm.pbf", 100_000, [25.6, 35.8, 44.8, 42.1])
    fake.add("/europe/germany-latest.osm.pbf", 6_000_000, [5.8, 47.2, 15.1, 55.1])  # büyük -> bölünür
    fake.add("/europe/germany/bayern-latest.osm.pbf", 300_000, [8.9, 47.2, 13.9, 50.6])
    fake.add("/europe/germany/berlin-latest.osm.pbf", 50_000, [13.0, 52.3, 13.8, 52.7])
    fake.add("/asia/gcc-states-latest.osm.pbf", 80_000, [34.0, 16.0, 56.0, 32.0])


class FakeBuilder(Builder):
    def __init__(self, cfg, work, nbytes=3000):
        super().__init__(cfg, work, jar="x")
        self.nbytes = nbytes
        self.calls = []
        self.have_osmium = False

    def preflight(self):
        pass

    def build(self, part, src, bounds, maxzoom, out):
        self.calls.append((part.id, maxzoom, bounds))
        n = self.nbytes(part.id, maxzoom) if callable(self.nbytes) else self.nbytes
        make_mbtiles(out, n)
        lo, hi = bmod.validate_mbtiles(out)
        from tools.mapbot.util import sha256_file
        return bmod.BuildResult(out, os.path.getsize(out), sha256_file(out), lo, hi, list(bounds))


def make_runner(cfg, base, tmp_path, builder=None, pub=None, clock=time.time, **kw):
    work = str(tmp_path / "work")
    pub = pub or DirPublisher(str(tmp_path / "pub"), "o/r")
    regions = Regions.load(os.path.join(ROOT, "data", "regions.json"))
    r = Runner(cfg, Http(cfg), pub, builder or FakeBuilder(cfg, work), regions, work,
               GitCommitter(str(tmp_path), False), str(tmp_path / "maps.json"), clock=clock, **kw)
    return r, pub


# ---------------------------------------------------------------- ağ
def test_throttle_rate():
    t = [0.0]
    slept = []
    th = Throttle(1000, clock=lambda: t[0], sleep=lambda s: (slept.append(s), t.__setitem__(0, t[0] + s)))
    for _ in range(10):
        th.wait(1000)
    assert 8.9 < sum(slept) < 10.1  # 10 KB @ 1 KB/s


def test_download_retry_resume_and_md5(fake, tmp_path):
    populate(fake)
    cfg = cfg_for(fake.base)
    fake.fail["/asia/turkey-240101.osm.pbf"] = [503, 429]
    http = Http(cfg)
    final, tag, n = http.fetch_first([fake.base + "/asia/turkey-latest.osm.pbf"], str(tmp_path / "t.pbf"))
    assert n == os.path.getsize(tmp_path / "t.pbf") and len(tag) == 32


def test_resume_partial(fake, tmp_path):
    populate(fake)
    cfg = cfg_for(fake.base)
    full = fake.files["/asia/turkey-latest.osm.pbf"]
    (tmp_path / "t.pbf.part").write_bytes(full[:5000])
    http = Http(cfg)
    http.fetch_first([fake.base + "/asia/turkey-latest.osm.pbf"], str(tmp_path / "t.pbf"))
    assert (tmp_path / "t.pbf").read_bytes() == full
    assert len(full) - 5000 <= http.bytes_total < len(full) - 4000  # + küçük md5 dosyası


def test_mirror_fallback(fake, tmp_path):
    populate(fake)
    cfg = cfg_for(fake.base)
    http = Http(cfg)
    bad = fake.base + "/nope/x-latest.osm.pbf"
    good = fake.base + "/asia/turkey-latest.osm.pbf"
    http.fetch_first([bad, good], str(tmp_path / "t.pbf"))
    assert (tmp_path / "t.pbf").exists()
    with pytest.raises(DownloadError):
        http.fetch_first([bad], str(tmp_path / "u.pbf"))


def test_md5_mismatch_deleted(fake, tmp_path):
    populate(fake)
    cfg = cfg_for(fake.base)
    http = Http(cfg)
    with pytest.raises(DownloadError):
        http.download(fake.base + "/asia/turkey-240101.osm.pbf", str(tmp_path / "x.pbf"), expect_md5="0" * 32)
    assert not (tmp_path / "x.pbf").exists()


# ---------------------------------------------------------------- ayar / plan
def test_config_limits():
    with pytest.raises(ConfigError):
        Config({"limits": {"file_size_limit_mb": 2100}})
    with pytest.raises(ConfigError):
        Config({"countries": ["TRX"]})


def test_real_config_loads():
    c = Config.load(os.path.join(ROOT, "config.yaml"))
    assert c.countries[0] == "TR" and "NO" in c.countries and len(set(c.countries)) == len(c.countries)


def planner(fake, **lim):
    populate(fake)
    cfg = cfg_for(fake.base, limits=lim)
    http = Http(cfg)
    idx = load_index(http, cfg, str(fake.base.replace("http://", "/tmp/idx_")))
    sizes = {"turkey": 0.1, "germany": 6.0, "bayern": 0.3, "berlin": 0.05, "gcc": 0.08}
    regions = Regions.load(os.path.join(ROOT, "data", "regions.json"))
    return Planner(cfg, idx, regions, lambda e: sizes.get(e.id)), cfg


def test_plan_tr_provinces(fake):
    p, _ = planner(fake)
    parts = p.plan("TR")
    assert len(parts) == 81 and parts[0].id.startswith("TR-") and all(x.clip for x in parts)
    assert parts[0].name["tr"].startswith("Türkiye – ")


def test_plan_de_children_ids(fake):
    p, _ = planner(fake)
    parts = p.plan("DE")
    assert sorted(x.id for x in parts) == ["DE-BE", "DE-BY"]
    assert all(x.clip is None for x in parts)
    assert [x for x in parts if x.id == "DE-BY"][0].name["tr"] == "Almanya – Bayern"


def test_plan_shared_extract_and_unresolved(fake):
    p, _ = planner(fake)
    qa = p.plan("QA")
    assert len(qa) == 1 and qa[0].clip and qa[0].extract == "gcc"
    with pytest.raises(Unresolved):
        p.plan("ZZ")


def test_zoom_drops_when_big_leaf(fake):
    p, cfg = planner(fake)
    assert p.pick_zoom(0.3) == 14
    assert p.pick_zoom(10.0) == cfg.zfloor


def test_grid_for_big_country_without_children(fake):
    p, _ = planner(fake, part_target_mb=0.05, max_pbf_mb=3)
    p.cfg.d["country_options"] = {}
    parts = p.plan("TR")
    assert len(parts) >= 2 and all(x.id.startswith("TR-G") for x in parts)


# ---------------------------------------------------------------- derleyici
def test_builder_refuses_world_bounds(tmp_path):
    b = Builder(cfg_for("http://x"), str(tmp_path), jar=str(tmp_path / "j.jar"))
    with pytest.raises(BuildError):
        b.build(type("P", (), {"id": "x"})(), "a.pbf", [-180, -90, 180, 90], 14, str(tmp_path / "o.mbtiles"))


# ---------------------------------------------------------------- uçtan uca
def test_end_to_end_cycle(fake, tmp_path):
    populate(fake)
    cfg = cfg_for(fake.base)
    now = [1_800_000_000.0]
    r, pub = make_runner(cfg, fake.base, tmp_path, clock=lambda: now[0])
    r.run()
    cat = json.load(open(tmp_path / "maps.json"))
    ids = {e["id"] for e in cat}
    assert {"DE-BY", "DE-BE", "TR-34", "TR-06"} <= ids and len(cat) == 83
    e = [x for x in cat if x["id"] == "TR-34"][0]
    f = tmp_path / "pub" / "maps-TR" / os.path.basename(e["url"])
    assert f.stat().st_size == e["size"] and e["url"].startswith("https://github.com/o/r/releases/download/maps-TR/")
    assert set(e) >= {"id", "name", "minzoom", "maxzoom", "size", "sha256", "url", "version", "license"}
    # TR yalnızca bir kez indirildi (81 il tek dosyadan)
    assert sum(1 for m, p in fake.hits if m == "GET" and p == "/asia/turkey-240101.osm.pbf") == 1
    # ikinci koşu: değişiklik yok -> yeniden üretim yok
    n_builds = len(r.builder.calls)
    now[0] += 86400
    r2, _ = make_runner(cfg, fake.base, tmp_path, builder=r.builder, pub=pub, clock=lambda: now[0])
    r2.run()
    assert len(r.builder.calls) == n_builds
    # kaynak değişti -> yalnızca o ülke yenilenir, eski paket (1 saat sonra) silinir, boyut büyümez
    fake.add("/europe/germany/berlin-latest.osm.pbf", 60_000, [13.0, 52.3, 13.8, 52.7], seed=b"b")
    now[0] += 86400
    r3, _ = make_runner(cfg, fake.base, tmp_path, builder=r.builder, pub=pub, clock=lambda: now[0])
    r3.run()
    assert [c[0] for c in r.builder.calls[n_builds:]] == ["DE-BE"]
    now[0] += 7200
    r4, _ = make_runner(cfg, fake.base, tmp_path, builder=r.builder, pub=pub, clock=lambda: now[0])
    r4.run()
    files = [n for n in os.listdir(tmp_path / "pub" / "maps-DE") if n.startswith("DE-BE")]
    assert len(files) == 1
    assert len(json.load(open(tmp_path / "maps.json"))) == 83


def test_zoom_drops_when_over_limit(fake, tmp_path):
    populate(fake)
    cfg = cfg_for(fake.base, countries=["DE"])
    big = lambda pid, z: 2_000_000 if z > 12 else 3000  # 1 MB sınırı aşar, z12'de sığar
    r, _ = make_runner(cfg, fake.base, tmp_path, builder=FakeBuilder(cfg, str(tmp_path / "work"), big))
    r.run()
    zs = {c[0]: c[1] for c in r.builder.calls}
    assert zs["DE-BY"] == 12


def test_failure_does_not_crash_and_retries(fake, tmp_path):
    populate(fake)
    cfg = cfg_for(fake.base, countries=["DE"])
    fake.fail["/europe/germany/bayern-240101.osm.pbf"] = [None] + [404] * 20  # ilk istek (boyut sorgusu) geçer
    now = [1_800_000_000.0]
    r, pub = make_runner(cfg, fake.base, tmp_path, clock=lambda: now[0])
    r.run()
    cs = r.state.d["countries"]["DE"]["parts"]
    assert cs["DE-BY"]["status"] == "failed" and cs["DE-BE"]["status"] == "done"
    fake.fail.clear()
    now[0] += 3 * 3600  # geri çekilme süresi geçti
    r2, _ = make_runner(cfg, fake.base, tmp_path, pub=pub, clock=lambda: now[0])
    r2.run()
    assert r2.state.d["countries"]["DE"]["parts"]["DE-BY"]["status"] == "done"


def test_budget_blocks_growth(fake, tmp_path):
    populate(fake)
    cfg = cfg_for(fake.base, countries=["DE"], limits={"max_total_gb": 0.000001})
    r, _ = make_runner(cfg, fake.base, tmp_path)
    r.run()
    parts = r.state.d["countries"]["DE"]["parts"]
    assert sum(1 for p in parts.values() if p.get("sha256")) <= 1


def test_deadline_stops_cleanly(fake, tmp_path):
    populate(fake)
    cfg = cfg_for(fake.base, schedule={"run_minutes": 5})
    r, _ = make_runner(cfg, fake.base, tmp_path, clock=lambda: 1_800_000_000.0 + 4000)
    r.run()  # süre baştan dolmuş: hiçbir şey yapmadan temiz çıkar
    assert not r.builder.calls


def test_shared_extract_downloaded_once(fake, tmp_path):
    populate(fake)
    cfg = cfg_for(fake.base, countries=["QA", "KW"])
    r, _ = make_runner(cfg, fake.base, tmp_path)
    r.run()
    gets = [p for m, p in fake.hits if m == "GET" and "gcc-states" in p and not p.endswith(".md5")]
    assert len(gets) == 1
    assert {c[0] for c in r.builder.calls} == {"QA", "KW"}


def test_gh_publisher_commands(tmp_path):
    from types import SimpleNamespace
    from tools.mapbot.publish import GhPublisher
    calls = []
    assets = {}

    def fake_gh(args, timeout=0):
        calls.append(args)
        if args[:2] == ["release", "view"]:
            return SimpleNamespace(returncode=1, stdout="", stderr="release not found")
        if args[:2] == ["release", "upload"]:
            assets[os.path.basename(args[3])] = os.path.getsize(args[3])
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        if args[0] == "api" and "--jq" in args and args[-1] == ".id":
            return SimpleNamespace(returncode=0, stdout="42\n", stderr="")
        if args[0] == "api" and "--paginate" in args:
            return SimpleNamespace(returncode=0, stdout="".join(f"{i}\t{n}\t{s}\n" for i, (n, s) in enumerate(assets.items())), stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    pub = GhPublisher("o/r", runner=fake_gh, sleep=lambda s: None)
    f = tmp_path / "TR-34-1.mbtiles"
    f.write_bytes(b"x" * 10)
    pub.put_asset("maps-TR", "TR-34-1.mbtiles", str(f))
    assert any(c[:2] == ["release", "create"] and "--latest=false" in c for c in calls)
    assert assets == {"TR-34-1.mbtiles": 10}


def test_preflight_detects_old_java(tmp_path):
    from types import SimpleNamespace
    jar = tmp_path / "p.jar"
    jar.write_bytes(b"x")

    def runner(cmd, cwd=None, timeout=None):
        raise BuildError("java hata kodu 1:\nYou are using Java 21 but Planetiler requires 25 or later. Install a newer Java")

    b = Builder(cfg_for("http://x"), str(tmp_path), jar=str(jar), runner=runner)
    with pytest.raises(BuildError, match="Java sürümü"):
        b.preflight()


def test_run_aborts_before_download_when_preflight_fails(fake, tmp_path):
    populate(fake)
    cfg = cfg_for(fake.base, countries=["DE"])
    work = str(tmp_path / "work")

    class Bad(FakeBuilder):
        def preflight(self):
            raise BuildError("Java sürümü yetersiz")

    r, _ = make_runner(cfg, fake.base, tmp_path, builder=Bad(cfg, work))
    r.run()
    assert not [1 for m, p in fake.hits if p.endswith(".osm.pbf") and m == "GET"]
