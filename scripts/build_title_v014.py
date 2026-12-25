"""Recolor the v013 title credit with the original copyright palette."""

import argparse
from io import BytesIO
from pathlib import Path
import struct

import numpy as np
from PIL import Image

from bof4_formats import RawImage, emi_sections
from build_full_even10_image import verify_members, write_image
from build_static_v012 import patch_members
from build_title_v013 import CREDIT_NEW, EXE, GAME_MEMBER, TITLE_MEMBER, frame, member, png_bytes, section
from patch_title_art import CREDIT_SIZE, CREDIT_UV, pal_rgb
from phase1_inventory import ROOT, save
from ps_font_atlas import retile, untile
from stage_full_even10 import read
from verify_even10_game_engine import Host, test_title_credit


NAME = 'BOF4_SLPS02728_zhCN_title_v014'
BASE = ROOT / 'build/title_v013/build_manifest.json'
COPYRIGHT_CLUT = 8


def recolor(art, copyright_palette, old_palette):
    x, y = CREDIT_UV
    w, h = CREDIT_SIZE
    before = art[y:y + h, x:x + w].copy()
    colors = pal_rgb(copyright_palette)
    assert copyright_palette[:2] == b'\0\0'
    used = np.unique(np.r_[art[208:232, :232].ravel(), art[232:256, :224].ravel()])
    assert used.tolist() == [0, 17, 42, 85, 118, 171, 224]
    actual = colors[used]
    assert np.all(np.ptp(actual, axis=1) <= 9)
    assert np.ptp(colors[np.unique(before)], axis=1).max() > 90

    # Preserve the credit's existing ink coverage, mapped onto the in-game copyright ramp.
    ramp = actual[1:].mean(axis=1)
    ink = pal_rgb(old_palette)[before, 0]
    darkest, lightest = ink[before != 0].min(), ink[before != 0].max()
    target = ramp[0] + (ink.astype(np.float32) - darkest) * (ramp[-1] - ramp[0]) / (lightest - darkest)
    after = used[1:][np.abs(target[:, :, None] - ramp).argmin(axis=2)]
    after[before == 0] = 0
    assert np.array_equal(before == 0, after == 0)
    assert np.any(after == 17) and np.ptp(colors[np.unique(after)], axis=1).max() <= 9
    changed = art.copy()
    changed[y:y + h, x:x + w] = after
    yy, xx = np.where(changed != art)
    assert len(xx) and min(xx) >= x and max(xx) < x + w and min(yy) >= y and max(yy) < y + h
    return changed, used.tolist(), len(xx)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('output', type=Path)
    parser.add_argument('--base-image', type=Path)
    args = parser.parse_args()
    out = args.output.resolve()
    assert out.is_relative_to(ROOT / 'build') and not out.exists()
    base = read(BASE)
    original = read(ROOT / 'original/source_manifest.json')['image']
    source = {'path': str(args.base_image.resolve()) if args.base_image else base['image'],
              'sha256': base['image_sha256'], 'size': base['image_bytes']}
    disc = RawImage(source['path'])
    japanese = RawImage(ROOT / original['path'])
    try:
        catalog = {entry['path']: entry for entry in disc.catalog()}
        data = member(disc, catalog, TITLE_MEMBER)
        specs = emi_sections(data)
        sections = {n: section(data, specs[n]) for n in range(9)}
        assert specs[COPYRIGHT_CLUT]['signature'] == '00080380'
        assert len(sections[COPYRIGHT_CLUT]) == 512
        exe = member(disc, catalog, EXE)
        game = member(disc, catalog, GAME_MEMBER)
        overlay = section(game, emi_sections(game)[1])
        call, = struct.unpack_from('<I', overlay, 0x11d4)
        hook = 0x80000000 | ((call & 0x3ffffff) << 2)
        assert hook == 0x80178620
        assert test_title_credit(Host(exe), hook, CREDIT_NEW) == 2

        texture = untile(sections[4], 4)
        palette = sections[COPYRIGHT_CLUT]
        patched, indices, changed_texels = recolor(texture, palette, sections[5])
        encoded = retile(patched, 4)
        assert len(encoded) == len(sections[4]) and np.array_equal(untile(encoded, 4), patched)
        palette_rgb = pal_rgb(palette)
        before_png, after_png = png_bytes(texture, palette_rgb), png_bytes(patched, palette_rgb)
        japanese_catalog = {entry['path']: entry for entry in japanese.catalog()}
        japanese_data = member(japanese, japanese_catalog, TITLE_MEMBER)
        japanese_specs = emi_sections(japanese_data)
        assert section(japanese_data, japanese_specs[COPYRIGHT_CLUT]) == palette
        japanese_png = png_bytes(untile(section(japanese_data, japanese_specs[4]), 4), palette_rgb)
        assert len(after_png) <= min(len(before_png), len(japanese_png))
        with Image.open(BytesIO(after_png)) as check:
            assert np.array_equal(np.array(check), patched)
        spec = specs[4]
        origin = {'member_lba': catalog[TITLE_MEMBER]['lba'], 'section_offset': spec['offset'],
                  'section_metadata': spec['metadata']}
        changes = {TITLE_MEMBER: {4: (origin, sections[4], encoded)}}
        updates, records, hashes, counts = patch_members(disc, changes)
        assert updates and len(updates) <= 4  # Credit crosses two tile columns and two tile rows.
    finally:
        japanese.close()
        disc.close()

    out.mkdir()
    (out / 'title_section_4.png').write_bytes(after_png)
    frame(out / '标题画面预览.png', sections, {4: patched}, CREDIT_NEW[1])
    preview = Image.open(out / '标题画面预览.png')
    x, y = CREDIT_NEW
    w, h = CREDIT_SIZE
    preview.crop((x - 10, y - 5, x + w + 10, y + h + 5)).resize(
        (432, 88), Image.Resampling.NEAREST).save(out / '署名局部.png')
    pending, image, cue = (out / (NAME + ext) for ext in ('.img.pending', '.img', '.cue'))
    digest, sectors = write_image(source, pending, updates)
    verify_members(pending, records, hashes)
    pending.rename(image)
    cue.write_text(f'FILE "{image.name}" BINARY\n  TRACK 01 MODE2/2352\n    INDEX 01 00:00:00\n', 'ascii')
    report = {'build_version': 14, 'cue': str(cue), 'image': str(image), 'image_sha256': digest,
              'parent_image': source['path'], 'parent_image_sha256': source['sha256'],
              'image_bytes': image.stat().st_size, 'compared_sectors': sectors, 'changed_sectors': len(updates),
              'changed_sector_edc_ecc_verified': len(updates), 'changed_sectors_by_member': counts,
              'iso_directory_unchanged': True, 'members_read_back': len(hashes), 'members_sha256': hashes,
              'runtime_tested': False, 'full_corpus_reinserted': True, 'credit_xy': CREDIT_NEW,
              'credit_rect': [*CREDIT_UV, *CREDIT_SIZE], 'credit_clut_section': COPYRIGHT_CLUT,
              'credit_palette_indices': indices, 'changed_texels': changed_texels,
              'texture_bytes': len(encoded), 'before_png_bytes': len(before_png),
              'original_png_bytes': len(japanese_png), 'after_png_bytes': len(after_png)}
    save(out / 'build_manifest.json', report)
    print(report)


if __name__ == '__main__':
    main()
