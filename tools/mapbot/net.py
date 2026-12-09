"""Kibar indirme katmanı.

- Tek bağlantı, ayarlanan azami hız (token bucket), indirmeler arası bekleme
- 429/503 ve ağ hatalarında Retry-After'a uyan üstel geri çekilme, Range ile kaldığı yerden devam
- md5 doğrulaması; kaynak başarısız olursa sıradaki kaynağa geçiş
"""
import os
import time
from urllib.parse import urlparse

from .util import log, rm


class DownloadError(Exception):
    pass


class HttpStatus(DownloadError):
    def __init__(self, code, url):
        super().__init__(f"HTTP {code}: {url}")
        self.code = code
        self.url = url


class Throttle:
    """Ortalama hızı bytes_per_sec'te tutar; boşta birikmiş 'kredi' yoktur (ani patlama yok)."""

    def __init__(self, bytes_per_sec, clock=time.monotonic, sleep=time.sleep):
        self.rate = bytes_per_sec
        self.clock = clock
        self.sleep = sleep
        self._next = clock()

    def wait(self, nbytes):
        if self.rate <= 0:
            return
        now = self.clock()
        if self._next < now:
            self._next = now
        self._next += nbytes / self.rate
        delay = self._next - now
        if delay > 0.001:
            self.sleep(delay)


def parse_md5(text):
    tok = (text or "").strip().split()
    if tok and len(tok[0]) == 32 and all(c in "0123456789abcdefABCDEF" for c in tok[0]):
        return tok[0].lower()
    return None


