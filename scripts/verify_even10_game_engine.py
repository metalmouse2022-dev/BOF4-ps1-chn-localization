"""Run linked MIPS hooks with a host memory model and explicit GPU stubs."""

import argparse
import hashlib
from pathlib import Path
import struct

from build_even10_game_engine import (FRAME_INDEX, PACKET_CURSOR, POLYGONS, RESIDENT,
                                      SECTION_INFO, SELECTED_FILE, TEXT_WINDOWS)
from phase1_inventory import save
from patch_title_art import CREDIT_SIZE, CREDIT_UV, CREDIT_XY
from stage_full_even10 import encode_index, read


RETURN = 0x80008000
STACK = 0x801fff00
MASK = 0xffffffff


def signed(value, bits=32):
    return (value ^ (1 << (bits - 1))) - (1 << (bits - 1))


class Host:
    def __init__(self, exe):
        self.ram = bytearray(0x200000)
        self.write(struct.unpack_from('<I', exe, 0x18)[0], exe[2048:])
        self.pages = []

    def memory(self, address, size):
        assert 0x80000000 <= address <= 0x80200000 - size, hex(address)
        return address - 0x80000000

    def write(self, address, data):
        start = self.memory(address, len(data))
        self.ram[start:start + len(data)] = data

    def put(self, address, value, size=4):
        self.write(address, (value & ((1 << (size * 8)) - 1)).to_bytes(size, 'little'))

    def get(self, address, size=4):
        start = self.memory(address, size)
        return int.from_bytes(self.ram[start:start + size], 'little')

    def run(self, entry, args=(), regs=None, stops=(RETURN,)):
        r = [0] * 32
        r[4:4 + len(args)] = args
        r[29], r[31] = STACK, RETURN
        for n, value in (regs or {}).items():
            r[n] = value
        pc, branch, pending = entry, None, None
        hi = lo = 0
        for _ in range(120000):
            if pc in stops:
                return pc, r
            if pc == 0x80138004:  # Native 12-byte page command. No GPU execution.
                pointer = self.get(PACKET_CURSOR)
                self.put(pointer, 0x02000000)
                self.put(PACKET_CURSOR, pointer + 12)
                self.pages.append(r[4])
                pc = r[31]
                continue
            word = self.get(pc)
            op, rs, rt, rd = word >> 26, word >> 21 & 31, word >> 16 & 31, word >> 11 & 31
            imm = word & 0xffff
            si = signed(imm, 16)
            left, right = r[rs], r[rt]
            following = pc + 4 if branch is None else branch
            branch = None
            if pending:
                r[pending[0]] = pending[1]
                pending = None
            if op in (2, 3):
                branch = ((pc + 4) & 0xf0000000) | ((word & 0x3ffffff) << 2)
                if op == 3:
                    r[31] = pc + 8
            elif op in (1, 4, 5, 6, 7):
                if op == 1:
                    assert rt in (0, 1, 17), hex(pc)
                    take = signed(left) < 0 if rt == 0 else signed(left) >= 0
                    if rt == 17:
                        r[31] = pc + 8
                else:
                    take = {4: left == right, 5: left != right, 6: signed(left) <= 0,
                            7: signed(left) > 0}[op]
                branch = pc + 4 + si * 4 if take else pc + 8
            elif op in (8, 9, 10, 11, 12, 13, 14, 15):
                r[rt] = {8: (left + si) & MASK, 9: (left + si) & MASK,
                         10: int(signed(left) < si), 11: int(left < si & MASK),
                         12: left & imm, 13: left | imm, 14: left ^ imm, 15: imm << 16}[op]
            elif op in (32, 33, 35, 36, 37):
                size = {32: 1, 33: 2, 35: 4, 36: 1, 37: 2}[op]
                address = (left + si) & MASK
                assert address % size == 0, (hex(pc), hex(address))
                value = self.get(address, size)
                pending = (rt, signed(value, size * 8) & MASK if op in (32, 33) else value)
            elif op in (40, 41, 43):
                size = {40: 1, 41: 2, 43: 4}[op]
                address = (left + si) & MASK
                assert address % size == 0, (hex(pc), hex(address))
                self.put(address, right, size)
            else:
                assert op == 0, (hex(pc), hex(word))
                fn = word & 63
                shift = word >> 6 & 31
                if fn in (8, 9):
                    branch = left
                    if fn == 9:
                        r[rd] = pc + 8
                elif fn in (24, 25):
                    value = signed(left) * signed(right) if fn == 24 else left * right
                    hi, lo = (value >> 32) & MASK, value & MASK
                elif fn == 27:
                    lo, hi = divmod(left, right)
                else:
                    values = {0: (right << shift) & MASK, 2: right >> shift,
                              3: (signed(right) >> shift) & MASK, 16: hi, 18: lo,
                              0x21: (left + right) & MASK, 0x23: (left - right) & MASK,
                              0x24: left & right, 0x25: left | right, 0x26: left ^ right,
                              0x2a: int(signed(left) < signed(right)), 0x2b: int(left < right)}
                    assert fn in values, (hex(pc), hex(word))
                    r[rd] = values[fn]
            r[0] = 0
            pc = following
        raise AssertionError(f'Instruction limit from {entry:08x}, stopped at {pc:08x}')


