"""The 12px branch's shared 4bpp texture layout."""

import os
from pathlib import Path
import struct

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from compact import CAPACITY, ROOT, STAGE, read
from build_probe_v001 import cmap, pack_texture
from ps_font_atlas import pixels


def _resolve_font():
    if env := os.environ.get('BOF4_FONT_FUSION12'):
        return Path(env)
    report = STAGE / 'report.json'
    if report.exists():
        return Path(read(report)['font'].replace('10px', '12px'))
    return ROOT / 'fonts/fusion-pixel-12px-monospaced-zh_hans.ttf'


FONT = _resolve_font()
SIZE = 12
BASE_CELLS = 21 * 18
CELLS = 399


def uv(cell):
    if cell < BASE_CELLS:
        y, x = divmod(cell, 21)
        return x * SIZE, y * SIZE
    # The extra row ends before the game's native CLUT row at y=240.
    # A partial 30 KiB tile covers only x=0..127.
    return (cell - BASE_CELLS) * SIZE, 228


def index_order(order):
    ranges = ((0, 0, 378), (1512, 378, 10), (1552, 388, 11))
    result = {}
    for ordinal, char in enumerate(order):
        start, cell, width = next(row for row in reversed(ranges) if ordinal >= row[0])
        plane, offset = divmod(ordinal - start, width)
        assert plane < 4
        result[char] = plane * 512 + cell + offset
    return result


def rasterize(keys, aliases):
    font = ImageFont.truetype(str(FONT), SIZE)
    coverage = cmap(FONT)
    masks = {}
    for key in sorted(keys):
        char = aliases.get(key, key)
        assert ord(char) in coverage, (key, char)
        left, top, right, bottom = font.getbbox(char)
        assert 0 <= left <= right <= SIZE and 0 <= top <= bottom <= SIZE, (key, char)
        canvas = Image.new('L', (SIZE, SIZE))
        ImageDraw.Draw(canvas).text((0, 0), char, font=font, fill=255)
        masks[key] = (np.asarray(canvas) >= 128).astype(np.uint8)
    return masks


def pack_atlas(old, indices, masks):
    old_atlas = pixels(old, 2)
    atlas = np.zeros_like(old_atlas)
    atlas[216:] = old_atlas[216:]
    assert len(indices) <= CAPACITY[len(old)]
    for char, index in indices.items():
        plane, cell = divmod(index, 512)
        x, y = uv(cell)
        last_tile = ((y + 11) // 32) * 2 + (x + 11) // 128
        assert last_tile < len(old) // 2048 and (x | y) & 1 == 0
        tile = atlas[y:y+SIZE, x:x+SIZE]
        assert not np.any(tile & (1 << plane)), (char, index)
        tile |= masks[char] << plane
    raw = pack_texture(atlas, len(old))
    back = pixels(raw, 2)
    assert len(raw) == len(old) and np.array_equal(back, atlas)
    assert np.array_equal(back[222:224], old_atlas[222:224])
    assert np.array_equal(back[240:], old_atlas[240:])
    return raw


def uv_table():
    coords = [uv(i) for i in range(CELLS)]
    assert len(set(coords)) == CELLS and all(x + SIZE <= 256 and y + SIZE <= 256 for x, y in coords)
    return struct.pack(f'<{CELLS}H', *(x | y << 8 for x, y in coords)) + b'\0\0'
