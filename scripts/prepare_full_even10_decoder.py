"""Generate and check the shared guarded CJK decoder for the full 10px codec."""

import argparse
import hashlib
from pathlib import Path
import struct

import capstone

from phase1_inventory import ROOT, save
from stage_full_even10 import encode_index, hash_file


def assemble():
    # a0=input, a1=readable bytes, a2=aligned 256*u16 short-code table,
    # a3=translated-stream flag. v0=index, -1=delegate, -2=invalid.
    # v1=number of bytes consumed for a glyph, zero otherwise.
    words, labels, fixups = [], {}, []

    def i(op, rs, rt, value):
        words.append(op << 26 | rs << 21 | rt << 16 | value & 0xffff)

    def r(rs, rt, rd, shift, function):
        words.append(rs << 21 | rt << 16 | rd << 11 | shift << 6 | function)

    def branch(op, rs, rt, name):
        fixups.append((len(words), name))
        i(op, rs, rt, 0)

    def mark(name):
        labels[name] = len(words)

    def nop():
        words.append(0)

    def jump_back():
        r(31, 0, 0, 0, 8)

    branch(4, 7, 0, 'delegate')
    i(9, 0, 3, 0)
    branch(4, 5, 0, 'invalid')
    nop()
    i(36, 4, 8, 0)
    nop()
    i(9, 8, 9, -0x12)
    i(11, 9, 10, 2)
    branch(5, 10, 0, 'native_pair')
    i(11, 5, 11, 2)
    i(9, 8, 9, -0xf8)
    i(11, 9, 10, 7)
    branch(5, 10, 0, 'extended_pair')
    nop()
    r(0, 8, 9, 1, 0)
    r(6, 9, 9, 0, 0x21)
    i(37, 9, 2, 0)
    i(13, 0, 10, 0xffff)
    branch(4, 2, 10, 'delegate')
    i(9, 0, 3, 1)
    branch(4, 0, 0, 'validate')
    nop()
    mark('native_pair')
    branch(5, 11, 0, 'invalid')
    nop()
    i(36, 4, 8, 1)
    r(0, 9, 9, 8, 0)
    r(9, 8, 2, 0, 0x25)
    i(11, 2, 10, 504)
    branch(4, 10, 0, 'invalid')
    i(9, 0, 3, 2)
    branch(4, 0, 0, 'validate')
    nop()
    mark('extended_pair')
    branch(5, 11, 0, 'invalid')
    nop()
    i(36, 4, 8, 1)
    r(0, 9, 10, 8, 0)
    i(9, 8, 8, -0x20)
    i(11, 8, 11, 223)
    branch(4, 11, 0, 'invalid')
    r(0, 9, 11, 5, 0)
    r(10, 11, 10, 0, 0x23)
    r(10, 9, 10, 0, 0x23)
    r(10, 8, 2, 0, 0x21)
    i(9, 2, 2, 504)
    i(9, 0, 3, 2)
    mark('validate')
    i(11, 2, 10, 2040)
    branch(4, 10, 0, 'invalid')
    i(12, 2, 9, 511)
    i(11, 9, 10, 500)
    branch(4, 10, 0, 'invalid')
    nop()
    jump_back()
    nop()
    mark('delegate')
    i(9, 0, 3, 0)
    jump_back()
    i(9, 0, 2, -1)
    mark('invalid')
    i(9, 0, 3, 0)
    jump_back()
    i(9, 0, 2, -2)
    for position, target in fixups:
        words[position] |= (labels[target] - position - 1) & 0xffff
    return struct.pack(f'<{len(words)}I', *words)


