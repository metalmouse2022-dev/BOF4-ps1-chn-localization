"""Build v011 from the verified v010 image, replacing only named UI assets."""

import argparse
from collections import Counter
from pathlib import Path
import shutil
import struct

import numpy as np
from PIL import Image

from bof4_formats import RawImage, emi_sections
from build_full_even10_image import PAYLOAD, SECTOR, sha, verify_members, write_image
from build_probe_v001 import checksum_sector, pack_texture
from patch_title_art import CREDIT, CREDIT_SIZE, CREDIT_XY, patch as title_art, preview as title_preview
from patch_world_map_legend import (BOXES, DRAGON_LABELS, dragon_labels, patch as map_legend,
                                    place_names, preview as legend_preview)
from phase1_inventory import ROOT, save
from prepare_ui_display_names import ROLE_MEMBER, ROLE_OFFSET, STAGE
from ps_font_atlas import pixels
from stage_full_even10 import read


WORLD = 'BIN/WORLD/AREAE005.EMI'
TITLE = 'BIN/SYSTEM/DEMO2.EMI'
DRAGONS = 'BIN/SYSTEM/SGAMEN.EMI'
EXE = 'SLPS_027.28'
NAME = 'BOF4_SLPS02728_zhCN_ui_v011'


def get_section(payload, section):
    return payload[section['offset']:section['offset'] + section['size']]


def names_atlas(raw, indices, masks):
    before = pixels(raw, 2)
    after = before.copy()
    for ch, index in indices.items():
        plane, cell = divmod(index, 512)
        row, col = divmod(cell, 25)
        part = after[row*10:row*10+10, col*10:col*10+10]
        assert not np.any(part & (1 << plane)), ch
        part |= masks[ch] << plane
    result = pack_texture(after, len(raw))
    assert len(result) == len(raw) and np.array_equal(pixels(result, 2), after)
    return result


def map_translations():
    plans = read(ROOT / 'work/full_reinsertion_20261111_compact_final/preflight/candidate_bank_plans.json')
    plan = next(b for b in plans if b['bank']['source'] == WORLD and b['bank']['section']['index'] == 8)
    source = next(b for b in read(ROOT / 'extracted/ps1_jp/text_blocks_phase4.json') if b['source'] == WORLD)
    translated = {e['row_id']: e['target'].split('<C:')[0] for e in plan['entries']}
    return {p: translated[row['id']] for row in source['rows'] if row['id'] in translated
            for p in row['pointer_indices']}


