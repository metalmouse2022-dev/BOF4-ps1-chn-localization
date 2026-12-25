"""Fix the two Charge sprites in the released Fusion12 v002 CD image."""

import argparse
from collections import defaultdict
from pathlib import Path
import subprocess
from uuid import uuid4

import numpy as np
from PIL import Image, ImageFont

from compact import BRANCH, ROOT, read
from bof4_formats import RawImage, emi_sections
from build_battle_labels_v017 import BACKGROUND, LIGHT_INK, OUTLINE, MENU_PALETTES
from build_full_even10_image import sha, verify_members, write_image
from build_regression_v015 import STATIC_CHECK
from build_static_v012 import expand, patch_members, place
from build_title_v013 import member, pal_rgb, png_bytes, section
from patch_world_map_legend import FONT, glyph_bitmap
from phase1_inventory import save
from ps_font_atlas import pixels, retile
from stage_full_even10 import hash_file


PARENT = BRANCH / '镜像_v002/build_manifest.json'
BOXES = {'img0000': (212, 0, 236, 12), 'img0006': (84, 0, 108, 12)}


def draw_label(font, text):
    glyph = glyph_bitmap(font, text, 8)
    mask = place(glyph, (12, 24), 4, 2)
    result = np.full(mask.shape, BACKGROUND, np.uint8)
    result[expand(mask)] = OUTLINE
    result[mask != 0] = LIGHT_INK
    return result


def update_textures(disc):
    catalog = {entry['path']: entry for entry in disc.catalog()}
    battle = member(disc, catalog, 'BIN/BATTLE/AB000_00.EMI')
    clut = section(battle, emi_sections(battle)[6])
    palettes = [pal_rgb(clut[offset:offset+32]) for offset in MENU_PALETTES]
    font = ImageFont.truetype(str(FONT), 8)
    old, new = draw_label(font, '换人'), draw_label(font, '突击')
    changes, details = defaultdict(dict), []
    for item in read(STATIC_CHECK)['textures']:
        ident = item['id']
        if ident not in BOXES:
            continue
        origin, = item['occurrences']
        name, index = origin['member'], origin['section']
        data = member(disc, catalog, name)
        spec = emi_sections(data)[index]
        before = section(data, spec)
        width = bytes.fromhex(spec['metadata'])[5] & 63
        atlas = pixels(before, width)
        x, y, right, bottom = BOXES[ident]
        assert np.array_equal(atlas[y:bottom, x:right], old), (name, index)
        escape = atlas[16:28, x:right].copy()
        atlas[y:bottom, x:right] = new
        raw = retile(atlas[:, ::2] | (atlas[:, 1::2] << 4), width)
        back = pixels(raw, width)
        assert len(raw) == len(before) and np.array_equal(back, atlas)
        assert np.array_equal(back[16:28, x:right], escape)
        size = len(png_bytes(back, None))
        assert size <= item['before_png_bytes']
        changes[name][index] = (origin, before, raw)
        details.append({'member': name, 'section': index, 'rect': list(BOXES[ident]),
                        'original_japanese': '突撃', 'old_label': '换人', 'new_label': '突击',
                        'original_png_bytes': item['before_png_bytes'], 'updated_png_bytes': size,
                        'native_bytes': len(raw), 'escape_identical': True})
    assert len(details) == len(BOXES)
    updates, directory, hashes, counts = patch_members(disc, changes)
    return updates, directory, hashes, counts, details, (palettes, old, new, escape)


def render_preview(output, data):
    palettes, old, new, escape = data
    pairs = [np.concatenate((palette[old], np.full((12, 4, 3), 235, np.uint8), palette[new]), axis=1)
             for palette in palettes]
    line = np.concatenate((palettes[0][escape], np.full((12, 4, 3), 235, np.uint8), palettes[0][escape]), axis=1)
    image = Image.fromarray(np.concatenate((*pairs, line)))
    image.resize((image.width * 8, image.height * 8), Image.Resampling.NEAREST).save(output)


def chd(tool, action, *args, cwd=None):
    result = subprocess.run((str(tool.resolve()), action, *map(str, args)), cwd=cwd, check=False, capture_output=True,
                            encoding='utf-8', errors='replace')
    if result.returncode:
        raise RuntimeError(f'chdman {action}: {result.stdout}\n{result.stderr}')
    return result.stdout


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('source', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--chdman', type=Path, required=True)
    args = parser.parse_args()
    source, output = args.source.resolve(), args.output.resolve()
    assert output.is_relative_to(ROOT) and output.suffix.lower() == '.chd' and not output.exists()
    report_dir = BRANCH / '镜像_v003'
    report_dir.mkdir(exist_ok=True)
    baseline = read(PARENT)
    work = report_dir / f'staging_{uuid4().hex[:8]}'
    work.mkdir()
    original, old_cue = work / 'old.bin', work / 'old.cue'
    chd(args.chdman, 'extractcd', '-i', source, '-o', old_cue, '-ob', original)
    cue_text = old_cue.read_text('ascii')
    assert cue_text.count('TRACK ') == 1 and 'MODE2/2352' in cue_text
    assert hash_file(original) == baseline['sha256']
    disc = RawImage(original)
    try:
        updates, directory, hashes, counts, textures, preview = update_textures(disc)
    finally:
        disc.close()
    assert len(updates) == 2 and len(hashes) == 2
    raw, cue, pending = work / 'v003.bin', work / 'v003.cue', work / 'v003.chd'
    receipt = {'path': str(original), 'sha256': baseline['sha256'], 'size': original.stat().st_size}
    digest, sectors = write_image(receipt, raw, updates)
    verify_members(raw, directory, hashes)
    cue.write_text(f'FILE "{raw.name}" BINARY\n  TRACK 01 MODE2/2352\n    INDEX 01 00:00:00\n', 'ascii')
    # Relative ASCII CUE/BIN paths avoid chdman's path conversion error on Windows.
    chd(args.chdman, 'createcd', '-i', cue.name, '-o', pending.name, '-c', 'cdlz,cdzl,cdfl', '-hs', '19584', cwd=work)
    chd(args.chdman, 'verify', '-i', pending)
    roundtrip, roundtrip_cue = work / 'readback.bin', work / 'readback.cue'
    chd(args.chdman, 'extractcd', '-i', pending, '-o', roundtrip_cue, '-ob', roundtrip)
    assert hash_file(roundtrip) == digest
    pending.rename(output)
    for path in (original, old_cue, raw, cue, roundtrip, roundtrip_cue):
        path.unlink()
    work.rmdir()
    render_preview(report_dir / '突击指令对照.png', preview)
    manifest = {'edition': 'fusion12-side-v003', 'parent_image_sha256': baseline['sha256'],
                'chd': str(output), 'chd_sha256': hash_file(output), 'raw_sha256': digest,
                'compared_sectors': sectors, 'changed_sectors': len(updates),
                'edc_ecc_verified': len(updates), 'sectors_by_member': counts,
                'member_sha256': hashes, 'chd_verified': True, 'roundtrip_verified': True,
                'runtime_tested': False, 'textures': textures}
    save(report_dir / 'build_manifest.json', manifest)
    print(output)
    print(f'{len(updates)} changed sectors, CHD SHA-256 {manifest["chd_sha256"]}')


if __name__ == '__main__':
    main()
