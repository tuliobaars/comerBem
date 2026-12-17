"""100% classical offline computer vision for comerBem: metadata privacy, dot-matrix
filtering, 1D barcode scanlines, projection/template label reading, and recipe linking.

Pure Python 3.11+ stdlib core (PNG/PGM/PPM/baseline-JPEG codecs, integral-image
Sauvola & Otsu binarization, separable greyscale erosion, 1D EAN-13/EAN-8/UPC-A
scanlines, projection-profile line & glyph segmentation, 12x16 bitmap + 4x4 zoning
+ topological hole/crossing structural matching). Optional PIL/numpy/cv2 acceleration
is auto-detected when available, with zero external dependency required.
"""

from __future__ import annotations

import copy
import math
import pathlib
import re
import struct
import zlib
from collections import deque
from dataclasses import dataclass
from typing import Any

from comerbem.meals import load_catalog, match_ingredient_ranked, rank_recipes_by_stock_and_cost
from comerbem.normalize import (
    extract_dates,
    extract_gtins_from_text,
    is_valid_ean,
    normalize_ocr,
    parse_scale_barcode,
    parse_scale_text,
    today_br,
    vote_dates,
)
from comerbem.storage import MemoryStore, strip_image_metadata_bytes

try:  # optional acceleration
    import numpy as _np  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - stdlib path exercised in CI
    _np = None

try:
    from PIL import Image as _PilImage  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover
    _PilImage = None

try:
    import cv2 as _cv2  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover
    _cv2 = None


# ---------------------------------------------------------------------------
# Lightweight image buffer & pure-Python codecs (PNG, PGM, PPM, baseline JPEG)
# ---------------------------------------------------------------------------


@dataclass
class ImageBuffer:
    """Row-major 8-bit grayscale (channels=1) or RGB (channels=3) pixel buffer."""

    width: int
    height: int
    channels: int
    data: bytearray

    def pixel_gray(self, x: int, y: int) -> int:
        if self.channels == 1:
            return self.data[y * self.width + x]
        idx = (y * self.width + x) * 3
        r, g, b = self.data[idx], self.data[idx + 1], self.data[idx + 2]
        return (77 * r + 150 * g + 29 * b) >> 8

    def to_gray(self) -> "ImageBuffer":
        if self.channels == 1:
            return ImageBuffer(self.width, self.height, 1, bytearray(self.data))
        n = self.width * self.height
        out = bytearray(n)
        d = self.data
        for i in range(n):
            p = i * 3
            out[i] = (77 * d[p] + 150 * d[p + 1] + 29 * d[p + 2]) >> 8
        return ImageBuffer(self.width, self.height, 1, out)

    def to_max_channel(self) -> "ImageBuffer":
        """Max(R, G, B) per pixel: colored backgrounds brighten while dark ink stays dark."""
        if self.channels == 1:
            return ImageBuffer(self.width, self.height, 1, bytearray(self.data))
        n = self.width * self.height
        out = bytearray(n)
        d = self.data
        for i in range(n):
            p = i * 3
            r, g, b = d[p], d[p + 1], d[p + 2]
            m = r if r >= g else g
            out[i] = m if m >= b else b
        return ImageBuffer(self.width, self.height, 1, out)

    def crop(self, x0: int, y0: int, x1: int, y1: int) -> "ImageBuffer":
        x0 = max(0, min(self.width - 1, int(x0)))
        y0 = max(0, min(self.height - 1, int(y0)))
        x1 = max(x0 + 1, min(self.width, int(x1)))
        y1 = max(y0 + 1, min(self.height, int(y1)))
        cw, ch = x1 - x0, y1 - y0
        c = self.channels
        out = bytearray(cw * ch * c)
        stride = self.width * c
        cstride = cw * c
        for row in range(ch):
            src_off = (y0 + row) * stride + x0 * c
            dst_off = row * cstride
            out[dst_off : dst_off + cstride] = self.data[src_off : src_off + cstride]
        return ImageBuffer(cw, ch, c, out)

    def rotate_90_cw(self) -> "ImageBuffer":
        w, h, c = self.width, self.height, self.channels
        out = bytearray(w * h * c)
        if c == 1:
            d = self.data
            for y in range(h):
                nx = h - 1 - y
                row_off = y * w
                for x in range(w):
                    out[x * h + nx] = d[row_off + x]
        else:
            d = self.data
            for y in range(h):
                nx = h - 1 - y
                row_off = y * w * 3
                for x in range(w):
                    sp = row_off + x * 3
                    dp = (x * h + nx) * 3
                    out[dp : dp + 3] = d[sp : sp + 3]
        return ImageBuffer(h, w, c, out)

    def rotate_180(self) -> "ImageBuffer":
        w, h, c = self.width, self.height, self.channels
        out = bytearray(w * h * c)
        d = self.data
        total = w * h
        if c == 1:
            for i in range(total):
                out[total - 1 - i] = d[i]
        else:
            for i in range(total):
                sp = i * 3
                dp = (total - 1 - i) * 3
                out[dp : dp + 3] = d[sp : sp + 3]
        return ImageBuffer(w, h, c, out)

    def rotate_270_cw(self) -> "ImageBuffer":
        w, h, c = self.width, self.height, self.channels
        out = bytearray(w * h * c)
        d = self.data
        if c == 1:
            for y in range(h):
                row_off = y * w
                for x in range(w):
                    out[(w - 1 - x) * h + y] = d[row_off + x]
        else:
            for y in range(h):
                row_off = y * w * 3
                for x in range(w):
                    sp = row_off + x * 3
                    dp = ((w - 1 - x) * h + y) * 3
                    out[dp : dp + 3] = d[sp : sp + 3]
        return ImageBuffer(h, w, c, out)

    def resize_bilinear(self, new_w: int, new_h: int) -> "ImageBuffer":
        new_w = max(1, int(new_w))
        new_h = max(1, int(new_h))
        if new_w == self.width and new_h == self.height:
            return ImageBuffer(self.width, self.height, self.channels, bytearray(self.data))
        c = self.channels
        out = bytearray(new_w * new_h * c)
        sx = self.width / new_w
        sy = self.height / new_h
        d = self.data
        w, h = self.width, self.height
        for ny in range(new_h):
            fy = (ny + 0.5) * sy - 0.5
            y0 = max(0, min(h - 1, int(math.floor(fy))))
            y1 = min(h - 1, y0 + 1)
            wy = max(0.0, min(1.0, fy - y0))
            wy0 = 1.0 - wy
            for nx in range(new_w):
                fx = (nx + 0.5) * sx - 0.5
                x0 = max(0, min(w - 1, int(math.floor(fx))))
                x1 = min(w - 1, x0 + 1)
                wx = max(0.0, min(1.0, fx - x0))
                wx0 = 1.0 - wx
                for ch in range(c):
                    p00 = d[(y0 * w + x0) * c + ch]
                    p10 = d[(y0 * w + x1) * c + ch]
                    p01 = d[(y1 * w + x0) * c + ch]
                    p11 = d[(y1 * w + x1) * c + ch]
                    val = (p00 * wx0 + p10 * wx) * wy0 + (p01 * wx0 + p11 * wx) * wy
                    out[(ny * new_w + nx) * c + ch] = max(0, min(255, int(round(val))))
        return ImageBuffer(new_w, new_h, c, out)


