"""Repair the v014 dialogue renderer, enemy roster and map labels."""

import argparse
from collections import defaultdict
from pathlib import Path
import re
import struct

import numpy as np
from PIL import Image

from bof4_formats import RawImage, emi_sections
from build_even10_game_engine import PACKET_CURSOR, RESIDENT, TEXT_WINDOWS, assemble, patch_exe
from build_full_even10_image import PAYLOAD, SECTOR, sha, verify_members, write_image
from build_probe_v001 import checksum_sector
from build_static_v012 import patch_members
from build_title_v013 import CREDIT_NEW, EXE, member, png_bytes, section
from patch_title_art import pal_rgb
from patch_world_map_legend import BOXES, DRAGON_LABELS, NODE_ORDER, REGIONS
from phase1_inventory import ROOT, save
from ps_font_atlas import pixels, retile, untile
from stage_full_even10 import read
from verify_even10_game_engine import Host, STACK, test_name_display, test_title_credit


BASE = ROOT / 'work/latest_build.json'
NAME = 'BOF4_SLPS02728_zhCN_fix_v015'
WORLD = 'BIN/WORLD/AREAE005.EMI'
STATIC_CHECK = ROOT / 'work/static_image_review/stage04/texture_verification.json'


def sparse_outline(mask):
    rim = mask.copy()
    rim[1:] |= mask[:-1]
    rim[:-1] |= mask[1:]
    rim[:, 1:] |= mask[:, :-1]
    rim[:, :-1] |= mask[:, 1:]
    return rim & ~mask


def map_text(original, current):
    before = {n: untile(current[n], 6) if n == 7 else pixels(current[n], 2) for n in (7, 15, 16, 17)}
    after = {n: img.copy() for n, img in before.items()}
    palette = {
        7: original[6][0xc00:0xe00],       # 0x3e00, VRAM (0,248), 8bpp
        15: original[20][32:64],           # 0x7f01, VRAM (16,508), 4bpp
        16: original[21][96:128],          # 0x7ec3 for region rows
        17: original[20][32:64],
    }
    assert pal_rgb(palette[7])[8, 0] > pal_rgb(palette[7])[14, 0]
    assert pal_rgb(palette[15])[1].max() < pal_rgb(palette[15])[5].min()
    assert pal_rgb(palette[16])[2].max() < pal_rgb(palette[16])[7].min()
    for (x, y, x2, y2), _, _, ink in BOXES:
        source = before[7][y:y2, x:x2]
        mask = source == ink
        assert mask.any() and np.isin(source, (ink, 14, 24)).all()
        target = after[7][y:y2, x:x2]
        target[:] = 24
        target[sparse_outline(mask)] = 14
        target[mask] = ink

    def redraw(n, x, y, w, h, old_ink, new_ink, rim):
        source = before[n][y:y+h, x:x+w]
        mask = source == old_ink
        assert mask.any() and np.isin(source, (0, old_ink, new_ink)).all()
        target = after[n][y:y+h, x:x+w]
        target[:] = 0
        target[sparse_outline(mask)] = rim
        target[mask] = new_ink

    for i, pointer in enumerate(NODE_ORDER):
        if pointer == 24:
            continue
        group, index = divmod(i, 48)
        y, x = divmod(index, 3)
        redraw(15 + group, x * 72, y * 16, 72, 16, 5, 1, 5)
        y, x = divmod(i, 4)
        redraw(17, x * 56, y * 16, 56, 16, 5, 1, 5)
    for col, regions in enumerate(REGIONS):
        for row, _ in enumerate(regions):
            redraw(16, col * 128, 112 + row * 16, 128, 16, 7, 2, 7)
    return before, after, palette


def engine(base):
    bridge_dir = ROOT / 'work/full_font_engine/even10_bridge_20261111_v1'
    bridge_report = read(bridge_dir / 'verification.json')
    bridge = (bridge_dir / 'even10_bridge.bin').read_bytes()
    table = (ROOT / 'work/full_even10_20261111_v3/singlebyte_indices.bin').read_bytes()
    names = read(ROOT / 'work/ui_v011/display_names.json')['entries']
    original = (ROOT / 'work/phase2/SLPS_027.28.original').read_bytes()
    assert sha(bridge) == bridge_report['image_sha256'] and sha(table) == bridge_report['table_sha256']
    payload, labels = assemble(bridge, table, bridge_report['entry_offsets'], names, credit_xy=CREDIT_NEW)
    assert patch_exe(original, payload, labels)[0] == base
    new_payload, new_labels = assemble(bridge, table, bridge_report['entry_offsets'], names,
                                       credit_xy=CREDIT_NEW, repair_names=True)
    assert new_labels['title_credit'] == labels['title_credit']
    exe, reserve, _ = patch_exe(original, new_payload, new_labels)
    for bank in read(ROOT / 'work/phase1/ps1_emi_catalog.json'):
        for spec in bank['sections']:
            address = int.from_bytes(bytes.fromhex(spec['signature']), 'little')
            if address & 0xffe00000 in (0x80000000, 0xa0000000):
                address = 0x80000000 | (address & 0x1fffff)
                assert address + ((spec['size'] + 2047) & ~2047) <= RESIDENT or address >= RESIDENT + reserve
    return exe, new_labels, names, reserve


