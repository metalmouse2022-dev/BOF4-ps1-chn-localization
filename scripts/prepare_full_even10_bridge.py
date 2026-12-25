"""Link the guarded decoder to the 10px packet builder and whole-glyph copy."""

import argparse
import hashlib
from pathlib import Path
import struct

import capstone

from phase1_inventory import ROOT, save
from prepare_even_sprt_candidate import packet
from stage_full_even10 import encode_index, hash_file, read


def link(decoder, renderer):
    words, labels, fixups = [], {}, []

    def i(op, rs, rt, immediate):
        words.append(op << 26 | rs << 21 | rt << 16 | immediate & 0xffff)

    def r(rs, rt, rd, fn):
        words.append(rs << 21 | rt << 16 | rd << 11 | fn)

    def mark(name):
        labels[name] = len(words)

    def branch(op, rs, rt, target):
        fixups.append((len(words), target))
        i(op, rs, rt, 0)

    def call(target):
        branch(1, 0, 17, target)  # bal
        words.append(0)

    def finish(frame):
        i(35, 29, 31, frame - 4)
        words.append(0)
        r(31, 0, 0, 8)
        i(9, 29, 29, frame)

    # draw(a0=packet, a1=XY, a2=text, a3=shade;
    #      stack+16=readable, +20=table, +24=translated).
    # v0=consumed or decoder status. v1=packet size (0 for transparent).
    mark('draw')
    i(9, 29, 29, -40)
    i(43, 29, 31, 36)
    i(43, 29, 4, 16)
    i(43, 29, 5, 20)
    i(43, 29, 7, 24)
    r(6, 0, 4, 0x21)
    i(35, 29, 5, 56)
    i(35, 29, 6, 60)
    i(35, 29, 7, 64)
    call('decode')
    branch(1, 2, 0, 'draw_return')  # bltz
    r(2, 0, 6, 0x21)
    i(43, 29, 3, 28)
    i(35, 29, 4, 16)
    i(35, 29, 5, 20)
    i(35, 29, 7, 24)
    call('packet')
    r(2, 0, 3, 0x21)
    i(35, 29, 2, 28)
    mark('draw_return')
    finish(40)

    # copy(a0=destination, a1=text, a2=readable, a3=writable;
    #      stack+16=table, +20=translated). Reserve space for a later NUL.
    # v0=consumed or -1 delegate / -2 malformed / -3 no room.
    mark('copy')
    i(9, 29, 29, -32)
    i(43, 29, 31, 28)
    i(43, 29, 4, 16)
    i(43, 29, 5, 20)
    i(43, 29, 7, 24)
    r(5, 0, 4, 0x21)
    r(6, 0, 5, 0x21)
    i(35, 29, 6, 48)
    i(35, 29, 7, 52)
    call('decode')
    branch(1, 2, 0, 'copy_return')
    i(35, 29, 8, 24)
    i(35, 29, 9, 16)
    r(3, 8, 8, 0x2b)  # sltu: consumed < writable
    branch(4, 8, 0, 'no_room')
    i(35, 29, 10, 20)
    words.append(0)    # load delay for source pointer
    i(36, 10, 8, 0)
    i(9, 0, 11, 1)
    branch(4, 3, 11, 'store_first')
    words.append(0)
    i(36, 10, 11, 1)
    words.append(0)
    i(40, 9, 11, 1)    # both bytes already read, even if buffers overlap
    mark('store_first')
    i(40, 9, 8, 0)
    r(3, 0, 2, 0x21)
    branch(4, 0, 0, 'copy_return')
    words.append(0)
    mark('no_room')
    i(9, 0, 2, -3)
    i(9, 0, 3, 0)
    mark('copy_return')
    finish(32)

    mark('decode')
    words.extend(struct.unpack(f'<{len(decoder) // 4}I', decoder))
    mark('packet')
    words.extend(struct.unpack(f'<{len(renderer) // 4}I', renderer))
    for position, target in fixups:
        displacement = labels[target] - position - 1
        assert -32768 <= displacement <= 32767
        words[position] |= displacement & 0xffff
    return words, labels