def check_leaf(words, raw, short_table, translated):
    """Evaluate just this leaf's integer instructions and read boundaries."""
    regs = [0] * 32
    regs[4:8] = [0x1000, len(raw), 0x2000, translated]
    regs[31] = len(words)
    cursor = 0
    branch = None
    delayed_load = None
    for _ in range(len(words)):
        if cursor == len(words):
            v0 = regs[2] - (1 << 32) if regs[2] >> 31 else regs[2]
            return v0, regs[3]
        word = words[cursor]
        op, rs, rt, rd = word >> 26, word >> 21 & 31, word >> 16 & 31, word >> 11 & 31
        uimm = word & 0xffff
        simm = uimm - 0x10000 if uimm & 0x8000 else uimm
        a, b = regs[rs], regs[rt]
        following = cursor + 1 if branch is None else branch
        branch = None
        if delayed_load:
            register, value = delayed_load
            regs[register] = value
            delayed_load = None
        if op in (4, 5):
            branch = cursor + 1 + simm if (a == b) == (op == 4) else cursor + 2
        elif op == 9:
            regs[rt] = (a + simm) & 0xffffffff
        elif op == 11:
            regs[rt] = int(a < (simm & 0xffffffff))
        elif op == 12:
            regs[rt] = a & uimm
        elif op == 13:
            regs[rt] = a | uimm
        elif op == 36:
            offset = a + simm - 0x1000
            assert 0 <= offset < len(raw)
            delayed_load = (rt, raw[offset])
        elif op == 37:
            offset = a + simm - 0x2000
            assert offset % 2 == 0 and 0 <= offset < 512
            delayed_load = (rt, short_table[offset // 2])
        else:
            assert op == 0
            fn = word & 63
            if fn == 0:
                regs[rd] = (b << (word >> 6 & 31)) & 0xffffffff
            elif fn == 8:
                branch = a
            elif fn == 0x21:
                regs[rd] = (a + b) & 0xffffffff
            elif fn == 0x23:
                regs[rd] = (a - b) & 0xffffffff
            else:
                assert fn == 0x25
                regs[rd] = a | b
        regs[0] = 0
        cursor = following
    raise AssertionError('Decoder did not return')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('stage', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    table_path = args.stage / 'singlebyte_indices.bin'
    table = struct.unpack('<256H', table_path.read_bytes())
    assert sum(index != 0xffff for index in table) == 148
    binary = assemble()
    words = struct.unpack(f'<{len(binary) // 4}I', binary)
    assert check_leaf(words, b'', table, 0) == (-1, 0)
    assert check_leaf(words, b'', table, 1) == (-2, 0)
    for lead in range(256):
        assert check_leaf(words, bytes((lead,)), table, 0) == (-1, 0)
        expected = (-2, 0) if lead in (0x12, 0x13) or 0xf8 <= lead <= 0xfe else (
            (table[lead], 1) if table[lead] != 0xffff else (-1, 0))
        assert check_leaf(words, bytes((lead,)), table, 1) == expected
    pair_cases = 0
    for lead in (0x12, 0x13, *range(0xf8, 0xff)):
        for tail in range(256):
            index = (lead - 0x12) * 256 + tail if lead <= 0x13 else 504 + (lead - 0xf8) * 223 + tail - 0x20
            valid = (index < 504 if lead <= 0x13 else 0x20 <= tail <= 0xfe and index < 2040)
            expected = (index, 2) if valid and (index & 511) < 500 else (-2, 0)
            raw = bytes((lead, tail))
            assert check_leaf(words, raw, table, 1) == expected, raw.hex()
            if expected[1]:
                assert encode_index(index) == raw
            pair_cases += 1
    out = args.output.resolve()
    assert out.is_relative_to(ROOT / 'work')
    out.mkdir(parents=True, exist_ok=False)
    decoder = out / 'guarded_cjk_decode.bin'
    decoder.write_bytes(binary)
    cs = capstone.Cs(capstone.CS_ARCH_MIPS, capstone.CS_MODE_MIPS32 | capstone.CS_MODE_LITTLE_ENDIAN)
    instructions = list(cs.disasm(binary, 0))
    assert len(instructions) * 4 == len(binary)
    (out / 'guarded_cjk_decode.asm').write_text('\n'.join(f'{i.address:04x} {i.mnemonic} {i.op_str}' for i in instructions) + '\n', 'utf-8')
    report = {'decoder_bytes': len(binary), 'decoder_sha256': hashlib.sha256(binary).hexdigest(),
              'table_sha256': hash_file(table_path), 'tested_two_byte_cases': pair_cases,
              'tested_single_byte_cases_both_modes': 512, 'empty_cases': 2,
              'input': {'a0': 'text pointer', 'a1': 'remaining readable bytes',
                        'a2': 'aligned 512-byte short-code table', 'a3': 'translated stream flag'},
              'output': {'v0': 'CJK index, -1 delegate, -2 invalid', 'v1': 'consumed bytes, zero on delegate/invalid'},
              'no_external_call_or_memory_write': True, 'scope': 'Host evaluation of isolated leaf instructions',
              'installed_in_game': False, 'runtime_tested': False}
    save(out / 'verification.json', report)
    print(report)


if __name__ == '__main__':
    main()
