import hashlib
import http.server
import json
import os
import sqlite3
import sys
import threading

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from tools.mapbot.pbf import make_header  # noqa: E402


class Fake:
    """Sahte Geofabrik: dizin, -latest yönlendirmesi, md5, Range, hata enjeksiyonu."""

    def __init__(self):
        self.files = {}      # yol -> bayt
        self.fail = {}       # yol -> [kod, ...] (sırayla tüketilir)
        self.hits = []
        self.base = ""

    def add(self, path, size, bbox, seed=b"a"):
        self.files[path] = make_header(bbox, 1700000000) + (seed * size)


@pytest.fixture
def fake():
    f = Fake()

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _serve(self, head):
            path = self.path
            f.hits.append((("HEAD" if head else "GET"), path))
            q = f.fail.get(path)
            code = q.pop(0) if q else None
            if code:
                self.send_response(code)
                if code in (429, 503):
                    self.send_header("Retry-After", "1")
                self.end_headers()
                return
            if path == "/index-v1-nogeom.json":
                body = json.dumps(f.index).encode()
            elif path.endswith("-latest.osm.pbf") or path.endswith("-latest.osm.pbf.md5"):
                dated = path.replace("-latest", "-240101")
                self.send_response(302)
                self.send_header("Location", dated)
                self.end_headers()
                return
            elif path.endswith(".md5"):
                data = f.files.get(path[:-4].replace("-240101", "-latest"))
                if data is None:
                    self.send_response(404); self.end_headers(); return
                body = (hashlib.md5(data).hexdigest() + "  x.osm.pbf\n").encode()
            else:
                data = f.files.get(path.replace("-240101", "-latest"))
                if data is None:
                    self.send_response(404); self.end_headers(); return
                body = data
            rng = self.headers.get("Range")
            start = 0
            if rng and rng.startswith("bytes="):
                start = int(rng[6:].split("-")[0])
                if start >= len(body):
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{len(body)}")
                    self.end_headers()
                    return
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {start}-{len(body)-1}/{len(body)}")
            else:
                self.send_response(200)
            self.send_header("Content-Length", str(len(body) - start))
            self.end_headers()
            if not head:
                self.wfile.write(body[start:])

        def do_GET(self):
            self._serve(False)

        def do_HEAD(self):
            self._serve(True)

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    f.base = f"http://127.0.0.1:{srv.server_address[1]}"
    f.index = {}
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f
    srv.shutdown()


def feature(base, ex_id, parent, path, codes1=None, codes2=None, name=None):
    p = {"id": ex_id, "name": name or ex_id.title(), "urls": {"pbf": f"{base}/{path}-latest.osm.pbf"}}
    if parent:
        p["parent"] = parent
    if codes1:
        p["iso3166-1:alpha2"] = codes1
    if codes2:
        p["iso3166-2"] = codes2
    return {"type": "Feature", "properties": p}


def make_mbtiles(path, nbytes=2000):
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE metadata (name text, value text)")
    con.execute("CREATE TABLE tiles (zoom_level integer, tile_column integer, tile_row integer, tile_data blob)")
    con.execute("INSERT INTO tiles VALUES (0,0,0,?)", (b"x" * nbytes,))
    con.execute("INSERT INTO tiles VALUES (5,1,1,?)", (b"y",))
    con.commit()
    con.close()