def regression_checks(exe, labels, names):
    host = Host(exe)
    host.put(labels['state'], TEXT_WINDOWS[0][0] + 0x400)
    count = test_name_display(host, labels, names)
    test_title_credit(host, labels['title_credit'], CREDIT_NEW)
    original = 0x8011294c
    bank = TEXT_WINDOWS[0][0] + 0x200
    state = 0x80115e2c
    host.put(labels['state'], bank + 128)
    host.put(labels['state'] + 16, 1)
    host.put(0x80115ecc, state)
    roles = [r for r in names if any(s[0] == 'BIN/SYSTEM/GAME.EMI' for s in r['sources'])]
    assert len(roles) == 7
    for i, role in enumerate(roles):
        record = original + i * 0x98
        host.write(record, bytes.fromhex(role['raw']))
    for i, role in enumerate(roles):
        record = original + i * 0x98
        encoded = bytes.fromhex(role['encoded'])
        host.put(original + 0x43c, i, 1)
        for control, reveal, draw in ((b'\x03', 0x8014495c, 0x80144220),
                                      (bytes((4, i)), 0x80144984, 0x80144230)):
            host.write(bank, control + b'\x00\x3c\x12\x57\x00')
            host.put(state + 16, bank)
            host.run(reveal, regs={17: 0x80110000, 19: original, 21: original - 1}, stops=(0x80144ca4,))
            display_address = host.get(state + 16) + 1
            assert display_address != record
            assert host.get(display_address, len(encoded)) == int.from_bytes(encoded, 'little')
            _, regs = host.run(draw, regs={16: bank, 23: original, 30: original - 1}, stops=(0x80144450,))
            assert regs[16] + 1 == display_address and host.get(state + 20) == bank + len(control) - 1
    # A stale reveal length previously stepped past this top-level NUL.
    _, regs = host.run(0x801441bc, regs={16: bank + 2, 17: 0}, stops=(0x80144468,))
    assert regs[16] == bank + 2
    _, regs = host.run(0x801441bc, regs={16: display_address + len(encoded) - 1, 17: 1, 18: bank + 1},
                       stops=(0x80144450,))
    assert regs[16] == bank + 1 and regs[17] & 1 == 0
    # Exercise the actual enemy-list return address, both highlight styles, and unrelated 8px callers.
    cursor, key = 0x80022000, 0x80115ffa
    for jp in ('めだまグミ', 'キャップ'):
        row = next(row for row in names if row['jp'] == jp)
        host.write(key, bytes.fromhex(row['raw']))
        for style in (0, 1):
            host.put(STACK + 16, key)
            host.put(PACKET_CURSOR, cursor)
            host.put(0x8010ecf8, cursor - 4)
            host.put(cursor - 4, 0xffffff)
            host.pages.clear()
            _, regs = host.run(0x80138ca8, (4, 24, style, 8), regs={31: 0x801c30f0},
                               stops=(0x801c30f0,))
            assert regs[29] == STACK and host.pages == [0, 1]
            assert host.get(PACKET_CURSOR) == cursor + 24 + 20 * len(row['zh'])
            for i in range(len(row['zh'])):
                assert host.get(cursor + 24 + i * 20 + 8) & 0xffff == 4 + i * 12
    host.put(STACK + 16, key)
    _, regs = host.run(0x80138ca8, (4, 24, 0, 8), stops=(0x80138cb0,))
    assert regs[29] == STACK - 48 and host.get(STACK + 16) == key
    return {'name_lookup_checks': count, 'dialogue_checks': 30, 'roster_checks': 5, 'credit_checks': 2}


