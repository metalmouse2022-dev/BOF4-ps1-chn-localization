"""Move the v012 credit into the title safe area and align the Chinese logo."""

import argparse
from collections import defaultdict
from io import BytesIO
from pathlib import Path
import struct

import numpy as np
from PIL import Image, ImageFont

from bof4_formats import RawImage, emi_sections
from build_even10_game_engine import PACKET_CURSOR
from build_full_even10_image import sha, verify_members, write_image
from build_probe_v001 import checksum_sector
from build_static_v012 import patch_members
from export_static_ps_images import indexed
from patch_title_art import CREDIT, CREDIT_SIZE, CREDIT_UV, CREDIT_XY, LOGO_FONT, TITLE, ink, logo_colors, pal_rgb
from phase1_inventory import ROOT, save
from ps_font_atlas import retile, untile
from stage_full_even10 import read
from verify_even10_game_engine import Host, test_title_credit


NAME = 'BOF4_SLPS02728_zhCN_title_v013'
BASE = ROOT / 'build/static_v012/build_manifest.json'
TITLE_MEMBER = 'BIN/SYSTEM/DEMO2.EMI'
GAME_MEMBER = 'BIN/SYSTEM/GAME.EMI'
EXE = 'SLPS_027.28'
CREDIT_NEW = ((640 - CREDIT_SIZE[0]) // 2, 408)
COPYRIGHT_TOP = 432
START_BOTTOM = 384
LOGO_BANNER = 118
LOGO_ORIGIN = (30, 96)


def member(disc, catalog, name):
    info = catalog[name]
    return disc.read(info['lba'], info['size'])


def section(data, spec):
    start = spec['offset']
    return data[start:start + spec['size']]


def logo_align(sections):
    before = {n: untile(sections[n], 4) for n in (0, 2)}
    after = {n: pic.copy() for n, pic in before.items()}
    left_iv = before[2][:LOGO_BANNER, 218:]
    right_iv = before[2][145:241, 120:188]
    top = np.flatnonzero(np.any(left_iv != 20, axis=1))[0]
    assert top == np.flatnonzero(np.any(right_iv != 20, axis=1))[0] == 19

    font = ImageFont.truetype(str(LOGO_FONT), 155)
    height = LOGO_BANNER - top
    area = np.full((LOGO_BANNER, 474), 20, np.uint8)
    positions = []
    for ch, (x0, x1) in zip(TITLE, ((4, 151), (153, 300), (302, 451)), strict=True):
        width = x1 - x0
        glyph = ink(ch, font, width - 22, height - 16)
        glyph = glyph.transform((width - 10, glyph.height), Image.Transform.AFFINE,
                                (1, 0.075, -7, 0, 1, 0), Image.Resampling.BICUBIC)
        layer = Image.new('L', (width + 12, height))
        layer.paste(glyph, (10, 8))
        pixels = logo_colors(layer)
        ys, xs = np.where(pixels != 20)
        glyph_indices = Image.fromarray(pixels[ys.min():ys.max() + 1, xs.min():xs.max() + 1])
        fitted = np.array(glyph_indices.resize((width, height), Image.Resampling.NEAREST))
        assert (fitted[0] != 20).any() and (fitted[-1] != 20).any()
        area[top:, x0:x1] = fitted
        positions.append([x0 + LOGO_ORIGIN[0], int(top) + LOGO_ORIGIN[1],
                          x1 + LOGO_ORIGIN[0], LOGO_BANNER + LOGO_ORIGIN[1]])
    assert np.all(area[:, 453:] == 20)
    # This final strip holds the registered mark and the gap before the unchanged IV.
    area[:, 453:474] = before[2][:LOGO_BANNER, 197:218]
    after[0][:LOGO_BANNER] = area[:, :256]
    after[2][:LOGO_BANNER, :197] = area[:, 256:453]
    assert np.array_equal(before[0][LOGO_BANNER:], after[0][LOGO_BANNER:])
    assert np.array_equal(before[2][LOGO_BANNER:], after[2][LOGO_BANNER:])
    assert np.array_equal(before[2][:LOGO_BANNER, 197:], after[2][:LOGO_BANNER, 197:])
    return before, after, int(top) + LOGO_ORIGIN[1], positions


def png_bytes(pixels, palette):
    img = indexed(pixels, 8, palette)
    variants = []
    for optimize in (True, False):
        sink = BytesIO()
        img.save(sink, format='PNG', optimize=optimize, compress_level=9)
        variants.append(sink.getvalue())
    return min(variants, key=len)


def patch_credit(disc, catalog):
    game = member(disc, catalog, GAME_MEMBER)
    overlay_spec = emi_sections(game)[1]
    assert overlay_spec['signature'] == '00a01a80'
    overlay = section(game, overlay_spec)
    # Decode the existing JAL from the second original copyright sprite.
    call, = struct.unpack_from('<I', overlay, 0x11d4)
    assert call == 0x0c05e188
    target = 0x80000000 | ((call & 0x3ffffff) << 2)
    before = member(disc, catalog, EXE)
    load, = struct.unpack_from('<I', before, 0x18)
    address = target + 0x40
    offset = 2048 + address - load
    old_y = 0x3c090000 | CREDIT_XY[1]
    assert struct.unpack_from('<4I', before, offset) == (old_y, 0x35290114, 0xad090008, 0x3c097d00)
    after = bytearray(before)
    struct.pack_into('<I', after, offset, (old_y & 0xffff0000) | CREDIT_NEW[1])
    assert after[:offset] == before[:offset] and after[offset + 4:] == before[offset + 4:]
    assert CREDIT_NEW[0] == CREDIT_XY[0]
    assert START_BOTTOM < CREDIT_NEW[1] < CREDIT_NEW[1] + CREDIT_SIZE[1] < COPYRIGHT_TOP
    assert all(x % 2 == 0 for x in (*CREDIT_NEW, *CREDIT_SIZE, *CREDIT_UV))
    count = test_title_credit(Host(after), target, CREDIT_NEW)
    host = Host(after)
    host.write(0x801aa000, overlay)
    cursor = 0x80022000
    host.put(PACKET_CURSOR, cursor)
    host.put(0x8010ed00, cursor - 4)
    host.put(cursor - 4, 0xffffff)
    host.run(0x801ab11c)
    assert host.get(PACKET_CURSOR) == cursor + 72
    assert [host.get(cursor + n * 4) for n in (1, 5, 6, 7, 10, 11, 12, 14, 15, 16, 17)] == [
        0xe100009e, 0x01b00057, 0x7d00d000, 0x001800e8, 0x01b0013f, 0x7d00e800, 0x001800e0,
        0x64808080, CREDIT_NEW[1] << 16 | CREDIT_NEW[0], 0x7d00b800, 0x000c0058,
    ]
    # These native packets delimit the title layout. Their positions and sizes stay intact.
    for pos, y, x, wh in ((0x1160, COPYRIGHT_TOP, 87, (232, 24)),
                          (0x11a0, COPYRIGHT_TOP, 319, (224, 24)),
                          (0x1238, 360, 165, (188, 24)),
                          (0x1274, 360, 353, (122, 24))):
        assert struct.unpack_from('<I', overlay, pos)[0] & 0xffff == y
        assert struct.unpack_from('<I', overlay, pos + 4)[0] & 0xffff == x
        size_pos = pos + (8 if pos == 0x1238 else 16)
        assert struct.unpack_from('<I', overlay, size_pos)[0] & 0xffff == wh[1]
        assert struct.unpack_from('<I', overlay, size_pos + 4)[0] & 0xffff == wh[0]
    return before, after, count + 1, address


def frame(path, sections, logo, credit_y):
    # Compose the native rectangle coordinates as an offline image preview.
    canvas = np.full((480, 640, 3), 255, np.uint8)
    for n, clut, x, y, u, v, w, h in (
        (0, 1, 30, 96, 0, 0, 256, 145), (2, 3, 286, 96, 0, 0, 256, 145),
        (2, 3, 542, 96, 120, 145, 68, 96), (2, 3, 542, 192, 188, 145, 68, 49),
        (4, 5, 171, 241, 0, 0, 256, 50), (4, 5, 427, 241, 214, 50, 42, 50),
        (6, 7, 165, 360, 0, 0, 188, 24), (6, 7, 353, 360, 0, 23, 122, 24),
        (4, 8, 87, COPYRIGHT_TOP, 0, 208, 232, 24), (4, 8, 319, COPYRIGHT_TOP, 0, 232, 224, 24),
        (4, 8, CREDIT_NEW[0], credit_y, *CREDIT_UV, *CREDIT_SIZE),
    ):
        art = logo[n] if n in logo else untile(sections[n], 4)
        indices = art[v:v + h, u:u + w]
        palette = pal_rgb(sections[clut])
        # Present the light-background phase of the title and prompt.
        if n == 6:
            palette = 255 - palette
        elif clut == 8:
            palette[0] = 255  # Zero CLUT word leaves the white background visible.
        else:
            palette[20 if n in (0, 2) else 1] = 255
        canvas[y:y + h, x:x + w] = palette[indices]
    Image.fromarray(canvas).save(path)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    out = args.output.resolve()
    assert out.is_relative_to(ROOT / 'build') and not out.exists()
    base = read(BASE)
    source = {'path': base['image'], 'sha256': base['image_sha256'], 'size': base['image_bytes']}
    japanese_source = read(ROOT / 'original/source_manifest.json')['image']
    original_disc = RawImage(ROOT / japanese_source['path'])
    try:
        original_catalog = {item['path']: item for item in original_disc.catalog()}
        original_data = member(original_disc, original_catalog, TITLE_MEMBER)
        original_specs = emi_sections(original_data)
    finally:
        original_disc.close()
    disc = RawImage(source['path'])
    try:
        catalog = {item['path']: item for item in disc.catalog()}
        data = member(disc, catalog, TITLE_MEMBER)
        specs = emi_sections(data)
        sections = {n: section(data, specs[n]) for n in range(9)}
        before, after, iv_top, positions = logo_align(sections)
        changes = defaultdict(dict)
        sizes, previews = [], {}
        for n in (0, 2):
            encoded = retile(after[n], 4)
            assert len(encoded) == len(sections[n]) and np.array_equal(untile(encoded, 4), after[n])
            palette = pal_rgb(sections[n + 1])
            old_png, new_png = png_bytes(before[n], palette), png_bytes(after[n], palette)
            original_texture = untile(section(original_data, original_specs[n]), 4)
            original_palette = pal_rgb(section(original_data, original_specs[n + 1]))
            original_png_size = len(png_bytes(original_texture, original_palette))
            assert len(new_png) <= min(len(old_png), original_png_size), n
            with Image.open(BytesIO(new_png)) as check:
                assert np.array_equal(np.array(check), after[n])
            previews[n] = new_png
            spec = specs[n]
            changes[TITLE_MEMBER][n] = ({'member_lba': catalog[TITLE_MEMBER]['lba'],
                                        'section_offset': spec['offset'], 'section_metadata': spec['metadata']},
                                       sections[n], encoded)
            sizes.append({'section': n, 'native_bytes': len(encoded),
                          'original_png_bytes': original_png_size,
                          'before_png_bytes': len(old_png), 'after_png_bytes': len(new_png)})
        exe, moved_exe, checks, address = patch_credit(disc, catalog)
        updates, records, hashes, counts = patch_members(disc, changes)
        offset = 2048 + address - struct.unpack_from('<I', exe, 0x18)[0]
        i, j = divmod(offset, 2048)
        lba = catalog[EXE]['lba'] + i
        assert lba not in updates and j <= 2044
        disc.handle.seek(lba * 2352)
        sector = bytearray(disc.handle.read(2352))
        assert sector[24 + j:28 + j] == exe[offset:offset + 4]
        sector[24 + j:28 + j] = moved_exe[offset:offset + 4]
        updates[lba] = checksum_sector(sector)
        hashes[EXE], counts[EXE] = sha(moved_exe), 1
    finally:
        disc.close()

    out.mkdir()
    for n, preview in previews.items():
        (out / f'title_section_{n}.png').write_bytes(preview)
    frame(out / '标题画面预览.png', sections, after, CREDIT_NEW[1])
    pending, image, cue = (out / (NAME + suffix) for suffix in ('.img.pending', '.img', '.cue'))
    digest, sectors = write_image(source, pending, updates)
    verify_members(pending, records, hashes)
    pending.rename(image)
    cue.write_text(f'FILE "{image.name}" BINARY\n  TRACK 01 MODE2/2352\n    INDEX 01 00:00:00\n', 'ascii')
    report = {'build_version': 13, 'cue': str(cue), 'image': str(image), 'image_sha256': digest,
              'parent_image_sha256': source['sha256'], 'image_bytes': image.stat().st_size,
              'compared_sectors': sectors, 'changed_sectors': len(updates),
              'changed_sector_edc_ecc_verified': len(updates), 'iso_directory_unchanged': True,
              'members_read_back': len(hashes), 'runtime_tested': False,
              'full_corpus_reinserted': True, 'changed_sectors_by_member': counts,
              'members_sha256': hashes, 'credit': CREDIT, 'credit_before_xy': CREDIT_XY,
              'credit_xy': CREDIT_NEW, 'credit_wh': CREDIT_SIZE, 'copyright_top': COPYRIGHT_TOP,
              'credit_queue_checks': checks, 'credit_y_instruction': hex(address),
              'iv_top': iv_top, 'logo_rectangles': positions, 'textures': sizes}
    save(out / 'build_manifest.json', report)
    print(report)


if __name__ == '__main__':
    main()
