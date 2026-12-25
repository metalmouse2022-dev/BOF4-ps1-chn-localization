"""Link the 10px font engine to the SLPS-02728 executable."""

import argparse
import hashlib
from pathlib import Path
import struct

from capstone import Cs, CS_ARCH_MIPS, CS_MODE_LITTLE_ENDIAN, CS_MODE_MIPS32

from bof4_formats import u32
from extract_text import JP_CONTROL_LENGTHS
from patch_title_art import CREDIT_SIZE, CREDIT_UV, CREDIT_XY
from phase1_inventory import ROOT, save
from stage_full_even10 import read


RESIDENT = 0x80177484
HEAP_BOUNDARY = RESIDENT - 4
PACKET_CURSOR = 0x8010ecc0
FRAME_INDEX = 0x8010ca04
SELECTED_FILE = 0x80114998
SECTION_INFO = 0x80114c94
TEXT_WINDOWS = ((0x80010000, 0x800136f8), (0x80016000, 0x8001a170),
                (0x8001a800, 0x8001bf4c), (0x801ec800, 0x801ee371))
NATIVE_ART_FILE = 0x2d9  # AREAD143.EMI, same texture destination as the font.
POLYGONS = (
    (0x80145d44, 0x80145dd4, 0x801466ec, 0x801467c8),
    (0x801467fc, 0x80146870, 0x8014717c, 0x80147340),
    (0x80147358, 0x801473cc, 0x80147cdc, 0x80147d8c),
)
WIDTHS = ((0x80139184, 0x801391fc), (0x80139234, 0x801392ac))


class Mips:
    registers = {name: n for n, name in enumerate((
        'zero at v0 v1 a0 a1 a2 a3 t0 t1 t2 t3 t4 t5 t6 t7 '
        's0 s1 s2 s3 s4 s5 s6 s7 t8 t9 k0 k1 gp sp fp ra').split())}

    def __init__(self, start):
        self.start = start
        self.words = []
        self.labels = {}
        self.fixups = []

    def label(self, name):
        self.labels[name] = self.start + 4 * len(self.words)

    def i(self, op, dst, src, value):
        r = self.registers
        self.words.append(op << 26 | r[src] << 21 | r[dst] << 16 | value & 0xffff)

    def r(self, fn, dst, lhs, rhs, shift=0):
        r = self.registers
        self.words.append(r[lhs] << 21 | r[rhs] << 16 | r[dst] << 11 | shift << 6 | fn)

    def nop(self):
        self.words.append(0)

    def value(self, dst, value):
        self.i(15, dst, 'zero', value >> 16)
        self.i(13, dst, dst, value)

    def address(self, dst, target):
        self.fixups.append((len(self.words), 'address', target))
        self.value(dst, 0)

    def branch(self, op, lhs, rhs, target):
        self.fixups.append((len(self.words), 'branch', target))
        self.i(op, rhs, lhs, 0)

    def jump(self, target, link=False):
        self.fixups.append((len(self.words), 'jump', target))
        self.words.append((3 if link else 2) << 26)

    def ret(self):
        self.r(8, 'zero', 'ra', 'zero')

    def binary(self):
        for index, kind, target in self.fixups:
            address = self.labels[target] if isinstance(target, str) else target
            pc = self.start + index * 4 + 4
            if kind == 'branch':
                delta = (address - pc) // 4
                assert -32768 <= delta < 32768
                self.words[index] |= delta & 0xffff
            elif kind == 'jump':
                assert pc >> 28 == address >> 28 and address & 3 == 0
                self.words[index] |= address >> 2 & 0x3ffffff
            else:
                self.words[index] |= address >> 16
                self.words[index + 1] |= address & 0xffff
        return struct.pack(f'<{len(self.words)}I', *self.words)


def loader(a):
    # Tail of the EMI section selector. Result v0=1 already set by the hook.
    # Clear any overlapping tracked range before native DMA can replace it.
    a.label('select_section')
    a.value('t0', SECTION_INFO)
    a.i(37, 't1', 't0', 16)
    a.i(35, 't2', 't0', 8)  # destination or VRAM kind
    a.i(35, 't3', 't0', 4)  # original byte count
    a.branch(4, 't1', 'zero', 'select_ram')
    a.i(9, 't4', 'zero', 3)
    a.branch(5, 't1', 't4', 'select_done')
    a.value('t4', 0x1c000200)
    a.branch(5, 't2', 't4', 'select_done')
    a.nop()
    a.value('t4', SELECTED_FILE)
    a.i(37, 't5', 't4', 0)
    a.address('t4', 'state')
    a.i(14, 't5', 't5', NATIVE_ART_FILE)
    a.r(0x2b, 't5', 'zero', 't5')
    a.i(43, 't5', 't4', 16)
    a.label('select_done')
    a.ret()
    a.nop()

    a.label('select_ram')
    a.r(0x21, 't3', 't2', 't3')
    a.address('t0', 'state')
    for n, (start, stop) in enumerate(TEXT_WINDOWS):
        following = f'select_next_{n}'
        store = f'select_store_{n}'
        a.value('t4', start)
        a.branch(4, 't2', 't4', store)
        a.r(0x21, 't5', 't3', 'zero')
        a.r(0x2b, 't5', 't4', 't3')
        a.branch(4, 't5', 'zero', following)
        a.value('t4', stop)
        a.r(0x2b, 't5', 't2', 't4')
        a.branch(4, 't5', 'zero', following)
        a.r(0x21, 't5', 'zero', 'zero')
        a.label(store)
        a.i(43, 't5', 't0', n * 4)
        a.label(following)
    a.ret()
    a.nop()


