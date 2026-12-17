"""100% synthetic deterministic PNG and JPEG-with-EXIF label & barcode fixtures.

Generates thermal scale tags, dot-matrix inkjet dates on noisy/tinted foil & carton
backgrounds, rotated labels, low-contrast labels, ROI-cluttered labels, and EXIF-tagged
JPEGs purely in Python 3.11+ stdlib with zero real commercial photos or external assets.
"""

from __future__ import annotations

import base64
import math
import struct
from functools import lru_cache
from typing import Any

from comerbem.vision import (
    _BASE_FONT_7X11,
    _EAN_G_RUNS,
    _EAN_L_RUNS,
    _EAN13_PARITY,
    _ZIGZAG_ORDER,
    ImageBuffer,
    encode_png,
)

# Reverse parity lookup: first digit -> tuple of 6 parities (0=L, 1=G)
_FIRST_DIGIT_PARITY: dict[str, tuple[int, ...]] = {v: k for k, v in _EAN13_PARITY.items()}


def compute_ean_check_digit(body: str) -> str:
    """Compute the standard GS1 modulo-10 check digit for 7, 11, or 12-digit body."""
    nums = [int(ch) for ch in body]
    total = sum(d * (3 if idx % 2 == 0 else 1) for idx, d in enumerate(reversed(nums)))
    return str((10 - (total % 10)) % 10)


def make_ean13(prefix12: str) -> str:
    assert len(prefix12) == 12 and prefix12.isdigit()
    return prefix12 + compute_ean_check_digit(prefix12)


def make_ean8(prefix7: str) -> str:
    assert len(prefix7) == 7 and prefix7.isdigit()
    return prefix7 + compute_ean_check_digit(prefix7)


def _runs_to_bits(runs: tuple[int, int, int, int], start_bar: int) -> list[int]:
    bits: list[int] = []
    cur = start_bar
    for r in runs:
        bits.extend([cur] * r)
        cur = 1 - cur
    return bits


def encode_ean_modules(code: str) -> list[int]:
    """Encode an 8-digit EAN-8 or 13-digit EAN-13 into 67 or 95 binary modules (1=bar, 0=space)."""
    if len(code) == 13:
        mods: list[int] = [1, 0, 1]  # start guard
        parities = _FIRST_DIGIT_PARITY[code[0]]
        for idx in range(6):
            d = int(code[1 + idx])
            runs = _EAN_G_RUNS[d] if parities[idx] else _EAN_L_RUNS[d]
            mods.extend(_runs_to_bits(runs, start_bar=0))
        mods.extend([0, 1, 0, 1, 0])  # center guard
        for idx in range(6):
            d = int(code[7 + idx])
            # R-code has exact same run-lengths as L-code, starting with bar (1)
            mods.extend(_runs_to_bits(_EAN_L_RUNS[d], start_bar=1))
        mods.extend([1, 0, 1])  # end guard
        return mods
    if len(code) == 8:
        mods = [1, 0, 1]
        for idx in range(4):
            mods.extend(_runs_to_bits(_EAN_L_RUNS[int(code[idx])], start_bar=0))
        mods.extend([0, 1, 0, 1, 0])
        for idx in range(4):
            mods.extend(_runs_to_bits(_EAN_L_RUNS[int(code[4 + idx])], start_bar=1))
        mods.extend([1, 0, 1])
        return mods
    raise ValueError(f"Código EAN deve ter 8 ou 13 dígitos: {code}")


# ---------------------------------------------------------------------------
# Pure-Python Synthetic Raster Canvas & Noise/Background Generators
# ---------------------------------------------------------------------------


