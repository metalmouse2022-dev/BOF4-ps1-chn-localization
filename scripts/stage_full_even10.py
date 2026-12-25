"""Build matching full-corpus text banks and even 10px font payloads offline."""

import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import re
import struct

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from build_probe_v001 import FONT, cmap, pack_texture
from extract_text import HIRAGANA, KANJI, KATAKANA, JP_PUNCT
from phase1_inventory import ROOT, save
from probe_suffix_pool_budget import rebuild
from ps_font_atlas import pixels


FONT10 = FONT.with_name(FONT.name.replace('12px', '10px'))
CELLS_PER_PLANE = 500
COLS = 25
TOKEN = re.compile(r'(<(?:C|RAW|GLYPH):[0-9a-fA-F]+>)')
# Fit the native 10px font without adding a second Chinese font. Both versions
# of the mammoth item name and the matching dialogue use the same short name.
DISPLAY_CHANGES = {
    'Je1a7ed14428cc62ce6ca': ('蹑手蹑脚、悄悄潜行', '轻手轻脚地潜行'),
    'Jf8ac72f671a45b4a927b': ('蹑手蹑脚、悄悄潜行', '轻手轻脚地潜行'),
    'Ja757a702c2e78ed6cfc2': ('猛犸肉', '毛象肉'),
    'Je7f94fcf85a6f2c2d350': ('猛犸肉', '毛象肉'),
    'J5a73b1e084f0a59bfdf1': ('咴儿咴', '嘶——'),
    'J696b7cdd4c40e75ae979': ('虚无缥缈', '虚无飘渺'),
    'J9c35cbb9fd4abcd2a925': ('赝品', '仿品'),
    'J82fc163c9258e50cbea2': ('赝品', '仿品'),
}


def read(path):
    return json.loads(path.read_text('utf-8'))


