"""Build and independently read back the 12px side edition from v017."""

import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import re
import struct

import numpy as np

from compact import BRANCH, CAPACITY, ROOT, STAGE, TOKEN, inputs, prepare, read
from bof4_formats import RawImage
from build_full_even10_image import PAYLOAD, SECTOR, sha, verify_members, write_image
from build_probe_v001 import checksum_sector
from build_ui_v011 import names_atlas
from build_title_v013 import GAME_MEMBER
from engine import engine
from layout import FONT, index_order, pack_atlas, rasterize
from phase1_inventory import save
from probe_suffix_pool_budget import rebuild
from stage_full_even10 import encode_index, unpack_index


NAME = 'BOF4_SLPS02728_zhCN_Fusion12_branch_v002'
PARENT_SHA = '2cbe0f99666021420b3d82d34cdb15f2ab8327763ce443026c0c8d4cbc50a109'
EXE = 'SLPS_027.28'


def encode(text, codes, native, aliases):
    parts = TOKEN.split(text)
    result = bytearray()
    for i, part in enumerate(parts):
        if i & 1:
            assert not part.startswith('<GLYPH:'), part
            result.extend(bytes.fromhex(part.split(':')[1][:-1]))
        else:
            for ch in part:
                result.extend(native[ch] if ch in native else codes[aliases.get(ch, ch)])
    return bytes(result)