def decode_at_pointer(a, decode, table):
    # a0=text. Return the shared decoder's index and byte count.
    # Native CJK keeps its ordinal and uses the new geometry after a font upload.
    a.label('decode_at_pointer')
    a.i(36, 't1', 'a0', 0)
    a.i(9, 't2', 'zero', 0x1d)
    a.branch(4, 't1', 't2', 'decode_copied')
    a.nop()
    a.address('t0', 'state')
    for n, (start, _) in enumerate(TEXT_WINDOWS):
        next_range = f'decode_next_{n}'
        a.value('t1', start)
        a.r(0x2b, 't1', 'a0', 't1')
        a.branch(5, 't1', 'zero', next_range)
        a.i(35, 't2', 't0', n * 4)
        a.nop()
        a.r(0x2b, 't1', 'a0', 't2')
        a.branch(5, 't1', 'zero', 'decode_live')
        a.r(0x23, 'a1', 't2', 'a0')
        a.label(next_range)
    a.i(35, 't1', 't0', 16)
    a.i(36, 't2', 'a0', 0)
    a.branch(4, 't1', 'zero', 'decode_delegate')
    a.nop()
    a.i(9, 't2', 't2', -0x12)
    a.i(11, 't2', 't2', 2)
    a.branch(4, 't2', 'zero', 'decode_delegate')
    a.i(9, 'a1', 'zero', 2)
    a.label('decode_live')
    a.value('a2', table)
    a.jump(decode)
    a.i(9, 'a3', 'zero', 1)
    a.label('decode_delegate')
    a.i(9, 'v0', 'zero', -1)
    a.ret()
    a.i(9, 'v1', 'zero', 0)
    # Mixed native/Chinese copy buffers use this unambiguous three-byte form
    # for indices beyond the original two-byte range.
    a.label('decode_copied')
    a.i(36, 't1', 'a0', 1)
    a.i(9, 'v0', 'zero', -2)
    a.i(9, 't1', 't1', -0x20)
    a.i(11, 't2', 't1', 16)
    a.branch(4, 't2', 'zero', 'decode_copied_return')
    a.i(9, 'v1', 'zero', 0)
    a.i(36, 't2', 'a0', 2)
    a.r(0, 't1', 'zero', 't1', 7)
    a.i(9, 't2', 't2', -0x20)
    a.i(11, 't3', 't2', 128)
    a.branch(4, 't3', 'zero', 'decode_copied_return')
    a.r(0x25, 't1', 't1', 't2')
    a.i(11, 't2', 't1', 2040)
    a.branch(4, 't2', 'zero', 'decode_copied_return')
    a.i(12, 't2', 't1', 511)
    a.i(11, 't2', 't2', 500)
    a.branch(4, 't2', 'zero', 'decode_copied_return')
    a.nop()
    a.r(0x21, 'v0', 't1', 'zero')
    a.i(9, 'v1', 'zero', 3)
    a.label('decode_copied_return')
    a.ret()
    a.nop()


def ordinary_draw(a, packet):
    a.label('ordinary_draw')
    a.jump('decode_at_pointer', link=True)
    a.r(0x21, 'a0', 's2', 'zero')
    a.i(9, 't0', 'zero', -1)
    a.branch(4, 'v0', 't0', 'ordinary_delegate')
    a.r(0x2a, 't0', 'v0', 'zero')
    a.branch(5, 't0', 'zero', 'ordinary_done')
    a.nop()
    a.r(0x21, 's2', 's2', 'v1')
    a.i(9, 's2', 's2', -1)  # The original loop advances the final byte.
    a.address('t0', 'state')
    a.i(35, 't1', 't0', 16)
    a.r(0x21, 't7', 'v0', 'zero')
    a.branch(4, 't1', 'zero', 'ordinary_done')
    a.nop()
    a.address('t0', 'shades')
    a.i(12, 't1', 's0', 63)
    a.r(0, 't1', 'zero', 't1', 2)
    a.r(0x21, 't0', 't0', 't1')
    a.i(35, 't6', 't0', 0)
    a.nop()
    a.r(2, 't1', 'zero', 't6', 25)
    a.branch(5, 't1', 'zero', 'ordinary_done')
    a.nop()

    # Reserve space for both packets before writing either of them.
    a.value('t0', FRAME_INDEX)
    a.i(36, 't1', 't0', 0)
    a.value('t0', PACKET_CURSOR)
    a.i(35, 't2', 't0', 0)
    a.r(0, 't3', 'zero', 't1', 3)
    a.r(0x21, 't3', 't3', 't1')
    a.r(0, 't3', 'zero', 't3', 12)
    a.value('t4', 0x80024fcc)
    a.r(0x21, 't3', 't3', 't4')
    a.i(9, 't2', 't2', 20)
    a.branch(5, 's7', 'zero', 'ordinary_budget')
    a.nop()
    a.i(9, 't2', 't2', 12)
    a.label('ordinary_budget')
    a.r(0x2b, 't2', 't2', 't3')
    a.branch(4, 't2', 'zero', 'ordinary_done')
    a.nop()
    a.i(9, 'sp', 'sp', -24)
    a.i(43, 't6', 'sp', 20)
    a.branch(5, 's7', 'zero', 'ordinary_page_ready')
    a.i(43, 't7', 'sp', 16)
    a.jump(0x80138004, link=True)
    a.i(9, 'a0', 'zero', 1)
    a.i(9, 's7', 'zero', 1)
    a.label('ordinary_page_ready')
    a.value('t0', PACKET_CURSOR)
    a.i(35, 'a0', 't0', 0)
    a.i(35, 'a2', 'sp', 16)
    a.r(0, 'a1', 'zero', 's5', 16)
    a.i(12, 't0', 's3', 0xffff)
    a.r(0x25, 'a1', 'a1', 't0')
    a.i(35, 'a3', 'sp', 20)
    a.jump(packet, link=True)
    a.nop()
    a.i(9, 'a0', 'zero', 1)
    a.jump(0x80132c24, link=True)
    a.r(0x21, 'a1', 'v0', 'zero')
    a.i(9, 'sp', 'sp', 24)
    a.label('ordinary_done')
    a.jump(0x80138c3c)
    a.nop()
    a.label('ordinary_delegate')
    a.i(36, 'v1', 's2', 0)
    a.jump(0x80138994)
    a.nop()