def _create_canvas(
    width: int,
    height: int,
    bg: tuple[int, int, int],
    *,
    seed: int = 0,
    noise: int = 0,
    gradient: tuple[int, int, int] = (0, 0, 0),
    foil_sheen: bool = False,
) -> ImageBuffer:
    data = bytearray(width * height * 3)
    br, bg_c, bb = bg
    gr, gg, gb = gradient
    state = (seed * 1103515245 + 12345) & 0x7FFFFFFF
    for y in range(height):
        yf = y / max(1, height - 1)
        sheen = int(14 * math.sin(y * 0.19) + 10 * math.cos(y * 0.07)) if foil_sheen else 0
        for x in range(width):
            xf = x / max(1, width - 1)
            n = 0
            if noise > 0:
                state = (state * 1664525 + 1013904223) & 0xFFFFFFFF
                n = ((state >> 16) % (2 * noise + 1)) - noise
            xsheen = int(10 * math.sin((x + y) * 0.08)) if foil_sheen else 0
            r = br + int(gr * xf) + sheen + xsheen + n
            g = bg_c + int(gg * yf) + sheen + xsheen + n
            b = bb + int(gb * (0.5 * xf + 0.5 * yf)) + sheen + xsheen + n
            idx = (y * width + x) * 3
            data[idx] = 0 if r < 0 else (255 if r > 255 else r)
            data[idx + 1] = 0 if g < 0 else (255 if g > 255 else g)
            data[idx + 2] = 0 if b < 0 else (255 if b > 255 else b)
    return ImageBuffer(width, height, 3, data)


def _draw_rect(
    img: ImageBuffer, x0: int, y0: int, w: int, h: int, color: tuple[int, int, int]
) -> None:
    r, g, b = color
    x1 = min(img.width, x0 + w)
    y1 = min(img.height, y0 + h)
    x0 = max(0, x0)
    y0 = max(0, y0)
    for y in range(y0, y1):
        row_off = y * img.width * 3
        for x in range(x0, x1):
            p = row_off + x * 3
            img.data[p] = r
            img.data[p + 1] = g
            img.data[p + 2] = b


def _draw_box_border(
    img: ImageBuffer, x0: int, y0: int, w: int, h: int, color: tuple[int, int, int], thickness: int = 2
) -> None:
    _draw_rect(img, x0, y0, w, thickness, color)
    _draw_rect(img, x0, y0 + h - thickness, w, thickness, color)
    _draw_rect(img, x0, y0, thickness, h, color)
    _draw_rect(img, x0 + w - thickness, y0, thickness, h, color)