def texts(plans, revised, changes, maps, book, receipts):
    native = {ch: bytes.fromhex(value) for ch, value in book['native'].items()}
    short = {ch: bytes.fromhex(value) for ch, value in book['singlebyte'].items()}
    records = []
    banks = []
    checks = Counter()
    for n, (plan, receipt) in enumerate(zip(plans, receipts, strict=True)):
        source = plan['bank']['source']
        section = receipt['section']
        assert source == receipt['source'] and plan['bank']['section'] == section
        stem = STAGE / 'text' / f'{n:03d}'
        old = stem.with_suffix('.bin').read_bytes()
        assert sha(old) == receipt['sha256']
        table_size, = struct.unpack_from('<H', old)
        pointers = read(stem.with_name(stem.name + '_pointers.json'))
        block = {'pointer_count': table_size // 2, 'pointer_table_hex': old[:table_size].hex(),
                 'rows': [{**p, 'id': p['row_id']} for p in pointers]}
        assert sorted(i for row in pointers for i in row['pointer_indices']) == list(range(table_size // 2))
        indices = maps[source]
        codes = {ch: encode_index(index) for ch, index in indices.items()}
        assert all(unpack_index(code) == indices[ch] for ch, code in codes.items())
        codes.update(short)
        old_indices = {**book['global_indices'], **book['local_indices'].get(source, {})}
        old_codes = {ch: encode_index(index) for ch, index in old_indices.items()}
        old_codes.update(short)
        entries = {row['row_id']: row for row in plan['entries']}
        values = []
        for row in block['rows']:
            ident = row['id']
            offset = row['offset']
            raw = old[offset:offset + row['length']]
            assert sha(raw) == row['target_sha256']
            assert all(struct.unpack_from('<H', old, p * 2)[0] == offset for p in row['pointer_indices'])
            if ident not in revised:
                values.append(raw)
                checks['raw_rows_preserved'] += 1
                continue
            entry = entries[ident]
            text = revised[ident]
            before = changes.get(ident, {}).get('before', text)
            assert encode(before, old_codes, native, book['codepoint_aliases']) == raw, ident
            if ident in changes:
                assert TOKEN.findall(text) == TOKEN.findall(before)
                assert re.findall(r'[A-Za-z0-9%]+', text) == re.findall(r'[A-Za-z0-9%]+', before), (ident, before, text)
            value = encode(text, codes, native, book['codepoint_aliases'])
            values.append(value)
            records.append({'row_id': ident, 'unit_id': entry['unit_id'], 'source': source,
                            'source_raw_sha256': entry['source_raw_sha256'], 'target': text})
        data, _, _ = rebuild(block, values, True)
        budget = plan['bank']['original_bytes']
        assert len(data) <= budget, (source, section, len(data), budget)
        checks['pointers_checked'] += block['pointer_count']
        banks.append((source, section, budget, data, n))
    return banks, records, dict(checks)


def encode_names(names, shared, aliases):
    result = []
    for row in names['entries']:
        encoded = bytearray()
        for ch in row['zh']:
            if ord(ch) < 0x80:
                encoded.append(ord(ch))
                continue
            index = shared[aliases.get(ch, ch)]
            if index < 500:
                encoded.extend(encode_index(index))
            else:
                encoded.extend((0x1d, 0x20 + (index >> 7), 0x20 + (index & 127)))
        result.append({**row, 'encoded': (encoded + b'\0').hex()})
    return result


def changed_members(parent, catalog, groups):
    updates, hashes, counts = {}, {}, Counter()
    for name, replacements in groups.items():
        loc = catalog[name]
        old = parent.read(loc['lba'], loc['size'])
        new = bytearray(old)
        end = 0
        for start, before, after in sorted(replacements, key=lambda item: item[0]):
            assert end <= start and len(before) == len(after), name
            end = start + len(before)
            assert old[start:end] == before, (name, start)
            new[start:end] = after
        hashes[name] = sha(new)
        for offset in range(0, len(new), PAYLOAD):
            before = old[offset:offset+PAYLOAD]
            after = new[offset:offset+PAYLOAD]
            if before == after:
                continue
            lba = loc['lba'] + offset // PAYLOAD
            parent.handle.seek(lba * SECTOR)
            raw = bytearray(parent.handle.read(SECTOR))
            assert raw[24:24+len(before)] == before and lba not in updates
            raw[24:24+len(after)] = after
            updates[lba] = checksum_sector(raw)
            counts[name] += 1
    return updates, hashes, counts


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--base-image', type=Path)
    parser.add_argument('--preflight', action='store_true')
    parser.add_argument('--output', type=Path, default=BRANCH / '镜像_v002')
    args = parser.parse_args()
    report, book, decisions, names, plans = inputs()
    revised, changes, legacy, common, required = prepare(report, book, decisions, names, plans)
    shared_order = legacy + sorted(common - set(legacy))
    shared = index_order(shared_order)
    assert all(shared[ch] == i for i, ch in enumerate(legacy))
    maps = defaultdict(lambda: shared)
    font_receipts = []
    for spec in report['fonts']:
        source = spec['source']
        indices = index_order(shared_order + sorted(required[source] - common))
        assert len(indices) <= CAPACITY[spec['bytes']], source
        maps[source] = indices
        font_receipts.append({'source': source, 'used': len(indices), 'capacity': CAPACITY[spec['bytes']],
                              'headroom': CAPACITY[spec['bytes']] - len(indices)})
    masks = rasterize(set.union(common, *required.values()), book['raster_aliases'])
    banks, records, checks = texts(plans, revised, changes, maps, book, report['banks'])
    counts = {'changed_units': len({row['unit_id'] for row in changes.values()}), 'changed_rows': len(changes),
              'shared_glyphs': len(shared), 'font_minimum_free': min(f['headroom'] for f in font_receipts),
              'text_minimum_free': min(budget - len(data) for _, _, budget, data, _ in banks),
              'text_banks': len(banks), 'font_banks': len(font_receipts), **checks}
    print(json.dumps(counts, ensure_ascii=False), flush=True)
    if args.preflight:
        return

    out = args.output.resolve()
    assert out.is_relative_to(BRANCH) and not out.exists() and args.base_image
    source = {'path': str(args.base_image.resolve()), 'sha256': PARENT_SHA, 'size': 697838400}
    with args.base_image.open('rb') as stream:
        assert hashlib.file_digest(stream, 'sha256').hexdigest() == PARENT_SHA
    table = [0xffff] * 256
    for ch, code in book['singlebyte'].items():
        table[int(code, 16)] = shared[ch]
    table = struct.pack('<256H', *table)
    new_names = encode_names(names, shared, book['codepoint_aliases'])
    old_masks = {ch: np.frombuffer(bytes.fromhex(raw), np.uint8).reshape(10, 10)
                 for ch, raw in names['new_glyph_masks_hex'].items()}
    parent = RawImage(source['path'])
    groups = defaultdict(list)
    try:
        directory = parent.catalog()
        catalog = {entry['path']: entry for entry in directory}
        base_exe = parent.read(catalog[EXE]['lba'], catalog[EXE]['size'])
        base_game = parent.read(catalog[GAME_MEMBER]['lba'], catalog[GAME_MEMBER]['size'])
        new_exe, game_patch, reserve, host = engine(base_exe, base_game, table, new_names, names['entries'])
        groups[EXE].append((0, base_exe, new_exe))
        groups[GAME_MEMBER].append(game_patch)
        for spec in report['fonts']:
            name = spec['source']
            raw = (STAGE / spec['payload']).read_bytes()
            assert sha(raw) == spec['sha256']
            old = names_atlas(raw, names['new_indices'], old_masks)
            new = pack_atlas(old, maps[name], masks)
            groups[name].append((spec['section']['offset'], old, new))
        for name, sec, budget, data, n in banks:
            raw = (STAGE / 'text' / f'{n:03d}.bin').read_bytes()
            assert sha(raw) == report['banks'][n]['sha256']
            groups[name].append((sec['offset'] + sec.get('bank_offset', 0), raw.ljust(budget, b'\0'), data.ljust(budget, b'\0')))
        updates, hashes, sector_counts = changed_members(parent, catalog, groups)
    finally:
        parent.close()

    out.mkdir()
    pending, image, cue = (out / (NAME + ext) for ext in ('.img.pending', '.img', '.cue'))
    digest, sectors = write_image(source, pending, updates)
    verify_members(pending, directory, hashes)
    pending.rename(image)
    cue.write_text(f'FILE "{image.name}" BINARY\n  TRACK 01 MODE2/2352\n    INDEX 01 00:00:00\n', 'ascii')
    with (BRANCH / '文本/回填稿.jsonl').open('w', encoding='utf-8', newline='\n') as stream:
        for row in records:
            stream.write(json.dumps(row, ensure_ascii=False, separators=(',', ':')) + '\n')
    save(BRANCH / '文本/缩译差异.json', changes)
    save(BRANCH / '文本/码表.json', {'global': shared, 'local': {k: {ch: i for ch, i in m.items() if ch not in shared}
                                                             for k, m in maps.items()},
                                   'singlebyte': book['singlebyte'], 'aliases': book['codepoint_aliases'],
                                   'native': book['native'], 'names': new_names})
    result = {**counts, 'edition': 'fusion12-side-v002', 'cue': str(cue), 'image': str(image), 'sha256': digest,
              'parent_sha256': PARENT_SHA, 'font': Path(FONT).name, 'font_sha256': sha(Path(FONT).read_bytes()),
              'full_corpus_reinserted': True, 'runtime_tested': False, 'compared_sectors': sectors,
              'changed_sectors': len(updates), 'edc_ecc_verified': len(updates), 'read_back_members': len(hashes),
              'sectors_by_member': sector_counts, 'member_sha256': hashes, 'font_receipts': font_receipts,
              'resident_bytes': reserve, 'host': host}
    save(out / 'build_manifest.json', result)
    print(f'{len(updates)} changed sectors; SHA-256 {digest}')


if __name__ == '__main__':
    main()