def packet_budget(a):
    # t6 = packet bytes. No writes. Shared with the three polygon entry checks.
    a.label('packet_budget')
    a.value('t0', FRAME_INDEX)
    a.i(36, 't1', 't0', 0)
    a.value('t0', PACKET_CURSOR)
    a.i(35, 't2', 't0', 0)
    a.r(0, 't3', 'zero', 't1', 3)
    a.r(0x21, 't3', 't3', 't1')
    a.r(0, 't3', 'zero', 't3', 12)
    a.value('t4', 0x80024fcc)
    a.r(0x21, 't3', 't3', 't4')
    a.r(0x21, 't2', 't2', 't6')
    a.ret()
    a.r(0x2b, 'v0', 't2', 't3')


def polygon_draw(a):
    a.label('polygon_uv')
    a.i(12, 't0', 'a1', 511)
    a.i(9, 't1', 'zero', 25)
    a.r(27, 'zero', 't0', 't1')
    a.r(16, 't0', 'zero', 'zero')
    a.r(18, 't1', 'zero', 'zero')
    for reg in ('t0', 't1'):
        a.r(0, 't2', 'zero', reg, 2)
        a.r(0x21, reg, reg, 't2')
        a.r(0, reg, 'zero', reg, 1)
    a.r(2, 't2', 'zero', 'a1', 9)
    a.r(2, 't3', 'zero', 'a2', 24)
    a.i(12, 't3', 't3', 1)
    a.r(0, 't3', 'zero', 't3', 6)
    a.r(0x21, 't2', 't2', 't3')
    a.i(9, 't2', 't2', 0x37b8)
    a.i(41, 't2', 'a0', 14)
    a.i(9, 't2', 'zero', 0x2e)  # 4bpp, ABR 1, VRAM x=896, y=0
    a.i(41, 't2', 'a0', 22)
    a.r(0, 't1', 'zero', 't1', 8)
    a.r(0x25, 't2', 't0', 't1')
    a.i(41, 't2', 'a0', 12)
    a.i(9, 't0', 't2', 9)
    a.i(41, 't0', 'a0', 20)
    a.i(9, 't1', 't2', 9 << 8)
    a.i(41, 't1', 'a0', 28)
    a.i(9, 't1', 't1', 9)
    a.ret()
    a.i(41, 't1', 'a0', 36)

    for n, (entry, dispatch, finish, skip) in enumerate(POLYGONS):
        a.label(f'polygon_entry_{n}')
        a.r(0x21, 't8', 'ra', 'zero')
        a.jump('packet_budget', link=True)
        a.i(9, 't6', 'zero', 52)
        a.branch(4, 'v0', 'zero', 'polygon_no_room')
        a.r(0x21, 'ra', 't8', 'zero')
        a.i(9, 'sp', 'sp', -40)
        a.jump(entry + 8)
        a.i(43, 's0', 'sp', 24)

        a.label(f'polygon_dispatch_{n}')
        a.jump('decode_at_pointer', link=True)
        a.r(0x21, 'a0', 's1', 'zero')
        a.i(9, 't0', 'zero', -1)
        a.branch(4, 'v0', 't0', f'polygon_delegate_{n}')
        a.r(0x2a, 't0', 'v0', 'zero')
        a.branch(5, 't0', 'zero', f'polygon_skip_{n}')
        a.nop()
        a.address('t0', 'state')
        a.i(35, 't0', 't0', 16)
        a.r(0x21, 'a1', 'v0', 'zero')
        a.branch(4, 't0', 'zero', f'polygon_skip_{n}')
        a.i(35, 'a0', 's2', -0x1340)
        a.address('t0', 'shades')
        a.i(37, 't1', 'a0', 14)
        a.nop()
        a.i(12, 't1', 't1', 63)
        a.r(0, 't1', 'zero', 't1', 2)
        a.r(0x21, 't0', 't0', 't1')
        a.i(35, 'a2', 't0', 0)
        a.nop()
        a.r(2, 't1', 'zero', 'a2', 25)
        a.branch(5, 't1', 'zero', f'polygon_skip_{n}')
        a.nop()
        a.jump('polygon_uv', link=True)
        a.nop()
        a.r(0, 't0', 'zero', 'a2', 8)
        a.r(2, 't0', 'zero', 't0', 8)
        a.i(43, 't0', 'a0', 4)
        a.i(15, 's0', 'zero', 0x8011)
        a.jump(finish)
        a.i(15, 's1', 'zero', 0x8011)
        a.label(f'polygon_skip_{n}')
        if n == 0:
            a.i(15, 's1', 'zero', 0x8011)  # First polygon advances X on exit.
        a.jump(skip)
        a.nop()
        a.label(f'polygon_delegate_{n}')
        a.i(36, 'v1', 's1', 0)
        a.jump(dispatch + 8)
        a.i(9, 'v0', 'zero', 0x13)
    a.label('polygon_no_room')
    a.ret()
    a.nop()