class Http:
    def __init__(self, cfg, sleep=time.sleep, clock=time.time):
        import requests
        import urllib3.util.connection as u3

        d = cfg["download"]
        if d.get("force_ipv4", True):
            u3.HAS_IPV6 = False  # bazı runner'larda IPv6 'Network is unreachable' verir
        self.requests = requests
        self.s = requests.Session()
        self.s.headers["User-Agent"] = d["user_agent"] + (f" (+https://github.com/{cfg.repo})" if cfg.repo else "")
        self.throttle = Throttle(cfg.bytes_per_sec, sleep=sleep)
        self.min_gap = float(d["min_gap_seconds"])
        self.head_gap = float(d["head_gap_seconds"])
        self.retries = int(d["retries"])
        self.backoff_base = float(d["backoff_base_seconds"])
        self.max_wait = float(d["max_wait_seconds"])
        self.sleep = sleep
        self.clock = clock
        self.bytes_total = 0
        self._last_dl_end = 0.0
        self._last_small = 0.0
        self.net_errors = (
            requests.exceptions.ConnectionError,
            requests.exceptions.Timeout,
            requests.exceptions.ChunkedEncodingError,
            requests.exceptions.ContentDecodingError,
        )

    # ---------- yardımcılar ----------
    def _gap(self, last, gap):
        wait = last + gap - self.clock()
        if wait > 0:
            self.sleep(wait)

    def _backoff(self, attempt, why, retry_after=None):
        if attempt >= self.retries:
            raise DownloadError(f"{self.retries} denemede başarısız: {why}")
        wait = retry_after if retry_after else self.backoff_base * (2 ** (attempt - 1))
        wait = min(max(wait, 1.0), self.max_wait)
        log.warning("bekleniyor %.0f sn (%s) [deneme %d/%d]", wait, why, attempt, self.retries)
        self.sleep(wait)

    @staticmethod
    def _retry_after(resp):
        v = resp.headers.get("Retry-After")
        if v and v.strip().isdigit():
            return float(v.strip())
        return None

    def _small(self, method, url, **kw):
        """Küçük istek (HEAD / md5 / indeks): hafif bekleme + yeniden deneme."""
        for attempt in range(1, self.retries + 1):
            self._gap(self._last_small, self.head_gap)
            try:
                r = self.s.request(method, url, timeout=(15, 60), allow_redirects=True, **kw)
            except self.net_errors as e:
                self._last_small = self.clock()
                self._backoff(attempt, e)
                continue
            self._last_small = self.clock()
            if r.status_code in (429, 500, 502, 503, 504):
                ra = self._retry_after(r)
                r.close()
                self._backoff(attempt, f"HTTP {r.status_code}", ra)
                continue
            return r
        raise DownloadError(f"{url}: istek başarısız")

    # ---------- küçük sorgular ----------
    def get_text(self, url, max_bytes=64 * 1024 * 1024):
        r = self._small("GET", url)
        with r:
            if r.status_code != 200:
                raise HttpStatus(r.status_code, url)
            data = r.content
        if len(data) > max_bytes:
            raise DownloadError(f"{url}: yanıt çok büyük")
        self.bytes_total += len(data)
        return data.decode("utf-8", "replace")

    def resolve(self, url):
        """(son_adres, boyut|None, last_modified|None). Yönlendirmeleri izler."""
        r = self._small("HEAD", url)
        with r:
            if r.status_code in (405, 501):  # HEAD desteklenmiyor
                r2 = self._small("GET", url, headers={"Range": "bytes=0-0"}, stream=True)
                with r2:
                    if r2.status_code not in (200, 206):
                        raise HttpStatus(r2.status_code, url)
                    cr = r2.headers.get("Content-Range", "")
                    size = int(cr.split("/")[-1]) if "/" in cr and cr.split("/")[-1].isdigit() else None
                    return r2.url, size, r2.headers.get("Last-Modified")
            if r.status_code != 200:
                raise HttpStatus(r.status_code, url)
            cl = r.headers.get("Content-Length")
            return r.url, int(cl) if cl and cl.isdigit() else None, r.headers.get("Last-Modified")

    def remote_tag(self, url):
        """Değişiklik etiketi: md5 varsa md5, yoksa 'boyut-lastmodified'."""
        final, size, lm = self.resolve(url)
        try:
            md5 = parse_md5(self.get_text(final + ".md5", max_bytes=4096))
        except DownloadError:
            md5 = None
        return md5 or f"{size}-{lm}"

    # ---------- büyük indirme ----------
    def download(self, url, dest, expect_md5=None, expect_size=None):
        """url -> dest (kısmi dosya dest+'.part' ile devam eder). İndirilen bayt sayısını döndürür."""
        part = dest + ".part"
        os.makedirs(os.path.dirname(dest) or ".", exist_ok=True)
        self._gap(self._last_dl_end, self.min_gap)
        attempt = 0
        done = False
        total = expect_size
        try:
            while not done:
                attempt += 1
                pos = os.path.getsize(part) if os.path.exists(part) else 0
                headers = {"Range": f"bytes={pos}-"} if pos else {}
                try:
                    resp = self.s.get(url, headers=headers, stream=True, timeout=(15, 45), allow_redirects=True)
                except self.net_errors as e:
                    self._backoff(attempt, e)
                    continue
                with resp:
                    code = resp.status_code
                    if code in (429, 500, 502, 503, 504):
                        self._backoff(attempt, f"HTTP {code}", self._retry_after(resp))
                        continue
                    if code == 416:
                        cr = resp.headers.get("Content-Range", "")
                        tail = cr.split("/")[-1]
                        if tail.isdigit() and int(tail) == pos:
                            done = True
                            continue
                        rm(part)
                        self._backoff(attempt, "416, baştan başlanıyor")
                        continue
                    if code not in (200, 206):
                        raise HttpStatus(code, url)
                    mode = "ab"
                    if code == 200:
                        pos = 0
                        mode = "wb"
                        cl = resp.headers.get("Content-Length")
                        total = int(cl) if cl and cl.isdigit() else total
                    else:
                        cr = resp.headers.get("Content-Range", "")
                        tail = cr.split("/")[-1]
                        total = int(tail) if tail.isdigit() else total
                    try:
                        with open(part, mode) as f:
                            for chunk in resp.iter_content(256 * 1024):
                                if not chunk:
                                    continue
                                self.throttle.wait(len(chunk))
                                f.write(chunk)
                                self.bytes_total += len(chunk)
                    except self.net_errors as e:
                        self._backoff(attempt, e)
                        continue
                size = os.path.getsize(part)
                if total is not None and size < total:
                    self._backoff(attempt, f"eksik veri {size}/{total}")
                    continue
                done = True
        finally:
            self._last_dl_end = self.clock()
        size = os.path.getsize(part)
        if total is not None and size != total:
            rm(part)
            raise DownloadError(f"boyut uyuşmuyor: {size} != {total}")
        if expect_md5:
            import hashlib
            h = hashlib.md5()
            with open(part, "rb") as f:
                for b in iter(lambda: f.read(1 << 20), b""):
                    h.update(b)
            if h.hexdigest() != expect_md5.lower():
                rm(part)
                raise DownloadError("md5 uyuşmuyor (bozuk indirme silindi)")
        os.replace(part, dest)
        return size

    def fetch_first(self, urls, dest):
        """Adayları sırayla dener. (kullanılan_adres, etiket, bayt) döner; hepsi başarısızsa DownloadError."""
        errors = []
        for url in urls:
            host = urlparse(url).netloc
            try:
                final, size, lm = self.resolve(url)
                try:
                    md5 = parse_md5(self.get_text(final + ".md5", max_bytes=4096))
                except DownloadError:
                    md5 = None
                n = self.download(final, dest, expect_md5=md5, expect_size=size)
                return final, (md5 or f"{size}-{lm}"), n
            except DownloadError as e:
                log.warning("kaynak başarısız (%s): %s", host, e)
                errors.append(f"{host}: {e}")
                rm(dest + ".part")
        raise DownloadError("tüm kaynaklar başarısız: " + " | ".join(errors))
