"""Pack the supplied title art into the existing DEMO2 textures."""

import argparse
from pathlib import Path
from uuid import uuid4

import numpy as np
from PIL import Image

from compact import BRANCH, ROOT, read
from bof4_formats import RawImage, emi_sections
from build_full_even10_image import verify_members, write_image
from build_static_v012 import patch_members
from build_title_v013 import CREDIT_NEW, TITLE_MEMBER, frame, member, png_bytes, section
from fix_battle_charge import chd
from patch_title_art import CREDIT_SIZE, CREDIT_UV, pal_rgb
from phase1_inventory import save
from ps_font_atlas import retile, untile
from stage_full_even10 import hash_file


def artwork(path):
    with Image.open(path) as image:
        source = image.convert('RGBA')
    assert source.size == (2172, 724), 'The supplied artwork has three bands at fixed pixel rows.'
    main = Image.new('RGBA', (580, 145))
    lower = Image.new('RGBA', (298, 50))
    for canvas, start, stop, max_size, y in (
        (main, 0, 484, (576, 141), 2),
        (lower, 484, 640, (266, 30), 0),
        (lower, 640, 724, (286, 17), 32),
    ):
        band = source.crop((0, start, source.width, stop))
        bounds = band.getchannel('A').point(lambda alpha: 255 if alpha >= 128 else 0).getbbox()
        band = band.crop(bounds)
        band.thumbnail(max_size, Image.Resampling.LANCZOS)
        canvas.paste(band, ((canvas.width - band.width) // 2, y))
    return main, lower


def indexed_art(image, palette, background, reserved, color_count):
    pixels = np.asarray(image)
    opaque = pixels[:, :, 3] >= 128
    rgb = pixels[opaque, :3]
    sample = Image.fromarray(rgb[None, :, :]).quantize(colors=color_count, dither=Image.Dither.NONE)
    colors = np.asarray(sample.getpalette(), dtype=np.uint16).reshape(-1, 3)[:color_count]
    rgb555 = (colors * 31 + 127) // 255
    words = rgb555[:, 0] | rgb555[:, 1] << 5 | rgb555[:, 2] << 10
    words[words == 0] = 0x0421  # The GPU treats a zero palette word as transparent.
    words = np.unique(words)
    updated = np.frombuffer(palette, '<u2').copy()
    slots = np.array([i for i in range(256) if i not in reserved][:len(words)], dtype=np.uint8)
    updated[slots] = words
    raw_palette = updated.tobytes()
    colors = pal_rgb(raw_palette)[slots].astype(np.int32)
    delta = rgb[:, None, :].astype(np.int32) - colors
    output = np.full(opaque.shape, background, dtype=np.uint8)
    output[opaque] = slots[np.sum(delta * delta, axis=2).argmin(axis=1)]
    return output, raw_palette


def replace_art(sections, path):
    before = {i: untile(sections[i], 4) for i in (0, 2, 4)}
    after = {i: grid.copy() for i, grid in before.items()}
    left, right, subtitle = (after[i] for i in (0, 2, 4))
    main_regions = (left[:145], right[:145], right[145:241, 120:188], right[145:194, 188:256])
    subtitle_regions = (subtitle[:50], subtitle[50:100, 214:256])
    x, y = CREDIT_UV
    w, h = CREDIT_SIZE
    assert sections[8][:2] == b'\0\0'
    subtitle[y:y + h, x:x + w] = 0
    for rect in main_regions:
        rect[:] = 20
    for rect in subtitle_regions:
        rect[:] = 1

    main, lower = artwork(path)
    assert sections[1] == sections[3]
    reserve_main = {0, *np.unique(left), *np.unique(right)}
    main_pixels, main_palette = indexed_art(main, sections[1], 20, reserve_main, 15)
    lower_pixels, lower_palette = indexed_art(lower, sections[5], 1, set(np.unique(subtitle)), 16)
    for rect, pixels in zip(main_regions, (
        main_pixels[:, :256], main_pixels[:, 256:512],
        main_pixels[:96, 512:], main_pixels[96:, 512:],
    ), strict=True):
        rect[:] = pixels
    subtitle_regions[0][:] = lower_pixels[:, :256]
    subtitle_regions[1][:] = lower_pixels[:, 256:]
    palettes = {1: main_palette, 3: main_palette, 5: lower_palette}
    changes = palettes.copy()
    sizes = []
    for index, grid in after.items():
        packed = retile(grid, 4)
        assert np.array_equal(untile(packed, 4), grid)
        old_png = len(png_bytes(before[index], pal_rgb(sections[index + 1])))
        new_png = len(png_bytes(grid, pal_rgb(palettes[index + 1])))
        original_png = (ROOT / 'work/ui_v011' / f'title_orig_{index}.png').stat().st_size
        assert new_png <= min(original_png, old_png), (index, original_png, old_png, new_png)
        sizes.append({'section': index, 'native_bytes': len(packed), 'original_png_bytes': original_png,
                      'v003_png_bytes': old_png, 'v004_png_bytes': new_png})
        changes[index] = packed
    return changes, sizes


def build(raw, art, chdman):
    previous = read(BRANCH / '镜像_v003/build_manifest.json')
    old_chd = Path(previous['chd'])
    output = old_chd.with_name(old_chd.stem.removesuffix('_v003') + '_v004.chd')
    assert not output.exists(), output
    receipt = {'path': str(raw), 'size': raw.stat().st_size, 'sha256': previous['raw_sha256']}
    report = BRANCH / '镜像_v004'
    report.mkdir(exist_ok=True)
    disc = RawImage(raw)
    try:
        catalog = {f['path']: f for f in disc.catalog()}
        title = member(disc, catalog, TITLE_MEMBER)
        specs = emi_sections(title)
        sections = {i: section(title, specs[i]) for i in range(9)}
        replacements, sizes = replace_art(sections, art)
        edits = {}
        for i, replacement in replacements.items():
            origin = {'member_lba': catalog[TITLE_MEMBER]['lba'], 'section_offset': specs[i]['offset'],
                      'section_metadata': specs[i]['metadata']}
            edits[i] = (origin, sections[i], replacement)
        updates, directory, hashes, counts = patch_members(disc, {TITLE_MEMBER: edits})
    finally:
        disc.close()
    preview = report / '标题画面离线预览.png'
    frame(preview, sections | replacements, {}, CREDIT_NEW[1])
    print(sizes, flush=True)
    stage = report / f'staging_{uuid4().hex[:8]}'
    stage.mkdir()
    cue, binfile, pending = (stage / f'title.{ext}' for ext in ('cue', 'bin', 'chd'))
    check_cue, check_bin = stage / 'check.cue', stage / 'check.bin'
    try:
        digest, sectors = write_image(receipt, binfile, updates)
        verify_members(binfile, directory, hashes)
        cue.write_text('FILE "title.bin" BINARY\n  TRACK 01 MODE2/2352\n    INDEX 01 00:00:00\n', 'ascii')
        chd(chdman, 'createcd', '-i', cue.name, '-o', pending.name, '-c', 'cdlz,cdzl,cdfl', '-hs', '19584', cwd=stage)
        assert pending.stat().st_size <= old_chd.stat().st_size, (pending.stat().st_size, old_chd.stat().st_size)
        chd(chdman, 'verify', '-i', pending)
        chd(chdman, 'extractcd', '-i', pending, '-o', check_cue, '-ob', check_bin)
        assert hash_file(check_bin) == digest
        pending.rename(output)
    finally:
        for path in (cue, binfile, pending, check_cue, check_bin):
            path.unlink(missing_ok=True)
        stage.rmdir()
    save(report / 'build_manifest.json', {
        'edition': 'fusion12-side-v004', 'parent_chd_sha256': previous['chd_sha256'],
        'parent_raw_sha256': previous['raw_sha256'], 'source_art_sha256': hash_file(art),
        'chd': str(output), 'chd_sha256': hash_file(output), 'raw_sha256': digest,
        'parent_chd_bytes': old_chd.stat().st_size, 'chd_bytes': output.stat().st_size,
        'raw_bytes': raw.stat().st_size, 'compared_sectors': sectors,
        'changed_sectors': len(updates), 'edc_ecc_verified': len(updates),
        'sectors_by_member': counts, 'member_sha256': hashes, 'textures': sizes,
        'chd_verified': True, 'roundtrip_verified': True, 'runtime_tested': False,
    })
    print(output)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('art', type=Path)
    parser.add_argument('base_image', type=Path)
    parser.add_argument('--chdman', type=Path, required=True)
    args = parser.parse_args()
    build(args.base_image.resolve(), args.art.resolve(), args.chdman)