def mirror_palette(a):
    # Preserve LoadImage's original arguments and mirror only foreground entries
    # of the 64 native 4bpp CLUTs at row 240. No GPU readback or extra commands.
    a.label('mirror_palette')
    for i, reg in enumerate(('t0', 't1', 't2', 't3')):
        a.i(37, reg, 'a0', i * 2)
    a.i(11, 't4', 't1', 241)
    a.branch(4, 't4', 'zero', 'palette_resume')
    a.i(11, 't4', 't0', 1024)
    a.branch(4, 't4', 'zero', 'palette_resume')
    a.r(0x21, 't3', 't3', 't1')
    a.i(11, 't4', 't3', 513)
    a.branch(4, 't4', 'zero', 'palette_resume')
    a.i(11, 't4', 't3', 241)
    a.branch(5, 't4', 'zero', 'palette_resume')
    a.r(0x21, 't5', 't0', 't2')
    a.i(11, 't4', 't5', 1025)
    a.branch(4, 't4', 'zero', 'palette_resume')
    a.i(9, 't3', 'zero', 240)
    a.r(0x23, 't1', 't3', 't1')
    a.r(25, 'zero', 't1', 't2')
    a.r(18, 't1', 'zero', 'zero')
    a.i(9, 't3', 't0', 14)
    a.r(2, 't3', 'zero', 't3', 4)
    a.r(0, 't4', 'zero', 't3', 4)
    a.i(9, 't4', 't4', 1)
    a.address('t6', 'shades')
    a.r(0, 't3', 'zero', 't3', 2)
    a.r(0x21, 't6', 't6', 't3')
    a.r(0x23, 't1', 't1', 't0')
    a.r(0, 't1', 'zero', 't1', 1)
    a.r(0x21, 't1', 't1', 'a1')
    a.label('palette_loop')
    a.r(0x2b, 't3', 't4', 't5')
    a.branch(4, 't3', 'zero', 'palette_resume')
    a.r(0, 't3', 'zero', 't4', 1)
    a.r(0x21, 't3', 't3', 't1')
    a.i(37, 't2', 't3', 0)
    a.i(15, 't7', 'zero', 0x0200)  # 0000 is a transparent source colour.
    a.branch(4, 't2', 'zero', 'palette_save')
    a.i(9, 't4', 't4', 16)
    a.i(12, 't3', 't2', 31)
    a.r(0, 't7', 'zero', 't3', 3)
    a.i(12, 't3', 't2', 0x3e0)
    a.r(0, 't3', 'zero', 't3', 6)
    a.r(0x25, 't7', 't7', 't3')
    a.i(12, 't3', 't2', 0x7c00)
    a.r(0, 't3', 'zero', 't3', 9)
    a.r(0x25, 't7', 't7', 't3')
    a.i(12, 't3', 't2', 0x8000)
    a.r(0, 't3', 'zero', 't3', 9)
    a.r(0x25, 't7', 't7', 't3')
    a.label('palette_save')
    a.i(43, 't7', 't6', 0)
    a.jump('palette_loop')
    a.i(9, 't6', 't6', 4)
    a.label('palette_resume')
    a.i(9, 'sp', 'sp', -32)
    a.jump(0x801634c0)
    a.i(43, 's0', 'sp', 16)


def width_hooks(a):
    saved = ('a0', 'a1', 'a2', 'a3', 't0', 't1', 't2', 't3', 'ra')
    for n, (entry, count) in enumerate(WIDTHS):
        a.label(f'width_{n}')
        a.i(9, 'sp', 'sp', -56)
        for i, reg in enumerate(saved):
            a.i(43, reg, 'sp', 16 + 4 * i)
        a.jump('decode_at_pointer', link=True)
        a.nop()
        for i, reg in enumerate(saved):
            a.i(35, reg, 'sp', 16 + 4 * i)
        a.i(9, 't8', 'zero', -1)
        a.branch(4, 'v0', 't8', f'width_delegate_{n}')
        a.i(9, 'sp', 'sp', 56)
        a.r(0x2b, 't8', 'zero', 'v1')
        a.r(0x23, 'v1', 'v1', 't8')
        a.jump(count)
        a.r(0x21, 'a0', 'a0', 'v1')
        a.label(f'width_delegate_{n}')
        a.i(36, 'v1', 'a0', 0)
        a.jump(entry + 8)
        a.nop()


def dialogue(a):
    a.label('reveal')
    # At the original dispatcher v0 is the current string pointer.
    a.jump('decode_at_pointer', link=True)
    a.r(0x21, 'a0', 'v0', 'zero')
    a.i(9, 't0', 'zero', -1)
    a.branch(4, 'v0', 't0', 'reveal_delegate')
    a.i(9, 't0', 'v1', -1)
    a.branch(4, 'v1', 'zero', 'reveal_ready')
    a.i(35, 'v1', 's1', 0x5ecc)
    a.nop()
    a.i(35, 'v0', 'v1', 0x10)
    a.nop()
    a.r(0x21, 'v0', 'v0', 't0')
    a.i(43, 'v0', 'v1', 0x10)
    a.label('reveal_ready')
    a.jump(0x80144c18)
    a.nop()
    a.label('reveal_delegate')
    a.i(36, 'v1', 'a0', 0)
    a.jump(0x8014458c)
    a.nop()

    a.label('dialogue_draw_step')
    a.jump('decode_at_pointer', link=True)
    a.r(0x21, 'a0', 's0', 'zero')
    a.i(9, 't0', 'zero', -1)
    a.branch(4, 'v0', 't0', 'dialogue_step_delegate')
    a.nop()
    a.branch(4, 'v1', 'zero', 'dialogue_step_done')
    a.i(9, 't0', 'v1', -1)
    a.r(0x21, 's0', 's0', 't0')
    a.label('dialogue_step_done')
    a.jump(0x80144438)
    a.nop()
    a.label('dialogue_step_delegate')
    a.i(36, 'v1', 's0', 0)
    a.jump(0x8014441c)
    a.nop()

    a.label('battle_dialogue')
    # This dialogue variant passes the pointer on the stack. Original battle
    # overlay calls keep their 8px raw path and font.
    a.i(9, 'sp', 'sp', -40)
    for i, reg in enumerate(('a0', 'a1', 'a2', 'a3', 'ra')):
        a.i(43, reg, 'sp', 20 + i * 4)
    a.i(35, 'a0', 'sp', 56)
    a.jump('decode_at_pointer', link=True)
    a.nop()
    for i, reg in enumerate(('a0', 'a1', 'a2', 'a3', 'ra')):
        a.i(35, reg, 'sp', 20 + i * 4)
    a.i(9, 't0', 'zero', -1)
    a.branch(4, 'v0', 't0', 'battle_delegate')
    a.i(9, 'sp', 'sp', 40)
    a.jump(0x80138900)
    a.i(9, 'a2', 'a2', 8)
    a.label('battle_delegate')
    a.jump(0x80138ca8)
    a.nop()