def patch_members(reader, engine_dir, names_path):
    engine = read(engine_dir / 'verification.json')
    host = read(engine_dir / 'host_verification.json')
    exe = (engine_dir / f'{EXE}.candidate').read_bytes()
    assert sha(exe) == engine['sha256'] == host['engine_sha256']
    assert host['display_name_and_cursor_checks'] == 367 and host['title_credit_queue_checks'] == 2
    names = read(names_path)
    assert engine['display_names'] == len(names['entries']) == 182
    masks = {ch: np.frombuffer(bytes.fromhex(bits), np.uint8).reshape(10, 10)
             for ch, bits in names['new_glyph_masks_hex'].items()}
    fonts = {row['source']: row for row in read(STAGE / 'report.json')['fonts']}
    assert len(fonts) == 296
    expected_previous = read(ROOT / 'build/full_v010/member_verification.json')['members_sha256']
    catalog = reader.catalog()
    members = {e['path']: e for e in catalog}
    previews = names_path.parent
    expected, updates, details = {}, {}, {}
    counts = Counter()
    for member in sorted(fonts.keys() | {WORLD, TITLE, DRAGONS, ROLE_MEMBER, EXE}):
        item = members[member]
        before = reader.read(item['lba'], item['size'])
        if member in expected_previous:
            assert sha(before) == expected_previous[member]
        data = bytearray(before)
        if member == EXE:
            data[:] = exe
        else:
            sections = emi_sections(before)

            def put(n, payload):
                section = sections[n]
                assert len(payload) == section['size']
                start = section['offset']
                data[start:start + len(payload)] = payload

            if member in fonts:
                spec = fonts[member]
                section = spec['section']
                raw = get_section(before, section)
                assert sha(raw) == spec['sha256'] and sections[section['index']] == section
                put(section['index'], names_atlas(raw, names['new_indices'], masks))

            if member == WORLD:
                raw = get_section(before, sections[7])
                assert sections[7]['signature'] == '08060014'
                legend, old_atlas, new_atlas = map_legend(raw)
                put(7, legend)
                legend_preview(previews / 'world_map_comparison.png', old_atlas, new_atlas)
                by_id = map_translations()
                raw = {n: get_section(before, sections[n]) for n in (15, 16, 17)}
                labels, positions, _, rendered = place_names(raw, by_id)
                for n, art in labels.items():
                    put(n, art)
                palette = np.array([0, 77, 75, 136, 161, 220, 225, 249, 48] + [115] * 7, np.uint8)
                preview = Image.fromarray(np.concatenate([palette[rendered[n]] for n in (15, 16, 17)], axis=1))
                preview.resize((1536, 512), Image.Resampling.NEAREST).save(previews / 'place_names_preview.png')
                assert get_section(data, sections[8]) == get_section(before, sections[8])
                details['world'] = {'legend_slots': len(BOXES), 'place_and_region_slots': positions,
                                    'already_localized_text_bank_preserved': True}
            if member == TITLE:
                raw = {n: get_section(before, sections[n]) for n in range(8)}
                updated, _, rendered = title_art(raw)
                for n, art in updated.items():
                    put(n, art)
                title_preview(previews / 'title_preview.png', raw, rendered)
                assert get_section(data, sections[6]) == raw[6]
                details['title'] = {'art_sections': sorted(updated), 'credit': CREDIT,
                                    'credit_xy': CREDIT_XY, 'credit_wh': CREDIT_SIZE,
                                    'english_prompt_texture_preserved': True}
            if member == DRAGONS:
                put(3, dragon_labels(get_section(before, sections[3])))
                details['dragon_labels'] = DRAGON_LABELS
            if member == ROLE_MEMBER:
                section = sections[1]
                assert section['signature'] == '00a01a80'
                offset = section['offset'] + 0x11d4  # Second copyright sprite enqueue.
                assert before[offset:offset + 4] == bytes.fromhex('09cb040c')
                instruction = 0x0c000000 | (engine['entries']['title_credit'] >> 2 & 0x3ffffff)
                struct.pack_into('<I', data, offset, instruction)
                for n in range(7):
                    start = section['offset'] + ROLE_OFFSET + n * 0x98
                    assert before[start:start + 8] == data[start:start + 8]
            assert emi_sections(data) == sections

        assert len(data) == len(before)
        expected[member] = sha(data)
        for offset in range(0, len(before), PAYLOAD):
            old, new = before[offset:offset + PAYLOAD], data[offset:offset + PAYLOAD]
            if old == new:
                continue
            lba = item['lba'] + offset // PAYLOAD
            assert lba not in updates
            reader.handle.seek(lba * SECTOR)
            sector = bytearray(reader.handle.read(SECTOR))
            assert sector[24:24 + len(old)] == old
            sector[24:24 + len(new)] = new
            updates[lba] = checksum_sector(sector)
            counts[member] += 1
    return updates, catalog, expected, counts, details


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('engine', type=Path)
    parser.add_argument('display_names', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    out = args.output.resolve()
    assert out.is_relative_to(ROOT / 'build') and not out.exists()
    base = read(ROOT / 'build/full_v010/build_manifest.json')
    source = {'path': base['image'], 'sha256': base['image_sha256'], 'size': base['image_bytes']}
    assert shutil.disk_usage(ROOT).free > source['size']
    reader = RawImage(source['path'])
    try:
        updates, catalog, expected, counts, details = patch_members(reader, args.engine, args.display_names)
    finally:
        reader.close()
    assert updates
    out.mkdir(exist_ok=False)
    pending, image, cue = (out / (NAME + suffix) for suffix in ('.img.pending', '.img', '.cue'))
    digest, sectors = write_image(source, pending, updates)
    verify_members(pending, catalog, expected)
    pending.rename(image)
    cue.write_text(f'FILE "{image.name}" BINARY\n  TRACK 01 MODE2/2352\n    INDEX 01 00:00:00\n', 'ascii')
    report = {'build_version': 11, 'cue': str(cue), 'image': str(image), 'image_sha256': digest,
              'parent_image_sha256': source['sha256'], 'image_bytes': image.stat().st_size,
              'compared_sectors': sectors, 'changed_sectors': len(updates), 'members_read_back': len(expected),
              'changed_sector_edc_ecc_verified': len(updates), 'iso_directory_unchanged': True,
              'full_corpus_reinserted': True, 'runtime_tested': False,
              'source_names': str(args.display_names), 'engine': str(args.engine / 'host_verification.json')}
    save(out / 'build_manifest.json', report)
    save(out / 'ui_verification.json', {**details, 'member_sha256': expected, 'changed_sectors_by_member': counts})
    print(report)


if __name__ == '__main__':
    main()
