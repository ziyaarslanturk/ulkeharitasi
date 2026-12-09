"""PBF başlığından (OSMHeader) sınır kutusu ve zaman damgasını okur; dış bağımlılık yok."""
import struct
import zlib


def _varint(buf, i):
    shift = 0
    val = 0
    while True:
        b = buf[i]
        i += 1
        val |= (b & 0x7F) << shift
        if not b & 0x80:
            return val, i
        shift += 7


def _fields(buf):
    i = 0
    n = len(buf)
    while i < n:
        key, i = _varint(buf, i)
        field, wt = key >> 3, key & 7
        if wt == 0:
            v, i = _varint(buf, i)
        elif wt == 2:
            ln, i = _varint(buf, i)
            v = buf[i:i + ln]
            i += ln
        elif wt == 1:
            v = buf[i:i + 8]
            i += 8
        elif wt == 5:
            v = buf[i:i + 4]
            i += 4
        else:
            raise ValueError("desteklenmeyen wire type")
        yield field, wt, v


def _zigzag(v):
    return (v >> 1) ^ -(v & 1)


def read_header(path):
    """{'bbox': [w,s,e,n]|None, 'timestamp': int|None, 'program': str|None} döner; geçersizse ValueError."""
    with open(path, "rb") as f:
        raw = f.read(4)
        if len(raw) < 4:
            raise ValueError("PBF çok kısa")
        hlen = struct.unpack(">I", raw)[0]
        if hlen <= 0 or hlen > 64 * 1024:
            raise ValueError("PBF başlık uzunluğu geçersiz")
        bh = f.read(hlen)
        btype, datasize = None, 0
        for fld, wt, v in _fields(bh):
            if fld == 1:
                btype = v.decode("ascii", "replace")
            elif fld == 3:
                datasize = v
        if btype != "OSMHeader" or datasize <= 0 or datasize > 32 * 1024 * 1024:
            raise ValueError("PBF OSMHeader bulunamadı")
        blob = f.read(datasize)
    data = None
    for fld, wt, v in _fields(blob):
        if fld == 1:
            data = bytes(v)
        elif fld == 3:
            data = zlib.decompress(bytes(v))
    if data is None:
        raise ValueError("PBF blob okunamadı")
    out = {"bbox": None, "timestamp": None, "program": None}
    for fld, wt, v in _fields(data):
        if fld == 1 and wt == 2:
            box = {}
            for bf, _, bv in _fields(v):
                box[bf] = _zigzag(bv) / 1e9
            if all(k in box for k in (1, 2, 3, 4)):
                out["bbox"] = [box[1], box[4], box[2], box[3]]  # left,bottom,right,top
        elif fld == 16 and wt == 2:
            out["program"] = v.decode("utf-8", "replace")
        elif fld == 32 and wt == 0:
            out["timestamp"] = v
    return out


def _enc_varint(n):
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _enc_field(fld, wt, payload):
    key = _enc_varint((fld << 3) | wt)
    if wt == 0:
        return key + _enc_varint(payload)
    return key + _enc_varint(len(payload)) + payload


def _enc_sint(v):
    return (v << 1) ^ (v >> 63)


def make_header(bbox=None, timestamp=None, program="test"):
    """Test/sahte kaynak için geçerli bir OSMHeader PBF bloğu üretir."""
    hb = b""
    if bbox:
        w, s, e, n = bbox
        box = (
            _enc_field(1, 0, _enc_sint(int(round(w * 1e9))))
            + _enc_field(2, 0, _enc_sint(int(round(e * 1e9))))
            + _enc_field(3, 0, _enc_sint(int(round(n * 1e9))))
            + _enc_field(4, 0, _enc_sint(int(round(s * 1e9))))
        )
        hb += _enc_field(1, 2, box)
    hb += _enc_field(4, 2, b"OsmSchema-V0.6")
    hb += _enc_field(16, 2, program.encode())
    if timestamp:
        hb += _enc_field(32, 0, timestamp)
    comp = zlib.compress(hb)
    blob = _enc_field(2, 0, len(hb)) + _enc_field(3, 2, comp)
    bh = _enc_field(1, 2, b"OSMHeader") + _enc_field(3, 0, len(blob))
    return struct.pack(">I", len(bh)) + bh + blob