def test_loader(h, state):
    checks = 0
    for index, (base, end) in enumerate(TEXT_WINDOWS):
        h.put(SECTION_INFO + 4, end - base)
        h.put(SECTION_INFO + 8, base)
        h.put(SECTION_INFO + 16, 0, 2)
        _, regs = h.run(0x80134170)
        assert regs[2] == 1 and h.get(state + index * 4) == end
        checks += 1
    # A spell overlay overlaps the fourth bank, with a different start.
    h.put(SECTION_INFO + 4, 0x7ff4)
    h.put(SECTION_INFO + 8, 0x801e6800)
    h.run(0x80134170)
    assert h.get(state + 12) == 0 and h.get(state + 8) != 0
    checks += 1
    h.put(SECTION_INFO + 8, 0x1c000200)
    h.put(SECTION_INFO + 16, 3, 2)
    for file, ready in ((0x2d9, 0), (0x243, 1)):
        h.put(SELECTED_FILE, file, 2)
        h.run(0x80134170)
        assert h.get(state + 16) == ready
        checks += 1
    return checks


def test_palette(h, address):
    rect, pixels = 0x80009500, 0x80009600
    # A partial update that spans row 240 and includes CLUT IDs 0, 1, 2.
    h.write(rect, struct.pack('<4H', 1, 239, 33, 2))
    h.write(pixels, b'\0' * 132)
    for n, color in enumerate((0x7c1f, 0x8000, 0x0000)):
        h.put(pixels + 66 + 32 * n, color, 2)
    _, regs = h.run(0x801634b8, (rect, pixels), stops=(0x801634c0,))
    assert regs[4:6] == [rect, pixels] and regs[29] == STACK - 32
    assert [h.get(address + n * 4) for n in range(4)] == [
        0x00f800f8, 0x01000000, 0x02000000, 0x00808080]
    h.write(rect, struct.pack('<4H', 0, 241, 64, 1))
    h.run(0x801634b8, (rect, pixels), stops=(0x801634c0,))
    assert h.get(address) == 0x00f800f8
    h.put(address, 0x00808080)
    return 2


def test_draw(h, state, vectors):
    start = TEXT_WINDOWS[0][0] + 0x100
    queue = 0x80022000
    checks = 0
    for pointer, raw, index in vectors:
        h.write(pointer, raw + b'\x00')
        h.put(PACKET_CURSOR, queue)
        h.put(FRAME_INDEX, 0, 1)
        h.put(0x8010ecf8, queue - 4)  # Layer 1's native queue tail pointer.
        h.put(queue - 4, 0xffffff)
        h.put(STACK + 16, pointer)
        h.pages.clear()
        _, regs = h.run(0x80138900, (16, 32, 0, 1))
        assert regs[29] == STACK
        if index is None:
            assert h.pages == [0] and h.get(PACKET_CURSOR) == queue + 12 + 20
            continue
        assert regs[2] == pointer + len(raw), (hex(pointer), raw.hex(), hex(regs[2]))
        assert h.pages == [0, 1] and h.get(PACKET_CURSOR) == queue + 24 + 20
        packet = queue + 24
        col, row = (index & 511) % 25, (index & 511) // 25
        assert h.get(packet + 4) == 0x66808080
        assert h.get(packet + 8) == 0x00200010
        assert h.get(packet + 12) == ((0x37b8 + (index >> 9)) << 16) | (row * 10 << 8) | col * 10
        assert h.get(packet + 16) == 0x000a000a
        checks += 1
    h.put(PACKET_CURSOR, 0x80024fcc - 32)
    h.put(STACK + 16, start)
    h.write(start, vectors[0][1] + b'\0')
    h.pages.clear()
    h.run(0x80138900, (16, 32, 0, 1))
    assert h.pages == [0] and h.get(PACKET_CURSOR) == 0x80024fcc - 20
    h.put(state + 16, 0)
    h.put(PACKET_CURSOR, queue)
    h.pages.clear()
    h.run(0x80138900, (16, 32, 0, 1))
    assert h.pages == [0] and h.get(PACKET_CURSOR) == queue + 12
    h.put(state + 16, 1)
    return checks + 2


