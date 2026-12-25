"""Replace reviewed Japanese texture lettering in the v011 disc."""

import argparse
from collections import Counter, defaultdict
from io import BytesIO
from pathlib import Path
import shutil

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from bof4_formats import RawImage, emi_sections
from build_full_even10_image import PAYLOAD, SECTOR, sha, verify_members, write_image
from build_probe_v001 import checksum_sector
from patch_title_art import SUBTITLE_FONT
from patch_world_map_legend import DRAGON_LABELS, FONT, dragon_labels, glyph_bitmap
from phase1_inventory import ROOT, save
from ps_font_atlas import pixels, retile, untile
from stage_full_even10 import read


NAME = 'BOF4_SLPS02728_zhCN_static_v012'
BASE = ROOT / 'build/ui_v011_final/build_manifest.json'
EXPORT = ROOT / 'extracted/ps1_static_images_v011'

BATTLE = (
    ((36, 0, 60, 12), '攻撃', '攻击'),
    ((84, 0, 108, 12), '交替', '换人'),
    ((36, 16, 60, 28), '特能', '技能'),
    ((84, 16, 108, 28), '逃走', '逃跑'),
    ((36, 32, 60, 44), '道具', '道具'),
    ((70, 32, 108, 44), 'コンボ', '连击'),
    ((36, 48, 60, 60), '防御', '防御'),
    ((70, 48, 108, 60), 'ソート', '排序'),
)
JOBS = (
    ('武器屋', '武器店'), ('道具屋', '道具店'), ('宿屋', '旅店'),
    ('探険家', '探险家'), ('よう兵', '佣兵'), ('遊び屋', '游乐屋'),
    ('発明家', '发明家'), ('音楽家', '音乐家'), ('芸術家', '艺术家'),
    ('フリー', '自由'), ('農家', '农家'), ('狩り', '狩猎'),
    ('土木', '土木'), ('メタル屋', '金属店'), ('保険屋', '保险店'),
)
FISH = (
    ((34, 234, 64, 244), 'キャスト', '抛竿', 13),
    ((34, 244, 66, 254), 'メニュー', '菜单', 13),
    ((106, 224, 134, 234), 'ヘルプ', '帮助', 13),
    ((106, 242, 136, 254), 'キャスト', '抛竿', 4),
)
DRAGONS = (
    ((192, 96, 220, 104), 'ヘンナー', '赫纳'),
    ((192, 104, 220, 112), 'パンク', '爆裂'),
    ((96, 120, 128, 128), 'ベヘモス', '贝希摩斯'),
    ((144, 120, 192, 128), 'バンダスナッチ', '班达斯奈奇'),
)
CHAPTERS = (
    ('第一章 めざめしもの', '第一章　觉醒者'),
    ('第二章 うつろわざるもの', '第二章　不变之物'),
    ('第三章 ながれ', '第三章　流转'),
    ('終章 うつろうもの', '终章　无常之物'),
)
SHOUTS = {
    'img0107': (
        (0, 64, 'まけないぞー！', '我才不会输！'),
        (64, 128, 'だいっキライ！', '最讨厌你了！'),
        (138, 174, 'さっさとかえれ！', '快给我回去！'),
        (208, 248, 'ワン！！', '汪！！'),
    ),
    'img0108': (
        (0, 64, 'コシぬけ！', '胆小鬼！'),
        (86, 118, '抵抗はやめなさい！', '别抵抗了！'),
        (136, 174, 'ハアー！！', '哈啊！！'),
    ),
}


def place(bitmap, shape, left, top):
    h, w = bitmap.shape
    assert 0 <= left <= shape[1] - w and 0 <= top <= shape[0] - h
    mask = np.zeros(shape, dtype=np.uint8)
    mask[top:top + h, left:left + w] = bitmap
    return mask


def expand(mask):
    return np.asarray(Image.fromarray(mask).filter(ImageFilter.MaxFilter(3))) != 0


def brush(text, font, max_width, max_height):
    x0, y0, x1, y1 = font.getbbox(text)
    canvas = Image.new('L', (x1 - x0, y1 - y0))
    ImageDraw.Draw(canvas).text((-x0, -y0), text, font=font, fill=255)
    canvas = canvas.crop(canvas.getbbox())
    return np.array(canvas.resize((min(canvas.width, max_width), max_height), Image.Resampling.LANCZOS))


