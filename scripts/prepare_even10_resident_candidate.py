"""Reserve startup heap space for the 10px bridge in a standalone EXE."""

import argparse
import hashlib
from pathlib import Path
import struct

from bof4_formats import RawImage, u32
from phase1_inventory import ROOT, save
from stage_full_even10 import read


HEAP_IMMEDIATE = 0x80131404
HEAP_CALL = 0x8013143C
OLD_BOUNDARY = 0x80177480
EXE_NAME = 'SLPS_027.28'


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    out = args.output.resolve()
    assert out.is_relative_to(ROOT / 'work')

    engine = ROOT / 'work/full_font_engine/even10_bridge_20261111_v1'
    verification = read(engine / 'verification.json')
    code = (engine / 'even10_bridge.bin').read_bytes()
    table = (ROOT / 'work/full_even10_20261111_v2/singlebyte_indices.bin').read_bytes()
    assert hashlib.sha256(code).hexdigest() == verification['image_sha256']
    assert hashlib.sha256(table).hexdigest() == verification['table_sha256']
    assert len(code) == verification['code_bytes'] and len(table) == verification['table_bytes']
    payload = code + table
    reserve = (len(payload) + 15) & ~15
    start = OLD_BOUNDARY + 4
    new_start = start + reserve

    original = (ROOT / f'work/phase2/{EXE_NAME}.original').read_bytes()
    source = read(ROOT / 'original/source_manifest.json')['image']
    image = RawImage(ROOT / source['path'])
    try:
        boot = next(e for e in image.catalog() if e['path'] == EXE_NAME)
        assert image.read(boot['lba'], boot['size']) == original
    finally:
        image.close()

    assert original[:8] == b'PS-X EXE' and len(original) == 2048 + u32(original, 0x1c)
    assert u32(original, 0x2c) == 0  # BIOS memfill is empty.
    load = u32(original, 0x18)

    def offset(address):
        return 2048 + address - load

    assert 2048 <= offset(start) < offset(new_start) <= len(original)
    assert not any(original[offset(start):offset(new_start)])
    # The startup BSS-clear loop stops at OLD_BOUNDARY. Leave it intact.
    assert original[offset(0x801313b0):offset(0x801313d4)].hex() == (
        '1780023cb03d42241780033c80746324000040ac040042242b084300fcff201400000000')
    assert original[offset(0x80131400):offset(0x80131428)].hex() == (
        '1780043c80748424c0200400c22004001780033c68cc638c00000000232843002328a40025208800')
    assert original[offset(HEAP_CALL):offset(HEAP_CALL) + 8].hex() == '289b050c04008420'
    assert original[offset(0x80166ca0):offset(0x80166ca0) + 12].hex() == 'a0000a240800400139000924'
    stack_top = u32(original, offset(0x80131460))
    stack_reserve = u32(original, offset(0x8016cc68))
    old_size = stack_top - stack_reserve - (OLD_BOUNDARY & 0x1fffffff)
    new_size = old_size - reserve
    assert new_size > 0 and start + old_size == new_start + new_size

    catalog = read(ROOT / 'work/phase1/ps1_emi_catalog.json')
    checked = 0
    rejected_tail = []
    for entry in catalog:
        for section in entry['sections']:
            address = int.from_bytes(bytes.fromhex(section['signature']), 'little')
            if address & 0xffe00000 not in (0x80000000, 0xa0000000):
                continue
            address = 0x80000000 | (address & 0x1fffff)
            end = address + ((section['size'] + 2047) & ~2047)
            checked += 1
            assert end <= start or address >= new_start, (entry['path'], section['index'])
            if address < 0x801f9000 and end > 0x801f8804:
                rejected_tail.append(entry['path'])

    candidate = bytearray(original)
    instruction = u32(original, offset(HEAP_IMMEDIATE))
    assert (instruction & 0xffff) + reserve < 0x8000
    struct.pack_into('<I', candidate, offset(HEAP_IMMEDIATE), instruction + reserve)
    candidate[offset(start):offset(start) + len(payload)] = payload
    assert candidate[:2048] == original[:2048] and len(candidate) == len(original)

    out.mkdir(parents=True, exist_ok=False)
    path = out / f'{EXE_NAME}.candidate'
    path.write_bytes(candidate)
    saved = path.read_bytes()
    assert saved[offset(start):offset(start) + len(payload)] == payload
    restored = bytearray(saved)
    changed = [(HEAP_IMMEDIATE, 4), (start, len(payload))]
    for address, size in changed:
        index = offset(address)
        restored[index:index + size] = original[index:index + size]
    assert restored == original

    report = {
        'source_exe_sha256': hashlib.sha256(original).hexdigest(),
        'candidate_exe_sha256': hashlib.sha256(saved).hexdigest(),
        'bridge_sha256': verification['image_sha256'],
        'table_sha256': verification['table_sha256'],
        'reserved_bytes': reserve,
        'entry_addresses': {name: hex(start + verification['entry_offsets'][name])
                            for name in ('draw', 'copy', 'decode', 'packet')},
        'table_address': hex(start + len(code)),
        'bios_heap_before': [hex(start), old_size],
        'bios_heap_after': [hex(new_start), new_size],
        'bios_heap_end_exclusive': hex(new_start + new_size),
        'absolute_emi_destinations_checked': checked,
        'rejected_exe_tail_overlays': rejected_tail,
        'changes': [{'address': hex(address), 'file_offset': offset(address), 'size': size,
                     'original_hex': original[offset(address):offset(address) + size].hex()}
                    for address, size in changed],
        'original_roundtrip_exact': True,
        'dynamic_game_ram_usage_verified': False,
        'text_callers_installed': False,
        'image_built': False,
        'runtime_tested': False,
    }
    save(out / 'verification.json', report)
    print(f'{reserve} bytes at {start:#010x}; BIOS heap {old_size} -> {new_size}; '
          f'{checked} fixed EMI ranges checked; {len(rejected_tail)} overlays cover the rejected tail.')


if __name__ == '__main__':
    main()
