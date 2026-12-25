"""Walk the saved full text banks with the guarded decoder and check glyph indices."""

import argparse
import hashlib
from pathlib import Path
import struct

from extract_text import JP_CONTROL_LENGTHS
from phase1_inventory import ROOT, save
from stage_full_even10 import TOKEN, hash_file, read


def read_token(raw, pos, short):
    lead = raw[pos]
    if lead in (0x12, 0x13) or 0xf8 <= lead <= 0xfe:
        tail = raw[pos + 1]
        if lead in (0x12, 0x13):
            index = (lead - 0x12) * 256 + tail
            assert index < 504
        else:
            assert 0x20 <= tail <= 0xfe
            index = 504 + (lead - 0xf8) * 223 + tail - 0x20
        assert index < 2040 and index & 511 < 500
        return 'cjk', index, 2
    if lead in short:
        return 'cjk', short[lead], 1
    if lead in JP_CONTROL_LENGTHS or lead == 0xff:
        size = JP_CONTROL_LENGTHS.get(lead, 1)
        assert pos + size <= len(raw)
        return 'control', raw[pos:pos + size], size
    return 'native', lead, 1


def verify_packet_builder(directory):
    receipt = read(directory / 'verification.json')
    code = (directory / 'cjk_even_packet_builder.bin').read_bytes()
    assert hashlib.sha256(code).hexdigest() == receipt['builder_sha256']
    words = struct.unpack('<44I', code)
    assert words[3] & 0xffff == 500 and words[5] & 0xffff == 25
    assert words[37] == 0x3c08000a and words[38] == 0x3508000a
    registers = {8: (1, 0), 9: (0, 1), 0: (0, 0)}
    for word in words[12:18]:
        rs, rt, rd, shift, fn = (word >> 21) & 31, (word >> 16) & 31, (word >> 11) & 31, (word >> 6) & 31, word & 63
        assert word >> 26 == 0
        if fn == 0:
            registers[rd] = tuple(value << shift for value in registers[rt])
        else:
            assert fn == 0x21
            registers[rd] = tuple(a + b for a, b in zip(registers[rs], registers[rt]))
    assert registers[8] == (10, 0) and registers[9] == (0, 10)
    assert receipt['packet_bytes'] == 20 and receipt['advance_width'] == 12


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('stage', type=Path)
    parser.add_argument('renderer', type=Path)
    args = parser.parse_args()
    stage = args.stage.resolve()
    assert stage.is_relative_to(ROOT / 'work')
    JP_CONTROL_LENGTHS.update({3: 1, 8: 1, 10: 2, 17: 1})
    report = read(stage / 'report.json')
    codebooks = read(stage / 'codebooks.json')
    decisions = read(stage / 'display_changes.json')
    plan_path = ROOT / 'work/full_reinsertion_20261111_compact_final/preflight/candidate_bank_plans.json'
    assert hash_file(plan_path) == report['source_candidate_sha256']
    plans = read(plan_path)
    originals = read(ROOT / 'extracted/ps1_jp/text_blocks_phase4.json')
    global_indices = codebooks['global_indices']
    short = {int(code, 16): global_indices[ch] for ch, code in codebooks['singlebyte'].items()}
    native = {ch: int(code, 16) for ch, code in codebooks['native'].items()}
    aliases = codebooks['codepoint_aliases']
    packed = struct.unpack('<256H', (stage / 'singlebyte_indices.bin').read_bytes())
    assert all(packed[i] == short.get(i, 0xffff) for i in range(256))
    assert not short.keys() & set(native.values())
    assert not short.keys() & set(range(0xf8, 0x100))
    for font in report['fonts']:
        file = stage / font['payload']
        assert file.stat().st_size == font['bytes'] and hash_file(file) == font['sha256']
        indices = list(global_indices.values()) + list(codebooks['local_indices'][font['source']].values())
        assert len(indices) == len(set(indices)) == font['used_cells']
        assert all(i < 2040 and i & 511 < 500 for i in indices)
    verify_packet_builder(args.renderer)

    spans = 0
    pointers = 0
    cjk = 0
    preserved = 0
    for number, (plan, original, receipt) in enumerate(zip(plans, originals, report['banks'], strict=True)):
        source = original['source']
        assert source == plan['bank']['source'] == receipt['source']
        assert original['section'] == plan['bank']['section'] == receipt['section']
        path = stage / receipt['payload']
        data = path.read_bytes()
        assert hashlib.sha256(data).hexdigest() == receipt['sha256'] and len(data) <= receipt['budget']
        assert struct.unpack_from('<H', data)[0] == original['pointer_table_size']
        mapping = read(stage / 'text' / f'{number:03d}_pointers.json')
        indices = {**global_indices, **codebooks['local_indices'].get(source, {})}
        targets = {entry['row_id']: entry for entry in plan['entries']}
        for row, saved in zip(original['rows'], mapping, strict=True):
            assert saved['row_id'] == row['id'] and saved['pointer_indices'] == row['pointer_indices']
            start = saved['offset']
            end = start + saved['length']
            assert original['pointer_table_size'] <= start < end <= len(data)
            for pointer in row['pointer_indices']:
                assert struct.unpack_from('<H', data, pointer * 2)[0] == start
                pointers += 1
            raw = data[start:end]
            entry = targets.get(row['id'])
            spans += 1
            if not entry or entry.get('preserve_raw_bytes'):
                assert raw == bytes.fromhex(row['raw_hex'])
                preserved += 1
                continue
            text = decisions.get(entry['unit_id'], {}).get('even10_display', entry['target'])
            pos = 0
            for part in TOKEN.split(text):
                if part.startswith(('<C:', '<RAW:')):
                    kind, value, width = read_token(raw, pos, short)
                    assert (kind, value) == ('control', bytes.fromhex(part.split(':')[1][:-1]))
                    pos += width
                    continue
                for ch in part:
                    kind, value, width = read_token(raw, pos, short)
                    if ch in native:
                        assert (kind, value) == ('native', native[ch])
                    else:
                        assert (kind, value) == ('cjk', indices[aliases.get(ch, ch)])
                        cjk += 1
                    pos += width
            assert pos == len(raw)
    result = {'font_payload_hashes_verified': len(report['fonts']), 'full_stream_spans_verified': spans,
              'pointer_references_verified': pointers, 'cjk_glyphs_decoded_and_bound_to_atlas_indices': cjk,
              'raw_rows_verified': preserved, 'all_text_banks_fit': True, 'short_code_indices_are_global': True,
              'mips_uv_expressions': ['10*column', '10*row'], 'standard_20_byte_packet_size': True,
              'opaque_ff_scope': 'One byte retained in the offline model',
              'runtime_decoder_hooks_installed': False, 'runtime_verified': False}
    save(stage / 'independent_verification.json', result)
    print(result)


if __name__ == '__main__':
    main()