def _draw_text(
    img: ImageBuffer,
    text: str,
    x: int,
    y: int,
    *,
    scale: int = 3,
    color: tuple[int, int, int] = (20, 20, 20),
    dot_matrix: bool = False,
    spacing: int = 2,
) -> None:
    """Render uppercase ASCII text onto `img` using solid strokes or dot-matrix inkjet dots."""
    cx = x
    step = scale if not dot_matrix else scale + 1
    dot_r = max(1, scale // 2) if dot_matrix else scale
    for ch in text.upper():
        if ch == " ":
            cx += 5 * step
            continue
        glyph = _BASE_FONT_7X11.get(ch)
        if glyph is None:
            cx += 5 * step
            continue
        for gy, row in enumerate(glyph):
            for gx, pix in enumerate(row):
                if pix != "#":
                    continue
                px = cx + gx * step
                py = y + gy * step
                if dot_matrix:
                    # Distinct ink-jet droplets separated by small 1-2px gaps
                    _draw_rect(img, px, py, dot_r, dot_r, color)
                else:
                    _draw_rect(img, px, py, scale, scale, color)
        cx += 7 * step + spacing * max(1, scale // 2)


def _draw_barcode(
    img: ImageBuffer,
    code: str,
    x: int,
    y: int,
    *,
    module_w: int = 3,
    bar_h: int = 56,
    fg: tuple[int, int, int] = (15, 15, 15),
    bg: tuple[int, int, int] | None = (250, 250, 250),
) -> None:
    mods = encode_ean_modules(code)
    total_w = len(mods) * module_w
    if bg is not None:
        _draw_rect(img, x - 12, y - 6, total_w + 24, bar_h + 12, bg)
    for idx, bit in enumerate(mods):
        if bit:
            _draw_rect(img, x + idx * module_w, y, module_w, bar_h, fg)


# ---------------------------------------------------------------------------
# Pure-Python Baseline JPEG Encoder with EXIF (for synthetic EXIF test photos)
# ---------------------------------------------------------------------------

_STD_LUMA_QT: tuple[int, ...] = (
    16, 11, 10, 16, 24, 40, 51, 61,
    12, 12, 14, 19, 26, 58, 60, 55,
    14, 13, 16, 24, 40, 57, 69, 56,
    14, 17, 22, 29, 51, 87, 80, 62,
    18, 22, 37, 56, 68, 109, 103, 77,
    24, 35, 55, 64, 81, 104, 113, 92,
    49, 64, 78, 87, 103, 121, 120, 101,
    72, 92, 95, 98, 112, 100, 103, 99,
)

# Standard Annex K luminance DC & AC Huffman specs
_DC_LUMA_BITS = bytes([0, 1, 5, 1, 1, 1, 1, 1, 1, 0, 0, 0, 0, 0, 0, 0])
_DC_LUMA_VALS = bytes(range(12))

_AC_LUMA_BITS = bytes([0, 2, 1, 3, 3, 2, 4, 3, 5, 5, 4, 4, 0, 0, 1, 0x7D])
_AC_LUMA_VALS = bytes([
    0x01, 0x02, 0x03, 0x00, 0x04, 0x11, 0x05, 0x12,
    0x21, 0x31, 0x41, 0x06, 0x13, 0x51, 0x61, 0x07,
    0x22, 0x71, 0x14, 0x32, 0x81, 0x91, 0xA1, 0x08,
    0x23, 0x42, 0xB1, 0xC1, 0x15, 0x52, 0xD1, 0xF0,
    0x24, 0x33, 0x62, 0x72, 0x82, 0x09, 0x0A, 0x16,
    0x17, 0x18, 0x19, 0x1A, 0x25, 0x26, 0x27, 0x28,
    0x29, 0x2A, 0x34, 0x35, 0x36, 0x37, 0x38, 0x39,
    0x3A, 0x43, 0x44, 0x45, 0x46, 0x47, 0x48, 0x49,
    0x4A, 0x53, 0x54, 0x55, 0x56, 0x57, 0x58, 0x59,
    0x5A, 0x63, 0x64, 0x65, 0x66, 0x67, 0x68, 0x69,
    0x6A, 0x73, 0x74, 0x75, 0x76, 0x77, 0x78, 0x79,
    0x7A, 0x83, 0x84, 0x85, 0x86, 0x87, 0x88, 0x89,
    0x8A, 0x92, 0x93, 0x94, 0x95, 0x96, 0x97, 0x98,
    0x99, 0x9A, 0xA2, 0xA3, 0xA4, 0xA5, 0xA6, 0xA7,
    0xA8, 0xA9, 0xAA, 0xB2, 0xB3, 0xB4, 0xB5, 0xB6,
    0xB7, 0xB8, 0xB9, 0xBA, 0xC2, 0xC3, 0xC4, 0xC5,
    0xC6, 0xC7, 0xC8, 0xC9, 0xCA, 0xD2, 0xD3, 0xD4,
    0xD5, 0xD6, 0xD7, 0xD8, 0xD9, 0xDA, 0xE1, 0xE2,
    0xE3, 0xE4, 0xE5, 0xE6, 0xE7, 0xE8, 0xE9, 0xEA,
    0xF1, 0xF2, 0xF3, 0xF4, 0xF5, 0xF6, 0xF7, 0xF8,
    0xF9, 0xFA,
])

_FDCT_COS: list[list[float]] = [
    [math.cos((2 * x + 1) * u * math.pi / 16.0) for u in range(8)]
    for x in range(8)
]
_FDCT_ALPHA: tuple[float, ...] = tuple(1.0 / math.sqrt(2.0) if k == 0 else 1.0 for k in range(8))


def _fdct_8x8(block: list[float]) -> list[float]:
    tmp = [0.0] * 64
    for y in range(8):
        row = y * 8
        for u in range(8):
            s = 0.0
            for x in range(8):
                s += block[row + x] * _FDCT_COS[x][u]
            tmp[row + u] = s * 0.5 * _FDCT_ALPHA[u]
    out = [0.0] * 64
    for u in range(8):
        for v in range(8):
            s = 0.0
            for y in range(8):
                s += tmp[y * 8 + u] * _FDCT_COS[y][v]
            out[v * 8 + u] = s * 0.5 * _FDCT_ALPHA[v]
    return out


def _build_huff_encode_table(bits: bytes, vals: bytes) -> dict[int, tuple[int, int]]:
    table: dict[int, tuple[int, int]] = {}
    code = 0
    idx = 0
    for length in range(1, 17):
        for _ in range(bits[length - 1]):
            table[vals[idx]] = (code, length)
            idx += 1
            code += 1
        code <<= 1
    return table


_DC_ENC = _build_huff_encode_table(_DC_LUMA_BITS, _DC_LUMA_VALS)
_AC_ENC = _build_huff_encode_table(_AC_LUMA_BITS, _AC_LUMA_VALS)


def _bit_length_and_bits(val: int) -> tuple[int, int]:
    if val == 0:
        return (0, 0)
    if val > 0:
        n = val.bit_length()
        return (n, val)
    n = (-val).bit_length()
    return (n, val + (1 << n) - 1)


def _build_synthetic_exif_app1(orientation: int = 1) -> bytes:
    make_str = b"CameraDeTeste\x00"
    model_str = b"ModeloSintetico\x00"
    date_str = b"2026:11:11 12:00:00\x00"
    offset_make = 74
    offset_model = offset_make + len(make_str)
    offset_date = offset_model + len(model_str)
    offset_gps = offset_date + len(date_str)
    entries = b"".join(
        [
            struct.pack(">HHII", 0x010F, 2, len(make_str), offset_make),
            struct.pack(">HHII", 0x0110, 2, len(model_str), offset_model),
            struct.pack(">HHIHH", 0x0112, 3, 1, orientation, 0),
            struct.pack(">HHII", 0x0132, 2, len(date_str), offset_date),
            struct.pack(">HHII", 0x8825, 4, 1, offset_gps),
        ]
    )
    gps_ifd = struct.pack(">HI", 0, 0)
    tiff = (
        b"MM\x00\x2a"
        + struct.pack(">IH", 8, 5)
        + entries
        + struct.pack(">I", 0)
        + make_str
        + model_str
        + date_str
        + gps_ifd
    )
    payload = b"Exif\x00\x00" + tiff
    return b"\xff\xe1" + struct.pack(">H", len(payload) + 2) + payload


def encode_jpeg_with_exif(
    image: ImageBuffer,
    *,
    quality: int = 96,
    orientation: int = 1,
    include_exif: bool = True,
) -> bytes:
    """Encode a grayscale baseline JPEG (with optional fake EXIF GPS/camera/date) in pure Python."""
    gray = image.to_gray()
    w, h = gray.width, gray.height
    scale = 5000 // quality if quality < 50 else max(1, (200 - 2 * quality))
    qt = [max(1, min(255, (_STD_LUMA_QT[i] * scale + 50) // 100)) for i in range(64)]

    out_bits = bytearray()
    bit_buf = 0
    bit_cnt = 0

    def _emit(code: int, nbits: int) -> None:
        nonlocal bit_buf, bit_cnt
        for shift in range(nbits - 1, -1, -1):
            bit_buf = (bit_buf << 1) | ((code >> shift) & 1)
            bit_cnt += 1
            if bit_cnt == 8:
                out_bits.append(bit_buf)
                if bit_buf == 0xFF:
                    out_bits.append(0x00)
                bit_buf = 0
                bit_cnt = 0

    dc_prev = 0
    for by in range(0, h, 8):
        for bx in range(0, w, 8):
            block = [0.0] * 64
            for y in range(8):
                sy = min(h - 1, by + y)
                for x in range(8):
                    sx = min(w - 1, bx + x)
                    block[y * 8 + x] = float(gray.data[sy * w + sx] - 128)
            dct = _fdct_8x8(block)
            zz = [int(round(dct[_ZIGZAG_ORDER[k]] / qt[k])) for k in range(64)]
            diff = zz[0] - dc_prev
            dc_prev = zz[0]
            nb, bits = _bit_length_and_bits(diff)
            c, cl = _DC_ENC[nb]
            _emit(c, cl)
            if nb:
                _emit(bits, nb)

            last_nz = 0
            for k in range(63, 0, -1):
                if zz[k] != 0:
                    last_nz = k
                    break
            k = 1
            while k <= last_nz:
                zrun = 0
                while k <= last_nz and zz[k] == 0:
                    zrun += 1
                    k += 1
                while zrun >= 16:
                    c, cl = _AC_ENC[0xF0]
                    _emit(c, cl)
                    zrun -= 16
                nb, bits = _bit_length_and_bits(zz[k])
                sym = (zrun << 4) | nb
                c, cl = _AC_ENC[sym]
                _emit(c, cl)
                _emit(bits, nb)
                k += 1
            if last_nz < 63:
                c, cl = _AC_ENC[0x00]
                _emit(c, cl)

    if bit_cnt > 0:
        _emit((1 << (8 - bit_cnt)) - 1, 8 - bit_cnt)

    app0 = b"\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    app1 = _build_synthetic_exif_app1(orientation=orientation) if include_exif else b""
    dqt = b"\xff\xdb\x00\x43\x00" + bytes(qt)
    sof0 = b"\xff\xc0" + struct.pack(">HBHHBBBB", 11, 8, h, w, 1, 1, 0x11, 0)
    dht_dc = b"\xff\xc4" + struct.pack(">HB", 3 + 16 + len(_DC_LUMA_VALS), 0x00) + _DC_LUMA_BITS + _DC_LUMA_VALS
    dht_ac = b"\xff\xc4" + struct.pack(">HB", 3 + 16 + len(_AC_LUMA_VALS), 0x10) + _AC_LUMA_BITS + _AC_LUMA_VALS
    sos_hdr = b"\xff\xda" + struct.pack(">HBBBBBB", 8, 1, 1, 0x00, 0, 63, 0)
    return b"\xff\xd8" + app0 + app1 + dqt + sof0 + dht_dc + dht_ac + sos_hdr + bytes(out_bits) + b"\xff\xd9"


# ---------------------------------------------------------------------------
# 14 Diverse Synthetic Label & Barcode Fixtures
# ---------------------------------------------------------------------------


def _build_fixture_catalog() -> dict[str, dict[str, Any]]:
    # 1. Dot-matrix inkjet VAL 19/03/2027 on tinted noisy foil background
    img1 = _create_canvas(460, 180, (220, 155, 115), seed=101, noise=16, gradient=(-35, -20, 15), foil_sheen=True)
    _draw_text(img1, "MOLHO TOMATE", 28, 24, scale=3, color=(25, 15, 10))
    _draw_text(img1, "VAL 19/03/2027", 28, 92, scale=3, color=(15, 12, 10), dot_matrix=True)

    # 2. VAL/LOTE two-line carton background
    img2 = _create_canvas(460, 210, (242, 236, 218), seed=202, noise=8, gradient=(-12, -10, -8))
    _draw_text(img2, "LEITE INTEGRAL", 26, 22, scale=3, color=(22, 34, 60))
    _draw_text(img2, "VAL/LOTE", 26, 84, scale=2, color=(25, 25, 25), dot_matrix=True)
    _draw_text(img2, "29/06/2027", 26, 132, scale=3, color=(20, 20, 20), dot_matrix=True)

    # 3. BEST BY 31.08.2027 on warm beige bag
    img3 = _create_canvas(480, 180, (238, 224, 194), seed=303, noise=10, gradient=(-18, -12, -8))
    _draw_text(img3, "NHOQUE BATATA", 24, 24, scale=3, color=(40, 28, 16))
    _draw_text(img3, "BEST BY 31.08.2027", 24, 96, scale=2, color=(18, 18, 18), dot_matrix=True)

    # 4. VENC 15-12-2026 on pale yellow cheese wrapper
    img4 = _create_canvas(460, 180, (246, 234, 165), seed=404, noise=12, gradient=(-15, -18, -10))
    _draw_text(img4, "QUEIJO MUCARELA", 24, 24, scale=3, color=(45, 30, 10))
    _draw_text(img4, "VENC 15-12-2026", 24, 94, scale=3, color=(20, 20, 20), dot_matrix=True)

    # 5. Thermal supermarket scale tag: Panceta with valid prefix-2 EAN-13 (2065840014899)
    ean_panceta = "2065840014899"
    img5 = _create_canvas(500, 320, (248, 248, 245), seed=505, noise=5)
    _draw_box_border(img5, 10, 10, 480, 300, (40, 40, 40), thickness=2)
    _draw_text(img5, "PANCETA CORTE SUL", 26, 24, scale=3, color=(15, 15, 15))
    _draw_text(img5, "PESO 0,482 KG", 26, 78, scale=2, color=(20, 20, 20))
    _draw_text(img5, "R$/KG 30,89  TOTAL 14,89", 26, 114, scale=2, color=(20, 20, 20))
    _draw_text(img5, "VAL 20/01/2027", 26, 154, scale=3, color=(15, 15, 15))
    _draw_barcode(img5, ean_panceta, 70, 214, module_w=3, bar_h=72)

    # 6. Thermal supermarket scale tag: Peito de Frango with valid prefix-2 EAN-13
    ean_frango = make_ean13("201234001947")
    img6 = _create_canvas(500, 320, (244, 246, 248), seed=606, noise=6)
    _draw_box_border(img6, 10, 10, 480, 300, (35, 35, 35), thickness=2)
    _draw_text(img6, "PEITO DE FRANGO", 26, 24, scale=3, color=(15, 15, 15))
    _draw_text(img6, "PESO 0,850 KG", 26, 78, scale=2, color=(20, 20, 20))
    _draw_text(img6, "R$/KG 22,90  TOTAL 19,47", 26, 114, scale=2, color=(20, 20, 20))
    _draw_text(img6, "VAL 18/11/2026", 26, 154, scale=3, color=(15, 15, 15))
    _draw_barcode(img6, ean_frango, 70, 214, module_w=3, bar_h=72)

    # 7. Dual FAB + VAL dates on light blue carton
    img7 = _create_canvas(460, 220, (205, 226, 244), seed=707, noise=9, gradient=(-16, -12, -8))
    _draw_text(img7, "IOGURTE NATURAL", 24, 22, scale=3, color=(20, 35, 65))
    _draw_text(img7, "FAB 01/11/2026", 24, 84, scale=3, color=(22, 22, 22))
    _draw_text(img7, "VAL 25/12/2026", 24, 140, scale=3, color=(18, 18, 18))

    # 8. Low-contrast label (dark gray on medium gray-tan paper)
    img8 = _create_canvas(460, 180, (182, 180, 168), seed=808, noise=8, gradient=(-12, -10, -8))
    _draw_text(img8, "MANTEIGA EXTRA", 24, 24, scale=3, color=(102, 100, 92))
    _draw_text(img8, "VAL 14/04/2027", 24, 96, scale=3, color=(95, 92, 85))

    # 9. Rotated 90 deg CW with valid EAN-13
    ean_arroz = make_ean13("789610250381")
    img9_base = _create_canvas(460, 250, (245, 243, 236), seed=909, noise=6)
    _draw_text(img9_base, "ARROZ BRANCO", 24, 20, scale=3, color=(20, 20, 20))
    _draw_text(img9_base, "VAL 10/08/2027", 24, 78, scale=3, color=(15, 15, 15))
    _draw_barcode(img9_base, ean_arroz, 55, 146, module_w=3, bar_h=68)
    img9 = img9_base.rotate_90_cw()

    # 10. Rotated 180 deg with valid EAN-13
    ean_feijao = make_ean13("789100031550")
    img10_base = _create_canvas(460, 250, (238, 228, 214), seed=1010, noise=7)
    _draw_text(img10_base, "FEIJAO PRETO", 24, 20, scale=3, color=(25, 18, 12))
    _draw_text(img10_base, "VENC 22/09/2027", 24, 78, scale=3, color=(18, 15, 12))
    _draw_barcode(img10_base, ean_feijao, 55, 146, module_w=3, bar_h=68)
    img10 = img10_base.rotate_180()

    # 11. Cluttered label with lower-right ROI target
    img11 = _create_canvas(620, 280, (242, 238, 232), seed=1111, noise=8)
    _draw_text(img11, "TOMATE ITALIANO", 24, 22, scale=3, color=(30, 20, 20))
    _draw_text(img11, "LOTE 99881", 24, 86, scale=2, color=(60, 60, 60))
    _draw_text(img11, "PESO 500G", 24, 134, scale=2, color=(60, 60, 60))
    _draw_box_border(img11, 210, 162, 390, 96, (90, 90, 90), thickness=2)
    _draw_text(img11, "VAL 05/02/2027", 226, 188, scale=2, color=(15, 15, 15), dot_matrix=True)

    # 12. EXP 30.11.2027 dot-matrix on tan carton
    img12 = _create_canvas(460, 180, (214, 188, 148), seed=1212, noise=13, gradient=(-18, -14, -10))
    _draw_text(img12, "CAFE EM PO", 24, 24, scale=3, color=(35, 22, 12))
    _draw_text(img12, "EXP 30.11.2027", 24, 96, scale=3, color=(15, 12, 10), dot_matrix=True)

    # 13. Compact DDMMAAAA date VAL 12072027
    img13 = _create_canvas(460, 180, (244, 241, 232), seed=1313, noise=7)
    _draw_text(img13, "FARINHA TRIGO", 24, 24, scale=3, color=(30, 25, 20))
    _draw_text(img13, "VAL 12072027", 24, 96, scale=3, color=(18, 18, 18))

    # 14. Synthetic JPEG with EXIF (GPS, camera, timestamp) + EAN-8 barcode + VAL 28/02/2027
    ean_sardinha = make_ean8("7891234")
    img14 = _create_canvas(440, 256, (236, 240, 244), seed=1414, noise=5)
    _draw_text(img14, "SARDINHA OLEO", 24, 20, scale=3, color=(20, 25, 35))
    _draw_text(img14, "VAL 28/02/2027", 24, 78, scale=3, color=(15, 15, 15))
    _draw_barcode(img14, ean_sardinha, 90, 146, module_w=3, bar_h=68)

    specs: list[dict[str, Any]] = [
        {
            "id": "molho_dotmatrix_foil",
            "titulo": "Molho de tomate (pontilhado sobre folha metalizada)",
            "modo": "rotulo",
            "formato": "png",
            "bytes": encode_png(img1),
            "width": img1.width,
            "height": img1.height,
            "expected_validade": "2027-03-19",
            "expected_fabricacao": None,
            "expected_gtin": None,
            "expected_ingrediente": "molho_tomate",
            "roi": None,
        },
        {
            "id": "leite_val_lote_carton",
            "titulo": "Leite UHT (VAL/LOTE em duas linhas)",
            "modo": "rotulo",
            "formato": "png",
            "bytes": encode_png(img2),
            "width": img2.width,
            "height": img2.height,
            "expected_validade": "2027-06-29",
            "expected_fabricacao": None,
            "expected_gtin": None,
            "expected_ingrediente": "leite_uht",
            "roi": None,
        },
        {
            "id": "nhoque_best_by",
            "titulo": "Nhoque de batata (BEST BY 31.08.2027)",
            "modo": "rotulo",
            "formato": "png",
            "bytes": encode_png(img3),
            "width": img3.width,
            "height": img3.height,
            "expected_validade": "2027-08-31",
            "expected_fabricacao": None,
            "expected_gtin": None,
            "expected_ingrediente": "nhoque",
            "roi": None,
        },
        {
            "id": "queijo_venc_hifen",
            "titulo": "Queijo muçarela (VENC 15-12-2026)",
            "modo": "rotulo",
            "formato": "png",
            "bytes": encode_png(img4),
            "width": img4.width,
            "height": img4.height,
            "expected_validade": "2026-12-15",
            "expected_fabricacao": None,
            "expected_gtin": None,
            "expected_ingrediente": "queijo_mucarela",
            "roi": None,
        },
        {
            "id": "panceta_balanca_termica",
            "titulo": "Etiqueta térmica de balança: Panceta (EAN-13 prefixo 2)",
            "modo": "balanca",
            "formato": "png",
            "bytes": encode_png(img5),
            "width": img5.width,
            "height": img5.height,
            "expected_validade": "2027-01-20",
            "expected_fabricacao": None,
            "expected_gtin": ean_panceta,
            "expected_preco_total": 14.89,
            "expected_peso_kg": 0.482,
            "expected_ingrediente": "panceta",
            "roi": None,
        },
        {
            "id": "frango_balanca_peso",
            "titulo": "Etiqueta térmica de balança: Peito de frango (EAN-13 prefixo 2)",
            "modo": "balanca",
            "formato": "png",
            "bytes": encode_png(img6),
            "width": img6.width,
            "height": img6.height,
            "expected_validade": "2026-11-18",
            "expected_fabricacao": None,
            "expected_gtin": ean_frango,
            "expected_preco_total": 19.47,
            "expected_peso_kg": 0.850,
            "expected_ingrediente": "peito_frango",
            "roi": None,
        },
        {
            "id": "iogurte_fab_val",
            "titulo": "Iogurte natural (FAB + VAL)",
            "modo": "rotulo",
            "formato": "png",
            "bytes": encode_png(img7),
            "width": img7.width,
            "height": img7.height,
            "expected_validade": "2026-12-25",
            "expected_fabricacao": "2026-11-01",
            "expected_gtin": None,
            "expected_ingrediente": "iogurte_natural",
            "roi": None,
        },
        {
            "id": "manteiga_low_contrast",
            "titulo": "Manteiga extra (baixo contraste)",
            "modo": "rotulo",
            "formato": "png",
            "bytes": encode_png(img8),
            "width": img8.width,
            "height": img8.height,
            "expected_validade": "2027-04-14",
            "expected_fabricacao": None,
            "expected_gtin": None,
            "expected_ingrediente": "manteiga",
            "roi": None,
        },
        {
            "id": "arroz_rotated_90",
            "titulo": "Arroz branco (rotacionado 90° + EAN-13)",
            "modo": "rotulo",
            "formato": "png",
            "bytes": encode_png(img9),
            "width": img9.width,
            "height": img9.height,
            "expected_validade": "2027-08-10",
            "expected_fabricacao": None,
            "expected_gtin": ean_arroz,
            "expected_ingrediente": "arroz_branco",
            "roi": None,
        },
        {
            "id": "feijao_rotated_180",
            "titulo": "Feijão preto (ponta-cabeça 180° + EAN-13)",
            "modo": "rotulo",
            "formato": "png",
            "bytes": encode_png(img10),
            "width": img10.width,
            "height": img10.height,
            "expected_validade": "2027-09-22",
            "expected_fabricacao": None,
            "expected_gtin": ean_feijao,
            "expected_ingrediente": "feijao_preto",
            "roi": None,
        },
        {
            "id": "tomate_roi_cluttered",
            "titulo": "Tomate italiano (região marcada ROI)",
            "modo": "rotulo",
            "formato": "png",
            "bytes": encode_png(img11),
            "width": img11.width,
            "height": img11.height,
            "expected_validade": "2027-02-05",
            "expected_fabricacao": None,
            "expected_gtin": None,
            "expected_ingrediente": "tomate",
            "roi": (0.34, 0.57, 0.63, 0.35),
        },
        {
            "id": "cafe_exp_dotted",
            "titulo": "Café em pó (EXP pontilhado em papelão)",
            "modo": "rotulo",
            "formato": "png",
            "bytes": encode_png(img12),
            "width": img12.width,
            "height": img12.height,
            "expected_validade": "2027-11-30",
            "expected_fabricacao": None,
            "expected_gtin": None,
            "expected_ingrediente": "cafe_po",
            "roi": None,
        },
        {
            "id": "farinha_compacto",
            "titulo": "Farinha de trigo (data compacta 12072027)",
            "modo": "rotulo",
            "formato": "png",
            "bytes": encode_png(img13),
            "width": img13.width,
            "height": img13.height,
            "expected_validade": "2027-07-12",
            "expected_fabricacao": None,
            "expected_gtin": None,
            "expected_ingrediente": "farinha_trigo",
            "roi": None,
        },
        {
            "id": "sardinha_ean8_jpeg",
            "titulo": "Sardinha (JPEG sintético com EXIF + EAN-8)",
            "modo": "rotulo",
            "formato": "jpeg",
            "bytes": encode_jpeg_with_exif(img14, quality=96, orientation=1, include_exif=True),
            "width": img14.width,
            "height": img14.height,
            "expected_validade": "2027-02-28",
            "expected_fabricacao": None,
            "expected_gtin": ean_sardinha,
            "expected_ingrediente": "sardinha",
            "has_exif": True,
            "roi": None,
        },
    ]
    return {s["id"]: s for s in specs}


@lru_cache(maxsize=1)
def _cached_catalog() -> dict[str, dict[str, Any]]:
    return _build_fixture_catalog()


def list_synthetic_samples() -> list[dict[str, Any]]:
    """Return metadata list for all synthetic label & barcode fixtures (without raw bytes)."""
    out: list[dict[str, Any]] = []
    for s in _cached_catalog().values():
        meta = {k: v for k, v in s.items() if k != "bytes"}
        meta["mime"] = "image/jpeg" if s["formato"] == "jpeg" else "image/png"
        out.append(meta)
    return out


def get_synthetic_sample(sample_id: str) -> dict[str, Any]:
    """Return a synthetic sample dict including raw bytes, base64, mime, and ground truth."""
    cat = _cached_catalog()
    if sample_id not in cat:
        raise KeyError(f"Exemplo sintético desconhecido: {sample_id}")
    item = dict(cat[sample_id])
    raw = item["bytes"]
    item["mime"] = "image/jpeg" if item["formato"] == "jpeg" else "image/png"
    item["base64"] = base64.b64encode(raw).decode("ascii")
    return item


__all__ = [
    "compute_ean_check_digit",
    "encode_ean_modules",
    "encode_jpeg_with_exif",
    "get_synthetic_sample",
    "list_synthetic_samples",
    "make_ean13",
    "make_ean8",
]