def redraw(before, ident, font, chapter_font, old_dragon_strip=None):
    after = before.copy()
    changed = np.zeros(before.shape, dtype=bool)
    labels = []

    def begin(box, jp, zh):
        x, y, x2, y2 = box
        assert all(p % 2 == 0 for p in box)
        assert 0 <= x < x2 <= before.shape[1] and 0 <= y < y2 <= before.shape[0]
        region = changed[y:y2, x:x2]
        assert not region.any()
        region[:] = True
        labels.append({'rect': list(box), 'jp': jp, 'zh': zh})
        return before[y:y2, x:x2], after[y:y2, x:x2]

    def draw(box, jp, zh, bg, outline, ink, left=False, allowed=None):
        source, target = begin(box, jp, zh)
        assert ink in source or allowed is not None
        assert len(np.unique(source)) > 1
        if allowed is not None:
            assert np.isin(source, allowed).all(), (ident, jp, np.unique(source))
        glyph = glyph_bitmap(font, zh, 8)
        x = min(1, source.shape[1] - glyph.shape[1]) if left else (source.shape[1] - glyph.shape[1]) // 2
        mask = place(glyph, source.shape, x, (source.shape[0] - 8) // 2)
        target[:] = bg
        if outline is not None:
            target[expand(mask)] = outline
        target[mask != 0] = ink
        assert not np.array_equal(source, target)

    if ident in ('img0000', 'img0006'):
        for (x, y, x2, y2), jp, zh in BATTLE:
            if ident == 'img0000' and x == 70:
                continue
            if ident == 'img0000':
                x += 128
                x2 += 128
            draw((x, y, x2, y2), jp, zh, 4, 6, 11, allowed=tuple(range(4, 12)))
    elif ident == 'img0392':
        for i, (jp, zh) in enumerate(JOBS):
            draw((208, i * 16, 244, i * 16 + 12), jp, zh, 0, 8, 2,
                 left=True, allowed=tuple(range(9)))
    elif ident == 'img0593':
        for box, jp, zh, ink in FISH:
            draw(box, jp, zh, 2, 1, ink, allowed=(1, 2, 4, 6, 10, 11, 13))
    elif ident in ('img0405', 'img1237'):
        for box, jp, zh in DRAGONS:
            draw(box, jp, zh, 0, 8, 2, left=True, allowed=tuple(range(9)))
        if ident == 'img1237':
            for row, names in enumerate(DRAGON_LABELS):
                for col, name in enumerate(names):
                    x, y = col * 48, 240 + row * 8
                    _, target = begin((x, y, x + 48, y + 8), None, name)
                    target[:] = old_dragon_strip[y - 240:y - 232, x:x + 48]
    elif ident == 'img0403':
        source, target = begin((14, 156, 52, 176), 'マニーロショップ', '玛尼罗商店')
        assert np.isin(source, (4, 6, 8, 10)).all()
        for row, word in enumerate(('玛尼罗', '商店')):
            glyph = glyph_bitmap(font, word, 8)
            mask = place(glyph, (8, target.shape[1] - 2), (target.shape[1] - 2 - glyph.shape[1]) // 2, 0)
            cell = target[2 + 8 * row:10 + 8 * row, 1:-1]
            cell[:] = 6
            cell[expand(mask)] = 10
            cell[mask != 0] = 4
        draw((12, 228, 54, 246), 'スタンプサービス', '集章服务', 2, None, 10)
        # Keep the decorative card edge, which crosses the replacement rectangle.
        target = after[228:246, 12:54]
        source = before[228:246, 12:54]
        border = ~np.isin(source, (2, 10))
        target[border] = source[border]
    elif ident == 'img0849':
        for i, (jp, zh) in enumerate(CHAPTERS):
            y = 24 + 64 * i
            source, target = begin((28, y, 228, y + 16), jp, zh)
            assert np.count_nonzero(source) > 500 and source.max() == 9
            glyph = brush(zh, chapter_font, target.shape[1] - 2, 14)
            matte = place(glyph, target.shape, (target.shape[1] - glyph.shape[1]) // 2, 1)
            target[:] = 0
            target[expand(matte >= 42)] = 1
            ink = matte >= 42
            target[ink] = (3 + matte[ink].astype(np.uint16) * 6 // 255).astype(np.uint8)
            assert np.array_equal(before[y:y + 16, :28], np.zeros((16, 28), np.uint8))
            assert not before[y:y + 16, 228:].any()
    elif ident == 'img0873':
        for i, y in enumerate((0, 96, 144, 192)):
            sail = ('ほをはる', '升帆') if i % 2 == 0 else ('ほをたたむ', '收帆')
            land = ('さんさく', '探索') if i < 2 else ('ていはく', '停泊')
            for (y0, y1), (jp, zh) in zip(((10, 20), (20, 32), (32, 42)), (('こぐ', '划桨'), sail, land)):
                draw((30, y + y0, 68, y + y1), jp, zh, 76, 71, 65, left=True,
                     allowed=(65, 66, 67, 68, 69, 70, 71, 76))
    elif ident in SHOUTS:
        font = ImageFont.truetype(str(SUBTITLE_FONT), 76)
        for y, y2, jp, zh in SHOUTS[ident]:
            source, target = begin((0, y, 256, y2), jp, zh)
            assert source.max() == 9
            ys, xs = np.nonzero(source)
            width, height = xs.max() - xs.min() + 1, ys.max() - ys.min() + 1
            glyph = brush(zh, font, width - 2, height - 2)
            mask = place(glyph, target.shape, (xs.min() + xs.max() + 1 - glyph.shape[1]) // 2, ys.min() + 1)
            ink = mask >= 88
            target[:] = 0
            target[expand(mask >= 32)] = 1
            target[expand(ink)] = 9
            target[ink] = 1
    else:
        raise ValueError(ident)
    assert np.array_equal(before[~changed], after[~changed])
    assert all(np.any(before[y:y2, x:x2] != after[y:y2, x:x2])
               for (x, y, x2, y2) in (label['rect'] for label in labels))
    return after, labels


def stage(out):
    font = ImageFont.truetype(str(FONT), 8)
    chapter_font = ImageFont.truetype(str(SUBTITLE_FONT), 18)
    export = read(EXPORT / 'manifest.json')
    before_images = {asset['id']: asset for asset in export['assets']}
    changes, results = defaultdict(dict), []
    for ident in ('img0000', 'img0006', 'img0107', 'img0108', 'img0392', 'img0403',
                  'img0405', 'img0593', 'img0849', 'img0873', 'img1237'):
        a = before_images[ident]
        raw = (EXPORT / a['raw']).read_bytes()
        width = a['tile_width']
        assert sha(raw) == a['sha256'] and a['kind'] == 'tiles'
        mode = 8 if ident == 'img0873' else 4
        original = untile(raw, width) if mode == 8 else pixels(raw, width)
        old_dragon_strip = None
        if ident == 'img1237':
            other = before_images['img0405']
            local = (EXPORT / other['raw']).read_bytes()
            native = dragon_labels(raw)
            old_dragon_strip = pixels(local, width)[240:, :240]
            assert np.array_equal(pixels(native, width)[240:, :240], old_dragon_strip)
        rendered, labels = redraw(original, ident, font, chapter_font, old_dragon_strip)
        packed = rendered if mode == 8 else rendered[:, ::2] | (rendered[:, 1::2] << 4)
        patched = retile(packed, width)[:len(raw)]
        assert len(patched) == len(raw) == a['bytes']
        read_back = untile(patched, width) if mode == 8 else pixels(patched, width)
        assert np.array_equal(read_back, rendered)
        # PNG is a reversible index preview. The disc itself stores fixed-size tiled data.
        previous_file = EXPORT / a['views'][f'{mode}bpp']
        with Image.open(previous_file) as previous:
            image = Image.frombytes('P', previous.size, rendered.tobytes())
            image.putpalette(previous.getpalette())
            assert np.array_equal(np.array(previous), original)
            new_file = out / (ident + '.png')
            encoded = []
            for bits in (4, 8) if mode == 4 else (8,):
                for optimize in (False, True):
                    sink = BytesIO()
                    image.save(sink, format='PNG', optimize=optimize, bits=bits, compress_level=9)
                    encoded.append(sink.getvalue())
            new_file.write_bytes(min(encoded, key=len))
        assert new_file.stat().st_size <= previous_file.stat().st_size, ident
        with Image.open(new_file) as check:
            assert np.array_equal(np.array(check), rendered)
        (out / (ident + '.bin')).write_bytes(patched)
        for entry in a['occurrences']:
            changes[entry['member']][entry['section']] = (entry, raw, patched)
        results.append({'id': ident, 'bit_depth': mode, 'before_bytes': len(raw), 'after_bytes': len(patched),
                        'before_png_bytes': previous_file.stat().st_size,
                        'after_png_bytes': new_file.stat().st_size,
                        'before_sha256': sha(raw), 'after_sha256': sha(patched),
                        'changed_texels': int(np.count_nonzero(original != rendered)),
                        'occurrences': a['occurrences'], 'labels': labels})
    return changes, results


def patch_members(disc, changes):
    catalog = disc.catalog()
    updates, hashes, counts = {}, {}, Counter()
    for entry in catalog:
        member = entry['path']
        if member not in changes:
            continue
        raw = disc.read(entry['lba'], entry['size'])
        sections = emi_sections(raw)
        candidate = bytearray(raw)
        for n, (origin, before, after) in changes[member].items():
            section = sections[n]
            start = section['offset']
            stop = start + section['size']
            assert entry['lba'] == origin['member_lba']
            assert start == origin['section_offset'] and section['metadata'] == origin['section_metadata']
            assert raw[start:stop] == before and len(after) == stop - start
            candidate[start:stop] = after
        assert len(candidate) == len(raw) and emi_sections(candidate) == sections
        hashes[member] = sha(candidate)
        for offset in range(0, len(raw), PAYLOAD):
            before = raw[offset:offset + PAYLOAD]
            after = candidate[offset:offset + PAYLOAD]
            if before == after:
                continue
            lba = entry['lba'] + offset // PAYLOAD
            disc.handle.seek(lba * SECTOR)
            sector = bytearray(disc.handle.read(SECTOR))
            assert lba not in updates and sector[24:24 + len(before)] == before
            sector[24:24 + len(after)] = after
            updates[lba] = checksum_sector(sector)
            counts[member] += 1
    assert changes.keys() == hashes.keys()
    return updates, catalog, hashes, counts


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('output', type=Path)
    parser.add_argument('--stage-only', action='store_true')
    args = parser.parse_args()
    out = args.output.resolve()
    assert out.is_relative_to(ROOT / ('work' if args.stage_only else 'build'))
    base = read(BASE)
    source = {'path': base['image'], 'sha256': base['image_sha256'], 'size': base['image_bytes']}
    assert read(EXPORT / 'manifest.json')['source_sha256'] == source['sha256']
    assert shutil.disk_usage(ROOT).free > source['size']
    out.mkdir(exist_ok=False)
    preview = out / 'textures'
    preview.mkdir()
    changes, results = stage(preview)
    save(out / 'texture_verification.json', {'textures': results})
    if args.stage_only:
        print(f'{len(results)} distinct textures staged')
        return
    disc = RawImage(source['path'])
    try:
        updates, catalog, hashes, counts = patch_members(disc, changes)
    finally:
        disc.close()
    assert updates
    pending, image, cue = (out / (NAME + suffix) for suffix in ('.img.pending', '.img', '.cue'))
    digest, sectors = write_image(source, pending, updates)
    verify_members(pending, catalog, hashes)
    pending.rename(image)
    cue.write_text(f'FILE "{image.name}" BINARY\n  TRACK 01 MODE2/2352\n    INDEX 01 00:00:00\n', 'ascii')
    report = {'build_version': 12, 'cue': str(cue), 'image': str(image),
              'image_sha256': digest, 'parent_image_sha256': source['sha256'],
              'image_bytes': image.stat().st_size, 'compared_sectors': sectors,
              'changed_sectors': len(updates), 'changed_sector_edc_ecc_verified': len(updates),
              'iso_directory_unchanged': True, 'members_read_back': len(hashes),
              'runtime_tested': False, 'full_corpus_reinserted': True,
              'textures_distinct': len(results), 'texture_occurrences': sum(len(x) for x in changes.values()),
              'changed_sectors_by_member': counts, 'members_sha256': hashes}
    save(out / 'build_manifest.json', report)
    print({k: v for k, v in report.items() if k not in ('changed_sectors_by_member', 'members_sha256')})


if __name__ == '__main__':
    main()