def copy_text(a):
    # a0=index, a1=destination, a2=writable glyph bytes excluding NUL.
    a.label('encode_copied')
    a.i(11, 't0', 'a0', 500)
    a.branch(4, 't0', 'zero', 'encode_extended')
    a.i(11, 't2', 'a2', 2)
    a.branch(5, 't2', 'zero', 'encode_no_room')
    a.r(2, 't1', 'zero', 'a0', 8)
    a.i(9, 't1', 't1', 0x12)
    a.i(40, 't1', 'a1', 0)
    a.i(40, 'a0', 'a1', 1)
    a.ret()
    a.i(9, 'v0', 'zero', 2)
    a.label('encode_extended')
    a.i(11, 't2', 'a2', 3)
    a.branch(5, 't2', 'zero', 'encode_no_room')
    a.i(9, 't1', 'zero', 0x1d)
    a.i(40, 't1', 'a1', 0)
    a.r(2, 't1', 'zero', 'a0', 7)
    a.i(9, 't1', 't1', 0x20)
    a.i(40, 't1', 'a1', 1)
    a.i(12, 't1', 'a0', 127)
    a.i(9, 't1', 't1', 0x20)
    a.i(40, 't1', 'a1', 2)
    a.ret()
    a.i(9, 'v0', 'zero', 3)
    a.label('encode_no_room')
    a.ret()
    a.i(9, 'v0', 'zero', 0)

    a.label('copy_text')
    a.r(0x21, 't9', 'a1', 'zero')
    a.jump('decode_at_pointer', link=True)
    a.r(0x21, 'a0', 'a1', 'zero')
    a.r(0x21, 'a1', 't9', 'zero')
    a.i(9, 't0', 'zero', -1)
    a.branch(4, 'v0', 't0', 'copy_delegate')
    a.i(12, 'a2', 's2', 255)
    a.r(0x2a, 't1', 'v0', 'zero')
    a.branch(5, 't1', 'zero', 'copy_finish')
    a.r(0x21, 'a0', 'v0', 'zero')
    a.jump('encode_copied', link=True)
    a.r(0x21, 'a1', 's0', 'zero')
    a.branch(4, 'v0', 'zero', 'copy_finish')
    a.r(0x21, 's0', 's0', 'v0')
    a.r(0x23, 's2', 's2', 'v0')
    a.i(9, 's2', 's2', 1)
    a.r(0x21, 'a1', 't9', 'v1')
    a.jump(0x80139488)
    a.i(9, 'a1', 'a1', -1)
    a.label('copy_finish')
    a.jump(0x801394b4)
    a.i(40, 'zero', 's0', 0)
    a.label('copy_delegate')
    a.i(36, 'v1', 'a1', 0)
    a.jump(0x801393a4)
    a.nop()


def copy_name(a):
    a.label('copy_name')
    a.i(9, 'sp', 'sp', -40)
    saved = ('s0', 's1', 's2', 's3', 'ra')
    for i, reg in enumerate(saved):
        a.i(43, reg, 'sp', 16 + 4 * i)
    a.i(12, 't0', 'a0', 255)
    a.r(0, 't0', 'zero', 't0', 5)
    a.value('s0', 0x8011264c)
    a.r(0x21, 's0', 's0', 't0')
    a.r(0x21, 's1', 'a2', 'zero')
    a.i(12, 's2', 'a1', 255)
    a.i(11, 't0', 's2', 32)
    a.branch(5, 't0', 'zero', 'name_loop')
    a.nop()
    a.i(9, 's2', 'zero', 31)
    a.label('name_loop')
    a.branch(4, 's2', 'zero', 'name_finish')
    a.i(36, 't0', 's1', 0)
    a.nop()
    a.branch(4, 't0', 'zero', 'name_finish')
    a.nop()
    a.jump('decode_at_pointer', link=True)
    a.r(0x21, 'a0', 's1', 'zero')
    a.i(9, 't0', 'zero', -1)
    a.branch(4, 'v0', 't0', 'name_native')
    a.r(0x2a, 't0', 'v0', 'zero')
    a.branch(5, 't0', 'zero', 'name_finish')
    a.r(0x21, 'a0', 'v0', 'zero')
    a.r(0x21, 'a1', 's0', 'zero')
    a.r(0x21, 's3', 'v1', 'zero')
    a.jump('encode_copied', link=True)
    a.r(0x21, 'a2', 's2', 'zero')
    a.branch(4, 'v0', 'zero', 'name_finish')
    a.nop()
    a.jump('name_continue')
    a.r(0x21, 's0', 's0', 'v0')

    a.label('name_native')
    a.i(36, 't0', 's1', 0)
    a.address('t1', 'control_sizes')
    a.i(11, 't2', 't0', 32)
    a.branch(4, 't2', 'zero', 'name_native_budget')
    a.i(9, 'v0', 'zero', 1)
    a.r(0x21, 't1', 't1', 't0')
    a.i(36, 'v0', 't1', 0)
    a.nop()
    a.label('name_native_budget')
    a.r(0x2b, 't2', 's2', 'v0')
    a.branch(5, 't2', 'zero', 'name_finish')
    a.r(0x21, 's3', 'v0', 'zero')
    a.r(0x21, 't2', 's1', 'zero')
    a.r(0x21, 't3', 'v0', 'zero')
    a.label('name_native_loop')
    a.i(36, 't0', 't2', 0)
    a.i(9, 't2', 't2', 1)
    a.i(40, 't0', 's0', 0)
    a.i(9, 't3', 't3', -1)
    a.branch(5, 't3', 'zero', 'name_native_loop')
    a.i(9, 's0', 's0', 1)
    a.label('name_continue')
    a.r(0x21, 's1', 's1', 's3')
    a.jump('name_loop')
    a.r(0x23, 's2', 's2', 'v0')

    a.label('name_finish')
    a.i(40, 'zero', 's0', 0)
    a.r(0x21, 'v0', 's0', 'zero')
    for i, reg in enumerate(saved):
        a.i(35, reg, 'sp', 16 + 4 * i)
    a.nop()
    a.ret()
    a.i(9, 'sp', 'sp', 40)


