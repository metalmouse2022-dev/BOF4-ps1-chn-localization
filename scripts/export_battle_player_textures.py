"""Decode compressed 4bpp battle-character sheets from the static-image export."""

import argparse
from pathlib import Path
import struct

import numpy as np
from PIL import Image, ImageDraw

from build_full_even10_image import sha
from export_static_ps_images import indexed, write_index
from patch_title_art import pal_rgb
from phase1_inventory import ROOT, save
from stage_full_even10 import read


def decompress(data, size):
    output = bytearray()
    window = bytearray(512)
    head, pos = 494, 0
    while len(output) < size:
        flags = data[pos]
        pos += 1
        for bit in range(8):
            if flags & (1 << bit):
                literal = data[pos]
                pos += 1
                count = 1
            else:
                literal = None
                low, high = data[pos:pos + 2]
                pos += 2
                offset = low | ((high & 0xf0) << 4)
                count = (high & 15) + 3
                assert offset < len(window)
            for i in range(count):
                value = literal if literal is not None else window[(offset + i) % len(window)]
                window[head] = value
                head = (head + 1) % len(window)
                output.append(value)
            if len(output) >= size:
                break
    assert len(output) == size and 0 <= len(data) - pos <= 3
    return bytes(output), pos


def sheets(package):
    table, palette, anim, footer = struct.unpack_from('<4I', package)
    assert table == 16 < palette < anim <= footer < len(package)
    assert anim - palette == 36 and package[palette:palette + 4] == b'\x04\x00\x00\x00'
    table_size, = struct.unpack_from('<I', package, table)
    assert table_size and table_size % 4 == 0 and table + table_size < palette
    offsets = [table + row[0] for row in struct.iter_unpack('<I', package[table:table + table_size])]
    offsets.append(palette)
    colors = pal_rgb(package[palette + 4:anim])
    for i, (offset, end) in enumerate(zip(offsets, offsets[1:])):
        assert offset % 4 == end % 4 == 0 and 12 < end - offset <= palette
        width, height, mode, size = struct.unpack_from('<HHII', package, offset)
        assert mode == 2 and width == 64 and 0 < height <= 256 and size == width * height * 2
        raw, consumed = decompress(package[offset + 12:end], size)
        packed = np.frombuffer(raw, np.uint8).reshape(height, width * 2)
        pixels = np.empty((height, width * 4), dtype=np.uint8)
        pixels[:, ::2], pixels[:, 1::2] = packed & 15, packed >> 4
        assert (pixels[:, ::2] | (pixels[:, 1::2] << 4)).tobytes() == raw
        yield i, offset, end, consumed, raw, pixels, colors


def write_gallery(out, result):
    groups = {}
    for entry in result['textures']:
        stem = entry['png'].split('_')[0]
        groups.setdefault(stem, []).append(entry['png'])
    page = ['<!doctype html><html lang="zh-CN"><meta charset="UTF-8"><title>战斗角色图页</title>',
            '<style>body{font:15px system-ui;margin:24px} img{max-width:100%} a{margin-right:8px}</style>',
            '<h1>战斗角色图页</h1><p><a href="../index.html">静态图片总览</a>'
            '<a href="manifest.json">图页、压缩区间及来源清单</a></p>']
    for stem, files in groups.items():
        links = ' '.join(f'<a href="{path}">{Path(path).stem}</a>' for path in files)
        page.append(f'<h2>{stem.upper()}</h2><p>{links}</p><img src="{stem}_contact.png" alt="{stem}">')
    (out / 'index.html').write_text('\n'.join(page), encoding='utf-8')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('export', type=Path)
    args = parser.parse_args()
    parent = args.export.resolve()
    assert parent.is_relative_to(ROOT / 'extracted')
    manifest = read(parent / 'manifest.json')
    out = parent / 'character_textures'
    out.mkdir()
    records, package_count, occurrences = [], 0, 0
    for asset in manifest['assets']:
        if asset['kind'] != 'character_package':
            continue
        package = (parent / asset['raw']).read_bytes()
        assert sha(package) == asset['sha256']
        entries = list(sheets(package))
        stem = Path(asset['occurrences'][0]['member']).stem
        contact = Image.new('RGB', (816, 112 * ((len(entries) + 2) // 3)), '#252525')
        draw = ImageDraw.Draw(contact)
        package_count += len(asset['occurrences'])
        occurrences += len(entries) * len(asset['occurrences'])
        for i, offset, end, consumed, raw, pixels, colors in entries:
            name = f'{stem.lower()}_{i:02}'
            raw_path, png_path = out / f'{name}.bin', out / f'{name}.png'
            raw_path.write_bytes(raw)
            img = indexed(pixels, 4, colors)
            img.save(png_path, bits=4, optimize=True, transparency=0)
            with Image.open(png_path) as previous:
                assert np.array_equal(np.array(previous), pixels)
                assert previous.getpalette() == img.getpalette()[:48]
            row, col = divmod(i, 3)
            x, y = 272 * col + 8, 112 * row + 6
            draw.text((x, y), f'{stem} / {i:02}', fill='white')
            rgba = Image.open(png_path).convert('RGBA')
            contact.paste(rgba, (x, y + 16), rgba)
            records.append({'package': asset['id'], 'texture_index': i, 'png': png_path.name,
                            'decoded': raw_path.name, 'xy': list(img.size), 'bit_depth': 4,
                            'package_offset': offset, 'stored_bytes': end - offset,
                            'compressed_bytes': consumed, 'decoded_bytes': len(raw),
                            'decoded_sha256': sha(raw),
                            'origins': asset['occurrences']})
        contact.save(out / f'{stem.lower()}_contact.png')
    result = {'source_sha256': manifest['source_sha256'], 'package_occurrences': package_count,
              'exported': len(records), 'texture_occurrences': occurrences, 'textures': records}
    save(out / 'manifest.json', result)
    write_gallery(out, result)
    write_index(parent, manifest['assets'], manifest['contact_sheets'])
    print({k: v for k, v in result.items() if k != 'textures'})


if __name__ == '__main__':
    main()