def audit_static(disc, cat, japanese, jp_cat, changes):
    results = []
    for asset in read(STATIC_CHECK)['textures']:
        depth = asset['bit_depth']
        decode = untile if depth == 8 else pixels
        boxes = [row['rect'] for row in asset['labels']]
        if asset['id'] == 'img0405':
            boxes.extend((col * 48, 240 + row * 8, col * 48 + 48, 248 + row * 8)
                         for row, names in enumerate(DRAGON_LABELS) for col in range(len(names)))
        extra_indices = []
        for origin in asset['occurrences']:
            name, n = origin['member'], origin['section']
            data = member(disc, cat, name)
            original = member(japanese, jp_cat, name)
            spec = emi_sections(data)[n]
            raw = section(data, spec)
            original_raw = section(original, emi_sections(original)[n])
            assert len(raw) == len(original_raw)
            width = bytes.fromhex(spec['metadata'])[5] & 63
            old, new = decode(original_raw, width), decode(raw, width)
            if asset['id'] == 'img1237':
                staged = (STATIC_CHECK.parent / 'textures' / 'img1237.bin').read_bytes()
                assert sha(staged) == asset['after_sha256']
                assert np.array_equal(new[:240], pixels(staged, width)[:240])
                sgamen = member(disc, cat, 'BIN/SYSTEM/SGAMEN.EMI')
                shared = pixels(section(sgamen, emi_sections(sgamen)[3]), width)
                assert np.array_equal(new[240:, :240], shared[240:, :240])
            else:
                assert sha(raw) == asset['after_sha256'], (asset['id'], name)
            touched = np.zeros(old.shape, dtype=bool)
            for x, y, x2, y2 in boxes:
                touched[y:y2, x:x2] = True
                a, b = old[y:y2, x:x2], new[y:y2, x:x2]
                extra = sorted(set(np.unique(b)) - set(np.unique(a)))
                if extra:
                    assert (asset['id'], (x, y, x2, y2), extra) == ('img0392', (208, 144, 244, 156), [2])
                    assert 1 in a and 8 in a
                    # The free-job tile has its own two original lettering indices.
                    b[b == 2] = 1
                    extra_indices.append({'member': name, 'section': n, 'rect': [x, y, x2, y2],
                                          'removed_index': 2, 'source_index': 1})
                assert set(np.unique(b)).issubset(set(np.unique(a)))
            assert np.array_equal(old[~touched], new[~touched]), (asset['id'], name)
            if asset['id'] == 'img0392':
                encoded = retile(new[:, ::2] | (new[:, 1::2] << 4), width)
                assert len(encoded) == len(raw) and np.array_equal(pixels(encoded, width), new)
                assert len(png_bytes(new, None)) <= len(png_bytes(old, None))
                changes[name][n] = (origin, raw, encoded)
        results.append({'id': asset['id'], 'copies': len(asset['occurrences']),
                        'checked_label_rectangles': len(boxes) * len(asset['occurrences']),
                        'palette_index_corrections': extra_indices})
    return results


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('output', type=Path)
    parser.add_argument('--base-image', type=Path, required=True)
    args = parser.parse_args()
    out = args.output.resolve()
    assert out.is_relative_to(ROOT / 'build') and not out.exists()
    base = read(BASE)
    while base['build_version'] != 14:
        base = base['previous_build']
    original_info = read(ROOT / 'original/source_manifest.json')['image']
    source = {'path': str(args.base_image.resolve()), 'sha256': base['image_sha256'], 'size': original_info['size']}
    source_disc = RawImage(source['path'])
    japanese = RawImage(ROOT / original_info['path'])
    try:
        cat = {entry['path']: entry for entry in source_disc.catalog()}
        jp_cat = {entry['path']: entry for entry in japanese.catalog()}
        raw = member(source_disc, cat, WORLD)
        original = member(japanese, jp_cat, WORLD)
        specs = emi_sections(raw)
        original_specs = emi_sections(original)
        source_textures = {n: section(raw, specs[n]) for n in range(len(specs))}
        native_textures = {n: section(original, original_specs[n]) for n in range(len(specs))}
        assert all(source_textures[n] == native_textures[n] for n in (6, 18, 19, 20, 21))
        before, after, palettes = map_text(native_textures, source_textures)
        changes = defaultdict(dict)
        audit = audit_static(source_disc, cat, japanese, jp_cat, changes)
        textures, previews = [], {}
        for n, array in after.items():
            depth = 8 if n == 7 else 4
            w = 6 if n == 7 else 2
            packed = array if depth == 8 else array[:, ::2] | (array[:, 1::2] << 4)
            encoded = retile(packed, w)
            read_back = untile if depth == 8 else pixels
            assert len(encoded) == len(source_textures[n]) and np.array_equal(read_back(encoded, w), array)
            palette = pal_rgb(palettes[n])
            png = png_bytes(array, palette)
            previous = png_bytes(before[n], palette)
            native = png_bytes(read_back(native_textures[n], w), palette)
            assert len(png) <= len(native), (n, len(png), len(native))
            spec = specs[n]
            changes[WORLD][n] = ({'member_lba': cat[WORLD]['lba'], 'section_offset': spec['offset'],
                                  'section_metadata': spec['metadata']}, source_textures[n], encoded)
            textures.append({'section': n, 'bytes': len(encoded), 'original_png': len(native),
                             'parent_png': len(previous), 'updated_png': len(png)})
            previews[n] = png

        old_exe = member(source_disc, cat, EXE)
        exe, labels, names, reserve = engine(old_exe)
        checks = regression_checks(exe, labels, names)
        updates, records, hashes, counts = patch_members(source_disc, changes)
        for i in range(0, len(old_exe), PAYLOAD):
            old, new = old_exe[i:i + PAYLOAD], exe[i:i + PAYLOAD]
            if old == new:
                continue
            lba = cat[EXE]['lba'] + i // PAYLOAD
            source_disc.handle.seek(lba * SECTOR)
            sector = bytearray(source_disc.handle.read(SECTOR))
            assert lba not in updates and sector[24:24 + len(old)] == old
            sector[24:24 + len(new)] = new
            updates[lba] = checksum_sector(sector)
            counts[EXE] += 1
        hashes[EXE] = sha(exe)
    finally:
        japanese.close()
        source_disc.close()

    out.mkdir()
    entries = read(ROOT / 'work/full_reinsertion_20261111_compact_final/preflight/candidate_bank_plans.json')
    dynamic_name_rows = sum(bool(re.search(r'<C:(?:03|04[0-9A-F]{2})>', row['target']))
                            for bank in entries for row in bank['entries'])
    save(out / '贴图与姓名检查.json', {'texture_groups': audit, 'dynamic_name_rows': dynamic_name_rows,
                                      'map_controls': len(BOXES), 'map_place_names': (len(NODE_ORDER) - 1) * 2,
                                      'map_regions': sum(map(len, REGIONS))})
    for n, png in previews.items():
        (out / f'map_section_{n}.png').write_bytes(png)
    tiles = []
    for n, x, y, w, h in ((16, 0, 112, 128, 16), (17, 0, 0, 56, 16), (7, 88, 122, 40, 26)):
        rgb = pal_rgb(palettes[n])
        rgb[24 if n == 7 else 0] = [217, 202, 158]
        parts = [rgb[data[n][y:y+h, x:x+w]] for data in (before, after)]
        tile = Image.fromarray(np.concatenate(parts, axis=1))
        tiles.append(tile.resize((tile.width * 3, tile.height * 3), Image.Resampling.NEAREST))
    preview = Image.new('RGB', (max(i.width for i in tiles), sum(i.height for i in tiles) + 12), '#e8e3d4')
    y = 0
    for tile in tiles:
        preview.paste(tile, (0, y))
        y += tile.height + 4
    preview.save(out / '地图字面对照.png')

    pending, image, cue = (out / (NAME + suffix) for suffix in ('.img.pending', '.img', '.cue'))
    digest, sectors = write_image(source, pending, updates)
    verify_members(pending, records, hashes)
    pending.rename(image)
    cue.write_text(f'FILE "{image.name}" BINARY\n  TRACK 01 MODE2/2352\n    INDEX 01 00:00:00\n', 'ascii')
    report = {'build_version': 15, 'cue': str(cue), 'image': str(image), 'image_sha256': digest,
              'image_bytes': image.stat().st_size, 'parent_image': source['path'],
              'parent_image_sha256': source['sha256'], 'compared_sectors': sectors,
              'changed_sectors': len(updates), 'changed_sector_edc_ecc_verified': len(updates),
              'changed_sectors_by_member': counts, 'members_read_back': len(hashes), 'members_sha256': hashes,
              'iso_directory_unchanged': True, 'runtime_tested': False, 'full_corpus_reinserted': True,
              'resident_bytes': reserve, 'offline_checks': checks, 'textures': textures,
              'dynamic_name_rows': dynamic_name_rows}
    save(out / 'build_manifest.json', report)
    print(report)


if __name__ == '__main__':
    main()
