import argparse
import os
import sys

from .builder import Builder
from .config import Config, ConfigError
from .net import Http
from .publish import DirPublisher, GhPublisher, GitCommitter
from .regions import Regions
from .runner import Runner
from .state import State
from .util import setup_logging, to_mb

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))


def main(argv=None):
    ap = argparse.ArgumentParser(prog="mapbot")
    ap.add_argument("cmd", choices=["run", "plan", "status"])
    ap.add_argument("--config", default=os.path.join(ROOT, "config.yaml"))
    ap.add_argument("--only", default="", help="ör. TR,DE")
    ap.add_argument("--local", default="", help="GitHub yerine bu dizine yayınla (deneme)")
    ap.add_argument("--no-git", action="store_true")
    ap.add_argument("--work", default=os.path.join(ROOT, "work"))
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args(argv)
    setup_logging(a.verbose)
    try:
        cfg = Config.load(a.config)
    except ConfigError as e:
        print(f"Ayar hatası: {e}")
        return 2
    only = [c.strip().upper() for c in a.only.split(",") if c.strip()] or None
    pub = DirPublisher(a.local, cfg.repo) if a.local else GhPublisher(cfg.repo)
    if a.cmd == "status":
        st = State.load(pub)
        print(f"Tur: {st.d['cycle']}  Toplam: {to_mb(st.total_bytes()) / 1024:.2f} GB")
        for cc, cs in st.d["countries"].items():
            ps = cs["parts"].values()
            done = sum(1 for p in ps if p.get("status") == "done")
            print(f"{cc}: {cs.get('status')}  {done}/{len(cs['parts'])}  {cs.get('error', '')[:80]}")
        return 0
    http = Http(cfg)
    regions = Regions.load(os.path.join(ROOT, "data", "regions.json"))
    builder = Builder(cfg, a.work)
    git = GitCommitter(ROOT, enabled=not (a.no_git or a.local))
    r = Runner(cfg, http, pub, builder, regions, a.work, git, os.path.join(ROOT, "maps.json"), only=only)
    if a.cmd == "plan":
        for cc, parts, notes, err in r.plan_only():
            if err:
                print(f"{cc}: HATA {err}")
                continue
            tot = sum(p.est_mb for p in parts)
            print(f"{cc}: {len(parts)} parça, tahmini {tot:.0f} MB, ilk: {parts[0].id} z{parts[0].maxzoom}")
            for n in notes:
                print("   uyarı:", n)
        return 0
    r.run()
    return 0  # hatalar özet ve durumda; bir sonraki çalışma yeniden dener


if __name__ == "__main__":
    sys.exit(main())
