"""Adapt the verified v017 renderer to native 12px atlases."""

import struct

from compact import ROOT, STAGE, read
from layout import CELLS, SIZE, uv, uv_table
from bof4_formats import emi_sections
from build_even10_game_engine import (Mips, RESIDENT, PACKET_CURSOR, FRAME_INDEX, POLYGONS,
                                      TEXT_WINDOWS, assemble, patch_exe)
from build_regression_v015 import regression_checks
from build_title_v013 import CREDIT_NEW
from prepare_full_even10_bridge import link
from stage_full_even10 import encode_index, hash_file
from verify_even10_game_engine import Host, STACK, test_loader, test_palette


def make_packet(start):
    a = Mips(start)
    a.i(11, 't0', 'a2', 2048)
    a.branch(4, 't0', 'zero', 'reject')
    a.i(12, 't1', 'a2', 511)
    a.i(11, 't0', 't1', CELLS)
    a.branch(4, 't0', 'zero', 'reject')
    a.r(2, 't2', 'zero', 'a3', 25)
    a.branch(5, 't2', 'zero', 'reject')
    a.r(0, 't1', 'zero', 't1', 1)
    a.address('t0', 'uv')
    a.r(0x21, 't1', 't0', 't1')
    a.i(37, 't1', 't1', 0)
    a.r(2, 't2', 'zero', 'a2', 9)
    a.i(9, 't2', 't2', 0x37b8)
    a.r(2, 't3', 'zero', 'a3', 24)
    a.i(12, 't3', 't3', 1)
    a.r(0, 't3', 'zero', 't3', 6)
    a.r(0x21, 't2', 't2', 't3')
    a.r(0, 't2', 'zero', 't2', 16)
    a.r(0x25, 't1', 't2', 't1')
    a.i(43, 't1', 'a0', 12)
    a.i(43, 'a1', 'a0', 8)
    a.value('t0', 0x04000000)
    a.i(43, 't0', 'a0', 0)
    a.r(0, 't1', 'zero', 'a3', 8)
    a.r(2, 't1', 'zero', 't1', 8)
    a.value('t0', 0x66000000)
    a.r(0x25, 't1', 't0', 't1')
    a.i(43, 't1', 'a0', 4)
    a.value('t0', SIZE << 16 | SIZE)
    a.i(43, 't0', 'a0', 16)
    a.ret()
    a.i(9, 'v0', 'zero', 20)
    a.label('reject')
    a.ret()
    a.i(9, 'v0', 'zero', 0)
    a.label('uv')
    return a.binary() + uv_table(), a.labels['uv']


def replace_limit(raw, start, end, word):
    old = struct.pack('<I', word | 500)
    at = raw.index(old, start, end)
    assert raw.find(old, at + 4, end) == -1 and at % 4 == 0
    struct.pack_into('<I', raw, at, word | CELLS)


def engine(parent_exe, parent_game, table, names, old_names):
    assets = ROOT / 'work/full_font_engine'
    original = (ROOT / 'work/phase2/SLPS_027.28.original').read_bytes()
    bridge_dir = assets / 'even10_bridge_20261111_v1'
    receipt = read(bridge_dir / 'verification.json')
    old_bridge = (bridge_dir / 'even10_bridge.bin').read_bytes()
    old_table = (STAGE / 'singlebyte_indices.bin').read_bytes()
    old_payload, old_labels = assemble(old_bridge, old_table, receipt['entry_offsets'], old_names,
                                       credit_xy=CREDIT_NEW, repair_names=True)
    assert patch_exe(original, old_payload, old_labels)[0] == parent_exe

    decoder_path = assets / 'guarded_decoder_20261111_v1/guarded_cjk_decode.bin'
    assert hash_file(decoder_path) == read(decoder_path.parent / 'verification.json')['decoder_sha256']
    decoder = bytearray(decoder_path.read_bytes())
    replace_limit(decoder, 0, len(decoder), 0x2d2a0000)  # sltiu t2,t1,limit
    _, offsets = link(decoder, b'')
    packet, lookup = make_packet(RESIDENT + offsets['packet'] * 4)
    words, offsets = link(decoder, packet)
    bridge = struct.pack(f'<{len(words)}I', *words)
    entries = {key: value * 4 for key, value in offsets.items()}
    payload, labels = assemble(bridge, table, entries, names, credit_xy=CREDIT_NEW, repair_names=True)
    payload = bytearray(payload)
    replace_limit(payload, labels['decode_copied'] - RESIDENT,
                  labels['decode_copied_return'] - RESIDENT, 0x2d4a0000)  # sltiu t2,t2,limit

    # Keep the original effect vertex calculation. Replace only the packed UV
    # calculation and make the right/bottom texel inclusive at offset 11.
    uv_entry = labels['polygon_uv']
    a = Mips(uv_entry)
    a.i(12, 't0', 'a1', 511)
    a.r(0, 't0', 'zero', 't0', 1)
    a.value('t1', lookup)
    a.r(0x21, 't1', 't1', 't0')
    a.i(37, 't0', 't1', 0)
    a.nop()
    a.r(2, 't1', 'zero', 't0', 8)
    a.i(12, 't0', 't0', 255)
    replacement = a.binary().ljust(44, b'\0')
    pos = uv_entry - RESIDENT
    assert struct.unpack_from('<II', payload, pos) == (0x30a801ff, 0x24090019)
    payload[pos:pos + 44] = replacement
    for i, old, new in ((23, 9, 11), (25, 9 << 8, 11 << 8), (27, 9, 11)):
        word, = struct.unpack_from('<I', payload, pos + i * 4)
        assert word & 0xffff == old
        struct.pack_into('<I', payload, pos + i * 4, word & 0xffff0000 | new)

    exe, reserved, _ = patch_exe(original, bytes(payload), labels)
    for member in read(ROOT / 'work/phase1/ps1_emi_catalog.json'):
        for section in member['sections']:
            addr = int.from_bytes(bytes.fromhex(section['signature']), 'little')
            if addr & 0xffe00000 in (0x80000000, 0xa0000000):
                start = 0x80000000 | (addr & 0x1fffff)
                assert start + ((section['size'] + 2047) & ~2047) <= RESIDENT or start >= RESIDENT + reserved
    checks = regression_checks(exe, labels, names)
    checks.update(check_geometry(exe, labels, table))
    old_title = old_labels['title_credit']
    new_title = labels['title_credit']
    game_patch = patch_title_call(parent_game, exe, old_title, new_title)
    checks['title_overlay_call'] = {'old_target': hex(old_title), 'new_target': hex(new_title),
                                    'packets_written_bytes': 72}
    return exe, game_patch, reserved, checks


