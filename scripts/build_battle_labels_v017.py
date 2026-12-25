"""Replace faint battle-command ink with the native light menu color."""

import argparse
from collections import defaultdict

import numpy as np
from PIL import Image

from bof4_formats import RawImage, emi_sections
from build_full_even10_image import sha, verify_members, write_image
from build_regression_v015 import STATIC_CHECK
from build_static_v012 import patch_members
from build_title_v013 import member, pal_rgb, png_bytes, section
from phase1_inventory import ROOT, save
from ps_font_atlas import pixels, retile
from stage_full_even10 import read


BASE = ROOT / 'build/regression_v015_final/build_manifest.json'
NAME = 'BOF4_SLPS02728_zhCN_battle_v017'
BACKGROUND, OUTLINE, OLD_INK, LIGHT_INK = 4, 6, 11, 1
PALETTE_MEMBER = 'BIN/BATTLE/AB000_00.EMI'
PALETTE_SECTION = 6
MENU_PALETTES = (0x40, 0x60)


def redraw(current, labels):
    updated = current.copy()
    label_pixels = np.zeros(current.shape, dtype=bool)
    for label in labels:
        x, y, x2, y2 = label['rect']
        source = current[y:y2, x:x2]
        mask = source == OLD_INK
        assert mask.any() and np.isin(source, (BACKGROUND, OUTLINE, OLD_INK)).all()
        target = updated[y:y2, x:x2]
        target[mask] = LIGHT_INK
        assert np.array_equal(target == LIGHT_INK, mask)
        assert np.array_equal(source[~mask], target[~mask])
        label_pixels[y:y2, x:x2] = True
    assert np.array_equal(current[~label_pixels], updated[~label_pixels])
    return updated


def preview(path, before, after, palettes):
    rows = []
    for row, y in enumerate(range(0, 64, 16)):
        colors = pal_rgb(palettes[1 if row == 0 else 0])
        tiles = [colors[a[y:y+12, 36:60]] for a in (before, after)]
        rows.append(np.concatenate((tiles[0], np.full((12, 3, 3), 226, np.uint8), tiles[1]), axis=1))
    image = Image.fromarray(np.concatenate(rows))
    image.resize((image.width * 5, image.height * 5), Image.Resampling.NEAREST).save(path)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('output', type=str)
    args = parser.parse_args()
    out = (ROOT / args.output).resolve()
    assert out.is_relative_to(ROOT / 'build') and not out.exists()
    base = read(BASE)
    source = {'path': base['image'], 'size': base['image_bytes'], 'sha256': base['image_sha256']}
    source_disc = RawImage(source['path'])
    japanese = RawImage(ROOT / read(ROOT / 'original/source_manifest.json')['image']['path'])
    changes, results = defaultdict(dict), []
    try:
        cat = {entry['path']: entry for entry in source_disc.catalog()}
        jp_cat = {entry['path']: entry for entry in japanese.catalog()}
        battle = member(source_disc, cat, PALETTE_MEMBER)
        palette = section(battle, emi_sections(battle)[PALETTE_SECTION])
        jp_battle = member(japanese, jp_cat, PALETTE_MEMBER)
        assert palette == section(jp_battle, emi_sections(jp_battle)[PALETTE_SECTION])
        palettes = [palette[offset:offset+32] for offset in MENU_PALETTES]
        for row in palettes:
            assert row[2*LIGHT_INK:2*LIGHT_INK+2] == b'\xd6\x5a'
            colors = pal_rgb(row).astype(int)
            assert colors[LIGHT_INK].mean() > colors[OLD_INK].mean()
            assert colors[LIGHT_INK].mean() - colors[OUTLINE].mean() >= 120
        for asset in read(STATIC_CHECK)['textures']:
            if asset['id'] not in ('img0000', 'img0006'):
                continue
            origin, = asset['occurrences']
            name, index = origin['member'], origin['section']
            data = member(source_disc, cat, name)
            spec = emi_sections(data)[index]
            raw = section(data, spec)
            jp = member(japanese, jp_cat, name)
            original = section(jp, emi_sections(jp)[index])
            assert sha(raw) == asset['after_sha256'] and sha(original) == asset['before_sha256']
            width = bytes.fromhex(spec['metadata'])[5] & 63
            current = pixels(raw, width)
            updated = redraw(current, asset['labels'])
            encoded = retile(updated[:, ::2] | (updated[:, 1::2] << 4), width)
            assert len(encoded) == len(raw) == len(original)
            assert np.array_equal(pixels(encoded, width), updated)
            jp_png = len(png_bytes(pixels(original, width), None))
            zh_png = len(png_bytes(updated, None))
            assert zh_png <= jp_png
            changes[name][index] = (origin, raw, encoded)
            results.append({'member': name, 'section': index, 'bytes': len(raw), 'original_png_bytes': jp_png,
                            'updated_png_bytes': zh_png, 'labels': asset['labels']})
            if asset['id'] == 'img0006':
                before_preview, after_preview = current, updated
        assert len(changes) == 2 and sum(len(row['labels']) for row in results) == 14
        updates, catalog, hashes, counts = patch_members(source_disc, changes)
    finally:
        japanese.close()
        source_disc.close()

    out.mkdir()
    pending, image, cue = (out / (NAME + suffix) for suffix in ('.img.pending', '.img', '.cue'))
    digest, sectors = write_image(source, pending, updates)
    verify_members(pending, catalog, hashes)
    pending.rename(image)
    cue.write_text(f'FILE "{image.name}" BINARY\n  TRACK 01 MODE2/2352\n    INDEX 01 00:00:00\n', 'ascii')
    preview(out / '战斗指令对照.png', before_preview, after_preview, palettes)
    report = {'build_version': 17, 'cue': str(cue), 'image': str(image), 'image_sha256': digest,
              'image_bytes': image.stat().st_size, 'parent_image_sha256': source['sha256'],
              'compared_sectors': sectors, 'changed_sectors': len(updates),
              'changed_sector_edc_ecc_verified': len(updates), 'changed_sectors_by_member': counts,
              'members_sha256': hashes, 'iso_directory_unchanged': True,
              'runtime_tested': False, 'full_corpus_reinserted': True, 'textures': results,
              'old_ink_index': OLD_INK, 'new_ink_index': LIGHT_INK, 'outline_index': OUTLINE,
              'normal_and_selected_ink_bgr555': '0x5ad6'}
    save(out / 'build_manifest.json', report)
    print(f'{len(updates)} changed sectors, {len(hashes)} members read back, SHA-256 {digest}')


if __name__ == '__main__':
    main()
