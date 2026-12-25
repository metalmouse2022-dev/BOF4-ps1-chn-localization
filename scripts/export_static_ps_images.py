"""Export the disc's static EMI textures with reversible index views and origins."""

import argparse
from collections import Counter
import csv
import hashlib
import html
from pathlib import Path
import struct

import numpy as np
from PIL import Image, ImageDraw

from bof4_formats import RawImage, emi_sections
from patch_title_art import pal_rgb
from phase1_inventory import ROOT, save
from ps_font_atlas import retile, untile
from stage_full_even10 import read


TIM_MAGIC = b'\x10\x00\x00\x00'


def indexed(array, mode, colors=None):
    img = Image.frombytes('P', (array.shape[1], array.shape[0]), array.tobytes())
    if colors is None:
        n = np.arange(256, dtype=np.uint16)
        levels = np.where(n == 0, 0, (48 + (n * 37) % 208) if mode == 8 else np.minimum(255, n * 29 + 46))
        colors = np.tile(levels[:, None], (1, 3)).astype(np.uint8)
    img.putpalette(np.pad(colors, ((0, 256 - len(colors)), (0, 0))).flatten().tolist())
    return img


def color16(tiled):
    words = np.frombuffer(tiled.tobytes(), '<u2').reshape(tiled.shape[0], tiled.shape[1] // 2)
    rgb = pal_rgb(tiled.tobytes()).reshape(*words.shape, 3)
    alpha = np.where(words == 0, 0, 255).astype(np.uint8)
    return Image.fromarray(np.dstack((rgb, alpha)))


def find_tim(data):
    pos = 0
    while (pos := data.find(TIM_MAGIC, pos)) != -1:
        start, pos = pos, pos + 4
        if start % 4 or start + 20 > len(data):
            continue
        flags = struct.unpack_from('<I', data, start + 4)[0]
        if flags not in (2, 3, 8, 9):
            continue
        offset = start + 8
        blocks = []
        for _ in range(2 if flags & 8 else 1):
            if offset + 12 > len(data):
                break
            size, x, y, w, h = struct.unpack_from('<I4H', data, offset)
            if not w or not h or size != 12 + w * h * 2 or offset + size > len(data):
                break
            if x + w > 1024 or y + h > 512:
                break
            blocks.append((x, y, w, h, data[offset + 12:offset + size]))
            offset += size
        else:
            if flags & 8 and blocks[0][2] not in (16, 256):
                continue
            yield start, offset, flags, blocks
            pos = offset


def save_images(asset, tiled, folder, palette=None):
    four = np.empty((tiled.shape[0], tiled.shape[1] * 2), np.uint8)
    four[:, 0::2], four[:, 1::2] = tiled & 15, tiled >> 4
    images = {'4bpp': indexed(four, 4), '8bpp': indexed(tiled, 8), '16bpp': color16(tiled)}
    if palette is not None:
        mode = 4 if len(palette) == 16 else 8
        images[f'color{mode}'] = indexed(four if mode == 4 else tiled, mode, palette)
    for mode, image in images.items():
        filename = f'{asset["id"]}_{mode}.png'
        path = folder / filename
        if path.exists():
            with Image.open(path) as previous:
                assert previous.mode == image.mode and previous.size == image.size
                assert previous.tobytes() == image.tobytes() and previous.getpalette() == image.getpalette()
        else:
            image.save(path, optimize=True)
        asset['views'][mode] = f'png/{filename}'


def known_palette(member, sections, data, section):
    stem = Path(member).stem
    index = section['index']
    if (stem == 'DEMO' and index == 0) or (stem == 'DEMO2' and index in (0, 2, 4, 6)) or stem.startswith('ART'):
        if index + 1 < len(sections) and sections[index + 1]['size'] in (32, 512):
            next_section = sections[index + 1]
            start = next_section['offset']
            return pal_rgb(data[start:start + next_section['size']])
    return None


def priority(asset):
    first = asset['occurrences'][0]['member']
    n = len(asset['occurrences'])
    if asset['known_font']:
        return (5, first, asset['id'])
    if '/SYSTEM/' in first or asset['kind'] == 'TIM':
        return (0, first, asset['id'])
    if '/SCENARIO/' in first or '/BATTLE/' in first:
        return (1, first, asset['id'])
    if n >= 3:
        return (2, first, asset['id'])
    if '/WORLD/' in first:
        return (3, first, asset['id'])
    return (4, first, asset['id'])


def contact_sheets(out, assets):
    directory = out / 'contact'
    directory.mkdir()
    ordered = sorted((a for a in assets if a['views']), key=priority)
    index = []
    for offset in range(0, len(ordered), 30):
        batch = ordered[offset:offset + 30]
        canvas = Image.new('RGB', (1200, ((len(batch) + 4) // 5) * 122), (27, 27, 29))
        text = ImageDraw.Draw(canvas)
        sheet = f'{offset // 30 + 1:03d}.jpg'
        for n, asset in enumerate(batch):
            y, x = divmod(n, 5)
            y *= 122
            x *= 240
            source = asset['occurrences'][0]
            caption = f'{asset["id"]} {Path(source["member"]).stem} s{source["section"]}'
            text.text((x + 3, y + 2), caption, fill=(255, 255, 255))
            if 'color8' in asset['views'] or 'color4' in asset['views']:
                modes = [next(k for k in ('color8', 'color4') if k in asset['views']), '4bpp', '16bpp']
            else:
                modes = [k for k in ('4bpp', '8bpp', '16bpp', 'tim') if k in asset['views']]
            for i, mode in enumerate(modes):
                image = Image.open(out / asset['views'][mode]).convert('RGBA')
                image.thumbnail((76, 99), Image.Resampling.NEAREST)
                canvas.paste(image, (x + i * 79 + 2, y + 19), image)
            asset['review_sheet'] = f'contact/{sheet}'
        canvas.save(directory / sheet, quality=91)
        index.append((sheet, batch[0]['id'], batch[-1]['id']))
    return index


def write_index(out, assets, sheets):
    rows = []
    with (out / 'origins.tsv').open('w', encoding='utf-8', newline='') as handle:
        writer = csv.writer(handle, delimiter='\t')
        writer.writerow(('编号', '容器', '节', '节内偏移', '字节', '格式', 'VRAM', 'SHA256'))
        for asset in assets:
            for occurrence in asset['occurrences']:
                writer.writerow((asset['id'], occurrence['member'], occurrence['section'],
                                 occurrence['inside_section'], asset['bytes'], asset['kind'],
                                 occurrence.get('vram'), asset['sha256']))
            first = asset['occurrences'][0]
            links = ' '.join(f'<a href="{path}">{mode}</a>' for mode, path in asset['views'].items())
            raw = f'<a href="{asset["raw"]}">原码</a>'
            rows.append(f'<tr><td>{asset["id"]}</td><td>{html.escape(first["member"])}</td><td>{first["section"]}</td>'
                        f'<td>{len(asset["occurrences"])}</td><td>{asset["bytes"]}</td><td>{links} {raw}</td></tr>')
    contact = ' '.join(f'<a href="contact/{sheet}">{sheet[:-4]}</a>' for sheet, _, _ in sheets)
    character_gallery = ('<p><a href="character_textures/index.html">战斗角色图页</a></p>'
                         if (out / 'character_textures/index.html').exists() else '')
    style = ('body{font:15px system-ui;margin:24px;color:#24242a}table{border-collapse:collapse;width:100%}'
             'td,th{padding:5px 8px;border-bottom:1px solid #ddd;text-align:left}a{margin-right:8px}')
    page = ('<!doctype html><html lang="zh-CN"><meta charset="UTF-8"><title>静态图片导出</title>'
            f'<style>{style}</style><h1>龙战士4 静态图片</h1><p>相同纹理只存一份，所有来源见 '
            f'<a href="origins.tsv">来源表</a>。多种位深是同一纹理的读取方式，具体颜色由游戏的调色板决定。'
            f'</p>{character_gallery}<p>总览 {contact}</p><table><tr><th>编号</th><th>首个来源</th><th>节</th><th>份数</th>'
            f'<th>字节</th><th>图像及原码</th></tr>{"".join(rows)}</table></html>')
    (out / 'index.html').write_text(page, encoding='utf-8')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('base_manifest', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    manifest = read(args.base_manifest)
    source = Path(manifest['image'])
    out = args.output.resolve()
    assert out.is_relative_to(ROOT / 'extracted')
    with source.open('rb') as handle:
        assert hashlib.file_digest(handle, 'sha256').hexdigest() == manifest['image_sha256']
    assert not (out / 'manifest.json').exists(), 'Complete export already exists'
    out.mkdir(parents=True, exist_ok=True)
    for n in ('raw', 'png'):
        (out / n).mkdir(exist_ok=True)

    font_list = read(ROOT / 'work/full_even10_20261111_v3/report.json')['fonts']
    fonts = {(item['source'], item['section']['index']) for item in font_list}
    keys, assets, counts = {}, [], Counter()
    disc = RawImage(source)

    def add(kind, raw, width, occurrence):
        digest = hashlib.sha256(raw).hexdigest()
        key = kind, width, digest
        counts[kind] += 1
        if key in keys:
            keys[key]['occurrences'].append(occurrence)
            return keys[key], False
        ident = f'img{len(assets):04d}'
        path = out / 'raw' / f'{ident}.bin'
        if path.exists():
            assert path.read_bytes() == raw
        else:
            path.write_bytes(raw)
        asset = {'id': ident, 'kind': kind, 'bytes': len(raw), 'sha256': digest,
                 'raw': f'raw/{path.name}', 'views': {}, 'occurrences': [occurrence],
                 'known_font': (occurrence['member'], occurrence['section']) in fonts}
        keys[key] = asset
        assets.append(asset)
        return asset, True

    try:
        for entry in disc.catalog():
            member = entry['path']
            if not member.endswith(('.EMI', '027.28')):
                continue
            content = disc.read(entry['lba'], entry['size'])
            sections = emi_sections(content) if member.endswith('.EMI') else [
                {'index': -1, 'offset': 0, 'size': len(content), 'metadata': '00' * 16}]
            for section in sections:
                offset = section['offset']
                raw = content[offset:offset + section['size']]
                info = bytes.fromhex(section['metadata'])
                tag = int.from_bytes(info[12:14], 'little')
                occurrence = {'member': member, 'section': section['index'], 'member_lba': entry['lba'],
                              'section_offset': offset, 'inside_section': 0,
                              'section_metadata': section['metadata']}
                if tag == 3:
                    if raw == b'\0':
                        add('empty', raw, 0, occurrence)
                        continue
                    width = info[5] & 63
                    if not width:
                        assert len(raw) == 2048, occurrence
                        width = 1
                        occurrence['single_tile_zero_width_field'] = True
                    assert len(raw) % 2048 == 0, occurrence
                    occurrence['vram'] = [(info[7] & 63) * 32, (info[6] & 31) * 32]
                    asset, fresh = add('tiles', raw, width, occurrence)
                    if fresh:
                        tiled = untile(raw, width)
                        assert retile(tiled, width)[:len(raw)] == raw
                        asset['tile_width'] = width
                        asset['stored_tiles'] = len(raw) // 2048
                        asset['vram_words_xy'] = [tiled.shape[1] // 2, tiled.shape[0]]
                        save_images(asset, tiled, out / 'png', known_palette(member, sections, content, section))
                elif tag == 4:
                    add('character_package', raw, 0, occurrence)
                for start, end, flags, blocks in find_tim(raw):
                    obj, fresh = add('TIM', raw[start:end], flags, {**occurrence, 'inside_section': start})
                    if fresh:
                        _, _, w, h, pix = blocks[-1]
                        data = np.frombuffer(pix, np.uint8).reshape(h, w * 2)
                        if flags in (8, 9):
                            colors = pal_rgb(blocks[0][4])
                            colors = colors[:16 if flags == 8 else 256]
                            save_images(obj, data, out / 'png', colors)
                        else:
                            name = f'{obj["id"]}_tim.png'
                            if flags == 2:
                                picture = color16(data)
                            else:
                                picture = Image.fromarray(data[:, :(w*2 // 3)*3].reshape(h, -1, 3))
                            picture.save(out / 'png' / name, optimize=True)
                            obj['views']['tim'] = f'png/{name}'
    finally:
        disc.close()
    sheets = contact_sheets(out, assets)
    write_index(out, assets, sheets)
    save(out / 'manifest.json', {'source_sha256': manifest['image_sha256'], 'build_version': manifest['build_version'],
                                'occurrence_counts': counts, 'distinct_counts': Counter(a['kind'] for a in assets),
                                'contact_sheets': sheets, 'assets': assets})
    print(f'{len(assets)} distinct records, {dict(counts)}, {len(sheets)} review sheets')


if __name__ == '__main__':
    main()
