"""Minimal PNG decoder — pure standard library.

Lumo needs raw pixels for native icons (``HICON``), which have nothing to do
with the browser, so a tiny decoder is the cheapest way to stay dependency-free.
Only what icons actually use is supported: non-interlaced, 8-bit RGB/RGBA/grey,
and any bit depth for palette images.
"""

from __future__ import annotations

import struct
import zlib
from typing import Tuple

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

_CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}


def png_size(data: bytes) -> Tuple[int, int]:
    """Read width/height from the IHDR chunk without decoding pixel data."""
    if len(data) < 24 or data[:8] != PNG_SIGNATURE:
        raise ValueError("not a PNG file")
    width, height = struct.unpack(">II", data[16:24])
    return int(width), int(height)


def decode_png(data: bytes) -> Tuple[int, int, bytes]:
    """Decode a PNG into ``(width, height, rgba_bytes)``."""
    if data[:8] != PNG_SIGNATURE:
        raise ValueError("not a PNG file")

    pos = 8
    width = height = bitdepth = colortype = interlace = 0
    palette = b""
    transparency = b""
    idat: list[bytes] = []

    while pos + 8 <= len(data):
        length = struct.unpack(">I", data[pos:pos + 4])[0]
        ctype = data[pos + 4:pos + 8]
        chunk = data[pos + 8:pos + 8 + length]
        pos += 12 + length
        if ctype == b"IHDR":
            width, height, bitdepth, colortype, _comp, _filt, interlace = struct.unpack(
                ">IIBBBBB", chunk
            )
        elif ctype == b"PLTE":
            palette = chunk
        elif ctype == b"tRNS":
            transparency = chunk
        elif ctype == b"IDAT":
            idat.append(chunk)
        elif ctype == b"IEND":
            break

    if width <= 0 or height <= 0:
        raise ValueError("PNG has no IHDR")
    if interlace:
        raise ValueError("interlaced PNG is not supported")
    if colortype not in _CHANNELS:
        raise ValueError(f"unsupported PNG color type {colortype}")
    if bitdepth not in (1, 2, 4, 8):
        raise ValueError(f"unsupported PNG bit depth {bitdepth}")

    channels = _CHANNELS[colortype]
    try:
        raw = zlib.decompress(b"".join(idat))
    except zlib.error as exc:
        raise ValueError(f"corrupt PNG data: {exc}") from exc

    stride = (width * channels * bitdepth + 7) // 8
    bpp = max(1, (channels * bitdepth) // 8)
    rows = _unfilter(raw, width, height, stride, bpp)

    rgba = bytearray(width * height * 4)

    if colortype == 6 and bitdepth == 8:          # RGBA
        return width, height, bytes(rows)
    if colortype == 2 and bitdepth == 8:          # RGB
        for i in range(width * height):
            rgba[i * 4:i * 4 + 3] = rows[i * 3:i * 3 + 3]
            rgba[i * 4 + 3] = 255
        return width, height, bytes(rgba)
    if colortype == 0 and bitdepth == 8:          # grey
        for i in range(width * height):
            value = rows[i]
            rgba[i * 4:i * 4 + 4] = bytes((value, value, value, 255))
        return width, height, bytes(rgba)
    if colortype == 4 and bitdepth == 8:          # grey + alpha
        for i in range(width * height):
            value = rows[i * 2]
            rgba[i * 4:i * 4 + 4] = bytes((value, value, value, rows[i * 2 + 1]))
        return width, height, bytes(rgba)
    if colortype == 3:                            # palette
        entries = len(palette) // 3
        for y in range(height):
            for x in range(width):
                index = _palette_index(rows, y * stride, x, bitdepth)
                i = (y * width + x) * 4
                if index < entries:
                    rgba[i] = palette[index * 3]
                    rgba[i + 1] = palette[index * 3 + 1]
                    rgba[i + 2] = palette[index * 3 + 2]
                rgba[i + 3] = transparency[index] if index < len(transparency) else 255
        return width, height, bytes(rgba)

    raise ValueError(f"unsupported PNG combination ({colortype}/{bitdepth})")


def _unfilter(raw: bytes, width: int, height: int, stride: int, bpp: int) -> bytearray:
    out = bytearray(stride * height)
    prev = bytearray(stride)
    pos = 0
    for y in range(height):
        if pos >= len(raw):
            raise ValueError("truncated PNG scanlines")
        filter_type = raw[pos]
        pos += 1
        line = bytearray(raw[pos:pos + stride])
        if len(line) < stride:
            raise ValueError("truncated PNG scanline")
        pos += stride
        if filter_type == 1:      # Sub
            for i in range(bpp, stride):
                line[i] = (line[i] + line[i - bpp]) & 0xFF
        elif filter_type == 2:    # Up
            for i in range(stride):
                line[i] = (line[i] + prev[i]) & 0xFF
        elif filter_type == 3:    # Average
            for i in range(stride):
                left = line[i - bpp] if i >= bpp else 0
                line[i] = (line[i] + ((left + prev[i]) >> 1)) & 0xFF
        elif filter_type == 4:    # Paeth
            for i in range(stride):
                a = line[i - bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                predictor = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                line[i] = (line[i] + predictor) & 0xFF
        elif filter_type != 0:
            raise ValueError(f"bad PNG filter {filter_type}")
        out[y * stride:(y + 1) * stride] = line
        prev = line
    return out


def _palette_index(rows: bytearray, row_offset: int, x: int, bitdepth: int) -> int:
    if bitdepth == 8:
        return rows[row_offset + x]
    per_byte = 8 // bitdepth
    byte = rows[row_offset + x // per_byte]
    shift = 8 - bitdepth * (x % per_byte + 1)
    return (byte >> shift) & ((1 << bitdepth) - 1)


def fit_square(rgba: bytes, width: int, height: int, size: int) -> Tuple[int, int, bytes]:
    """Centre-crop to a square and box-downscale to ``size`` x ``size``."""
    size = max(1, int(size))
    if width == size and height == size:
        return width, height, rgba
    side = min(width, height)
    left = (width - side) // 2
    top = (height - side) // 2
    step = max(1, side // size)
    out = bytearray(size * size * 4)
    for y in range(size):
        for x in range(size):
            r = g = b = a = 0
            count = 0
            for dy in range(step):
                py = top + min(side - 1, y * step + dy)
                base = (py * width) * 4
                for dx in range(step):
                    px = left + min(side - 1, x * step + dx)
                    i = base + px * 4
                    r += rgba[i]
                    g += rgba[i + 1]
                    b += rgba[i + 2]
                    a += rgba[i + 3]
                    count += 1
            o = (y * size + x) * 4
            out[o] = r // count
            out[o + 1] = g // count
            out[o + 2] = b // count
            out[o + 3] = a // count
    return size, size, bytes(out)


def load_png(path: str, size: int | None = None) -> Tuple[int, int, bytes]:
    with open(path, "rb") as fh:
        data = fh.read()
    width, height, rgba = decode_png(data)
    if size:
        width, height, rgba = fit_square(rgba, width, height, size)
    return width, height, rgba


__all__ = ["decode_png", "load_png", "png_size", "fit_square", "PNG_SIGNATURE"]