def evaluate(words, entry, arguments, stack_arguments, raw, table, destination, size):
    """Check the saved bridge's instructions against bounded host memory."""
    stack = 0xa00
    memory = bytearray(b'\xcd' * 0xc00)
    memory[0x100:0x100 + len(raw)] = raw
    memory[0x400:0x600] = table
    for n, value in enumerate(stack_arguments):
        struct.pack_into('<I', memory, stack + 16 + 4 * n, value)
    readable = ((0x100, 0x100 + len(raw)), (0x400, 0x600), (stack - 40, stack + 28))
    written = []
    regs = [0] * 32
    regs[4:8] = arguments
    regs[29], regs[31] = stack, len(words) * 4
    hi = lo = 0
    pc = entry
    branch = None
    load = None
    for _ in range(len(words) * 2):
        if pc == len(words):
            assert regs[29] == stack
            result = regs[2] - (1 << 32) if regs[2] >> 31 else regs[2]
            return result, regs[3], bytes(memory[destination:destination + size]), written
        word = words[pc]
        op, rs, rt, rd = word >> 26, word >> 21 & 31, word >> 16 & 31, word >> 11 & 31
        uimm = word & 0xffff
        simm = uimm - 0x10000 if uimm & 0x8000 else uimm
        a, b = regs[rs], regs[rt]
        following = pc + 1 if branch is None else branch
        branch = None
        if load:
            regs[load[0]] = load[1]
            load = None
        if op in (1, 4, 5):
            if op == 1:
                assert rt in (0, 17)
                taken = bool(a >> 31) if rt == 0 else not a >> 31
                if rt == 17:
                    regs[31] = (pc + 2) * 4
            else:
                taken = (a == b) == (op == 4)
            branch = pc + 1 + simm if taken else pc + 2
        elif op == 9:
            regs[rt] = (a + simm) & 0xffffffff
        elif op == 11:
            regs[rt] = int(a < (simm & 0xffffffff))
        elif op == 12:
            regs[rt] = a & uimm
        elif op == 13:
            regs[rt] = a | uimm
        elif op == 15:
            regs[rt] = uimm << 16
        elif op in (35, 36, 37):
            width = {35: 4, 36: 1, 37: 2}[op]
            address = a + simm
            assert any(start <= address and address + width <= end for start, end in readable)
            load = (rt, int.from_bytes(memory[address:address + width], 'little'))
        elif op in (40, 43):
            width = 1 if op == 40 else 4
            address = a + simm
            assert (stack - 40 <= address and address + width <= stack) or (
                destination <= address and address + width <= destination + size)
            memory[address:address + width] = b.to_bytes(4, 'little')[:width]
            if address < stack - 40:
                written.extend(range(address - destination, address - destination + width))
        else:
            assert op == 0
            fn = word & 63
            if fn == 0:
                regs[rd] = (b << (word >> 6 & 31)) & 0xffffffff
            elif fn == 2:
                regs[rd] = b >> (word >> 6 & 31)
            elif fn == 8:
                branch = a // 4
            elif fn == 16:
                regs[rd] = hi
            elif fn == 18:
                regs[rd] = lo
            elif fn == 27:
                lo, hi = divmod(a, b)
            elif fn == 0x21:
                regs[rd] = (a + b) & 0xffffffff
            elif fn == 0x23:
                regs[rd] = (a - b) & 0xffffffff
            elif fn == 0x2b:
                regs[rd] = int(a < b)
            else:
                assert fn == 0x25
                regs[rd] = a | b
        regs[0] = 0
        pc = following
    raise AssertionError('Bridge did not return')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    root = ROOT / 'work/full_font_engine'
    stage = ROOT / 'work/full_even10_20261111_v2'
    decoder_path = root / 'guarded_decoder_20261111_v1/guarded_cjk_decode.bin'
    renderer_path = root / 'even10_sprt_20261111_v1/cjk_even_packet_builder.bin'
    table_path = stage / 'singlebyte_indices.bin'
    assert hash_file(decoder_path) == read(decoder_path.parent / 'verification.json')['decoder_sha256']
    assert hash_file(renderer_path) == read(renderer_path.parent / 'verification.json')['builder_sha256']
    assert hash_file(table_path) == read(decoder_path.parent / 'verification.json')['table_sha256']
    table = table_path.read_bytes()
    words, labels = link(decoder_path.read_bytes(), renderer_path.read_bytes())
    draw_tests = copy_tests = 0
    samples = [(encode_index(index), index, 1) for index in (0, 499, 512, 1011, 1024, 1523, 1536, 2035)]
    samples += [(bytes((code,)), index, 1) for code, index in enumerate(struct.unpack('<256H', table)) if index != 0xffff]
    samples += [(b'', -2, 1), (b'\xf8', -2, 1), (b'\xf8\x00', -2, 1), (b'\xf8\xff', -2, 1),
                (b'\x13\xff', -2, 1), (b'\xff', -1, 1), (b'\xf8\x41', -1, 0), (b'\x12\x01', -1, 0)]
    for raw, index, mode in samples:
        xy = 0x00400020
        for shade in (0x00f800f8, 0x01000000, 0x02000000):
            result, length, saved, writes = evaluate(words, labels['draw'], [0x200, xy, 0x100, shade],
                                                      [len(raw), 0x400, mode], raw, table, 0x200, 20)
            expected = packet(xy, index, shade, 10) if index >= 0 and not shade & 0x02000000 else b''
            assert result == (len(raw) if index >= 0 else index) and length == len(expected)
            assert saved == expected.ljust(20, b'\xcd') and sorted(writes) == list(range(len(expected)))
            draw_tests += 1
        for space in range(4):
            result, count, saved, writes = evaluate(words, labels['copy'], [0x200, 0x100, len(raw), space],
                                                     [0x400, mode], raw, table, 0x200, space)
            expected = raw if index >= 0 and len(raw) < space else b''
            assert result == (len(expected) if expected else index if index < 0 else -3)
            assert count == len(expected) and saved == expected.ljust(space, b'\xcd')
            assert sorted(writes) == list(range(len(expected)))
            copy_tests += 1
    out = args.output.resolve()
    assert out.is_relative_to(ROOT / 'work')
    out.mkdir(parents=True, exist_ok=False)
    code = struct.pack(f'<{len(words)}I', *words)
    path = out / 'even10_bridge.bin'
    path.write_bytes(code)
    cs = capstone.Cs(capstone.CS_ARCH_MIPS, capstone.CS_MODE_MIPS32 | capstone.CS_MODE_LITTLE_ENDIAN)
    listing = list(cs.disasm(code, 0))
    assert len(listing) * 4 == len(code)
    (out / 'even10_bridge.asm').write_text('\n'.join(f'{i.address:04x} {i.mnemonic} {i.op_str}' for i in listing) + '\n', 'utf-8')
    receipt = {'code_bytes': len(code), 'table_bytes': len(table), 'image_sha256': hash_file(path),
               'table_sha256': hash_file(table_path), 'entry_offsets': {k: v * 4 for k, v in labels.items()},
               'draw_tests_passed': draw_tests, 'bounded_copy_tests_passed': copy_tests,
               'new_game_ram_address_assigned': False, 'installed_in_game': False, 'runtime_tested': False,
               'scope': 'Host evaluation of linked instructions. Packet queue, text origin and live color still supplied by caller.'}
    save(out / 'verification.json', receipt)
    print(receipt)


if __name__ == '__main__':
    main()
