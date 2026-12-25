"""Skip the unassigned sound in Ludia dialogue 28."""

import argparse
from pathlib import Path
import struct
from uuid import uuid4

from compact import BRANCH, read
from bof4_formats import RawImage, emi_sections
from build_full_even10_image import verify_members, write_image
from build_static_v012 import patch_members
from fix_battle_charge import chd
from phase1_inventory import save
from stage_full_even10 import hash_file


SCENE = 'BIN/WORLD/AREAM044.EMI'
DIALOGUE = 28
BEFORE = bytes.fromhex('17 05 05 0a 00 3c fe 33 fe 37 fe 34 23 00')
AFTER = BEFORE[:3] + BEFORE[5:] + bytes(2)


def prepare(raw):
    disc = RawImage(raw)
    try:
        item = next(entry for entry in disc.catalog() if entry['path'] == SCENE)
        scene = disc.read(item['lba'], item['size'])
        specs = emi_sections(scene)
        # The map supplies group 03. Its first effect record is empty.
        sound = specs[8]
        assert sound['signature'] == '03000000'
        assert scene[sound['offset']:sound['offset'] + 8] == b'\xff' * 8
        text = specs[10]
        offset = text['offset']
        bank = scene[offset:offset + text['size']]
        table_bytes, = struct.unpack_from('<H', bank)
        pointers = struct.unpack_from(f'<{table_bytes // 2}H', bank)
        start = pointers[DIALOGUE]
        end = start + len(BEFORE)
        assert table_bytes <= start and bank[start:end] == BEFORE
        assert [i for i, pointer in enumerate(pointers) if start <= pointer < end] == [DIALOGUE]
        patched_bank = bank[:start] + AFTER + bank[end:]
        origin = {'member_lba': item['lba'], 'section_offset': offset, 'section_metadata': text['metadata']}
        updates, catalog, hashes, counts = patch_members(disc, {SCENE: {10: (origin, bank, patched_bank)}})
    finally:
        disc.close()
    assert len(updates) == 1
    return updates, catalog, hashes, counts, start


def main(chdman):
    parent = read(BRANCH / '镜像_v004/build_manifest.json')
    old_chd = Path(parent['chd'])
    output = old_chd.with_name(old_chd.stem.removesuffix('_v004') + '_v005.chd')
    assert not output.exists(), output
    report = BRANCH / '镜像_v005'
    report.mkdir(exist_ok=True)
    stage = report / f'staging_{uuid4().hex[:8]}'
    stage.mkdir()
    old_cue, old_bin = stage / 'old.cue', stage / 'old.bin'
    cue, raw, pending = (stage / f'fixed.{ext}' for ext in ('cue', 'bin', 'chd'))
    check_cue, check_bin = stage / 'check.cue', stage / 'check.bin'
    try:
        chd(chdman, 'extractcd', '-i', old_chd, '-o', old_cue, '-ob', old_bin)
        updates, catalog, hashes, counts, offset = prepare(old_bin)
        receipt = {'path': str(old_bin), 'size': parent['raw_bytes'], 'sha256': parent['raw_sha256']}
        digest, sectors = write_image(receipt, raw, updates)
        verify_members(raw, catalog, hashes)
        print(f'{SCENE} dialogue {DIALOGUE}: {len(updates)} changed sector', flush=True)
        cue.write_text('FILE "fixed.bin" BINARY\n  TRACK 01 MODE2/2352\n    INDEX 01 00:00:00\n', 'ascii')
        chd(chdman, 'createcd', '-i', cue.name, '-o', pending.name, '-c', 'cdlz,cdzl,cdfl', '-hs', '19584', cwd=stage)
        chd(chdman, 'verify', '-i', pending)
        chd(chdman, 'extractcd', '-i', pending, '-o', check_cue, '-ob', check_bin)
        assert hash_file(check_bin) == digest
        pending.rename(output)
    finally:
        for file in (old_cue, old_bin, cue, raw, pending, check_cue, check_bin):
            file.unlink(missing_ok=True)
        stage.rmdir()
    save(report / 'build_manifest.json', {
        'edition': 'fusion12-side-v005', 'parent_chd_sha256': parent['chd_sha256'],
        'parent_raw_sha256': parent['raw_sha256'], 'chd': str(output),
        'chd_bytes': output.stat().st_size, 'chd_sha256': hash_file(output), 'raw_sha256': digest,
        'raw_bytes': parent['raw_bytes'], 'compared_sectors': sectors,
        'changed_sectors': len(updates), 'edc_ecc_verified': len(updates),
        'sectors_by_member': counts, 'member_sha256': hashes,
        'dialogue': {'member': SCENE, 'section': 10, 'pointer': DIALOGUE, 'offset': offset,
                     'before': BEFORE.hex(), 'after': AFTER.hex(), 'missing_effect': '0300'},
        'chd_verified': True, 'roundtrip_verified': True, 'runtime_tested': False,
    })
    print(output)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--chdman', type=Path, required=True)
    main(parser.parse_args().chdman)