def display_names(a):
    a.label('display_name')
    a.r(0x21, 'v0', 'a0', 'zero')
    a.address('t0', 'state')
    a.i(35, 't1', 't0', 16)
    a.value('t2', 0x80000000)
    a.branch(4, 't1', 'zero', 'name_lookup_done')
    a.r(0x2b, 't1', 'a0', 't2')
    a.branch(5, 't1', 'zero', 'name_lookup_done')
    a.value('t2', 0x801ffff9)
    a.r(0x2b, 't1', 'a0', 't2')
    a.branch(4, 't1', 'zero', 'name_lookup_done')
    a.nop()
    for n, (start, _) in enumerate(TEXT_WINDOWS):
        nxt = f'name_source_next_{n}'
        a.value('t1', start)
        a.r(0x2b, 't1', 'a0', 't1')
        a.branch(5, 't1', 'zero', nxt)
        a.i(35, 't2', 't0', n * 4)
        a.nop()
        a.r(0x2b, 't2', 'a0', 't2')
        a.branch(5, 't2', 'zero', 'name_lookup_done')
        a.nop()
        a.label(nxt)
    a.i(36, 't1', 'a0', 0)
    a.address('t0', 'name_offsets')
    a.r(0, 't1', 'zero', 't1', 1)
    a.r(0x21, 't0', 't0', 't1')
    a.i(37, 't1', 't0', 0)
    a.i(37, 't2', 't0', 2)
    a.address('t4', 'name_entries')
    a.r(0x23, 't2', 't2', 't1')
    a.r(0, 't3', 'zero', 't1', 1)
    a.r(0x21, 't3', 't3', 't1')
    a.r(0, 't3', 'zero', 't3', 2)
    a.r(0x21, 't4', 't4', 't3')
    a.label('name_key_loop')
    a.branch(4, 't2', 'zero', 'name_lookup_done')
    a.r(0x21, 't5', 'a0', 'zero')
    a.r(0x21, 't6', 't4', 'zero')
    a.i(9, 't7', 'zero', 8)
    a.label('name_key_byte')
    a.i(36, 't0', 't5', 0)
    a.i(36, 't1', 't6', 0)
    a.i(9, 't5', 't5', 1)
    a.branch(5, 't0', 't1', 'name_key_miss')
    a.i(9, 't6', 't6', 1)
    a.branch(4, 't0', 'zero', 'name_key_match')
    a.i(9, 't7', 't7', -1)
    a.branch(5, 't7', 'zero', 'name_key_byte')
    a.nop()
    a.label('name_key_match')
    a.i(35, 'v0', 't4', 8)
    a.ret()
    a.nop()
    a.label('name_key_miss')
    a.i(9, 't2', 't2', -1)
    a.jump('name_key_loop')
    a.i(9, 't4', 't4', 12)
    a.label('name_lookup_done')
    a.ret()
    a.nop()

    a.label('display_name_entry')
    # One-character calls also receive interior pointers during native dialogue.
    a.i(12, 't0', 'a3', 255)
    a.i(11, 't0', 't0', 2)
    a.branch(5, 't0', 'zero', 'display_name_resume')
    a.r(0x21, 't1', 'zero', 'zero')
    a.r(0x21, 't9', 'ra', 'zero')
    a.r(0x21, 't8', 'a0', 'zero')
    a.i(35, 'a0', 'sp', 16)
    a.jump('display_name', link=True)
    a.nop()
    a.r(0x21, 'a0', 't8', 'zero')
    a.r(0x21, 'ra', 't9', 'zero')
    a.i(35, 't0', 'sp', 16)
    a.r(0x21, 't1', 'zero', 'zero')
    a.branch(4, 't0', 'v0', 'display_name_resume')
    a.nop()
    a.i(43, 'v0', 'sp', 16)
    a.r(0x21, 't1', 't0', 'zero')
    a.label('display_name_resume')
    a.i(9, 'sp', 'sp', -72)
    a.i(43, 't1', 'sp', 28)
    a.i(40, 'a3', 'sp', 20)
    a.jump(0x80138908)
    a.i(43, 's1', 'sp', 36)

    a.label('display_name_return')
    a.i(35, 't0', 'sp', 28)
    a.i(36, 't1', 'sp', 20)
    a.branch(4, 't0', 'zero', 'display_name_return_native')
    a.nop()
    a.branch(4, 'v1', 'zero', 'display_name_return_native')
    a.nop()
    a.r(0x21, 'v1', 't0', 'zero')
    a.i(11, 't2', 't1', 8)
    a.branch(5, 't2', 'zero', 'display_name_return_loop')
    a.nop()
    a.i(9, 't1', 'zero', 8)
    a.label('display_name_return_loop')
    a.i(36, 't0', 'v1', 0)
    a.i(9, 't1', 't1', -1)
    a.branch(4, 't0', 'zero', 'display_name_return_native')
    a.nop()
    a.branch(5, 't1', 'zero', 'display_name_return_loop')
    a.i(9, 'v1', 'v1', 1)
    a.label('display_name_return_native')
    a.i(35, 'ra', 'sp', 68)
    a.jump(0x80138c7c)
    a.i(35, 'fp', 'sp', 64)

    for label, register, resume in (('display_name_inline', 's2', 0x80138c40),
                                     ('display_name_dialogue', 's0', 0x80144450),
                                     ('display_name_copy', 'a1', 0x80139488)):
        a.label(label)
        a.jump('display_name', link=True)
        a.i(9, 'a0', register, 1)
        a.jump(resume)
        a.i(9, register, 'v0', -1)