def test_advance_and_copy(h, vectors):
    box = 0x80115e2c
    h.put(0x80115ecc, box)
    target = 0x80009000
    checks = 0
    for pointer, raw, index in vectors:
        h.write(pointer, raw + b'\0')
        h.put(box + 16, pointer)
        step_target, _ = h.run(0x80144584, regs={2: pointer, 17: 0x80110000},
                               stops=(0x80144c18, 0x8014458c))
        if index is None:
            assert step_target == 0x8014458c and h.get(box + 16) == pointer
        else:
            assert step_target == 0x80144c18 and h.get(box + 16) == pointer + len(raw) - 1
            _, regs = h.run(0x80144414, regs={16: pointer}, stops=(0x80144438,))
            assert regs[16] == pointer + len(raw) - 1
        for width, expected in ((0x80139164, 1), (0x80139214, 12)):
            _, regs = h.run(width, (pointer,))
            assert regs[2] == expected and regs[29] == STACK
        if index is None:
            copied = raw
        elif index < 500:
            copied = (0x1200 + index).to_bytes(2, 'big')
        else:
            copied = bytes((0x1d, 0x20 + (index >> 7), 0x20 + (index & 127)))
        for limit in range(1, 5):
            h.write(target, b'\xcd' * 8)
            _, regs = h.run(0x80139344, (limit, pointer, target))
            expected = copied if limit >= len(copied) else b''
            assert regs[29] == STACK
            assert h.get(target, 8).to_bytes(8, 'little') == (expected + b'\0').ljust(8, b'\xcd')
            checks += 1
    return checks


