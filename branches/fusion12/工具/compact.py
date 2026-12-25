"""Read the frozen 10px corpus and calculate the independent 12px text budget."""

from collections import defaultdict
from pathlib import Path
import re
import sys

BRANCH = Path(__file__).resolve().parents[1]
ROOT = BRANCH.parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))

from stage_full_even10 import TOKEN, read

STAGE = ROOT / 'work/full_even10_20261111_v3'
RULES = BRANCH / '文本/缩译词表.tsv'
PROTECTED = {'BIN/SYSTEM/INIT.EMI', 'BIN/SYSTEM/GAME.EMI'}
CAPACITY = {28672: 1512, 30720: 1552, 32768: 1596}


def inputs():
    return (read(STAGE / 'report.json'), read(STAGE / 'codebooks.json'),
            read(STAGE / 'display_changes.json'), read(ROOT / 'work/ui_v011/display_names.json'),
            read(ROOT / 'work/full_reinsertion_20261111_compact_final/preflight/candidate_bank_plans.json'))


def prepare(report, book, decisions, names, plans):
    rules = {}
    for line in RULES.read_text('utf-8').splitlines():
        if line and not line.startswith('#'):
            old, new = line.split('\t')
            assert not TOKEN.search(old + new)
            rules[old] = new
    variants = re.compile('|'.join(map(re.escape, sorted(rules, key=len, reverse=True))))
    aliases, native = book['codepoint_aliases'], book['native']
    legacy = [ch for ch, index in book['global_indices'].items() if index < 349]
    assert len(legacy) == 349
    shared = set(legacy) | set(book['singlebyte'])
    shared.update(aliases.get(ch, ch) for row in names['entries'] for ch in row['zh'] if ord(ch) >= 0x3400)
    font_sources = {font['source'] for font in report['fonts']}
    required = defaultdict(set)
    revised = {}
    changes = {}
    for plan in plans:
        source = plan['bank']['source']
        for row in plan['entries']:
            if row.get('preserve_raw_bytes'):
                continue
            uid = row['unit_id']
            before = decisions.get(uid, {}).get('even10_display', row['target'])
            pieces = TOKEN.split(before)
            after = []
            for i, part in enumerate(pieces):
                candidate = variants.sub(lambda m: rules[m[0]], part) if i % 2 == 0 and source not in PROTECTED else part
                after.append(candidate if len(candidate) <= len(part) else part)
            text = ''.join(after)
            revised[row['row_id']] = text
            if text != before:
                changes[row['row_id']] = {'unit_id': uid, 'source': source, 'before': before, 'after': text}
            required[source].update(aliases.get(ch, ch) for part in after[::2] for ch in part if ch not in native)
        if source not in font_sources or '/WORLD/' not in source:
            shared.update(required[source])
    return revised, changes, legacy, shared, required


if __name__ == '__main__':
    report, book, decisions, names, plans = inputs()
    _, changes, _, shared, required = prepare(report, book, decisions, names, plans)
    print('shared', len(shared), 'changed units', len({v['unit_id'] for v in changes.values()}))
    for size, capacity in CAPACITY.items():
        counts = [(len(shared | required[bank['source']]), bank['source'])
                  for bank in report['fonts'] if bank['bytes'] == size]
        print(size, capacity, 'max', max(counts), 'overflow', sum(n > capacity for n, _ in counts))
    print('new public:', ''.join(sorted(shared - set(book['global_indices']) - set(names['new_indices']))))