def title_credit(a, xy=CREDIT_XY):
    a.label('title_credit')
    a.i(9, 'sp', 'sp', -24)
    a.i(43, 'ra', 'sp', 16)
    a.jump(0x80132c24, link=True)
    a.nop()
    a.jump('packet_budget', link=True)
    a.i(9, 't6', 'zero', 20)
    a.branch(4, 'v0', 'zero', 'title_credit_return')
    a.value('t0', PACKET_CURSOR)
    a.i(35, 't0', 't0', 0)
    commands = (0x04000000, 0x64808080, xy[0] | xy[1] << 16,
                0x7d000000 | CREDIT_UV[0] | CREDIT_UV[1] << 8, CREDIT_SIZE[0] | CREDIT_SIZE[1] << 16)
    for n, value in enumerate(commands):
        a.value('t1', value)
        a.i(43, 't1', 't0', n * 4)
    a.i(9, 'a0', 'zero', 3)
    a.jump(0x80132c24, link=True)
    a.i(9, 'a1', 'zero', 20)
    a.label('title_credit_return')
    a.i(35, 'ra', 'sp', 16)
    a.nop()
    a.ret()
    a.i(9, 'sp', 'sp', 24)


def fix_name_consumers(a):
    # Native reveal stores a pointer one byte before the substituted string.
    a.label('reveal_name')
    a.r(0x21, 't8', 'a0', 'zero')
    a.jump('display_name', link=True)
    a.i(9, 'a0', 'v0', 1)
    a.i(9, 'v0', 'v0', -1)
    a.jump(0x80144ca4)
    a.i(43, 'v0', 't8', 16)

    # The enemy roster is the only caller redirected from the native 8px renderer.
    a.label('battle_roster_name')
    a.value('t0', 0x801c30f0)
    a.branch(5, 'ra', 't0', 'battle_roster_native')
    a.nop()
    a.r(0x21, 't9', 'ra', 'zero')
    a.r(0x21, 't8', 'a0', 'zero')
    a.i(35, 'a0', 'sp', 16)
    a.jump('display_name', link=True)
    a.nop()
    a.i(35, 't0', 'sp', 16)
    a.r(0x21, 'a0', 't8', 'zero')
    a.branch(4, 'v0', 't0', 'battle_roster_native')
    a.r(0x21, 'ra', 't9', 'zero')
    a.i(43, 'v0', 'sp', 16)
    a.jump(0x80138900)
    a.i(9, 'a2', 'a2', 8)
    a.label('battle_roster_native')
    a.i(9, 'sp', 'sp', -48)
    a.jump(0x80138cb0)
    a.i(43, 's0', 'sp', 16)


def name_data(a, names):
    records = sorted((bytes.fromhex(row['raw']), bytes.fromhex(row['encoded'])) for row in names)
    assert all(len(raw) == 8 and raw[0] != 0 and encoded.endswith(b'\0') for raw, encoded in records)
    assert len({raw for raw, _ in records}) == len(records)
    # First-byte buckets keep each per-frame lookup bounded to a few native keys.
    offsets = [sum(raw[0] < n for raw, _ in records) for n in range(257)]
    header = struct.pack('<257H', *offsets) + b'\0\0'
    a.labels['name_offsets'] = a.labels['shades'] + 64 * 4
    a.labels['name_entries'] = a.labels['name_offsets'] + len(header)
    start = a.labels['name_entries'] + len(records) * 12
    keys, strings = bytearray(), bytearray()
    for raw, encoded in records:
        keys.extend(raw + struct.pack('<I', start + len(strings)))
        strings.extend(encoded)
    return header + keys + strings


def assemble(bridge, table, entries, names=None, *, credit_xy=CREDIT_XY, repair_names=False):
    a = Mips(RESIDENT + len(bridge) + len(table))
    loader(a)
    decode_at_pointer(a, RESIDENT + entries['decode'], RESIDENT + len(bridge))
    ordinary_draw(a, RESIDENT + entries['packet'])
    packet_budget(a)
    polygon_draw(a)
    mirror_palette(a)
    dialogue(a)
    copy_text(a)
    copy_name(a)
    width_hooks(a)
    if names:
        display_names(a)
        title_credit(a, credit_xy)
        if repair_names:
            fix_name_consumers(a)
    a.label('state')
    a.labels['control_sizes'] = a.labels['state'] + 20
    a.labels['shades'] = a.labels['control_sizes'] + 32
    controls = bytes({**JP_CONTROL_LENGTHS, 0x0a: 2, 0x12: 2, 0x13: 2}.get(n, 1) for n in range(32))
    neutral_shades = struct.pack('<I', 0x00808080) * 64
    extra = name_data(a, names) if names else b''
    return bridge + table + a.binary() + bytes(20) + controls + neutral_shades + extra, a.labels