def hash_file(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def encode_index(index):
    assert 0 <= index < 2040
    if index < 504:
        return (0x1200 + index).to_bytes(2, 'big')
    lead, tail = divmod(index - 504, 223)
    return bytes((0xf8 + lead, 0x20 + tail))


def unpack_index(code):
    if code[0] in (0x12, 0x13):
        return int.from_bytes(code, 'big') - 0x1200
    return 504 + (code[0] - 0xf8) * 223 + code[1] - 0x20


def raw_indices(order):
    assert len(order) <= CELLS_PER_PLANE * 4
    return {ch: (n // CELLS_PER_PLANE) * 512 + n % CELLS_PER_PLANE
            for n, ch in enumerate(order)}


def masks_for(characters, raster):
    font = ImageFont.truetype(str(FONT10), 10)
    coverage = cmap(FONT10)
    masks = {}
    for key in characters:
        ch = raster.get(key, key)
        assert ord(ch) in coverage, ch
        left, top, right, bottom = font.getbbox(ch)
        assert 0 <= left <= right <= 10 and 0 <= top <= bottom <= 10, ch
        canvas = Image.new('L', (10, 10))
        ImageDraw.Draw(canvas).text((0, 0), ch, font=font, fill=255)
        masks[key] = (np.array(canvas) >= 128).astype(np.uint8)
    return masks


def make_atlas(font, indices, masks):
    atlas = np.zeros((font['height'], 256), np.uint8)
    for key, index in indices.items():
        plane, cell = divmod(index, 512)
        row, col = divmod(cell, COLS)
        u, v = col * 10, row * 10
        atlas[v:v + 10, u:u + 10] |= masks[key] << plane
    palette_rows = {}
    for y, colour in ((222, 0x4210), (223, 0xc210)):
        colours = [colour if n & (1 << plane) else 0 for plane in range(4) for n in range(16)]
        palette_rows[y] = struct.pack('<64H', *colours)
        packed = np.frombuffer(palette_rows[y], np.uint8)
        atlas[y, 0::2], atlas[y, 1::2] = packed & 15, packed >> 4
    data = pack_texture(atlas, font['bytes'])
    back = pixels(data, 2)
    assert len(data) == font['bytes']
    for y, expected in palette_rows.items():
        assert (back[y, 0::2] | back[y, 1::2] << 4).tobytes() == expected
    for key, index in indices.items():
        plane, cell = divmod(index, 512)
        row, col = divmod(cell, COLS)
        u, v = col * 10, row * 10
        assert u % 2 == v % 2 == 0 and v + 10 <= 200
        assert np.array_equal((back[v:v + 10, u:u + 10] >> plane) & 1, masks[key])
    return data


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('output', type=Path)
    out = parser.parse_args().output.resolve()
    assert out.is_relative_to(ROOT / 'work')
    out.mkdir(parents=True, exist_ok=False)
    (out / 'atlas').mkdir()
    (out / 'text').mkdir()
    source_dir = ROOT / 'work/full_reinsertion_20261111_compact_final/preflight'
    corpus = ROOT / 'translations/full_jp_v1'
    summary = read(source_dir / 'summary.json')
    assert summary['input_status_sha256'] == hash_file(corpus / 'all_translation_status.json')
    assert summary['input_compact_forms_sha256'] == hash_file(corpus / 'compact_display_forms.json')
    plans_path = source_dir / 'candidate_bank_plans.json'
    plans = read(plans_path)
    original = read(ROOT / 'extracted/ps1_jp/text_blocks_phase4.json')
    alias_path = ROOT / 'work/glyph_alias_20261111_v1/alias_plan.json'
    alias = read(alias_path)
    assert alias['compact_forms_sha256'] == summary['input_compact_forms_sha256']
    alias_keys = alias['codepoint_to_storage_key']
    raster = alias['storage_key_to_raster_character']
    key_for = lambda ch: alias_keys.get(ch, ch)
    dictionary = read(ROOT / 'work/twobyte_escape_20261111_v3/report.json')
    assert dictionary['source_candidate_sha256'] == hash_file(plans_path)
    short = {key_for(ch): bytes((code,)) for ch, code in
             zip(dictionary['singlebyte_characters'], dictionary['singlebyte_codes']) if code != 0xf8}
    assert len(short) == 148 and not any(code[0] >= 0xf8 for code in short.values())
    retained = {int(x, 16) for x in dictionary['retained_native_kana_codes']}
    native = {chr(c): bytes((c,)) for c in range(0x20, 0x5e)}
    native.update({ch: bytes((code,)) for code, ch in JP_PUNCT.items()})
    kana = {ch: code for start, letters in ((0x5e, HIRAGANA), (0xae, KATAKANA))
            for code, ch in enumerate(letters, start)}
    native.update({ch: bytes((code,)) for ch, code in kana.items() if code in retained})
    corrections = read(ROOT / 'translations/ps_glyph_review.json')['global_corrections']
    legacy = [corrections.get(f'{0x1200 + i:04x}', ch) for i, ch in enumerate(KANJI)]
    assert len(legacy) == len(set(legacy)) == 349
    fonts = read(ROOT / 'work/phase2/ps_font/font_banks.json')
    init = next(font for font in fonts if font['source'] == 'BIN/SYSTEM/INIT.EMI')
    native_base = init['glyph_hashes'][:len(legacy)]
    excluded_fonts = [font['source'] for font in fonts if font['glyph_hashes'][:len(legacy)] != native_base]
    # AREAD143 uses the usual texture destination for scene artwork.
    fonts = [font for font in fonts if font['glyph_hashes'][:len(legacy)] == native_base]
    font_sources = {font['source'] for font in fonts}
    required = defaultdict(set)
    decisions = {}
    for plan in plans:
        source = plan['bank']['source']
        for entry in plan['entries']:
            if entry.get('preserve_raw_bytes'):
                continue
            uid = entry['unit_id']
            text = entry['target']
            if uid in DISPLAY_CHANGES:
                old, new = DISPLAY_CHANGES[uid]
                assert old in text
                changed = text.replace(old, new)
                assert len(changed) <= len(text) and TOKEN.findall(changed) == TOKEN.findall(text)
                decision = {'original_display': text, 'even10_display': changed,
                            'source_raw_sha256': entry['source_raw_sha256']}
                if uid in decisions:
                    assert decisions[uid] == decision
                decisions[uid] = decision
                text = changed
            required[source].update(key_for(ch) for ch in TOKEN.sub('', text) if ch not in native)
    assert set(decisions) == DISPLAY_CHANGES.keys()
    # The runtime short-code lookup is shared by every resident atlas. Keep
    # even scene-only short-code glyphs at the same physical index everywhere.
    shared = set(legacy) | short.keys()
    for source, needed in required.items():
        if '/WORLD/' not in source or source not in font_sources:
            shared.update(needed)
    global_order = legacy + sorted(shared - set(legacy))
    global_codes = raw_indices(global_order)
    masks = masks_for(set().union(shared, *required.values()), raster)
    for index in range(2040):
        code = encode_index(index)
        assert unpack_index(code) == index
        if code[0] >= 0xf8:
            assert 0x20 <= code[1] <= 0xfe

    font_receipts = []
    contexts = {}
    for n, font in enumerate(fonts):
        source = font['source']
        indices = raw_indices(global_order + sorted(required[source] - shared))
        assert all(indices[ch] == index for ch, index in global_codes.items())
        data = make_atlas(font, indices, masks)
        path = out / 'atlas' / f'{n:03d}.bin'
        path.write_bytes(data)
        contexts[source] = {ch: index for ch, index in indices.items() if ch not in shared}
        font_receipts.append({'source': source, 'section': font['section'], 'payload': str(path.relative_to(out)),
                              'bytes': len(data), 'used_cells': len(indices), 'free_cells': 2000 - len(indices),
                              'sha256': hash_file(path)})

    text_receipts = []
    copied_raw = 0
    checked_refs = 0
    for n, (plan, block) in enumerate(zip(plans, original, strict=True)):
        source = block['source']
        assert (plan['bank']['source'], plan['bank']['section']) == (source, block['section'])
        indices = {**global_codes, **contexts.get(source, {})}
        book = {ch: encode_index(index) for ch, index in indices.items()}
        book.update(short)
        entries = {entry['row_id']: entry for entry in plan['entries']}
        values = []
        for row in block['rows']:
            raw = bytes.fromhex(row['raw_hex'])
            entry = entries.get(row['id'])
            if not entry or entry.get('preserve_raw_bytes'):
                assert not any(t['hex'][:2] in ('12', '13') and len(t['hex']) == 4 for t in row['tokens'])
                copied_raw += 1
                values.append(raw)
                continue
            assert hashlib.sha256(raw).hexdigest() == entry['source_raw_sha256']
            text = decisions.get(entry['unit_id'], {}).get('even10_display', entry['target'])
            encoded = bytearray()
            for part in TOKEN.split(text):
                if part.startswith(('<C:', '<RAW:')):
                    encoded.extend(bytes.fromhex(part.split(':')[1][:-1]))
                else:
                    assert not part.startswith('<GLYPH:')
                    for ch in part:
                        encoded.extend(native[ch] if ch in native else book[key_for(ch)])
            values.append(bytes(encoded))
        data, mapping, _ = rebuild(block, values, True)
        budget = plan['bank']['original_bytes']
        path = out / 'text' / f'{n:03d}.bin'
        path.write_bytes(data)
        back = path.read_bytes()
        assert struct.unpack_from('<H', back)[0] == block['pointer_table_size']
        for row, value in zip(block['rows'], values):
            for p in row['pointer_indices']:
                start = struct.unpack_from('<H', back, p * 2)[0]
                assert back[start:start + len(value)] == value
                checked_refs += 1
        save(out / 'text' / f'{n:03d}_pointers.json', mapping)
        text_receipts.append({'source': source, 'section': block['section'], 'payload': str(path.relative_to(out)),
                              'bytes': len(data), 'budget': budget, 'headroom': budget - len(data),
                              'sha256': hash_file(path)})

    save(out / 'codebooks.json', {'font': str(FONT10), 'global_indices': global_codes, 'local_indices': contexts,
                                  'codepoint_aliases': alias_keys, 'raster_aliases': raster,
                                  'singlebyte': {ch: code.hex() for ch, code in short.items()},
                                  'native': {ch: code.hex() for ch, code in native.items()}})
    short_table = [0xffff] * 256
    for key, code in short.items():
        short_table[code[0]] = global_codes[key]
    (out / 'singlebyte_indices.bin').write_bytes(struct.pack('<256H', *short_table))
    save(out / 'display_changes.json', decisions)
    report = {'scope': 'Offline staging for all current text and font resources',
              'font': str(FONT10), 'font_sha256': hash_file(FONT10), 'font_size': 10,
              'same_font_for_all_candidate_cjk': True, 'texture_step': [10, 10], 'screen_advance': 12,
              'source_candidate_sha256': hash_file(plans_path), 'alias_plan_sha256': hash_file(alias_path),
              'display_adjustment_units': len(decisions), 'shared_cells': len(shared), 'cells_per_atlas': 2000,
              'font_payloads': len(font_receipts), 'minimum_font_headroom': min(f['free_cells'] for f in font_receipts),
              'non_font_textures_preserved': excluded_fonts,
              'text_banks': len(text_receipts), 'minimum_text_headroom': min(t['headroom'] for t in text_receipts),
              'over_budget_banks': sum(t['headroom'] < 0 for t in text_receipts),
              'text_excess_bytes': sum(max(0, -t['headroom']) for t in text_receipts),
              'total_text_headroom_separate_banks': sum(t['headroom'] for t in text_receipts),
              'text_banks_with_zero_headroom': sum(t['headroom'] == 0 for t in text_receipts),
              'short_code_global_indices': len(short), 'short_code_table_bytes': 512,
              'pointer_references_read_back': checked_refs, 'raw_rows_preserved': copied_raw,
              'installed_in_game': False, 'game_image_modified': False, 'runtime_tested': False,
              'fonts': font_receipts, 'banks': text_receipts}
    save(out / 'report.json', report)
    print(json.dumps({k: v for k, v in report.items() if k not in ('fonts', 'banks')}, ensure_ascii=False))


if __name__ == '__main__':
    main()
