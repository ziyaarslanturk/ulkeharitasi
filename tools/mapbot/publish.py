"""GitHub Releases yayıncısı (gh CLI) ve test/yerel kullanım için dizin tabanlı yayıncı."""
import json
import os
import shutil
import subprocess
import time

from .util import log


class PublishError(Exception):
    pass


class DirPublisher:
    """Yerel dizine yayınlar (deneme / test)."""

    def __init__(self, root, repo="local/test"):
        self.root = root
        self.repo = repo
        os.makedirs(root, exist_ok=True)

    def ensure_release(self, tag, title="", notes=""):
        os.makedirs(os.path.join(self.root, tag), exist_ok=True)

    def list_assets(self, tag):
        d = os.path.join(self.root, tag)
        if not os.path.isdir(d):
            return {}
        return {n: {"id": n, "size": os.path.getsize(os.path.join(d, n))} for n in os.listdir(d)}

    def put_asset(self, tag, name, path):
        self.ensure_release(tag)
        shutil.copyfile(path, os.path.join(self.root, tag, name + ".tmp"))
        os.replace(os.path.join(self.root, tag, name + ".tmp"), os.path.join(self.root, tag, name))

    def delete_asset(self, tag, name):
        try:
            os.remove(os.path.join(self.root, tag, name))
        except FileNotFoundError:
            pass

    def read_asset_text(self, tag, name):
        p = os.path.join(self.root, tag, name)
        if not os.path.exists(p):
            return None
        with open(p, "r", encoding="utf-8") as f:
            return f.read()

    def asset_url(self, tag, name):
        return f"https://github.com/{self.repo}/releases/download/{tag}/{name}"


class GhPublisher:
    def __init__(self, repo, runner=None, sleep=time.sleep):
        self.repo = repo
        self._runner = runner or self._exec
        self.sleep = sleep
        self._known = set()

    @staticmethod
    def _exec(args, timeout=3600):
        return subprocess.run(["gh"] + args, capture_output=True, text=True, timeout=timeout)

    def _gh(self, args, retries=4, ok_codes=(0,), timeout=3600):
        last = None
        for i in range(1, retries + 1):
            try:
                p = self._runner(args, timeout=timeout)
            except subprocess.TimeoutExpired:
                last = "zaman aşımı"
                p = None
            if p is not None:
                if p.returncode in ok_codes:
                    return p
                last = (p.stderr or p.stdout or "").strip()[-400:]
                if "HTTP 404" in last or "release not found" in last or "not found" in last.lower():
                    return p
            log.warning("gh %s başarısız (%d/%d): %s", " ".join(args[:3]), i, retries, last)
            self.sleep(min(60, 5 * i * i))
        raise PublishError(f"gh {' '.join(args[:3])}: {last}")

    # ----- release / asset -----
    def ensure_release(self, tag, title="", notes=""):
        if tag in self._known:
            return
        p = self._gh(["release", "view", tag, "--repo", self.repo], ok_codes=(0, 1))
        if p.returncode != 0:
            self._gh(["release", "create", tag, "--repo", self.repo, "--title", title or tag,
                      "--notes", notes or "Otomatik üretilen çevrimdışı harita paketleri.", "--latest=false"])
        self._known.add(tag)

    def list_assets(self, tag):
        p = self._gh(["api", f"repos/{self.repo}/releases/tags/{tag}", "--jq", ".id"], ok_codes=(0, 1))
        if p.returncode != 0 or not p.stdout.strip().isdigit():
            return {}
        rid = p.stdout.strip()
        p = self._gh(["api", "--paginate", f"repos/{self.repo}/releases/{rid}/assets?per_page=100",
                      "--jq", ".[] | [.id, .name, .size] | @tsv"])
        out = {}
        for line in p.stdout.splitlines():
            parts = line.split("\t")
            if len(parts) == 3 and parts[2].isdigit():
                out[parts[1]] = {"id": parts[0], "size": int(parts[2])}
        return out

    def delete_asset(self, tag, name):
        a = self.list_assets(tag).get(name)
        if a:
            self._gh(["api", "-X", "DELETE", f"repos/{self.repo}/releases/assets/{a['id']}"])

    def put_asset(self, tag, name, path):
        """Yükler ve boyutu doğrular. Paketler sürümlü adla gelir ({id}-{sürüm}.mbtiles), bu yüzden
        eski dosya, katalog güncellenene kadar bozulmadan kalır."""
        self.ensure_release(tag)
        size = os.path.getsize(path)
        send = path
        if os.path.basename(path) != name:
            send = os.path.join(os.path.dirname(path), name)
            if os.path.exists(send):
                os.remove(send)
            try:
                os.link(path, send)
            except OSError:
                shutil.copyfile(path, send)
        try:
            self._gh(["release", "upload", tag, send, "--repo", self.repo, "--clobber"])
            got = self.list_assets(tag).get(name)
            if not got or got["size"] != size:
                raise PublishError(f"{name}: yükleme doğrulanamadı")
        finally:
            if send != path and os.path.exists(send):
                os.remove(send)

    def read_asset_text(self, tag, name):
        p = self._gh(["release", "download", tag, "--repo", self.repo, "-p", name, "-O", "-"], ok_codes=(0, 1))
        if p.returncode != 0:
            return None
        return p.stdout

    def asset_url(self, tag, name):
        return f"https://github.com/{self.repo}/releases/download/{tag}/{name}"


class GitCommitter:
    """Dosyaları depoya işler (yalnızca değiştiyse). True: depo yerel halle uyumlu (değişiklik yok / itildi).
    Hatalar akışı durdurmaz; False döner."""

    def __init__(self, repo_dir, enabled, runner=None):
        self.dir = repo_dir
        self.enabled = enabled
        self._run = runner or (lambda a: subprocess.run(["git"] + a, cwd=repo_dir, capture_output=True, text=True))

    def commit(self, files, message):
        if not self.enabled:
            return True
        try:
            self._run(["config", "user.name", "github-actions[bot]"])
            self._run(["config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com"])
            self._run(["add"] + files)
            if self._run(["diff", "--cached", "--quiet"]).returncode == 0:
                return True
            self._run(["commit", "-m", message])
            for i in range(3):
                self._run(["pull", "--rebase", "--autostash"])
                if self._run(["push"]).returncode == 0:
                    return True
                time.sleep(5 * (i + 1))
            log.warning("git push başarısız (bir sonraki çalışmada yeniden denenecek)")
        except Exception as e:
            log.warning("git işlemi başarısız: %s", e)
        return False