def test_names(h, vectors):
    record = 0x8011264c
    target = 0x80009000
    native = 0x80112000
    source = vectors[0][0]
    code, index = vectors[0][1:]
    canonical = (0x1200 + index).to_bytes(2, 'big') if index < 500 else bytes((
        0x1d, 0x20 + (index >> 7), 0x20 + (index & 127)))
    h.write(native, b'\xf8\x00')
    _, regs = h.run(0x80139090, (0, 8, native))
    assert regs[2] == record + 1 and h.get(record, 2) == 0x00f8
    h.write(source, b'\x07\x00' + code + b'\0')
    h.write(target, b'\xcd' * 12)
    h.run(0x80139344, (8, source, target))
    expected = b'\xf8' + canonical + b'\0'
    assert h.get(target, 12).to_bytes(12, 'little') == expected.ljust(12, b'\xcd')
    for maximum in (0, 1, len(canonical), 32, 255):
        h.write(record, b'\xcd' * 33)
        h.write(source, code * 15 + b'\0')
        _, regs = h.run(0x80139090, (0, maximum, source))
        expected = canonical * min(15, min(maximum, 31) // len(canonical))
        assert h.get(record, 33).to_bytes(33, 'little') == (expected + b'\0').ljust(33, b'\xcd')
        assert regs[2] == record + len(expected) and regs[29] == STACK
    return 7


def test_polygon(h, vectors):
    packet = 0x80022800
    h.put(PACKET_CURSOR, packet)
    checks = 0
    for n, (entry, dispatch, finish, _) in enumerate(POLYGONS):
        _, regs = h.run(entry, (4, 0x80010100), stops=(entry + 8,))
        assert regs[29] == STACK - 40 and regs[4:6] == [4, 0x80010100]
        for pointer, raw, index in vectors:
            h.write(pointer, raw + b'\0')
            h.write(packet, b'\xcd' * 40)
            stop, _ = h.run(dispatch, regs={17: pointer, 18: 0x80110000}, stops=(finish, dispatch + 8))
            if index is None:
                assert stop == dispatch + 8 and h.get(packet, 40) == int.from_bytes(b'\xcd' * 40, 'little')
            else:
                assert stop == finish
                u, v = (index & 511) % 25 * 10, (index & 511) // 25 * 10
                assert [h.get(packet + off, 2) for off in (12, 20, 28, 36)] == [
                    (v << 8) | u, (v << 8) | (u + 9), ((v + 9) << 8) | u, ((v + 9) << 8) | (u + 9)]
                assert h.get(packet + 14, 2) == 0x37b8 + (index >> 9)
                assert h.get(packet + 22, 2) == 0x2e
                assert h.get(packet + 4) == 0x00808080
            checks += 1
        h.put(PACKET_CURSOR, 0x80024fcc - 52)
        h.run(entry, (4, 0x80010100))
        h.put(PACKET_CURSOR, packet)
    return checks


def test_name_display(h, labels, rows):
    original = 0x80112000
    cursor = 0x80022000
    bank = TEXT_WINDOWS[0][0] + 0x100
    h.put(labels['state'] + 16, 1)
    for row in rows:
        raw = bytes.fromhex(row['raw'])
        encoded = bytes.fromhex(row['encoded'])
        h.write(original, raw)
        _, regs = h.run(labels['display_name'], (original,))
        assert regs[2] != original and h.get(regs[2], len(encoded)).to_bytes(len(encoded), 'little') == encoded
        h.write(bank, raw)
        _, regs = h.run(labels['display_name'], (bank,))
        assert regs[2] == bank
    for jp in ('ニーナ', 'めだまグミ'):
        row = next(row for row in rows if row['jp'] == jp)
        raw = bytes.fromhex(row['raw'])
        h.write(original, raw)
        h.put(STACK + 16, original)
        h.put(PACKET_CURSOR, cursor)
        h.put(0x8010ecf8, cursor - 4)
        h.put(cursor - 4, 0xffffff)
        h.pages.clear()
        _, regs = h.run(0x80138900, (16, 32, 0, 6 if jp == 'ニーナ' else 8))
        assert regs[2] == original + len(raw.rstrip(b'\0'))
        assert h.pages == [0, 1] and h.get(PACKET_CURSOR) == cursor + 24 + 20 * len(row['zh'])
    h.write(0x8011294c, bytes.fromhex(next(row for row in rows if row['jp'] == 'ニーナ')['raw']))
    h.write(bank, b'\x04\x00\x12\x00\0')
    h.put(STACK + 16, bank)
    h.put(PACKET_CURSOR, cursor)
    h.put(0x8010ecf8, cursor - 4)
    h.put(cursor - 4, 0xffffff)
    h.pages.clear()
    _, regs = h.run(0x80138900, (16, 32, 0, 255))
    assert regs[2] == bank + 4 and h.get(PACKET_CURSOR) == cursor + 24 + 20 * 3
    return len(rows) * 2 + 3


def test_title_credit(h, entry, xy=CREDIT_XY):
    for start, expected_extra in ((0x80022000, 20), (0x80024fcc - 40, 0)):
        h.put(PACKET_CURSOR, start)
        h.put(0x8010ed00, start - 4)
        h.put(start - 4, 0xffffff)
        h.put(start, 0x04000000)
        _, regs = h.run(entry, (3, 20))
        assert regs[29] == STACK and h.get(PACKET_CURSOR) == start + 20 + expected_extra
        if expected_extra:
            assert h.get(start + 24) == 0x64808080
            assert h.get(start + 28) == (xy[0] | xy[1] << 16)
            assert h.get(start + 32) == (0x7d000000 | CREDIT_UV[0] | CREDIT_UV[1] << 8)
            assert h.get(start + 36) == (CREDIT_SIZE[0] | CREDIT_SIZE[1] << 16)
    return 2


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('engine', type=Path)
    parser.add_argument('--display-names', type=Path)
    args = parser.parse_args()
    engine = args.engine.resolve()
    source = read(engine / 'verification.json')
    exe = (engine / 'SLPS_027.28.candidate').read_bytes()
    digest = hashlib.sha256(exe).hexdigest()
    assert digest == source['sha256']
    host = Host(exe)
    labels = source['entries']
    state = labels['state']
    table = RESIDENT + 652
    short = next((n, host.get(table + n * 2, 2)) for n in range(0x86, 0xf8)
                 if host.get(table + n * 2, 2) != 0xffff)
    start = TEXT_WINDOWS[0][0] + 0x100
    raw_native = 0x80112000
    vectors = [(start, bytes((short[0],)), short[1])]
    vectors += [(start, encode_index(i), i) for i in (0, 499, 512, 1011, 1024, 1536, 2035)]
    vectors += [(raw_native, bytes((short[0],)), None),
                (raw_native, bytes((0x1d, 0x2c, 0x20)), 1536)]
    result = {'engine_sha256': digest, 'loader_transition_checks': test_loader(host, state),
              'palette_upload_checks': test_palette(host, labels['shades']),
              'linked_ordinary_draw_checks': test_draw(host, state, vectors),
              'reveal_width_copy_checks': test_advance_and_copy(host, vectors),
              'native_variable_and_name_checks': test_names(host, vectors),
              'polygon_texture_and_budget_checks': test_polygon(host, vectors),
              'gpu_page_call_stubbed': True, 'ps1_runtime_tested': False}
    if source.get('display_names', 0):
        names = read(args.display_names)['entries']
        assert len(names) == source['display_names']
        result['display_name_and_cursor_checks'] = test_name_display(host, labels, names)
        result['title_credit_queue_checks'] = test_title_credit(host, labels['title_credit'])
    save(engine / 'host_verification.json', result)
    print(result)


if __name__ == '__main__':
    main()
