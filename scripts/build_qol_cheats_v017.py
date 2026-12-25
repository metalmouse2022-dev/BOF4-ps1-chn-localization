"""Build and verify the standalone DuckStation cheats for the v017 image."""

import hashlib
import json
from pathlib import Path
import struct

from bof4_formats import RawImage
from verify_even10_game_engine import Host


ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / 'build/battle_v017'
OUTPUT = BUILD / '金手指'
FILENAME = 'SLPS-02728.cht'
BATTLE = 'BIN/BWORLD/AREAB000.EMI'
FIELD = 'BIN/SYSTEM/FLD_MAIN.EMI'
LEARNING = 'BIN/BATTLE/BTLMOVE.EMI'
FISHING = 'BIN/WORLD/AREAE000.EMI'


def words(data):
    return [word for word, in struct.iter_unpack('<I', data)]


def raw_words(values):
    return struct.pack(f'<{len(values)}I', *values)


def verify_export(text, entries, descriptions):
    blocks = text.split('\n\n')[1:]
    assert len(blocks) == len(entries)
    checks = 0
    for block, (key, (start, original, patched)) in zip(blocks, entries.items()):
        title, type_line, activation, description, *code = block.strip().splitlines()
        assert title == f'[{descriptions[key][0]}]' and description == f'Description = {descriptions[key][1]}'
        assert type_line == 'Type = Gameshark' and activation == 'Activation = EndFrame'
        operations = [tuple(int(field, 16) for field in line.split()) for line in code]

        def apply(data):
            for command, value in operations:
                offset = (0x80000000 | command & 0xffffff) - start
                if command >> 24 == 0xa4:
                    if struct.unpack_from('<I', data, offset)[0] != value:
                        return
                else:
                    assert command >> 24 == 0xa6 and 0 <= offset <= len(data) - 2
                    assert struct.unpack_from('<H', data, offset)[0] == value >> 16
                    struct.pack_into('<H', data, offset, value & 0xffff)

        candidate = bytearray(original)
        apply(candidate)
        assert candidate == patched
        apply(candidate)
        assert candidate == patched
        checks += 2
        for i in range(0, len(original), 4):
            candidate = bytearray(original)
            candidate[i] ^= 1
            mismatch = candidate[:]
            apply(candidate)
            assert candidate == mismatch, (key, i)
            checks += 1
    return checks


