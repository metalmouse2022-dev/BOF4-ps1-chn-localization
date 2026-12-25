"""Redraw Japanese world-map legends in their original indexed texture."""

import os
import hashlib
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageFilter

from build_probe_v001 import pack_texture
from ps_font_atlas import pixels, retile, untile
from stage_full_even10 import FONT10


FONT = Path(os.environ.get('BOF4_FONT_PIXEL8', Path(__file__).resolve().parents[1] / 'fonts/xiaodianzhen-8px.ttf'))
SECTION = 7
NODE_ORDER = (32, 33, 34, 35, 36, 39, 40, 41, 42, 31, 24, 43, 88, 45, 66, 71, 38, 37,
              65, 90, 46, 48, 49, 64, 50, 51, 53, 72, 54, 52, 55, 56, 57, 58, 62, 59,
              60, 61, 91, 98, 99, 100, 101, 73, 74, 75, 76, 77, 78, 79, 80, 81, 82,
              83, 84, 85, 86, 87, 63, 47)
REGIONS = (
    ('大砂漠南部', '温迪亚地区', '修克地区', '大砂漠北部', '西大陆中部', '北方群岛', '黄金平野'),
    ('鲁迪亚地区', '中央高地', '阿斯塔纳地区', '贝塔半岛', '辛加山地', '希奥海', '西大陆南部'),
)
DRAGON_LABELS = (
    ('灵光龙', '皇龙', '灵体龙', '暴君龙', '双足飞龙'),
    ('贾布吉布', '武者龙', '骑士龙', '大蛇', '贾巴沃克'),
)
BOXES = (
    ((28, 102, 55, 112), 'キャンプ', '扎营', 12),
    ((28, 118, 55, 128), 'キャンプ', '扎营', 8),
    ((29, 133, 46, 143), '入る', '进入', 12),
    ((29, 149, 46, 159), '入る', '进入', 8),
    ((92, 127, 117, 137), 'マップ', '地图', 8),
    ((92, 137, 119, 146), 'メニュー', '菜单', 8),
    ((36, 171, 64, 181), 'カーソル', '光标', 8),
    ((36, 181, 60, 190), 'もどる', '返回', 8),
    ((36, 191, 61, 200), 'リスト', '列表', 12),
    ((36, 200, 60, 209), 'もどる', '返回', 8),
    *(( (148 + x, y0, x1 + x, y1), jp, zh, 8)
      for x in (0, 72)
      for y0, y1, x1, jp, zh in (
          (205, 214, 173, 'サーチ', '查找'),
          (214, 223, 174, 'スピード', '加速'),
          (223, 232, 172, 'リスト', '列表'),
          (232, 241, 172, 'もどる', '返回'),
      )),
)


def glyph_bitmap(font, text, size):
    canvas = Image.new('L', (len(text) * size, size))
    draw = ImageDraw.Draw(canvas)
    for i, ch in enumerate(text):
        bounds = font.getbbox(ch)
        assert bounds[2] - bounds[0] <= size and bounds[3] - bounds[1] <= size, ch
        draw.text((i * size - bounds[0], -bounds[1]), ch, font=font, fill=255)
    mask = (np.asarray(canvas) >= 128).astype(np.uint8)
    assert all(mask[:, i * size:(i + 1) * size].any() for i in range(len(text)))
    return mask