def _paeth_predictor(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa = abs(p - a)
    pb = abs(p - b)
    pc = abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def decode_png(data: bytes) -> ImageBuffer:
    """Decode an 8-bit/16-bit non-interlaced PNG (color types 0, 2, 3, 4, 6) in pure Python."""
    sig = b"\x89PNG\r\n\x1a\n"
    if not data.startswith(sig):
        raise ValueError("Dados não são PNG válido")
    i = 8
    width = height = bit_depth = color_type = interlace = 0
    palette: list[tuple[int, int, int]] = []
    idat_chunks: list[bytes] = []
    while i + 8 <= len(data):
        length = struct.unpack(">I", data[i : i + 4])[0]
        ctype = data[i + 4 : i + 8]
        payload = data[i + 8 : i + 8 + length]
        i += 12 + length
        if ctype == b"IHDR":
            width, height, bit_depth, color_type, _, _, interlace = struct.unpack(">IIBBBBB", payload)
        elif ctype == b"PLTE":
            palette = [(payload[k], payload[k + 1], payload[k + 2]) for k in range(0, len(payload) - 2, 3)]
        elif ctype == b"IDAT":
            idat_chunks.append(payload)
        elif ctype == b"IEND":
            break

    if width <= 0 or height <= 0 or interlace != 0:
        raise ValueError("PNG inválido ou entrelaçado não suportado")
    spp_map = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
    if color_type not in spp_map or bit_depth not in (8, 16):
        raise ValueError(f"Formato PNG não suportado (color={color_type}, depth={bit_depth})")

    raw = zlib.decompress(b"".join(idat_chunks))
    spp = spp_map[color_type]
    bpp = max(1, (spp * bit_depth + 7) // 8)
    row_bytes = (width * spp * bit_depth + 7) // 8
    stride = 1 + row_bytes
    if len(raw) < height * stride:
        raise ValueError("Fluxo IDAT PNG truncado")

    recon = bytearray(height * row_bytes)
    for y in range(height):
        f = raw[y * stride]
        src_start = y * stride + 1
        dst_start = y * row_bytes
        prev_start = (y - 1) * row_bytes
        if f == 0:
            recon[dst_start : dst_start + row_bytes] = raw[src_start : src_start + row_bytes]
        elif f == 1:
            for x in range(row_bytes):
                a = recon[dst_start + x - bpp] if x >= bpp else 0
                recon[dst_start + x] = (raw[src_start + x] + a) & 0xFF
        elif f == 2:
            for x in range(row_bytes):
                b = recon[prev_start + x] if y > 0 else 0
                recon[dst_start + x] = (raw[src_start + x] + b) & 0xFF
        elif f == 3:
            for x in range(row_bytes):
                a = recon[dst_start + x - bpp] if x >= bpp else 0
                b = recon[prev_start + x] if y > 0 else 0
                recon[dst_start + x] = (raw[src_start + x] + ((a + b) >> 1)) & 0xFF
        elif f == 4:
            for x in range(row_bytes):
                a = recon[dst_start + x - bpp] if x >= bpp else 0
                b = recon[prev_start + x] if y > 0 else 0
                c = recon[prev_start + x - bpp] if (y > 0 and x >= bpp) else 0
                recon[dst_start + x] = (raw[src_start + x] + _paeth_predictor(a, b, c)) & 0xFF
        else:
            raise ValueError(f"Filtro PNG desconhecido: {f}")

    step = 2 if bit_depth == 16 else 1
    if color_type == 0:
        out = bytearray(width * height)
        for idx in range(width * height):
            out[idx] = recon[idx * step]
        return ImageBuffer(width, height, 1, out)
    if color_type == 2:
        out = bytearray(width * height * 3)
        for idx in range(width * height):
            p = idx * 3 * step
            out[idx * 3 : idx * 3 + 3] = bytes((recon[p], recon[p + step], recon[p + 2 * step]))
        return ImageBuffer(width, height, 3, out)
    if color_type == 3:
        out = bytearray(width * height * 3)
        for idx in range(width * height):
            r, g, b = palette[recon[idx]]
            out[idx * 3 : idx * 3 + 3] = bytes((r, g, b))
        return ImageBuffer(width, height, 3, out)
    if color_type == 4:
        out = bytearray(width * height)
        for idx in range(width * height):
            p = idx * 2 * step
            gray = recon[p]
            alpha = recon[p + step]
            out[idx] = (gray * alpha + 255 * (255 - alpha)) // 255
        return ImageBuffer(width, height, 1, out)
    # color_type == 6 (RGBA -> composite onto white background)
    out = bytearray(width * height * 3)
    for idx in range(width * height):
        p = idx * 4 * step
        a = recon[p + 3 * step]
        if a == 255:
            out[idx * 3 : idx * 3 + 3] = bytes((recon[p], recon[p + step], recon[p + 2 * step]))
        else:
            inv = 255 - a
            out[idx * 3] = (recon[p] * a + 255 * inv) // 255
            out[idx * 3 + 1] = (recon[p + step] * a + 255 * inv) // 255
            out[idx * 3 + 2] = (recon[p + 2 * step] * a + 255 * inv) // 255
    return ImageBuffer(width, height, 3, out)


def encode_png(image: ImageBuffer) -> bytes:
    """Encode an ImageBuffer (1-ch grayscale or 3-ch RGB) as a valid PNG byte stream."""
    w, h, c = image.width, image.height, image.channels
    color_type = 0 if c == 1 else 2
    stride = w * c
    raw = bytearray(h * (1 + stride))
    for y in range(h):
        dst = y * (1 + stride)
        raw[dst] = 0  # filter None
        src = y * stride
        raw[dst + 1 : dst + 1 + stride] = image.data[src : src + stride]

    def _chunk(ctype: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(ctype + payload) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + ctype + payload + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", w, h, 8, color_type, 0, 0, 0)
    idat = zlib.compress(bytes(raw), 6)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")


def decode_pnm(data: bytes) -> ImageBuffer:
    """Decode binary/ASCII PGM (P5/P2) or PPM (P6/P3) into an ImageBuffer."""
    pos = 0
    n = len(data)

    def _next_token() -> bytes:
        nonlocal pos
        while pos < n:
            b = data[pos]
            if b in (9, 10, 13, 32):
                pos += 1
            elif b == 35:  # '#' comment
                while pos < n and data[pos] != 10:
                    pos += 1
            else:
                break
        start = pos
        while pos < n and data[pos] not in (9, 10, 13, 32, 35):
            pos += 1
        return data[start:pos]

    magic = _next_token()
    if magic not in (b"P2", b"P3", b"P5", b"P6"):
        raise ValueError(f"Cabeçalho PNM inválido: {magic!r}")
    width = int(_next_token())
    height = int(_next_token())
    maxval = int(_next_token())
    channels = 1 if magic in (b"P2", b"P5") else 3
    if magic in (b"P5", b"P6"):
        pos += 1  # single whitespace byte before binary raster
        expected = width * height * channels
        buf = bytearray(data[pos : pos + expected])
        if maxval != 255 and maxval > 0:
            buf = bytearray(min(255, int(v * 255 / maxval)) for v in buf)
        return ImageBuffer(width, height, channels, buf)
    vals = [int(_next_token()) for _ in range(width * height * channels)]
    if maxval != 255 and maxval > 0:
        vals = [min(255, int(v * 255 / maxval)) for v in vals]
    return ImageBuffer(width, height, channels, bytearray(vals))


def encode_pnm(image: ImageBuffer) -> bytes:
    """Encode an ImageBuffer as PGM (P5) or PPM (P6)."""
    magic = b"P5" if image.channels == 1 else b"P6"
    header = f"{magic.decode()} {image.width} {image.height} 255\n".encode("ascii")
    return header + bytes(image.data)


# ---------- Pure-Python Baseline JPEG Decoder (SOF0 8-bit fallback when PIL/cv2 absent) ----------

_ZIGZAG_ORDER: tuple[int, ...] = (
    0, 1, 8, 16, 9, 2, 3, 10,
    17, 24, 32, 25, 18, 11, 4, 5,
    12, 19, 26, 33, 40, 48, 41, 34,
    27, 20, 13, 6, 7, 14, 21, 28,
    35, 42, 49, 56, 57, 50, 43, 36,
    29, 22, 15, 23, 30, 37, 44, 51,
    58, 59, 52, 45, 38, 31, 39, 46,
    53, 60, 61, 54, 47, 55, 62, 63,
)

_COS_TABLE: list[list[float]] = [
    [math.cos((2 * x + 1) * u * math.pi / 16.0) * (1.0 / math.sqrt(2.0) if u == 0 else 1.0) for u in range(8)]
    for x in range(8)
]


def _idct_8x8(block: list[int]) -> list[int]:
    tmp = [0.0] * 64
    for y in range(8):
        row = y * 8
        for x in range(8):
            cx = _COS_TABLE[x]
            s = 0.0
            for u in range(8):
                s += block[row + u] * cx[u]
            tmp[row + x] = s * 0.5
    out = [0] * 64
    for x in range(8):
        for y in range(8):
            cy = _COS_TABLE[y]
            s = 0.0
            for v in range(8):
                s += tmp[v * 8 + x] * cy[v]
            val = int(round(s * 0.5 + 128.0))
            out[y * 8 + x] = 0 if val < 0 else (255 if val > 255 else val)
    return out


class _BitReader:
    def __init__(self, scan: bytes) -> None:
        self.data = scan
        self.pos = 0
        self.buf = 0
        self.bits = 0
        self.eof = False

    def _next_byte(self) -> int:
        if self.pos >= len(self.data):
            self.eof = True
            return 0
        b = self.data[self.pos]
        self.pos += 1
        if b == 0xFF and self.pos < len(self.data):
            nxt = self.data[self.pos]
            if nxt == 0x00:
                self.pos += 1
            elif 0xD0 <= nxt <= 0xD7:
                self.pos += 1
                return self._next_byte()
            elif nxt == 0xD9:
                self.pos -= 1
                self.eof = True
                return 0
        return b

    def bit(self) -> int:
        if self.bits == 0:
            self.buf = self._next_byte()
            self.bits = 8
        self.bits -= 1
        return (self.buf >> self.bits) & 1

    def read_bits(self, n: int) -> int:
        v = 0
        for _ in range(n):
            v = (v << 1) | self.bit()
        return v

    def align_byte(self) -> None:
        self.bits = 0


def _decode_huffman_symbol(reader: _BitReader, table: dict[tuple[int, int], int]) -> int:
    code = 0
    for length in range(1, 17):
        code = (code << 1) | reader.bit()
        sym = table.get((length, code))
        if sym is not None:
            return sym
    return 0


def _extend_sign(val: int, nbits: int) -> int:
    if nbits == 0:
        return 0
    vt = 1 << (nbits - 1)
    return val - (1 << nbits) + 1 if val < vt else val


def decode_jpeg_baseline(data: bytes) -> ImageBuffer:
    """Decode a baseline SOF0 JPEG byte stream in pure Python (or via PIL/cv2 when installed)."""
    if _PilImage is not None:  # pragma: no cover
        import io
        pil_img = _PilImage.open(io.BytesIO(data))
        mode = "L" if pil_img.mode == "L" else "RGB"
        conv = pil_img.convert(mode)
        return ImageBuffer(conv.width, conv.height, 1 if mode == "L" else 3, bytearray(conv.tobytes()))
    if _cv2 is not None and _np is not None:  # pragma: no cover
        arr = _np.frombuffer(data, dtype=_np.uint8)
        bgr = _cv2.imdecode(arr, _cv2.IMREAD_COLOR)
        if bgr is not None:
            rgb = _cv2.cvtColor(bgr, _cv2.COLOR_BGR2RGB)
            return ImageBuffer(rgb.shape[1], rgb.shape[0], 3, bytearray(rgb.tobytes()))

    if len(data) < 4 or data[:2] != b"\xff\xd8":
        raise ValueError("JPEG inválido")
    q_tables: dict[int, list[int]] = {}
    huff_dc: dict[int, dict[tuple[int, int], int]] = {}
    huff_ac: dict[int, dict[tuple[int, int], int]] = {}
    width = height = 0
    comps: list[tuple[int, int, int, int]] = []  # (cid, hsamp, vsamp, qid)
    scan_comps: list[tuple[int, int, int]] = []  # (cid, dc_id, ac_id)
    restart_interval = 0
    scan_start = -1

    i = 2
    n = len(data)
    while i < n - 1:
        if data[i] != 0xFF:
            i += 1
            continue
        while i < n - 1 and data[i + 1] == 0xFF:
            i += 1
        marker = data[i + 1]
        if marker == 0xD9:
            break
        if marker in (0xD8, 0x00) or (0xD0 <= marker <= 0xD7):
            i += 2
            continue
        seg_len = struct.unpack(">H", data[i + 2 : i + 4])[0]
        seg = data[i + 4 : i + 2 + seg_len]
        if marker == 0xDB:  # DQT
            p = 0
            while p < len(seg):
                info = seg[p]
                prec = (info >> 4) & 0x0F
                qid = info & 0x0F
                p += 1
                if prec == 0:
                    q_tables[qid] = list(seg[p : p + 64])
                    p += 64
                else:
                    q_tables[qid] = list(struct.unpack(">64H", seg[p : p + 128]))
                    p += 128
        elif marker == 0xC0:  # SOF0
            prec, height, width, ncomp = struct.unpack(">BHHB", seg[:6])
            if prec != 8:
                raise ValueError("Apenas JPEG 8 bits é suportado")
            comps = []
            for k in range(ncomp):
                cid, hv, qid = seg[6 + k * 3 : 9 + k * 3]
                comps.append((cid, (hv >> 4) & 0x0F, hv & 0x0F, qid))
        elif marker == 0xC4:  # DHT
            p = 0
            while p < len(seg):
                info = seg[p]
                cls = (info >> 4) & 0x0F
                hid = info & 0x0F
                counts = seg[p + 1 : p + 17]
                p += 17
                table: dict[tuple[int, int], int] = {}
                code = 0
                for length in range(1, 17):
                    cnt = counts[length - 1]
                    for _ in range(cnt):
                        sym = seg[p]
                        p += 1
                        table[(length, code)] = sym
                        code += 1
                    code <<= 1
                if cls == 0:
                    huff_dc[hid] = table
                else:
                    huff_ac[hid] = table
        elif marker == 0xDD:  # DRI
            restart_interval = struct.unpack(">H", seg[:2])[0]
        elif marker == 0xDA:  # SOS
            ns = seg[0]
            scan_comps = []
            for k in range(ns):
                cid = seg[1 + k * 2]
                da = seg[2 + k * 2]
                scan_comps.append((cid, (da >> 4) & 0x0F, da & 0x0F))
            scan_start = i + 2 + seg_len
            break
        i += 2 + seg_len

    if width <= 0 or height <= 0 or scan_start < 0 or not comps:
        raise ValueError("JPEG baseline incompleto")

    max_h = max(c[1] for c in comps)
    max_v = max(c[2] for c in comps)
    mcu_w = max_h * 8
    mcu_h = max_v * 8
    mcus_x = (width + mcu_w - 1) // mcu_w
    mcus_y = (height + mcu_h - 1) // mcu_h

    comp_map = {cid: (hs, vs, qid) for cid, hs, vs, qid in comps}
    plane_bufs = {cid: bytearray(mcus_x * hs * 8 * mcus_y * vs * 8) for cid, hs, vs, _ in comps}
    dc_prev = {cid: 0 for cid, _, _, _ in comps}
    reader = _BitReader(data[scan_start:])
    mcu_count = 0

    for my in range(mcus_y):
        for mx in range(mcus_x):
            if restart_interval and mcu_count > 0 and mcu_count % restart_interval == 0:
                reader.align_byte()
                for cid in dc_prev:
                    dc_prev[cid] = 0
            mcu_count += 1
            for cid, dc_id, ac_id in scan_comps:
                hs, vs, qid = comp_map[cid]
                qt = q_tables[qid]
                dc_tab = huff_dc[dc_id]
                ac_tab = huff_ac[ac_id]
                pw = mcus_x * hs * 8
                for bv in range(vs):
                    for bh in range(hs):
                        zz = [0] * 64
                        s = _decode_huffman_symbol(reader, dc_tab)
                        diff = _extend_sign(reader.read_bits(s), s)
                        dc_prev[cid] += diff
                        zz[0] = dc_prev[cid]
                        k = 1
                        while k < 64:
                            rs = _decode_huffman_symbol(reader, ac_tab)
                            if rs == 0:
                                break
                            run = (rs >> 4) & 0x0F
                            size = rs & 0x0F
                            if rs == 0xF0:
                                k += 16
                                continue
                            k += run
                            if k >= 64:
                                break
                            zz[_ZIGZAG_ORDER[k]] = _extend_sign(reader.read_bits(size), size) * qt[k]
                            k += 1
                        zz[0] *= qt[0]
                        pixels8 = _idct_8x8(zz)
                        bx = (mx * hs + bh) * 8
                        by = (my * vs + bv) * 8
                        pbuf = plane_bufs[cid]
                        for py in range(8):
                            off = (by + py) * pw + bx
                            pbuf[off : off + 8] = bytes(pixels8[py * 8 : py * 8 + 8])

    if len(comps) == 1:
        cid, hs, vs, _ = comps[0]
        pw = mcus_x * hs * 8
        pbuf = plane_bufs[cid]
        out = bytearray(width * height)
        for y in range(height):
            out[y * width : (y + 1) * width] = pbuf[y * pw : y * pw + width]
        return ImageBuffer(width, height, 1, out)

    # 3 components YCbCr -> RGB
    c_ids = [c[0] for c in comps]
    p0, p1, p2 = plane_bufs[c_ids[0]], plane_bufs[c_ids[1]], plane_bufs[c_ids[2]]
    hs0, vs0, _ = comp_map[c_ids[0]]
    hs1, vs1, _ = comp_map[c_ids[1]]
    hs2, vs2, _ = comp_map[c_ids[2]]
    pw0, pw1, pw2 = mcus_x * hs0 * 8, mcus_x * hs1 * 8, mcus_x * hs2 * 8
    out = bytearray(width * height * 3)
    for y in range(height):
        y1 = (y * vs1) // max_v
        y2 = (y * vs2) // max_v
        y0 = (y * vs0) // max_v
        for x in range(width):
            yv = p0[y0 * pw0 + (x * hs0) // max_h]
            cb = p1[y1 * pw1 + (x * hs1) // max_h] - 128
            cr = p2[y2 * pw2 + (x * hs2) // max_h] - 128
            r = int(yv + 1.402 * cr)
            g = int(yv - 0.344136 * cb - 0.714136 * cr)
            b = int(yv + 1.772 * cb)
            idx = (y * width + x) * 3
            out[idx] = 0 if r < 0 else (255 if r > 255 else r)
            out[idx + 1] = 0 if g < 0 else (255 if g > 255 else g)
            out[idx + 2] = 0 if b < 0 else (255 if b > 255 else b)
    return ImageBuffer(width, height, 3, out)


def decode_image(source: bytes | pathlib.Path | ImageBuffer) -> ImageBuffer:
    """Decode PNG, PGM/PPM, or baseline JPEG bytes/path into an ImageBuffer."""
    if isinstance(source, ImageBuffer):
        return source
    if isinstance(source, pathlib.Path):
        source = source.read_bytes()
    if not isinstance(source, (bytes, bytearray)):
        raise TypeError("Imagem deve ser bytes, Path ou ImageBuffer")
    data = bytes(source)
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return decode_png(data)
    if data[:2] in (b"P2", b"P3", b"P5", b"P6"):
        return decode_pnm(data)
    if data.startswith(b"\xff\xd8"):
        return decode_jpeg_baseline(data)
    raise ValueError("Formato de imagem não reconhecido (use PNG, PGM, PPM ou JPEG)")


# ---------------------------------------------------------------------------
# EXIF Metadata Inspection & Lossless Privacy Stripping
# ---------------------------------------------------------------------------


def inspect_jpeg_metadata(data: bytes | pathlib.Path) -> dict[str, Any]:
    """Inspect JPEG bytes for privacy-sensitive EXIF metadata (never mutates input).

    Returns ``{"exif": bool, "gps": bool, "aparelho": bool, "data": bool,
    "orientacao": int | None, "removidos": list[str]}``.
    """
    raw = data.read_bytes() if isinstance(data, pathlib.Path) else bytes(data)
    out: dict[str, Any] = {
        "exif": False,
        "gps": False,
        "aparelho": False,
        "data": False,
        "orientacao": None,
        "removidos": [],
    }
    if len(raw) < 4 or raw[:2] != b"\xff\xd8":
        return out

    i = 2
    n = len(raw)
    removidos: list[str] = []
    while i + 4 <= n:
        if raw[i] != 0xFF:
            break
        while i < n - 1 and raw[i + 1] == 0xFF:
            i += 1
        if i >= n - 1:
            break
        marker = raw[i + 1]
        if marker in (0xDA, 0xD9):
            break
        seg_len = struct.unpack(">H", raw[i + 2 : i + 4])[0]
        seg_end = min(n, i + 2 + seg_len)
        if marker == 0xE1 and raw[i + 4 : i + 10] == b"Exif\x00\x00":
            out["exif"] = True
            tiff = raw[i + 10 : seg_end]
            if len(tiff) >= 8 and tiff[:2] in (b"II", b"MM"):
                endian = "<" if tiff[:2] == b"II" else ">"
                ifd_off = struct.unpack(f"{endian}I", tiff[4:8])[0]
                if ifd_off + 2 <= len(tiff):
                    count = struct.unpack(f"{endian}H", tiff[ifd_off : ifd_off + 2])[0]
                    for idx in range(count):
                        pos = ifd_off + 2 + idx * 12
                        if pos + 12 > len(tiff):
                            break
                        tag = struct.unpack(f"{endian}H", tiff[pos : pos + 2])[0]
                        if tag == 0x8825:
                            out["gps"] = True
                        elif tag in (0x010F, 0x0110):
                            out["aparelho"] = True
                        elif tag == 0x0132:
                            out["data"] = True
                        elif tag == 0x0112:
                            out["orientacao"] = struct.unpack(f"{endian}H", tiff[pos + 8 : pos + 10])[0]
            removidos.append("Exif")
        elif marker == 0xE1:
            removidos.append("XMP" if b"adobe" in raw[i + 4 : min(i + 32, seg_end)].lower() else "APP1")
        elif marker == 0xFE:
            removidos.append("comentario")
        elif 0xE3 <= marker <= 0xEF:
            removidos.append(f"APP{marker - 0xE0}")
        i = seg_end

    out["removidos"] = list(dict.fromkeys(removidos))
    return out


def strip_metadata_safely(image_bytes: bytes) -> tuple[bytes, dict[str, Any]]:
    """Inspect metadata and return `(clean_bytes, meta_summary)` using `strip_image_metadata_bytes`."""
    if image_bytes.startswith(b"\xff\xd8"):
        meta = inspect_jpeg_metadata(image_bytes)
        try:
            cleaned = strip_image_metadata_bytes(image_bytes, keep_orientation=True, keep_icc=True)
        except Exception:
            cleaned = image_bytes
        return cleaned, meta
    if image_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        try:
            cleaned = strip_image_metadata_bytes(image_bytes)
        except Exception:
            cleaned = image_bytes
        changed = len(cleaned) != len(image_bytes)
        return cleaned, {
            "exif": False,
            "gps": False,
            "aparelho": False,
            "data": False,
            "orientacao": None,
            "removidos": ["PNG-chunks"] if changed else [],
        }
    return image_bytes, {
        "exif": False,
        "gps": False,
        "aparelho": False,
        "data": False,
        "orientacao": None,
        "removidos": [],
    }


def _apply_exif_orientation(img: ImageBuffer, orientation: int | None) -> ImageBuffer:
    if orientation == 3:
        return img.rotate_180()
    if orientation == 6:
        return img.rotate_90_cw()
    if orientation == 8:
        return img.rotate_270_cw()
    return img


# ---------------------------------------------------------------------------
# Dot-Matrix Filter (filtroMatricial port) + Otsu / Sauvola Binarization
# ---------------------------------------------------------------------------


def _sliding_min_1d(arr: list[int] | bytearray, length: int, r: int) -> list[int]:
    """O(N) 1D sliding minimum with window [i - r, i + r] clamped to [0, length - 1]."""
    if r <= 0:
        return list(arr)
    out = [0] * length
    dq: deque[int] = deque()
    # Pre-seed first r elements (positions 0..min(r-1, length-1))
    end_init = min(length, r)
    for j in range(end_init):
        v = arr[j]
        while dq and arr[dq[-1]] >= v:
            dq.pop()
        dq.append(j)
    for i in range(length):
        right = i + r
        if right < length:
            v = arr[right]
            while dq and arr[dq[-1]] >= v:
                dq.pop()
            dq.append(right)
        left_bound = i - r
        while dq and dq[0] < left_bound:
            dq.popleft()
        out[i] = arr[dq[0]]
    return out


def dot_matrix_filter(gray_or_rgb: ImageBuffer | bytes | list[list[int]], k: int = 3) -> ImageBuffer | list[list[int]]:
    """Classical `filtroMatricial`: max-channel + separable greyscale erosion + contrast stretch.

    Joins disconnected ink-jet / dot-matrix dots into solid strokes while turning tinted
    colored packaging backgrounds bright.
    """
    is_2d_list = isinstance(gray_or_rgb, list)
    if is_2d_list:
        h = len(gray_or_rgb)
        w = len(gray_or_rgb[0]) if h else 0
        buf = bytearray(w * h)
        for y, row in enumerate(gray_or_rgb):
            buf[y * w : (y + 1) * w] = bytes(int(v) & 0xFF for v in row)
        img = ImageBuffer(w, h, 1, buf)
    else:
        img = decode_image(gray_or_rgb)

    gray = img.to_max_channel()
    w, h = gray.width, gray.height
    k_int = max(1, int(k))
    r = (k_int - 1) >> 1

    if _np is not None and w > 0 and h > 0:  # pragma: no cover - optional acceleration
        arr = _np.frombuffer(gray.data, dtype=_np.uint8).reshape(h, w)
        if r > 0:
            pad_h = _np.pad(arr, ((0, 0), (r, r)), mode="edge")
            win_h = _np.lib.stride_tricks.sliding_window_view(pad_h, 2 * r + 1, axis=1)
            horiz = win_h.min(axis=2)
            pad_v = _np.pad(horiz, ((r, r), (0, 0)), mode="edge")
            win_v = _np.lib.stride_tricks.sliding_window_view(pad_v, 2 * r + 1, axis=0)
            eroded = win_v.min(axis=2)
        else:
            eroded = arr
        lo = int(eroded.min())
        hi = int(eroded.max())
        if hi > lo:
            stretched = ((eroded.astype(_np.float32) - lo) * (255.0 / (hi - lo))).clip(0, 255).astype(_np.uint8)
        else:
            stretched = eroded
        res = ImageBuffer(w, h, 1, bytearray(stretched.tobytes()))
    else:
        src = gray.data
        if r == 0:
            eroded = bytearray(src)
        else:
            tmp = bytearray(w * h)
            for y in range(h):
                off = y * w
                row = src[off : off + w]
                tmp[off : off + w] = bytes(_sliding_min_1d(row, w, r))
            eroded = bytearray(w * h)
            for x in range(w):
                col = [tmp[y * w + x] for y in range(h)]
                col_min = _sliding_min_1d(col, h, r)
                for y in range(h):
                    eroded[y * w + x] = col_min[y]
        lo = min(eroded) if eroded else 0
        hi = max(eroded) if eroded else 0
        if hi > lo:
            scale = 255.0 / (hi - lo)
            out = bytearray(int((v - lo) * scale + 0.5) for v in eroded)
        else:
            out = eroded
        res = ImageBuffer(w, h, 1, out)

    if is_2d_list:
        return [list(res.data[y * w : (y + 1) * w]) for y in range(h)]
    return res


def otsu_threshold(gray: ImageBuffer) -> int:
    """Compute global Otsu threshold maximizing between-class variance."""
    g = gray.to_gray() if gray.channels != 1 else gray
    hist = [0] * 256
    for v in g.data:
        hist[v] += 1
    total = len(g.data)
    if total == 0:
        return 128
    sum_all = sum(i * hist[i] for i in range(256))
    sum_b = 0.0
    w_b = 0
    best_var = -1.0
    thresh = 128
    for t in range(256):
        w_b += hist[t]
        if w_b == 0:
            continue
        w_f = total - w_b
        if w_f == 0:
            break
        sum_b += t * hist[t]
        m_b = sum_b / w_b
        m_f = (sum_all - sum_b) / w_f
        var_between = w_b * w_f * (m_b - m_f) ** 2
        if var_between > best_var:
            best_var = var_between
            thresh = t
    return thresh


def binarize_otsu(image: ImageBuffer, invert: bool = False) -> ImageBuffer:
    """Binarize image into foreground=255 (ink) and background=0 using Otsu threshold."""
    g = image.to_gray() if image.channels != 1 else image
    t = otsu_threshold(g)
    out = bytearray(len(g.data))
    if invert:
        for i, v in enumerate(g.data):
            out[i] = 255 if v > t else 0
    else:
        for i, v in enumerate(g.data):
            out[i] = 255 if v <= t else 0
    return ImageBuffer(g.width, g.height, 1, out)


def binarize_sauvola(
    image: ImageBuffer,
    window: int = 25,
    k: float = 0.22,
    r: float = 128.0,
    min_std: float = 6.0,
) -> ImageBuffer:
    """Adaptive local binarization using O(W*H) summed-area integral tables (Sauvola 2000).

    Foreground (dark ink) pixels are output as 255, background as 0.
    """
    g = image.to_gray() if image.channels != 1 else image
    w, h = g.width, g.height
    if w == 0 or h == 0:
        return ImageBuffer(w, h, 1, bytearray())

    # Integral images of size (h + 1) x (w + 1)
    stride = w + 1
    integ = [0] * ((h + 1) * stride)
    integ2 = [0] * ((h + 1) * stride)
    d = g.data
    for y in range(1, h + 1):
        row_sum = 0
        row_sum2 = 0
        src_off = (y - 1) * w
        cur_off = y * stride
        prev_off = (y - 1) * stride
        for x in range(1, w + 1):
            v = d[src_off + x - 1]
            row_sum += v
            row_sum2 += v * v
            integ[cur_off + x] = integ[prev_off + x] + row_sum
            integ2[cur_off + x] = integ2[prev_off + x] + row_sum2

    half = max(3, int(window) // 2)
    global_t = otsu_threshold(g)
    out = bytearray(w * h)
    for y in range(h):
        y0 = max(0, y - half)
        y1 = min(h, y + half + 1)
        off0 = y0 * stride
        off1 = y1 * stride
        row_out = y * w
        for x in range(w):
            x0 = max(0, x - half)
            x1 = min(w, x + half + 1)
            area = (y1 - y0) * (x1 - x0)
            s = integ[off1 + x1] - integ[off0 + x1] - integ[off1 + x0] + integ[off0 + x0]
            s2 = integ2[off1 + x1] - integ2[off0 + x1] - integ2[off1 + x0] + integ2[off0 + x0]
            mean = s / area
            var = max(0.0, s2 / area - mean * mean)
            std = math.sqrt(var)
            if std < min_std:
                # Flat region: defer to global threshold biased away from noise
                thresh = min(mean - 8.0, float(global_t))
            else:
                thresh = mean * (1.0 + k * (std / r - 1.0))
            out[row_out + x] = 255 if d[row_out + x] < thresh else 0
    return ImageBuffer(w, h, 1, out)


# ---------------------------------------------------------------------------
# 1D Barcode Scanline Decoder (EAN-13, EAN-8, UPC-A)
# ---------------------------------------------------------------------------

# Digit run-length patterns (7 modules per digit across 4 alternating runs)
_EAN_L_RUNS: tuple[tuple[int, int, int, int], ...] = (
    (3, 2, 1, 1),  # 0
    (2, 2, 2, 1),  # 1
    (2, 1, 2, 2),  # 2
    (1, 4, 1, 1),  # 3
    (1, 1, 3, 2),  # 4
    (1, 2, 3, 1),  # 5
    (1, 1, 1, 4),  # 6
    (1, 3, 1, 2),  # 7
    (1, 2, 1, 3),  # 8
    (3, 1, 1, 2),  # 9
)

# G-code is reverse of L-code (in run lengths)
_EAN_G_RUNS: tuple[tuple[int, int, int, int], ...] = tuple(tuple(reversed(p)) for p in _EAN_L_RUNS)

# Parity map for first digit of EAN-13 (0=L, 1=G)
_EAN13_PARITY: dict[tuple[int, ...], str] = {
    (0, 0, 0, 0, 0, 0): "0",
    (0, 0, 1, 0, 1, 1): "1",
    (0, 0, 1, 1, 0, 1): "2",
    (0, 0, 1, 1, 1, 0): "3",
    (0, 1, 0, 0, 1, 1): "4",
    (0, 1, 1, 0, 0, 1): "5",
    (0, 1, 1, 1, 0, 0): "6",
    (0, 1, 0, 1, 0, 1): "7",
    (0, 1, 0, 1, 1, 0): "8",
    (0, 1, 1, 0, 1, 0): "9",
}


def _decode_digit_runs(runs: list[int], allow_g: bool) -> tuple[str, int, float] | None:
    """Decode one 4-run (7-module) EAN digit using bar+space edge-to-edge invariants.

    Returns ``(digit_char, parity_0L_1G, error)`` or ``None``.
    """
    total = sum(runs)
    if total < 4:
        return None
    scale = 7.0 / total
    n0, n1, n2, n3 = runs[0] * scale, runs[1] * scale, runs[2] * scale, runs[3] * scale
    # Edge-to-edge invariants (e1 = r0+r1, e2 = r1+r2) resist bar-width growth/shrinkage
    e1 = n0 + n1
    e2 = n1 + n2

    best: tuple[str, int, float] | None = None
    for d, pat in enumerate(_EAN_L_RUNS):
        pe1 = pat[0] + pat[1]
        pe2 = pat[1] + pat[2]
        err = abs(e1 - pe1) + abs(e2 - pe2) + 0.35 * (
            abs(n0 - pat[0]) + abs(n1 - pat[1]) + abs(n2 - pat[2]) + abs(n3 - pat[3])
        )
        if best is None or err < best[2]:
            best = (str(d), 0, err)
    if allow_g:
        for d, pat in enumerate(_EAN_G_RUNS):
            pe1 = pat[0] + pat[1]
            pe2 = pat[1] + pat[2]
            err = abs(e1 - pe1) + abs(e2 - pe2) + 0.35 * (
                abs(n0 - pat[0]) + abs(n1 - pat[1]) + abs(n2 - pat[2]) + abs(n3 - pat[3])
            )
            if best is None or err < best[2]:
                best = (str(d), 1, err)
    if best is None or best[2] > 2.4:
        return None
    return best


def _scanline_binarize_adaptive(line: list[int]) -> list[int]:
    """Local sliding min/max midpoint binarization for a 1D scanline (1 = dark bar, 0 = space)."""
    n = len(line)
    if n < 30:
        return []
    win = max(16, min(64, n // 10))
    half = win // 2
    out = [0] * n
    # Prefix min/max or sliding blocks
    for i in range(n):
        a = 0 if i < half else i - half
        b = n if i + half >= n else i + half + 1
        seg = line[a:b]
        lo = min(seg)
        hi = max(seg)
        if hi - lo < 22:
            out[i] = 0
        else:
            out[i] = 1 if line[i] < (lo + hi) * 0.5 else 0
    return out


def _run_lengths(bits: list[int]) -> list[tuple[int, int]]:
    """Convert binary scanline into [(value, length), ...]."""
    if not bits:
        return []
    runs: list[tuple[int, int]] = []
    cur = bits[0]
    cnt = 1
    for v in bits[1:]:
        if v == cur:
            cnt += 1
        else:
            runs.append((cur, cnt))
            cur = v
            cnt = 1
    runs.append((cur, cnt))
    return runs


def _guard_ok(r0: int, r1: int, r2: int) -> bool:
    lo = min(r0, r1, r2)
    hi = max(r0, r1, r2)
    return lo >= 1 and hi <= max(2, int(2.6 * lo + 0.5))


def _center_guard_ok(r: list[int], unit: float) -> bool:
    if len(r) != 5:
        return False
    lo = min(r)
    hi = max(r)
    return lo >= 1 and hi <= max(2, int(2.6 * lo + 0.5)) and abs((sum(r) / 5.0) - unit) <= max(1.5, 0.7 * unit)


def _decode_runs_1d(runs: list[tuple[int, int]]) -> list[tuple[str, str]]:
    """Attempt EAN-13 (59 runs) and EAN-8 (43 runs) decoding from a single run-length stream."""
    found: list[tuple[str, str]] = []
    nr = len(runs)
    for idx in range(nr):
        val, r0 = runs[idx]
        if val != 1:
            continue
        # EAN-13: 59 runs (start 3 + left 24 + mid 5 + right 24 + end 3) + quiet zones
        if idx + 59 <= nr:
            lens = [runs[idx + k][1] for k in range(59)]
            if _guard_ok(lens[0], lens[1], lens[2]) and _guard_ok(lens[56], lens[57], lens[58]):
                unit = (sum(lens[0:3]) + sum(lens[27:32]) + sum(lens[56:59])) / 11.0
                q_left = idx == 0 or (runs[idx - 1][0] == 0 and runs[idx - 1][1] >= max(2, int(2.5 * unit)))
                q_right = (idx + 59 == nr) or (runs[idx + 59][0] == 0 and runs[idx + 59][1] >= max(2, int(2.5 * unit)))
                if unit >= 0.9 and q_left and q_right and _center_guard_ok(lens[27:32], unit):
                    left_digits: list[str] = []
                    parities: list[int] = []
                    ok = True
                    for d_i in range(6):
                        res = _decode_digit_runs(lens[3 + d_i * 4 : 7 + d_i * 4], allow_g=True)
                        if res is None:
                            ok = False
                            break
                        left_digits.append(res[0])
                        parities.append(res[1])
                    if ok and tuple(parities) in _EAN13_PARITY:
                        first_digit = _EAN13_PARITY[tuple(parities)]
                        right_digits: list[str] = []
                        for d_i in range(6):
                            res = _decode_digit_runs(lens[32 + d_i * 4 : 36 + d_i * 4], allow_g=False)
                            if res is None:
                                ok = False
                                break
                            right_digits.append(res[0])
                        if ok:
                            code = first_digit + "".join(left_digits) + "".join(right_digits)
                            if is_valid_ean(code):
                                fmt = "UPC-A" if code.startswith("0") else "EAN-13"
                                found.append((fmt, code))
        # EAN-8: 43 runs (start 3 + left 16 + mid 5 + right 16 + end 3) + quiet zones
        if idx + 43 <= nr:
            lens = [runs[idx + k][1] for k in range(43)]
            if _guard_ok(lens[0], lens[1], lens[2]) and _guard_ok(lens[40], lens[41], lens[42]):
                unit = (sum(lens[0:3]) + sum(lens[19:24]) + sum(lens[40:43])) / 11.0
                q_left = idx == 0 or (runs[idx - 1][0] == 0 and runs[idx - 1][1] >= max(2, int(2.5 * unit)))
                q_right = (idx + 43 == nr) or (runs[idx + 43][0] == 0 and runs[idx + 43][1] >= max(2, int(2.5 * unit)))
                if unit >= 0.9 and q_left and q_right and _center_guard_ok(lens[19:24], unit):
                    left_d: list[str] = []
                    right_d: list[str] = []
                    ok = True
                    for d_i in range(4):
                        res = _decode_digit_runs(lens[3 + d_i * 4 : 7 + d_i * 4], allow_g=False)
                        if res is None:
                            ok = False
                            break
                        left_d.append(res[0])
                    if ok:
                        for d_i in range(4):
                            res = _decode_digit_runs(lens[24 + d_i * 4 : 28 + d_i * 4], allow_g=False)
                            if res is None:
                                ok = False
                                break
                            right_d.append(res[0])
                    if ok:
                        code = "".join(left_d) + "".join(right_d)
                        if is_valid_ean(code):
                            found.append(("EAN-8", code))
    return found


def decode_ean_scanlines(image: ImageBuffer | bytes | pathlib.Path) -> list[dict[str, Any]]:
    """Deterministic multi-row horizontal & vertical 1D scanline decoder for EAN-13, EAN-8, UPC-A.

    Performs adaptive 1D bar/space quantization, run-length 101/01010 guard-bar detection,
    L/G/R edge-to-edge parity decoding, check-digit validation, and scale-barcode decoding
    via ``normalize.parse_scale_barcode``.
    """
    img = decode_image(image).to_gray()
    w, h = img.width, img.height
    d = img.data
    votes: dict[str, dict[str, Any]] = {}

    def _record(fmt: str, code: str, orient: str) -> None:
        entry = votes.get(code)
        if entry is None:
            bal = parse_scale_barcode(code) if len(code) == 13 and code.startswith("2") else None
            entry = {
                "formato": fmt,
                "codigo": code,
                "gtin": code,
                "upc_a": code[1:] if len(code) == 13 and code.startswith("0") else None,
                "balanca": bal,
                "votos": 0,
                "orientacoes": set(),
            }
            votes[code] = entry
        entry["votos"] += 1
        entry["orientacoes"].add(orient)

    def _scan_line(vals: list[int], orient: str) -> None:
        # Try both adaptive local midpoint and global Otsu-like midpoint
        bits_list = [_scanline_binarize_adaptive(vals)]
        lo, hi = min(vals), max(vals)
        if hi - lo >= 24:
            mid = (lo + hi) * 0.5
            bits_list.append([1 if v < mid else 0 for v in vals])
        for bits in bits_list:
            if not bits:
                continue
            for seq_bits in (bits, bits[::-1]):
                runs = _run_lengths(seq_bits)
                for fmt, code in _decode_runs_1d(runs):
                    _record(fmt, code, orient)

    # Sample horizontal rows (dense coverage across height)
    step_y = max(1, h // 48)
    for y in range(0, h, step_y):
        off = y * w
        _scan_line(list(d[off : off + w]), "horizontal")

    # Sample vertical columns (handles 90/270-degree rotated barcodes)
    step_x = max(1, w // 48)
    for x in range(0, w, step_x):
        _scan_line([d[y * w + x] for y in range(h)], "vertical")

    filtered = [
        r for r in votes.values()
        if r["votos"] >= (3 if r["formato"] == "EAN-8" else 2)
    ]
    results = sorted(filtered, key=lambda r: (-(1 if len(r["codigo"]) == 13 else 0), -r["votos"], r["codigo"]))
    for r in results:
        r["orientacoes"] = sorted(r["orientacoes"])
    return results


# ---------------------------------------------------------------------------
# Classical Glyph Templates (12x16 normalized + 4x4 zoning + holes/crossings)
# ---------------------------------------------------------------------------

# Crisp 7x11 canonical pixel masks (uppercase + digits + date punctuation)
_BASE_FONT_7X11: dict[str, tuple[str, ...]] = {
    "0": (
        ".#####.",
        "##...##",
        "##..###",
        "##.#.##",
        "##.#.##",
        "###..##",
        "##...##",
        "##...##",
        "##...##",
        "##...##",
        ".#####.",
    ),
    "1": (
        "...##..",
        "..###..",
        ".####..",
        "...##..",
        "...##..",
        "...##..",
        "...##..",
        "...##..",
        "...##..",
        "...##..",
        ".######",
    ),
    "2": (
        ".#####.",
        "##...##",
        ".....##",
        ".....##",
        "....##.",
        "...##..",
        "..##...",
        ".##....",
        "##.....",
        "##.....",
        "#######",
    ),
    "3": (
        ".#####.",
        "##...##",
        ".....##",
        ".....##",
        "..####.",
        ".....##",
        ".....##",
        ".....##",
        ".....##",
        "##...##",
        ".#####.",
    ),
    "4": (
        "....##.",
        "...###.",
        "..####.",
        ".##.##.",
        "##..##.",
        "##..##.",
        "#######",
        "....##.",
        "....##.",
        "....##.",
        "....##.",
    ),
    "5": (
        "#######",
        "##.....",
        "##.....",
        "##.....",
        "######.",
        ".....##",
        ".....##",
        ".....##",
        ".....##",
        "##...##",
        ".#####.",
    ),
    "6": (
        ".#####.",
        "##...##",
        "##.....",
        "##.....",
        "######.",
        "##...##",
        "##...##",
        "##...##",
        "##...##",
        "##...##",
        ".#####.",
    ),
    "7": (
        "#######",
        "##...##",
        ".....##",
        "....##.",
        "....##.",
        "...##..",
        "...##..",
        "..##...",
        "..##...",
        "..##...",
        "..##...",
    ),
    "8": (
        ".#####.",
        "##...##",
        "##...##",
        "##...##",
        ".#####.",
        "##...##",
        "##...##",
        "##...##",
        "##...##",
        "##...##",
        ".#####.",
    ),
    "9": (
        ".#####.",
        "##...##",
        "##...##",
        "##...##",
        "##...##",
        ".######",
        ".....##",
        ".....##",
        ".....##",
        "##...##",
        ".#####.",
    ),
    "/": (
        ".....##",
        ".....##",
        "....##.",
        "....##.",
        "...##..",
        "...##..",
        "..##...",
        "..##...",
        ".##....",
        "##.....",
        "##.....",
    ),
    "-": (
        ".......",
        ".......",
        ".......",
        ".......",
        ".......",
        ".#####.",
        ".......",
        ".......",
        ".......",
        ".......",
        ".......",
    ),
    ".": (
        ".......",
        ".......",
        ".......",
        ".......",
        ".......",
        ".......",
        ".......",
        ".......",
        ".......",
        "..##...",
        "..##...",
    ),
    ",": (
        ".......",
        ".......",
        ".......",
        ".......",
        ".......",
        ".......",
        ".......",
        ".......",
        "...##..",
        "...##..",
        "..##...",
    ),
    ":": (
        ".......",
        ".......",
        "..##...",
        "..##...",
        ".......",
        ".......",
        ".......",
        "..##...",
        "..##...",
        ".......",
        ".......",
    ),
    "A": (
        "..###..",
        ".##.##.",
        "##...##",
        "##...##",
        "##...##",
        "#######",
        "##...##",
        "##...##",
        "##...##",
        "##...##",
        "##...##",
    ),
    "B": (
        "######.",
        "##...##",
        "##...##",
        "##...##",
        "######.",
        "##...##",
        "##...##",
        "##...##",
        "##...##",
        "##...##",
        "######.",
    ),
    "C": (
        ".#####.",
        "##...##",
        "##.....",
        "##.....",
        "##.....",
        "##.....",
        "##.....",
        "##.....",
        "##.....",
        "##...##",
        ".#####.",
    ),
    "D": (
        "#####..",
        "##..##.",
        "##...##",
        "##...##",
        "##...##",
        "##...##",
        "##...##",
        "##...##",
        "##...##",
        "##..##.",
        "#####..",
    ),
    "E": (
        "#######",
        "##.....",
        "##.....",
        "##.....",
        "######.",
        "##.....",
        "##.....",
        "##.....",
        "##.....",
        "##.....",
        "#######",
    ),
    "F": (
        "#######",
        "##.....",
        "##.....",
        "##.....",
        "######.",
        "##.....",
        "##.....",
        "##.....",
        "##.....",
        "##.....",
        "##.....",
    ),
    "G": (
        ".#####.",
        "##...##",
        "##.....",
        "##.....",
        "##.....",
        "##..###",
        "##...##",
        "##...##",
        "##...##",
        "##...##",
        ".#####.",
    ),
    "H": (
        "##...##",
        "##...##",
        "##...##",
        "##...##",
        "#######",
        "##...##",
        "##...##",
        "##...##",
        "##...##",
        "##...##",
        "##...##",
    ),
    "I": (
        ".#####.",
        "...##..",
        "...##..",
        "...##..",
        "...##..",
        "...##..",
        "...##..",
        "...##..",
        "...##..",
        "...##..",
        ".#####.",
    ),
    "J": (
        "..#####",
        ".....##",
        ".....##",
        ".....##",
        ".....##",
        ".....##",
        ".....##",
        "##...##",
        "##...##",
        "##...##",
        ".#####.",
    ),
    "K": (
        "##...##",
        "##..##.",
        "##.##..",
        "####...",
        "###....",
        "###....",
        "####...",
        "##.##..",
        "##..##.",
        "##...##",
        "##...##",
    ),
    "L": (
        "##.....",
        "##.....",
        "##.....",
        "##.....",
        "##.....",
        "##.....",
        "##.....",
        "##.....",
        "##.....",
        "##.....",
        "#######",
    ),
    "M": (
        "##...##",
        "###.###",
        "#######",
        "#######",
        "##.#.##",
        "##...##",
        "##...##",
        "##...##",
        "##...##",
        "##...##",
        "##...##",
    ),
    "N": (
        "##...##",
        "###..##",
        "####.##",
        "#######",
        "##.####",
        "##..###",
        "##...##",
        "##...##",
        "##...##",
        "##...##",
        "##...##",
    ),
    "O": (
        ".#####.",
        "##...##",
        "##...##",
        "##...##",
        "##...##",
        "##...##",
        "##...##",
        "##...##",
        "##...##",
        "##...##",
        ".#####.",
    ),
    "P": (
        "######.",
        "##...##",
        "##...##",
        "##...##",
        "######.",
        "##.....",
        "##.....",
        "##.....",
        "##.....",
        "##.....",
        "##.....",
    ),
    "Q": (
        ".#####.",
        "##...##",
        "##...##",
        "##...##",
        "##...##",
        "##...##",
        "##...##",
        "##.#.##",
        "##..###",
        "##...##",
        ".#####.",
    ),
    "R": (
        "######.",
        "##...##",
        "##...##",
        "##...##",
        "######.",
        "####...",
        "##.##..",
        "##..##.",
        "##...##",
        "##...##",
        "##...##",
    ),
    "S": (
        ".#####.",
        "##...##",
        "##.....",
        "##.....",
        ".#####.",
        ".....##",
        ".....##",
        ".....##",
        ".....##",
        "##...##",
        ".#####.",
    ),
    "T": (
        "#######",
        "...##..",
        "...##..",
        "...##..",
        "...##..",
        "...##..",
        "...##..",
        "...##..",
        "...##..",
        "...##..",
        "...##..",
    ),
    "U": (
        "##...##",
        "##...##",
        "##...##",
        "##...##",
        "##...##",
        "##...##",
        "##...##",
        "##...##",
        "##...##",
        "##...##",
        ".#####.",
    ),
    "V": (
        "##...##",
        "##...##",
        "##...##",
        "##...##",
        "##...##",
        "##...##",
        "##...##",
        ".##.##.",
        ".##.##.",
        "..###..",
        "...#...",
    ),
    "W": (
        "##...##",
        "##...##",
        "##...##",
        "##...##",
        "##...##",
        "##.#.##",
        "#######",
        "#######",
        "###.###",
        "##...##",
        "##...##",
    ),
    "X": (
        "##...##",
        "##...##",
        ".##.##.",
        "..###..",
        "...#...",
        "...#...",
        "..###..",
        ".##.##.",
        "##...##",
        "##...##",
        "##...##",
    ),
    "Y": (
        "##...##",
        "##...##",
        ".##.##.",
        "..###..",
        "...#...",
        "...##..",
        "...##..",
        "...##..",
        "...##..",
        "...##..",
        "...##..",
    ),
    "Z": (
        "#######",
        ".....##",
        "....##.",
        "...##..",
        "...##..",
        "..##...",
        ".##....",
        ".##....",
        "##.....",
        "##.....",
        "#######",
    ),
    "$": (
        "...#...",
        ".#####.",
        "##.#...",
        "##.#...",
        ".#####.",
        "...#.##",
        "...#.##",
        ".#####.",
        "...#...",
        ".......",
        ".......",
    ),
}

_GLYPH_W = 12
_GLYPH_H = 16


def _tight_crop_mask(mask: list[int], w: int, h: int) -> tuple[list[int], int, int]:
    x0, y0, x1, y1 = w, h, -1, -1
    for y in range(h):
        row = y * w
        for x in range(w):
            if mask[row + x]:
                if x < x0:
                    x0 = x
                if x > x1:
                    x1 = x
                if y < y0:
                    y0 = y
                if y > y1:
                    y1 = y
    if x1 < x0:
        return [0] * (w * h), w, h
    nw, nh = x1 - x0 + 1, y1 - y0 + 1
    out = [0] * (nw * nh)
    for y in range(nh):
        out[y * nw : (y + 1) * nw] = mask[(y0 + y) * w + x0 : (y0 + y) * w + x1 + 1]
    return out, nw, nh


def _resample_glyph(mask: list[int], sw: int, sh: int, dw: int = _GLYPH_W, dh: int = _GLYPH_H) -> list[float]:
    """Resample binary glyph mask to dw x dh float [0..1] grid using area/bilinear sampling."""
    out = [0.0] * (dw * dh)
    sx = sw / dw
    sy = sh / dh
    for dy in range(dh):
        y0 = dy * sy
        y1 = min(float(sh), (dy + 1) * sy)
        iy0 = int(math.floor(y0))
        iy1 = min(sh - 1, int(math.floor(max(y0, y1 - 1e-6))))
        for dx in range(dw):
            x0 = dx * sx
            x1 = min(float(sw), (dx + 1) * sx)
            ix0 = int(math.floor(x0))
            ix1 = min(sw - 1, int(math.floor(max(x0, x1 - 1e-6))))
            acc = 0.0
            cnt = 0
            for py in range(iy0, iy1 + 1):
                for px in range(ix0, ix1 + 1):
                    acc += mask[py * sw + px]
                    cnt += 1
            out[dy * dw + dx] = acc / cnt if cnt else 0.0
    return out


def _zoning_4x4(grid: list[float]) -> list[float]:
    """Compute normalized 4x4 spatial density descriptor (16 values) on a 12x16 grid."""
    zones = [0.0] * 16
    for zy in range(4):
        for zx in range(4):
            s = 0.0
            for py in range(zy * 4, (zy + 1) * 4):
                for px in range(zx * 3, (zx + 1) * 3):
                    s += grid[py * _GLYPH_W + px]
            zones[zy * 4 + zx] = s / 12.0
    norm = math.sqrt(sum(v * v for v in zones))
    if norm > 1e-9:
        zones = [v / norm for v in zones]
    return zones


def _count_holes(mask: list[int], w: int, h: int) -> int:
    """Count enclosed background holes inside a binary glyph mask via border flood-fill."""
    pw, ph = w + 2, h + 2
    vis = bytearray(pw * ph)
    for y in range(h):
        for x in range(w):
            if mask[y * w + x]:
                vis[(y + 1) * pw + (x + 1)] = 2  # foreground barrier

    def _fill(sx: int, sy: int) -> None:
        stack = [sy * pw + sx]
        vis[sy * pw + sx] = 1
        while stack:
            p = stack.pop()
            x, y = p % pw, p // pw
            if x > 0 and vis[p - 1] == 0:
                vis[p - 1] = 1
                stack.append(p - 1)
            if x + 1 < pw and vis[p + 1] == 0:
                vis[p + 1] = 1
                stack.append(p + 1)
            if y > 0 and vis[p - pw] == 0:
                vis[p - pw] = 1
                stack.append(p - pw)
            if y + 1 < ph and vis[p + pw] == 0:
                vis[p + pw] = 1
                stack.append(p + pw)

    _fill(0, 0)
    holes = 0
    for y in range(1, ph - 1):
        for x in range(1, pw - 1):
            p = y * pw + x
            if vis[p] == 0:
                holes += 1
                _fill(x, y)
    return holes


def _stroke_crossings(grid: list[float]) -> tuple[int, int, int, int, int, int]:
    """Count foreground segments along 3 horizontal & 3 vertical scan probes on 12x16 grid."""
    def _h(row: int) -> int:
        c = 0
        prev = False
        off = row * _GLYPH_W
        for x in range(_GLYPH_W):
            cur = grid[off + x] >= 0.45
            if cur and not prev:
                c += 1
            prev = cur
        return c

    def _v(col: int) -> int:
        c = 0
        prev = False
        for y in range(_GLYPH_H):
            cur = grid[y * _GLYPH_W + col] >= 0.45
            if cur and not prev:
                c += 1
            prev = cur
        return c

    return (_h(3), _h(8), _h(12), _v(2), _v(6), _v(9))


@dataclass(frozen=True)
class _GlyphTemplate:
    char: str
    aspect: float
    grid: tuple[float, ...]
    mean: float
    norm: float
    zones: tuple[float, ...]
    holes: int
    crossings: tuple[int, int, int, int, int, int]


def _dilate_mask(mask: list[int], w: int, h: int) -> list[int]:
    out = [0] * (w * h)
    for y in range(h):
        for x in range(w):
            if mask[y * w + x]:
                for dy in (-1, 0, 1):
                    for dx in (-1, 0, 1):
                        nx, ny = x + dx, y + dy
                        if 0 <= nx < w and 0 <= ny < h:
                            out[ny * w + nx] = 1
    return out


def _build_template(ch: str, raw_mask: list[int], rw: int, rh: int) -> _GlyphTemplate:
    tight, tw, th = _tight_crop_mask(raw_mask, rw, rh)
    grid = _resample_glyph(tight, tw, th)
    mean = sum(grid) / len(grid)
    norm = math.sqrt(sum((v - mean) ** 2 for v in grid)) or 1.0
    return _GlyphTemplate(
        char=ch,
        aspect=tw / max(1, th),
        grid=tuple(grid),
        mean=mean,
        norm=norm,
        zones=tuple(_zoning_4x4(grid)),
        holes=_count_holes(tight, tw, th),
        crossings=_stroke_crossings(grid),
    )


def _init_templates() -> list[_GlyphTemplate]:
    templates: list[_GlyphTemplate] = []
    for ch, rows in _BASE_FONT_7X11.items():
        rh = len(rows)
        rw = len(rows[0])
        raw = [1 if c == "#" else 0 for row in rows for c in row]
        templates.append(_build_template(ch, raw, rw, rh))
        # Also include a thicker/eroded variant (padded first so dilation expands cleanly)
        if ch not in (".", ",", "-", ":"):
            pw, ph = rw + 2, rh + 2
            padded = [0] * (pw * ph)
            for y in range(rh):
                for x in range(rw):
                    padded[(y + 1) * pw + (x + 1)] = raw[y * rw + x]
            templates.append(_build_template(ch, _dilate_mask(padded, pw, ph), pw, ph))
    return templates


_TEMPLATES: list[_GlyphTemplate] = _init_templates()


def _match_glyph(
    mask: list[int],
    gw: int,
    gh: int,
    rel_y0: float,
    rel_y1: float,
    line_h: int,
) -> tuple[str, float]:
    """Classify a single segmented binary glyph mask using 12x16 NCC + 4x4 zoning + structure."""
    if gw <= 0 or gh <= 0:
        return ("", 0.0)
    fill = sum(mask) / (gw * gh)
    if fill < 0.05:
        return ("", 0.0)

    aspect = gw / max(1, gh)
    rel_h = gh / max(1.0, float(line_h))

    # Immediate structural checks for punctuation
    if rel_h < 0.36:
        if aspect >= 1.35 and rel_y0 >= 0.25 and rel_y1 <= 0.80:
            return ("-", 0.92)
        if rel_y1 >= 0.72 and aspect <= 1.35:
            # Distinguish comma (taller/tailed) vs period
            if gh >= 4 and aspect < 0.85 and rel_h > 0.22:
                return (",", 0.80)
            return (".", 0.90)
        if aspect >= 1.4:
            return ("-", 0.82)
        return (".", 0.75)

    # Check colon ':' (two vertically separated blobs with empty middle band)
    if aspect <= 0.55 and rel_h >= 0.42:
        row_has = [any(mask[y * gw + x] for x in range(gw)) for y in range(gh)]
        mid_lo = gh // 3
        mid_hi = (2 * gh) // 3
        top_has = any(row_has[:mid_lo])
        bot_has = any(row_has[mid_hi:])
        mid_empty = not any(row_has[mid_lo:mid_hi]) if mid_hi > mid_lo else False
        if top_has and bot_has and mid_empty:
            return (":", 0.92)

    grid = _resample_glyph(mask, gw, gh)
    mean = sum(grid) / len(grid)
    norm = math.sqrt(sum((v - mean) ** 2 for v in grid)) or 1.0
    zones = _zoning_4x4(grid)
    holes = _count_holes(mask, gw, gh)
    cross = _stroke_crossings(grid)

    best_ch = "?"
    best_score = -1.0

    for tpl in _TEMPLATES:
        if tpl.char in (".", ",", "-", ":"):
            continue
        # Normalized cross-correlation on 12x16 bitmap
        ncc = sum((grid[i] - mean) * (tpl.grid[i] - tpl.mean) for i in range(len(grid))) / (norm * tpl.norm)
        # 4x4 zoning cosine similarity
        cos_z = sum(zones[i] * tpl.zones[i] for i in range(16))
        # Structural alignment: aspect ratio + holes + crossings
        aspect_ratio_err = abs(math.log(max(0.15, aspect) / max(0.15, tpl.aspect)))
        aspect_sim = max(0.0, 1.0 - aspect_ratio_err * 0.9)
        hole_bonus = 0.08 if holes == tpl.holes else (-0.08 if abs(holes - tpl.holes) >= 1 else 0.0)
        cross_matches = sum(1 for i in range(6) if cross[i] == tpl.crossings[i]) / 6.0

        score = 0.52 * ncc + 0.28 * cos_z + 0.12 * aspect_sim + 0.08 * cross_matches + hole_bonus

        # Narrow single-bar disambiguation ('1' vs 'I' vs 'L' vs '/')
        if tpl.char == "1" and aspect < 0.45:
            score += 0.04
        if tpl.char == "/" and aspect < 0.85:
            # Check anti-diagonal dominance for '/'
            tr = sum(grid[y * _GLYPH_W + x] for y in range(4) for x in range(8, 12))
            bl = sum(grid[y * _GLYPH_W + x] for y in range(12, 16) for x in range(4))
            tl = sum(grid[y * _GLYPH_W + x] for y in range(4) for x in range(4))
            br = sum(grid[y * _GLYPH_W + x] for y in range(12, 16) for x in range(8, 12))
            if (tr + bl) > 2.0 * (tl + br + 0.5) and holes == 0:
                score += 0.12

        if score > best_score:
            best_score = score
            best_ch = tpl.char

    return (best_ch, round(max(0.0, min(1.0, best_score)), 3))


# ---------------------------------------------------------------------------
# Projection-Profile Line & Glyph Segmentation
# ---------------------------------------------------------------------------


def _is_barcode_band(bin_img: ImageBuffer, y0: int, y1: int) -> bool:
    """Detect if a horizontal band is a 1D barcode rather than text (high vertical bar uniformity)."""
    bh = y1 - y0 + 1
    w = bin_img.width
    if bh < 18 or w < 60:
        return False
    d = bin_img.data
    mid_y = (y0 + y1) // 2
    # Count horizontal 0<->255 transitions across middle row and top/bottom quarters
    q1_y = y0 + bh // 4
    q3_y = y0 + (3 * bh) // 4
    trans_counts: list[int] = []
    for ry in (q1_y, mid_y, q3_y):
        off = ry * w
        trans = 0
        prev = d[off]
        for x in range(1, w):
            cur = d[off + x]
            if cur != prev:
                trans += 1
                prev = cur
        trans_counts.append(trans)
    # EAN-13 has 59 transitions; EAN-8 has 43 transitions; text lines have inconsistent transitions across quarters
    min_t = min(trans_counts)
    max_t = max(trans_counts)
    if min_t >= 34 and max_t <= min_t * 1.45:
        # Verify columns are tall solid bars in the middle band
        bar_cols = 0
        solid_cols = 0
        for x in range(w):
            if d[mid_y * w + x]:
                bar_cols += 1
                if d[q1_y * w + x] and d[q3_y * w + x]:
                    solid_cols += 1
        if bar_cols >= 20 and solid_cols / bar_cols >= 0.78:
            return True
    return False


def _strip_rule_lines(bin_img: ImageBuffer) -> ImageBuffer:
    """Clear contiguous horizontal/vertical box-border rule lines without erasing text or barcodes."""
    w, h = bin_img.width, bin_img.height
    d = bytearray(bin_img.data)
    min_h_run = max(48, int(0.32 * w))
    min_v_run = max(48, int(0.28 * h))

    # Clear long contiguous horizontal runs (box borders / underline rules)
    for y in range(h):
        off = y * w
        x = 0
        while x < w:
            if d[off + x]:
                start = x
                while x < w and d[off + x]:
                    x += 1
                if x - start >= min_h_run:
                    for kx in range(start, x):
                        d[off + kx] = 0
            else:
                x += 1

    # Clear isolated long contiguous vertical runs (left/right box borders), skipping dense barcode bars
    for x in range(w):
        y = 0
        while y < h:
            if d[y * w + x]:
                start = y
                while y < h and d[y * w + x]:
                    y += 1
                if y - start >= min_v_run:
                    mid_y = (start + y) // 2
                    # Count horizontal transitions near mid_y: barcodes have >= 20 transitions in +-40px
                    lx0 = max(0, x - 40)
                    lx1 = min(w, x + 40)
                    trans = 0
                    prev = d[mid_y * w + lx0]
                    for tx in range(lx0 + 1, lx1):
                        cur = d[mid_y * w + tx]
                        if cur != prev:
                            trans += 1
                            prev = cur
                    if trans < 16:
                        for ky in range(start, y):
                            d[ky * w + x] = 0
            else:
                y += 1

    return ImageBuffer(w, h, 1, d)


def _segment_lines(bin_img: ImageBuffer) -> list[tuple[int, int]]:
    """Segment binary foreground (255=ink) into text line bands [(y0, y1), ...]."""
    clean = _strip_rule_lines(bin_img)
    w, h = clean.width, clean.height
    d = clean.data
    row_sums = [0] * h
    for y in range(h):
        off = y * w
        s = 0
        for x in range(w):
            if d[off + x]:
                s += 1
        row_sums[y] = s

    # Also update bin_img in-place? No, pass clean or apply same mask:
    bin_img.data[:] = clean.data

    # Suppress remaining dense horizontal rule rows (>75% of width solid)
    for y in range(h):
        if row_sums[y] > 0.75 * w:
            row_sums[y] = 0

    bands: list[tuple[int, int]] = []
    in_band = False
    y0 = 0
    for y, cnt in enumerate(row_sums):
        if cnt > 0 and not in_band:
            in_band = True
            y0 = y
        elif cnt == 0 and in_band:
            if y - y0 >= 5:
                bands.append((y0, y - 1))
            in_band = False
    if in_band and h - y0 >= 5:
        bands.append((y0, h - 1))

    # Merge bands separated by only 1 empty row if both are thin (e.g. broken dot-matrix stroke)
    merged: list[tuple[int, int]] = []
    for band in bands:
        if merged and band[0] - merged[-1][1] <= 2 and (band[1] - merged[-1][0] <= 28):
            merged[-1] = (merged[-1][0], band[1])
        else:
            merged.append(band)

    return [b for b in merged if not _is_barcode_band(bin_img, b[0], b[1])]


def _extract_glyph_boxes(bin_img: ImageBuffer, y0: int, y1: int) -> list[tuple[int, int, int, int, bool]]:
    """Extract ordered glyph boxes (gx0, gy0, gx1, gy1, space_before) within a line band."""
    w = bin_img.width
    d = bin_img.data
    lh = y1 - y0 + 1
    col_sums = [0] * w
    for x in range(w):
        s = 0
        for y in range(y0, y1 + 1):
            if d[y * w + x]:
                s += 1
        col_sums[x] = s

    # Suppress vertical border bars (>88% of line height across entire image or thin isolated edge)
    spans: list[tuple[int, int]] = []
    in_span = False
    x0 = 0
    for x, cnt in enumerate(col_sums):
        if cnt > 0 and not in_span:
            in_span = True
            x0 = x
        elif cnt == 0 and in_span:
            spans.append((x0, x - 1))
            in_span = False
    if in_span:
        spans.append((x0, w - 1))

    if not spans:
        return []

    # Split abnormally wide touched-character spans at local projection minima
    split_spans: list[tuple[int, int]] = []
    for sx0, sx1 in spans:
        sw = sx1 - sx0 + 1
        if sw > max(12, int(1.35 * lh)) and sw < int(6.0 * lh):
            # Recursive valley split
            queue = [(sx0, sx1)]
            while queue:
                ax0, ax1 = queue.pop(0)
                aw = ax1 - ax0 + 1
                if aw <= max(10, int(1.25 * lh)):
                    split_spans.append((ax0, ax1))
                    continue
                lo_x = ax0 + aw // 4
                hi_x = ax1 - aw // 4
                if hi_x <= lo_x:
                    split_spans.append((ax0, ax1))
                    continue
                min_x = min(range(lo_x, hi_x + 1), key=lambda cx: col_sums[cx])
                if col_sums[min_x] <= max(2, lh // 4):
                    if min_x > ax0:
                        queue.append((ax0, min_x - 1))
                    if min_x < ax1:
                        queue.append((min_x + 1, ax1))
                else:
                    split_spans.append((ax0, ax1))
        else:
            split_spans.append((sx0, sx1))
    split_spans.sort()

    # Estimate word-space threshold from inter-glyph gaps
    gaps = [split_spans[k][0] - split_spans[k - 1][1] - 1 for k in range(1, len(split_spans))]
    small_gaps = sorted(g for g in gaps if g <= max(3, int(0.45 * lh)))
    char_gap_med = small_gaps[len(small_gaps) // 2] if small_gaps else max(1, lh // 8)
    space_thresh = max(int(0.42 * lh), int(char_gap_med * 2.2) + 1)

    boxes: list[tuple[int, int, int, int, bool]] = []
    prev_x1: int | None = None
    for sx0, sx1 in split_spans:
        # Tight vertical bounds inside [y0, y1]
        gy0, gy1 = y1 + 1, y0 - 1
        for y in range(y0, y1 + 1):
            row_off = y * w
            if any(d[row_off + x] for x in range(sx0, sx1 + 1)):
                if y < gy0:
                    gy0 = y
                if y > gy1:
                    gy1 = y
        if gy1 < gy0:
            continue
        gh = gy1 - gy0 + 1
        gw = sx1 - sx0 + 1
        if gw * gh < 4 and gh < 3:
            continue
        space_before = prev_x1 is not None and (sx0 - prev_x1 - 1) >= space_thresh
        boxes.append((sx0, gy0, sx1, gy1, space_before))
        prev_x1 = sx1
    return boxes


def _recognize_binary(bin_img: ImageBuffer) -> list[dict[str, Any]]:
    """Recognize text lines from a binarized foreground=255 image."""
    lines_out: list[dict[str, Any]] = []
    w = bin_img.width
    d = bin_img.data
    for y0, y1 in _segment_lines(bin_img):
        boxes = _extract_glyph_boxes(bin_img, y0, y1)
        if not boxes:
            continue
        lh = y1 - y0 + 1
        chars: list[str] = []
        confs: list[float] = []
        for gx0, gy0, gx1, gy1, space_before in boxes:
            if space_before and chars and chars[-1] != " ":
                chars.append(" ")
            gw = gx1 - gx0 + 1
            gh = gy1 - gy0 + 1
            mask = [1 if d[y * w + x] else 0 for y in range(gy0, gy1 + 1) for x in range(gx0, gx1 + 1)]
            ch, sc = _match_glyph(mask, gw, gh, (gy0 - y0) / max(1, lh), (gy1 - y0) / max(1, lh), lh)
            if ch:
                chars.append(ch)
                confs.append(sc)
        raw_text = "".join(chars).strip()
        if not raw_text:
            continue
        mean_conf = sum(confs) / len(confs) if confs else 0.0
        lines_out.append(
            {
                "texto": _postprocess_line_tokens(raw_text),
                "texto_bruto": raw_text,
                "altura": lh,
                "caixa": (boxes[0][0], y0, boxes[-1][2], y1),
                "confianca": round(mean_conf, 3),
            }
        )
    return lines_out


_ANCHOR_LEXICON: tuple[str, ...] = (
    "VALIDADE",
    "VALID",
    "VAL",
    "VENCIMENTO",
    "VENC",
    "BEST",
    "BEFORE",
    "EXP",
    "FABRICACAO",
    "FABR",
    "FAB",
    "LOTE",
    "PESO",
    "PRECO",
    "TOTAL",
    "KG",
)


def _postprocess_line_tokens(line: str) -> str:
    """Apply deterministic token-level OCR cleanup (anchor spelling & digit/separator disambiguation)."""
    tokens = line.split()
    cleaned: list[str] = []
    for tok in tokens:
        # Check if token looks predominantly numeric / date-like
        digits_or_sep = sum(1 for c in tok if c.isdigit() or c in "/.-:")
        if len(tok) >= 3 and digits_or_sep / len(tok) >= 0.55 and not tok.isalpha():
            fixed = (
                tok.replace("O", "0")
                .replace("D", "0")
                .replace("Q", "0")
                .replace("I", "1")
                .replace("L", "1")
                .replace("Z", "2")
                .replace("S", "5")
                .replace("B", "8")
            )
            cleaned.append(fixed)
        else:
            # Fuzzy anchor correction (edit distance <= 1 for 3+ char anchor words)
            up = tok.strip(":.,-")
            punct = tok[len(up) :]
            matched_anchor = None
            if len(up) >= 3 and up.isalpha():
                for anc in _ANCHOR_LEXICON:
                    if len(anc) == len(up):
                        diffs = sum(1 for a, b in zip(up, anc) if a != b)
                        if diffs <= (1 if len(anc) <= 5 else 2):
                            matched_anchor = anc
                            break
            cleaned.append((matched_anchor + punct) if matched_anchor else tok)
    return " ".join(cleaned)


def _lines_to_text(lines: list[dict[str, Any]]) -> str:
    return "\n".join(l["texto"] for l in lines if l.get("texto"))


# ---------------------------------------------------------------------------
# Multi-Pass Pipeline: read_label_image
# ---------------------------------------------------------------------------

_ANCHOR_RE = re.compile(
    r"\b(VAL|VALIDADE|VALID|V[BRE8]L|VAI|VENCIMENTO|VENC|EXP|BEST|FAB|LOTE|PESO|PRECO|TOTAL|KG)\b"
)


def _parse_roi(roi: tuple[float, float, float, float], w: int, h: int) -> tuple[int, int, int, int]:
    rx, ry, rw, rh = roi
    if max(rx, ry, rw, rh) <= 1.5:
        x0 = int(round(rx * w))
        y0 = int(round(ry * h))
        x1 = int(round((rx + rw) * w))
        y1 = int(round((ry + rh) * h))
    else:
        x0, y0, x1, y1 = int(round(rx)), int(round(ry)), int(round(rx + rw)), int(round(ry + rh))
    return (max(0, x0), max(0, y0), min(w, max(x0 + 1, x1)), min(h, max(y0 + 1, y1)))


def _run_ocr_variants(
    img: ImageBuffer,
    today: str,
    pass_prefix: str,
    base_weight: float,
    include_dot_matrix: bool = True,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Run Otsu, Sauvola, and optional dot-matrix (k=3, k=5) passes on `img`."""
    readings: list[dict[str, Any]] = []
    passos: list[dict[str, Any]] = []
    all_lines: list[dict[str, Any]] = []

    def _eval(name: str, bin_img: ImageBuffer, peso: float) -> dict[str, Any]:
        lines = _recognize_binary(bin_img)
        txt = _lines_to_text(lines)
        ext = extract_dates(txt, today=today)
        ext["peso"] = peso
        ext["texto"] = txt
        readings.append(ext)
        passos.append(
            {
                "etapa": f"{pass_prefix}:{name}",
                "linhas": len(lines),
                "validade": ext.get("validade"),
                "confianca": ext.get("confianca", 0.0),
                "texto": txt,
            }
        )
        all_lines.extend(lines)
        return ext

    gray = img.to_max_channel()
    _eval("otsu", binarize_otsu(gray), base_weight)
    _eval("sauvola", binarize_sauvola(gray), base_weight)

    if include_dot_matrix:
        for k in (3, 5):
            dm = dot_matrix_filter(img, k=k)
            assert isinstance(dm, ImageBuffer)
            _eval(f"matricial_k{k}_otsu", binarize_otsu(dm), round(base_weight * 0.75, 2))
            _eval(f"matricial_k{k}_sauvola", binarize_sauvola(dm), round(base_weight * 0.75, 2))

    return readings, passos, all_lines


def _has_confident_date(readings: list[dict[str, Any]]) -> bool:
    v = vote_dates(readings)
    return bool(v.get("validade") and not v.get("conflito") and (v.get("confianca", 0.0) >= 0.85 or v.get("fieis", 0) >= 2))


def _suggest_product_and_recipes(
    lines: list[dict[str, Any]],
    gtin: str | None,
    balanca: dict[str, Any] | None,
    validade: str | None,
    today: str,
    store: Any | None,
    catalog: dict[str, Any] | None,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]], list[dict[str, Any]]]:
    cat = catalog or load_catalog()
    ing_map = {g["id"]: g for g in cat["ingredientes"]}
    suggested: dict[str, Any] | None = None

    if gtin and store is not None and hasattr(store, "lookup_product"):
        known = store.lookup_product(gtin)
        if known and known.get("ingrediente_id") in ing_map:
            ing = ing_map[known["ingrediente_id"]]
            suggested = {
                "ingrediente_id": ing["id"],
                "nome": ing["nome"],
                "escore": 1.0,
                "via": "gtin",
                "descricao": known.get("descricao") or ing["nome"],
            }

    if suggested is None:
        # Sort lines tallest first (product names are printed larger than date/ingredient fine print)
        ordered = sorted(lines, key=lambda l: (-l.get("confianca", 0.0), -l.get("altura", 0)))
        for line in ordered:
            txt = line.get("texto", "")
            if not txt or len(txt.strip()) < 4 or _ANCHOR_RE.search(normalize_ocr(txt)):
                continue
            matches = match_ingredient_ranked(txt, store=store, catalog=cat, limit=1)
            if matches and matches[0]["escore"] >= 0.72:
                ing = ing_map[matches[0]["id"]]
                suggested = {
                    "ingrediente_id": ing["id"],
                    "nome": ing["nome"],
                    "escore": matches[0]["escore"],
                    "via": "texto_rotulo",
                    "descricao": txt[:60],
                }
                break

    # Build a temporary store view including the scanned item so recipe ranking surfaces matches
    sim_store = MemoryStore(cat)
    if store is not None and hasattr(store, "state"):
        for lot in store.state().get("lotes", []):
            sim_store.save_lot(copy.deepcopy(lot))
    if suggested is not None:
        ing = ing_map[suggested["ingrediente_id"]]
        qty = 500.0 if ing["unidade_base"] != "un" else 2.0
        if balanca and balanca.get("peso_kg"):
            qty = float(balanca["peso_kg"]) * 1000.0 if ing["unidade_base"] == "g" else float(balanca["peso_kg"])
        sim_store.save_lot(
            {
                "id": "_scan_preview_lot",
                "ingrediente_id": ing["id"],
                "descricao": suggested.get("descricao") or ing["nome"],
                "quantidade": qty,
                "quantidade_inicial": qty,
                "local": ing.get("armazenamento") or "geladeira",
                "data_compra": today,
                "validade": validade,
                "validade_origem": "rotulo" if validade else "estimada",
                "status": "ativo",
                "excluido": 0,
            }
        )

    recipes_out: list[dict[str, Any]] = []
    if len(sim_store.state()["lotes"]) > 0:
        try:
            ranked = rank_recipes_by_stock_and_cost(store=sim_store, catalog=cat)
            recipes_out = [r for r in ranked if r.get("coverage", 0.0) > 0][:5]
            if not recipes_out:
                recipes_out = ranked[:3]
        except Exception:
            recipes_out = []

    atlas_out: list[dict[str, Any]] = []
    try:
        from comerbem import atlas as _atlas  # type: ignore[import-not-found]

        if hasattr(_atlas, "match_pantry_to_atlas"):
            lots = sim_store.state()["lotes"]
            if lots:
                atlas_out = _atlas.match_pantry_to_atlas(lots, catalog=cat, today=today, limit=4)
    except Exception:
        atlas_out = []

    return suggested, recipes_out, atlas_out


def read_label_image(
    image_bytes: bytes,
    *,
    today: str | None = None,
    roi: tuple[float, float, float, float] | None = None,
    store: Any = None,
    catalog: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Read expiry/fabrication dates, 1D barcodes, scale data, and recipe links offline.

    Multi-pass classical pipeline:
      (A) Full-frame upright pass + horizontal/vertical 1D EAN-13/EAN-8/UPC-A scanlines
          (with automatic 90/180/270-degree orientation fallback when upright yields no date).
      (B) Anchor-zone local crop + dot-matrix erosion variants (k=3, k=5).
      (C) Optional user ROI crop ``(x, y, w, h)``.
    """
    ref_day = today or today_br().isoformat()
    _, meta_removida = strip_metadata_safely(image_bytes)
    raw_img = decode_image(image_bytes)
    img = _apply_exif_orientation(raw_img, meta_removida.get("orientacao"))

    readings: list[dict[str, Any]] = []
    passos: list[dict[str, Any]] = []
    collected_lines: list[dict[str, Any]] = []

    # --- Pass A: 1D Barcode Scanlines ---
    barcodes = decode_ean_scanlines(img)
    gtin = barcodes[0]["gtin"] if barcodes else None
    balanca = barcodes[0]["balanca"] if barcodes else None
    passos.append(
        {
            "etapa": "A:barras",
            "codigos": [b["codigo"] for b in barcodes],
            "gtin": gtin,
        }
    )

    # --- Pass C (if explicit ROI provided, prioritize it) ---
    if roi is not None:
        x0, y0, x1, y1 = _parse_roi(roi, img.width, img.height)
        crop = img.crop(x0, y0, x1, y1)
        r_c, p_c, l_c = _run_ocr_variants(crop, ref_day, "C:roi", 1.0, include_dot_matrix=True)
        readings.extend(r_c)
        passos.extend(p_c)
        collected_lines.extend(l_c)
    else:
        # --- Pass A: Full-frame overview ---
        r_a, p_a, l_a = _run_ocr_variants(img, ref_day, "A:visao", 0.85, include_dot_matrix=False)
        readings.extend(r_a)
        passos.extend(p_a)
        collected_lines.extend(l_a)

        # --- Pass B: Anchor-zone crop + dot-matrix variants (k=3, k=5) ---
        if not _has_confident_date(readings):
            anchor_lines = [
                l for l in l_a if _ANCHOR_RE.search(normalize_ocr(l["texto"])) and "VALOR" not in normalize_ocr(l["texto"])
            ]
            for idx, aline in enumerate(anchor_lines[:3]):
                x0, y0, x1, y1 = aline["caixa"]
                lh = max(12, y1 - y0 + 1)
                cx0 = max(0, x0 - int(1.5 * lh))
                cy0 = max(0, y0 - int(1.0 * lh))
                cx1 = min(img.width, max(x1 + int(2.0 * lh), x0 + int(15 * lh)))
                cy1 = min(img.height, y1 + int(3.2 * lh))
                crop = img.crop(cx0, cy0, cx1, cy1)
                r_b, p_b, l_b = _run_ocr_variants(crop, ref_day, f"B:ancora_{idx}", 1.0, include_dot_matrix=True)
                readings.extend(r_b)
                passos.extend(p_b)
                collected_lines.extend(l_b)
                if _has_confident_date(readings):
                    break

        # Full-frame dot-matrix pass if still missing a confident date (ink-jet on foil/tinted carton)
        if not _has_confident_date(readings):
            r_dm, p_dm, l_dm = _run_ocr_variants(img, ref_day, "B:matricial_total", 0.7, include_dot_matrix=True)
            readings.extend(r_dm)
            passos.extend(p_dm)
            collected_lines.extend(l_dm)

        # Orientation fallback (90/180/270 deg) if still no valid date found
        if not any(r.get("validade") for r in readings):
            for angle, rot_img in (
                (90, img.rotate_90_cw()),
                (180, img.rotate_180()),
                (270, img.rotate_270_cw()),
            ):
                r_rot, p_rot, l_rot = _run_ocr_variants(
                    rot_img, ref_day, f"A:rot_{angle}", 0.9, include_dot_matrix=True
                )
                if any(r.get("validade") for r in r_rot):
                    readings.extend(r_rot)
                    passos.extend(p_rot)
                    collected_lines = l_rot  # prefer lines from the matching orientation
                    break

    voted = vote_dates(readings)
    combined_texts = [p["texto"] for p in passos if p.get("texto")]
    full_text = "\n".join(dict.fromkeys(combined_texts))

    scale_text = parse_scale_text(full_text)
    if any(v is not None for v in scale_text.values()):
        balanca = {**(balanca or {}), **{k: v for k, v in scale_text.items() if v is not None}}
    if gtin is None:
        text_gtins = extract_gtins_from_text(full_text)
        if text_gtins:
            gtin = text_gtins[0]
            if len(gtin) == 13 and gtin.startswith("2") and balanca is None:
                balanca = parse_scale_barcode(gtin)

    produto_sugerido, receitas_sugeridas, atlas_sugestoes = _suggest_product_and_recipes(
        collected_lines,
        gtin=gtin,
        balanca=balanca,
        validade=voted.get("validade"),
        today=ref_day,
        store=store,
        catalog=catalog,
    )

    return {
        "validade": voted.get("validade"),
        "fabricacao": voted.get("fabricacao"),
        "pesagem": voted.get("pesagem"),
        "confianca": voted.get("confianca", 0.0),
        "conflito": bool(voted.get("conflito", False)),
        "trecho": voted.get("trecho"),
        "alternativas": voted.get("alternativas", []),
        "gtin": gtin,
        "balanca": balanca,
        "produto_sugerido": produto_sugerido,
        "texto": full_text,
        "passos": passos,
        "meta_removida": meta_removida,
        "receitas_sugeridas": receitas_sugeridas,
        "atlas_sugestoes": atlas_sugestoes,
    }


__all__ = [
    "ImageBuffer",
    "binarize_otsu",
    "binarize_sauvola",
    "decode_ean_scanlines",
    "decode_image",
    "decode_jpeg_baseline",
    "decode_png",
    "decode_pnm",
    "dot_matrix_filter",
    "encode_png",
    "encode_pnm",
    "inspect_jpeg_metadata",
    "otsu_threshold",
    "read_label_image",
    "strip_metadata_safely",
]