def patch_exe(original, payload, labels):
    load = u32(original, 0x18)
    offset = lambda address: 2048 + address - load
    reserve = (len(payload) + 15) & ~15
    assert HEAP_BOUNDARY & 0xffff == 0x7480
    start, end = offset(RESIDENT), offset(RESIDENT) + reserve
    assert end <= len(original) and not any(original[start:end])
    candidate = bytearray(original)
    candidate[start:start + len(payload)] = payload
    changes = [{'address': hex(RESIDENT), 'offset': start, 'size': len(payload)}]

    def patch(address, expected, replacement):
        i = offset(address)
        assert original[i:i + len(expected)] == expected, hex(address)
        assert len(expected) == len(replacement)
        candidate[i:i + len(replacement)] = replacement
        changes.append({'address': hex(address), 'offset': i, 'size': len(expected)})

    def hook(address, expected, label, delay=0):
        opcode = 0x08000000 | (labels[label] >> 2 & 0x3ffffff)
        patch(address, bytes.fromhex(expected), struct.pack('<II', opcode, delay))

    heap_boundary = HEAP_BOUNDARY + reserve
    patch(0x80131400, bytes.fromhex('1780043c80748424'), struct.pack(
        '<II', 0x3c040000 | ((heap_boundary + 0x8000) >> 16), 0x24840000 | (heap_boundary & 0xffff)))
    hook(0x80134170, '0800e00301000224', 'select_section', 0x24020001)
    hook(0x8013898c, '0000439200000000', 'ordinary_draw')
    hook(0x80144584, '0000439000000000', 'reveal')
    hook(0x80144414, '0000039200000000', 'dialogue_draw_step')
    hook(0x8013939c, '0000a39000000000', 'copy_text')
    patch(0x801394b0, bytes.fromhex('000003a2'), bytes.fromhex('000000a2'))
    hook(0x80139090, 'ff00a5301c00a010', 'copy_name')
    hook(0x801634b8, 'e0ffbd271000b0af', 'mirror_palette')
    for n, (entry, dispatch, _, _) in enumerate(POLYGONS):
        hook(entry, 'd8ffbd271800b0af', f'polygon_entry_{n}')
        hook(dispatch, '0000239213000224', f'polygon_dispatch_{n}')
    for n, (entry, _) in enumerate(WIDTHS):
        hook(entry, '0000839000000000', f'width_{n}')
    patch(0x80144388, bytes.fromhex('2ae3040c'),
          struct.pack('<I', 0x0c000000 | (labels['battle_dialogue'] >> 2 & 0x3ffffff)))
    if 'display_name' in labels:
        hook(0x80138900, 'b8ffbd272400b1af', 'display_name_entry')
        hook(0x80138c74, '4400bf8f4000be8f', 'display_name_return')
        for label, expected, addresses in (
                ('display_name_inline', '10e30408', (0x80138b28, 0x80138b58)),
                ('display_name_dialogue', '14110508', (0x80144218, 0x80144258)),
                ('display_name_copy', '22e50408', (0x80139424, 0x80139454))):
            replacement = 0x08000000 | (labels[label] >> 2 & 0x3ffffff)
            for address in addresses:
                patch(address, bytes.fromhex(expected), struct.pack('<I', replacement))
    if 'reveal_name' in labels:
        for address, delay, store in ((0x80144954, 0x00601021, 0xac830010),
                                      (0x801449d0, 0, 0xac820010)):
            patch(address, struct.pack('<II', 0x08000000 | (0x80144ca4 >> 2 & 0x3ffffff), store),
                  struct.pack('<II', 0x08000000 | (labels['reveal_name'] >> 2 & 0x3ffffff), delay))
        # At top-level NUL, end the current draw even if the reveal count is stale.
        word, = struct.unpack_from('<I', original, offset(0x801441c0))
        assert word == 0x104000a3
        branch = (0x80144468 - 0x801441c4) // 4
        patch(0x801441c0, struct.pack('<I', word), struct.pack('<I', 0x10400000 | branch))
        hook(0x80138ca8, 'd0ffbd271000b0af', 'battle_roster_name')
    return bytes(candidate), reserve, changes


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('output', type=Path)
    parser.add_argument('--display-names', type=Path)
    args = parser.parse_args()
    out = args.output.resolve()
    assert out.is_relative_to(ROOT / 'work')
    source = ROOT / 'work/full_font_engine/even10_bridge_20261111_v1'
    bridge = (source / 'even10_bridge.bin').read_bytes()
    table = (ROOT / 'work/full_even10_20261111_v3/singlebyte_indices.bin').read_bytes()
    check = read(source / 'verification.json')
    assert hashlib.sha256(bridge).hexdigest() == check['image_sha256']
    assert hashlib.sha256(table).hexdigest() == check['table_sha256']
    original = (ROOT / 'work/phase2/SLPS_027.28.original').read_bytes()
    names = read(args.display_names)['entries'] if args.display_names else None
    payload, labels = assemble(bridge, table, check['entry_offsets'], names)
    candidate, reserve, changes = patch_exe(original, payload, labels)
    catalog = read(ROOT / 'work/phase1/ps1_emi_catalog.json')
    for entry in catalog:
        for section in entry['sections']:
            addr = int.from_bytes(bytes.fromhex(section['signature']), 'little')
            if addr & 0xffe00000 not in (0x80000000, 0xa0000000):
                continue
            addr = 0x80000000 | (addr & 0x1fffff)
            size = (section['size'] + 2047) & ~2047
            assert addr + size <= RESIDENT or addr >= RESIDENT + reserve, entry['path']
    restored = bytearray(candidate)
    for change in changes:
        i = change['offset']
        end = i + change['size']
        restored[i:end] = original[i:end]
    assert restored == original
    out.mkdir(parents=True, exist_ok=False)
    path = out / 'SLPS_027.28.candidate'
    path.write_bytes(candidate)
    mips = Cs(CS_ARCH_MIPS, CS_MODE_MIPS32 | CS_MODE_LITTLE_ENDIAN)
    start = labels['select_section']
    listing = list(mips.disasm(payload[start - RESIDENT:labels['state'] - RESIDENT], start))
    assert len(listing) * 4 == labels['state'] - start
    (out / 'hooks.asm').write_text('\n'.join(
        f'{ins.address:08x} {ins.mnemonic} {ins.op_str}' for ins in listing) + '\n', 'utf8')
    save(out / 'verification.json', {'resident_bytes': reserve, 'entries': labels, 'changes': changes,
                                     'display_names': len(names) if names else 0,
                                     'sha256': hashlib.sha256(candidate).hexdigest(),
                                     'restores_exact_original': True, 'runtime_tested': False,
                                     'disc_image_built': False})
    print(f'{len(payload)} payload bytes; {reserve} reserved; {len(changes)} EXE patch ranges')


if __name__ == '__main__':
    main()