def mips_checks(exe, overlays, entries):
    checks = {}

    def host_for(path, index, names):
        cpu = Host(exe)
        address, payload = overlays[(path, index)]
        cpu.write(address, payload)
        for name in names:
            start, original, patched = entries[name]
            assert cpu.get(start, len(original)) == int.from_bytes(original, 'little')
            cpu.write(start, patched)
        return cpu

    battle_checks = 0
    for xp in (1, 2, 4):
        for gold in (1, 5):
            active = [name for name in (f'xp{xp}', f'gold{gold}') if name in entries]
            cpu = host_for(BATTLE, 3, active)
            enemy, tally = 0x801c6ec0, 0x80115f30
            for xp_start, xp_reward, gold_start, gold_reward in (
                (0, 0, 0, 0), (13, 23, 5, 17), (999_998, 7, 99_998, 3),
                (900_000, 999_999, 37_000, 65_535), (999_999, 0, 99_999, 0),
            ):
                cpu.put(tally + 0x18, xp_start)
                cpu.put(tally + 0x1c, gold_start)
                cpu.put(enemy + 0xa8, xp_reward)
                cpu.put(enemy + 0x11e, gold_reward, 2)
                # Replace the prior native cleanup call with its return for this isolated test.
                _, regs = cpu.run(0x801b7144, regs={2: 0, 17: enemy}, stops=(0x801d7e18,))
                expected_cap = 0xf0000 if xp == 1 else 999_999
                assert regs[18] == expected_cap
                _, regs = cpu.run(0x801b715c, regs={17: enemy, 18: regs[18]}, stops=(0x801b7290,))
                assert cpu.get(tally + 0x18) == min(999_999, xp_start + xp_reward * xp)
                assert cpu.get(tally + 0x1c) == min(99_999, gold_start + gold_reward * gold)
                # Verify the first native loot call still receives enemy and item slot zero.
                assert regs[4:6] == [enemy, 0] and regs[31] == 0x801b71b8
                battle_checks += 1
    checks['battle_reward_cases'] = battle_checks

    for enabled in (False, True):
        cpu = host_for(FIELD, 6, ['encounter'] if enabled else [])
        for count, adaptive in ((10, 2), (20, -8), (80, 2), (126, 0), (127, 0), (230, 10), (50, -3)):
            cpu.put(0x8010f2a7, count, 1)
            cpu.put(0x8010f2a8, adaptive, 1)
            cpu.run(0x801d71e8, regs={2: 0x80110000, 7: 1}, stops=(0x801d7220,))
            total = (count + adaptive * 4) * (2 if enabled else 1)
            assert cpu.get(0x8010f2a7, 1) == min(254, max(1, total))
        cpu.put(0x8010f2a7, 42, 1)
        cpu.run(0x801d71e0, regs={2: 1, 7: 1}, stops=(0x801d723c,))
        assert cpu.get(0x8010f2a7, 1) == 42
    checks['encounter_cases'] = 16

    for enabled in (False, True):
        cpu = host_for(LEARNING, 3, ['learning'] if enabled else [])
        for roll in (-1, 0, 100):
            stop, regs = cpu.run(0x801d8458, regs={2: roll & 0xffffffff, 19: 8, 22: 12},
                                 stops=(0x8018cda8, 0x801d8478))
            assert (stop == 0x8018cda8) == (enabled or roll < 0)
            assert regs[4] == 20
        cpu.put(0x801c79b8 + 0x139, 1, 1)
        stop, _ = cpu.run(0x801d82e4, regs={17: 0x801c79b8}, stops=(0x801d82f4, 0x801d8478))
        assert stop == 0x801d8478
    checks['learning_cases'] = 8

    for enabled in (False, True):
        cpu = host_for(FISHING, 25, ['fishing'] if enabled else [])
        for i in range(30):
            table = 0x801c25e4 + 58 * i
            reference, cap = cpu.get(table + 4, 2), cpu.get(table + 6, 2)
            assert reference > 0 and 0 < cap < 1000
            for size in (0, reference // 2, reference, reference * 2):
                calculated = cap * (size * 10 // reference) // 10
                _, regs = cpu.run(0x801b54f4, regs={2: calculated, 4: cap})
                assert regs[2] == min(cap, calculated * (2 if enabled else 1))
    checks['fish_score_cases'] = 240

    for enabled in (False, True):
        cpu = host_for(BATTLE, 3, ['drops'] if enabled else [])
        thresholds = [0, 4, 8, 24, 48, 64, 128, 256] if enabled else [0, 2, 4, 16, 32, 64, 128, 256]
        for index, limit in enumerate(thresholds):
            threshold = cpu.get(0x801c641c + index * 2, 2)
            assert threshold == limit
            for roll in (0, max(0, limit - 1), min(255, limit), 255):
                stop, _ = cpu.run(0x801b731c, regs={2: threshold, 3: roll}, stops=(0x801b7328, 0x801b738c))
                assert (stop == 0x801b7328) == (roll < limit)
    checks['drop_cases'] = 64
    return checks


def main():
    manifest = json.loads((BUILD / 'build_manifest.json').read_text('utf-8'))
    path = Path(manifest['image'])
    with path.open('rb') as image:
        image_hash = hashlib.file_digest(image, 'sha256').hexdigest()
    assert manifest['build_version'] == 17 and image_hash == manifest['image_sha256']
    image = RawImage(path)
    overlays = {}
    exe = None
    try:
        for row in image.catalog():
            if row['path'] == 'SLPS_027.28':
                exe = image.read(row['lba'], row['size'])
            if not row['path'].endswith('.EMI'):
                continue
            header = image.read(row['lba'], min(row['size'], 2048))
            if header[8:16] != b'MATH_TBL':
                continue
            offset = 2048
            for index in range(struct.unpack_from('<I', header)[0]):
                size, address = struct.unpack_from('<II', header, 16 + index * 16)
                assert offset + size <= row['size']
                if address & 0xffe00000 in (0x80000000, 0xa0000000):
                    address = 0x80000000 | (address & 0x1fffff)
                    if address + size > 0x801b54e4:
                        overlays[(row['path'], index)] = (address, image.read(row['lba'] + offset // 2048, size))
                offset += (size + 2047) & ~2047
    finally:
        image.close()
    assert exe is not None

    entries = {}
    descriptions = {}
    expected_sources = {}

    def add(key, title, description, path, section, start, end, replacements):
        address, payload = overlays[(path, section)]
        original = payload[start - address:end - address]
        assert len(original) == end - start and start % 4 == end % 4 == 0
        patched = words(original)
        for target, (expected, updated) in replacements.items():
            assert start <= target < end and target % 4 == 0
            index = (target - start) // 4
            assert patched[index] == expected, (key, hex(target), hex(patched[index]))
            patched[index] = updated
        entries[key] = (start, original, raw_words(patched))
        descriptions[key] = (title, description)
        expected_sources[key] = (path, section)

    for multiplier, shift in ((2, 1), (4, 2)):
        add(f'xp{multiplier}', f'战斗经验 ×{multiplier}', '原有结算上限。两档经验只勾一档。',
            BATTLE, 3, 0x801b713c, 0x801b7178, {
                0x801b7144: (0, 0x3c12000f),            # preload the native cap during lbu delay
                0x801b7158: (0x3c12000f, 0x3652423f),   # complete the cap in jal delay
                0x801b7164: (0x8c820018, 0x8e2300a8),
                0x801b7168: (0x8e2300a8, 0x8c820018),
                0x801b716c: (0x3652423f, 0x00031800 | shift << 6),
            })
    add('gold5', '战斗金钱 ×5', '只加成战斗收入，保留原有结算上限。',
        BATTLE, 3, 0x801b7178, 0x801b71c4, {
            0x801b7190: (0x34a5869f, 0x00033080),   # a2 = reward * 4
            0x801b7194: (0x00431021, 0x00661821),   # v1 = reward * 5
            0x801b7198: (0xac82001c, 0x34a6869f),   # a2 = native cap, a1 low byte stays zero
            0x801b719c: (0x00a2102b, 0x00431021),
            0x801b71a0: (0x10400002, 0x00c2182b),
            0x801b71a4: (0, 0x10600002),
            0x801b71a8: (0xac85001c, 0xac82001c),
            0x801b71ac: (0x02202021, 0xac86001c),
            0x801b71b4: (0x00002821, 0x02202021),   # loot helper masks a1 to its low byte
        })
    add('encounter', '跑图随机遇敌间隔加长', '普通遇敌计数约 ×2，保留原有计数范围。',
        FIELD, 6, 0x801d71e0, 0x801d7220, {
            0x801d71f8: (0x00c01021, 0x00861821),
            0x801d71fc: (0x00821821, 0x00031840),
            0x801d7210: (0x00c41021, 0x00601021),
        })
    add('learning', '防御学招免随机判定', '仍须防御并遇到可学习的敌技。',
        LEARNING, 3, 0x801d8450, 0x801d8478, {0x801d8458: (0x04410007, 0)})
    add('fishing', '钓鱼纪录积分 ×2', '刷新鱼种长度纪录时计算，保留每种鱼原有积分上限。',
        FISHING, 25, 0x801b54e4, 0x801b551c, {
            0x801b54f4: (0x00401821, 0x00021840),
            0x801b54f8: (0x00021400, 0x00031400),
        })
    add('drops', '低概率掉落适度提高', '原掉率低于 25% 的四档提高约 1.5 到 2 倍。',
        BATTLE, 3, 0x801c641c, 0x801c642c, {
            0x801c641c: (0x00020000, 0x00040000),
            0x801c6420: (0x00100004, 0x00180008),
            0x801c6424: (0x00400020, 0x00400030),
        })

    lines = ['; 龙战士4 PS 日版汉化 v017，SLPS-02728', f'; IMG SHA-256 {image_hash}',
             '; 关闭或切换后用游戏内存档重启。经验 ×2、×4 只选一项。', '']
    signatures = {}
    for key, (start, original, patched) in entries.items():
        matches = [(name, n) for (name, n), (address, payload) in overlays.items()
                   if address <= start and payload[start - address:start - address + len(original)] == original]
        assert expected_sources[key] in matches, (key, matches)
        signatures[key] = [{'member': name, 'section': n} for name, n in matches]
        title, description = descriptions[key]
        lines.extend((f'[{title}]', 'Type = Gameshark', 'Activation = EndFrame', f'Description = {description}'))
        # All A4 comparisons run before the first A6 write. v0.1-12083 supports both opcodes.
        lines.extend(f'A4{(start + i * 4) & 0xffffff:06X} {value:08X}' for i, value in enumerate(words(original)))
        for i, (old, new) in enumerate(zip(struct.iter_unpack('<H', original), struct.iter_unpack('<H', patched))):
            if old != new:
                lines.append(f'A6{(start + i * 2) & 0xffffff:06X} {old[0]:04X}{new[0]:04X}')
        lines.append('')

    checks = mips_checks(exe, overlays, entries)
    OUTPUT.mkdir(exist_ok=True)
    text = '\n'.join(lines)
    export_checks = verify_export(text, entries, descriptions)
    cht = OUTPUT / FILENAME
    cht.write_text(text, encoding='utf-8', newline='\n')
    exported = cht.read_bytes()
    assert exported == text.encode('utf-8')
    report = {'build_version': 17, 'image_sha256': image_hash, 'cheat_sha256': hashlib.sha256(exported).hexdigest(),
              'examined_ram_sections': len(overlays), 'signature_matches': signatures,
              'instruction_checks': checks, 'export_checks': export_checks,
              'duckstation_version_source_checked': '0.1-12083',
              'runtime_tested': False}
    (OUTPUT / '离线校验.json').write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    print(f'{len(entries)} cheats, {sum(checks.values())} MIPS cases, {export_checks} export cases, {len(overlays)} RAM sections')


if __name__ == '__main__':
    main()
