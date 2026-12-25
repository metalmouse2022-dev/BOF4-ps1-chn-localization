"""Bind new role and enemy display names to original 8-byte records."""

import argparse
from collections import defaultdict
from itertools import takewhile
from pathlib import Path

from bof4_formats import RawImage
from extract_text import decode_jp
from phase1_inventory import ROOT, save
from stage_full_even10 import FONT10, cmap, masks_for, raw_indices, read


STAGE = ROOT / 'work/full_even10_20261111_v3'
ROLE_MEMBER = 'BIN/SYSTEM/GAME.EMI'
ROLE_OFFSET = 0xb834


def source_names(image, catalog):
    game = next(e for e in catalog if e['path'] == ROLE_MEMBER)
    party = game['sections'][1]
    raw = image.read(game['lba'] + party['offset'] // 2048, party['size'])
    role_rows = []
    for i in range(7):
        offset = ROLE_OFFSET + i * 0x98
        key = raw[offset:offset + 8]
        assert raw[offset + 8] == i
        role_rows.append((f'role-{i}', key, [(ROLE_MEMBER, 1, offset)]))
    enemies = defaultdict(list)
    for entry in catalog:
        if '/BWORLD/' not in entry['path']:
            continue
        for section in entry['sections']:
            if section['signature'] != '00581f80':
                continue
            raw = image.read(entry['lba'] + section['offset'] // 2048, section['size'])
            assert len(raw) >= 0xa0 and (len(raw) - 0xa0) % 0x108 == 0
            for offset in range(0xa0, len(raw), 0x108):
                key = raw[offset:offset + 8]
                if key[0] != 0:
                    enemies[key].append((entry['path'], section['index'], offset))
    assert len(enemies) == 179
    return role_rows + [(str(i), key, locations) for i, (key, locations) in enumerate(enemies.items())]


def prepare(output):
    translated = {}
    for line in (ROOT / 'translations/ps_ui_names_zh.tsv').read_text('utf8').splitlines():
        if not line or line.startswith('#'):
            continue
        key, jp, zh = line.split('\t')
        assert key not in translated
        translated[key] = jp, zh
    source = read(ROOT / 'original/source_manifest.json')['image']
    image = RawImage(ROOT / source['path'])
    try:
        rows = source_names(image, read(ROOT / 'work/phase1/ps1_emi_catalog.json'))
    finally:
        image.close()

    book = read(STAGE / 'codebooks.json')
    common = book['global_indices']
    aliases = book['codepoint_aliases']
    last = max(max(common.values()), *(max(indices.values(), default=0) for indices in book['local_indices'].values()))
    ordinal = (last >> 9) * 500 + (last & 511) + 1
    unique = {}
    for ident, key, locations in rows:
        tokens = list(takewhile(lambda token: token['hex'] != '00', decode_jp(key)))
        assert all(t['kind'] == 'glyph' for t in tokens)
        jp = ''.join(t['text'] for t in tokens)
        if ident not in translated:
            assert ident in ('39', '175') and jp in ('？？？？', '\u3000')
            continue
        source, zh = translated[ident]
        assert source == jp and len(zh) <= len(tokens), ident
        if key in unique:
            assert unique[key]['zh'] == zh
            unique[key]['sources'].extend(locations)
        else:
            unique[key] = {'jp': jp, 'zh': zh, 'raw': key.hex(), 'sources': locations}
    assert len(translated) == 184 and len(unique) == 182
    chars = {aliases.get(ch, ch) for row in unique.values() for ch in row['zh'] if ord(ch) >= 0x3400}
    new = sorted(chars - common.keys())
    assert ordinal + len(new) <= 2000
    append = {ch: ((i // 500) << 9) | (i % 500) for i, ch in enumerate(new, ordinal)}
    font = cmap(FONT10)
    raster = book['raster_aliases']
    assert all(ord(raster.get(ch, ch)) in font for ch in append)
    all_indices = {**common, **append}
    for row in unique.values():
        encoded = bytearray()
        for ch in row['zh']:
            if ord(ch) < 0x80:
                assert 'A' <= ch <= 'C' and ch in row['jp']
                encoded.append(ord(ch))
                continue
            index = all_indices[aliases.get(ch, ch)]
            if index < 500:
                encoded.extend((0x1200 + index).to_bytes(2, 'big'))
            else:
                encoded.extend((0x1d, 0x20 + (index >> 7), 0x20 + (index & 127)))
        row['encoded'] = (encoded + b'\0').hex()
    masks = masks_for(append, raster)
    save(output, {'entries': list(unique.values()), 'new_indices': append,
                  'new_glyph_masks_hex': {ch: mask.astype('uint8').tobytes().hex() for ch, mask in masks.items()},
                  'first_new_ordinal': ordinal, 'minimum_headroom_after': 2000 - ordinal - len(new),
                  'party_source_records': 7, 'enemy_source_names': 179, 'enemy_names_translated': 177,
                  'two_non_japanese_placeholders_preserved': True})
    print(f'{len(unique)} display keys, {len(append)} appended glyphs, {2000 - ordinal - len(new)} spare cells')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('output', type=Path)
    out = parser.parse_args().output.resolve()
    assert out.is_relative_to(ROOT / 'work') and not out.exists()
    prepare(out)
