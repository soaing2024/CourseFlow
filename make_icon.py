# -*- coding: utf-8 -*-
"""生成 icon.ico（纯标准库，不依赖 Pillow）。

画一个圆角渐变方块 + 白色播放三角，再包成 Vista 之后的 PNG-in-ICO 格式。
"""

from __future__ import annotations

import os
import struct
import zlib

SIZE = 256
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "icon.ico")


def lerp(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def rounded_alpha(x, y, radius):
    """圆角矩形的覆盖率（0..1，简单 4x 超采样）。"""
    hits = 0
    for dx in (0.25, 0.75):
        for dy in (0.25, 0.75):
            px, py = x + dx, y + dy
            cx = min(max(px, radius), SIZE - radius)
            cy = min(max(py, radius), SIZE - radius)
            if (px - cx) ** 2 + (py - cy) ** 2 <= radius ** 2:
                hits += 1
    return hits / 4.0


def in_triangle(px, py):
    """居中的播放三角：左边缘 x0，右顶点 x1。"""
    x0, x1 = 96.0, 176.0
    cy = SIZE / 2
    half = 44.0
    if px < x0 or px > x1:
        return 0.0
    t = (px - x0) / (x1 - x0)
    limit = half * (1 - t)
    if abs(py - cy) <= limit:
        return 1.0
    return 0.0


def build_png():
    raw = bytearray()
    c1, c2 = (165, 180, 252), (110, 231, 183)
    for y in range(SIZE):
        raw.append(0)                        # filter type 0
        for x in range(SIZE):
            a = rounded_alpha(x, y, 56)
            t = (x + y) / (2.0 * SIZE)
            r, g, b = lerp(c1, c2, t)
            tri = in_triangle(x + 0.5, y + 0.5)
            if tri:
                r = g = b = int(255 * 0.96)
                a = max(a, 0.96)
            raw += bytes((r, g, b, int(a * 255)))

    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    ihdr = struct.pack(">IIBBBBB", SIZE, SIZE, 8, 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b""))


def main():
    png = build_png()
    # ICO: 6 字节头 + 1 个目录项（宽高 0 表示 256）+ PNG 数据
    ico = struct.pack("<HHH", 0, 1, 1)
    ico += struct.pack("<BBBBHHII", 0, 0, 0, 0, 1, 32, len(png), 22)
    ico += png
    with open(OUT, "wb") as fh:
        fh.write(ico)
    print(f"icon.ico 已生成：{OUT}  {len(ico) / 1024:.1f} KB")


if __name__ == "__main__":
    main()