def patch_title_call(game, exe, old_target, new_target):
    # GAME.EMI makes this call from the title overlay, outside SLPS_027.28.
    section = emi_sections(game)[1]
    load = int.from_bytes(bytes.fromhex(section['signature']), 'little')
    assert load == 0x801aa000
    start = section['offset']
    overlay = bytearray(game[start:start + section['size']])
    call = 0x801ab1d4 - load
    previous = struct.pack('<I', 0x0c000000 | ((old_target >> 2) & 0x3ffffff))
    replacement = struct.pack('<I', 0x0c000000 | ((new_target >> 2) & 0x3ffffff))
    assert overlay[call:call+4] == previous
    overlay[call:call+4] = replacement

    host = Host(exe)
    host.write(load, overlay)
    cursor = 0x80022000
    host.put(PACKET_CURSOR, cursor)
    host.put(0x8010ed00, cursor - 4)
    host.put(cursor - 4, 0xffffff)
    _, registers = host.run(0x801ab11c)
    assert registers[29] == STACK and host.get(PACKET_CURSOR) == cursor + 72
    assert [host.get(cursor + n * 4) for n in (1, 5, 6, 7, 10, 11, 12, 14, 15, 16, 17)] == [
        0xe100009e, 0x01b00057, 0x7d00d000, 0x001800e8, 0x01b0013f, 0x7d00e800, 0x001800e0,
        0x64808080, CREDIT_NEW[1] << 16 | CREDIT_NEW[0], 0x7d00b800, 0x000c0058,
    ]
    return start + call, previous, replacement


def check_geometry(exe, labels, table):
    host = Host(exe)
    state = labels['state']
    checks = {'loader': test_loader(host, state), 'palette': test_palette(host, labels['shades'])}
    start, end = TEXT_WINDOWS[0]
    ptr, queue = start + 0x100, 0x80022000
    host.put(state, end)
    host.put(state + 16, 1)
    host.put(FRAME_INDEX, 0, 1)
    # Exercise a first and last cell of every physical region and each plane.
    indices = [plane * 512 + cell for plane in range(4) for cell in (0, 377, 378, 387, 388, CELLS - 1)]
    samples = [(encode_index(index), index) for index in indices]
    samples += [(bytes((code,)), index) for code, index in enumerate(struct.unpack('<256H', table))
                if index != 0xffff]
    for raw, index in samples:
        host.write(ptr, raw + b'\0')
        host.put(PACKET_CURSOR, queue)
        host.put(STACK + 16, ptr)
        host.put(0x8010ecf8, queue - 4)
        host.put(queue - 4, 0xffffff)
        host.pages.clear()
        _, regs = host.run(0x80138900, (16, 32, 0, 1))
        x, y = uv(index & 511)
        assert regs[2] == ptr + len(raw) and host.pages == [0, 1]
        assert host.get(PACKET_CURSOR) == queue + 44
        assert host.get(queue + 36) == (0x37b8 + (index >> 9)) << 16 | y << 8 | x
        assert host.get(queue + 40) == 0x000c000c
    host.write(ptr, encode_index(CELLS) + b'\0')
    _, regs = host.run(labels['decode_at_pointer'], (ptr,))
    assert regs[2] == 0xfffffffe
    for _, dispatch, finish, _ in POLYGONS:
        for index in indices:
            host.put(PACKET_CURSOR, queue)
            host.write(ptr, encode_index(index) + b'\0')
            host.write(queue, b'\0' * 40)
            host.run(dispatch, regs={17: ptr, 18: 0x80110000}, stops=(finish,))
            x, y = uv(index & 511)
            assert [host.get(queue + offset, 2) for offset in (12, 20, 28, 36)] == [
                y << 8 | x, y << 8 | (x + 11), (y + 11) << 8 | x, (y + 11) << 8 | (x + 11)]
    checks.update(ordinary_packets=len(samples), polygon_packets=len(indices) * len(POLYGONS), rejected_boundary=1)
    return checks