def patch(raw):
    assert len(raw) == 98304
    original = untile(raw, 6)
    assert original.shape == (256, 384) and retile(original, 6) == raw
    out = original.copy()
    changed = np.zeros_like(out, dtype=bool)
    font = ImageFont.truetype(str(FONT), 8)
    for (x0, y0, x1, y1), jp, zh, color in BOXES:
        source = original[y0:y1, x0:x1]
        assert not changed[y0:y1, x0:x1].any()
        assert (source == color).any() and (source == 24).any(), (jp, color)
        assert source.shape[1] >= len(zh) * 8 and source.shape[0] >= 8
        mask = np.zeros_like(source, dtype=np.uint8)
        mask[(source.shape[0] - 8) // 2:(source.shape[0] - 8) // 2 + 8, :len(zh) * 8] = glyph_bitmap(font, zh, 8)
        shadow = np.asarray(Image.fromarray(mask * 255).filter(ImageFilter.MaxFilter(3))) != 0
        rendered = out[y0:y1, x0:x1]
        rendered[:] = 24
        rendered[shadow] = 14
        rendered[mask != 0] = color
        changed[y0:y1, x0:x1] = True
    assert np.array_equal(original[~changed], out[~changed])
    data = retile(out, 6)
    assert len(data) == len(raw) and np.array_equal(untile(data, 6), out)
    return data, original, out


def preview(path, original, localized):
    palette = np.full(256, 116, np.uint8)
    palette[[0, 8, 12, 14, 24]] = [0, 255, 180, 95, 45]
    before = palette[original[99:244, :257]]
    after = palette[localized[99:244, :257]]
    strip = np.concatenate([before, np.full((145, 8), 72, np.uint8), after], axis=1)
    img = Image.fromarray(strip)
    img.resize((img.width * 3, img.height * 3), Image.Resampling.NEAREST).save(path)


def receipt(raw, data):
    return {'section': SECTION, 'before_bytes': len(raw), 'after_bytes': len(data),
            'original_sha256': hashlib.sha256(raw).hexdigest(), 'localized_sha256': hashlib.sha256(data).hexdigest(),
            'font_sha256': hashlib.sha256(FONT.read_bytes()).hexdigest(),
            'labels': [{'box': box, 'jp': jp, 'zh': zh} for box, jp, zh, _ in BOXES]}


def trim(cell):
    ys, xs = np.nonzero(cell)
    return cell[ys.min():ys.max() + 1, xs.min():xs.max() + 1]


def place_names(sections, translations):
    original = {n: pixels(sections[n], 2) for n in (15, 16, 17)}
    out = {n: data.copy() for n, data in original.items()}
    use8 = ImageFont.truetype(str(FONT), 8)
    use10 = ImageFont.truetype(str(FONT10), 10)
    readback = []

    def paint(n, x, y, w, h, text, font, size, shadow, fill):
        cell = original[n][y:y+h, x:x+w]
        ys, xs = np.nonzero(cell)
        assert len(xs) and len(text) * size <= w - 2
        mask = np.zeros_like(cell)
        bitmap = glyph_bitmap(font, text, size)
        # Centre on the old ink. Different texture copies have different UV centres.
        left = max(1, min(w - bitmap.shape[1] - 1, (xs.min() + xs.max() + 1 - bitmap.shape[1]) // 2))
        top = max(1, min(h - size - 1, (ys.min() + ys.max() + 1 - size) // 2))
        mask[top:top+size, left:left+bitmap.shape[1]] = bitmap
        halo = np.asarray(Image.fromarray(mask * 255).filter(ImageFilter.MaxFilter(3))) != 0
        render = out[n][y:y+h, x:x+w]
        render[:] = 0
        render[halo] = shadow
        render[mask != 0] = fill
        readback.append({'section': n, 'rect': [x, y, w, h], 'text': text, 'size': size})

    differences = []
    for ordinal, pointer in enumerate(NODE_ORDER):
        group, ordinal_wide = divmod(ordinal, 48)
        wide_row, wide_col = divmod(ordinal_wide, 3)
        narrow_row, narrow_col = divmod(ordinal, 4)
        n = 15 + group
        left = original[n][wide_row*16:wide_row*16+16, wide_col*72:wide_col*72+72]
        right = original[17][narrow_row*16:narrow_row*16+16, narrow_col*56:narrow_col*56+56]
        if not np.array_equal(trim(left), trim(right)):
            differences.append(ordinal)
        if pointer == 24:  # Original question mark stays pixel-for-pixel.
            continue
        text = translations[pointer]
        paint(n, wide_col * 72, wide_row * 16, 72, 16, text, use8, 8, 1, 5)
        paint(17, narrow_col * 56, narrow_row * 16, 56, 16, text, use8, 8, 1, 5)
    assert differences == [7, 29, 41]
    for col, region_list in enumerate(REGIONS):
        for row, text in enumerate(region_list):
            paint(16, col * 128, 112 + row * 16, 128, 16, text, use10, 10, 2, 7)
    result = {n: pack_texture(data, len(sections[n])) for n, data in out.items()}
    for n, data in result.items():
        assert len(data) == len(sections[n]) and np.array_equal(pixels(data, 2), out[n])
    return result, readback, original, out


def dragon_labels(raw):
    assert len(raw) == 32768
    original = pixels(raw, 2)
    out = original.copy()
    font = ImageFont.truetype(str(FONT), 8)
    for row, names in enumerate(DRAGON_LABELS):
        for col, name in enumerate(names):
            x, y = col * 48, 240 + row * 8
            cell = out[y:y+8, x:x+48]
            assert (cell == 8).any() and (cell == 2).any()
            mask = np.zeros_like(cell)
            width = len(name) * 8
            assert width < cell.shape[1]
            mask[:, :width] = glyph_bitmap(font, name, 8)
            halo = np.asarray(Image.fromarray(mask * 255).filter(ImageFilter.MaxFilter(3))) != 0
            cell[:] = 0
            cell[halo] = 8
            cell[mask != 0] = 2
    assert np.array_equal(out[:240], original[:240]) and np.array_equal(out[240:, 240:], original[240:, 240:])
    data = pack_texture(out, len(raw))
    assert len(data) == len(raw) and np.array_equal(pixels(data, 2), out)
    return data
