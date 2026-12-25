"""Reinsert the validated full text and font payloads into same-size EMI files."""

import argparse
from collections import defaultdict
import hashlib
from pathlib import Path

from bof4_formats import RawImage, emi_sections
from phase1_inventory import ROOT, save
from stage_full_even10 import hash_file, read


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('stage', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    stage, out = args.stage.resolve(), args.output.resolve()
    assert stage.is_relative_to(ROOT / 'work') and out.is_relative_to(ROOT / 'work')
    stage_report = read(stage / 'report.json')
    check = read(stage / 'independent_verification.json')
    assert check['all_text_banks_fit'] and check['short_code_indices_are_global']
    original = read(ROOT / 'original/source_manifest.json')['image']
    source = ROOT / original['path']
    with source.open('rb') as handle:
        assert hashlib.file_digest(handle, 'sha256').hexdigest() == original['sha256']
    reader = RawImage(source)
    catalog = {entry['path']: entry for entry in reader.catalog()}
    jp_blocks = read(ROOT / 'extracted/ps1_jp/text_blocks_phase4.json')
    groups = defaultdict(list)
    for entry in stage_report['fonts']:
        groups[entry['source']].append((entry, entry['bytes'], None))
    for entry, jp in zip(stage_report['banks'], jp_blocks, strict=True):
        assert entry['source'] == jp['source'] and entry['section'] == jp['section']
        groups[entry['source']].append((entry, entry['budget'], jp['sha256']))
    out.mkdir(parents=True, exist_ok=False)
    members = []
    for member, entries in sorted(groups.items()):
        location = catalog[member]
        before = reader.read(location['lba'], location['size'])
        sections = emi_sections(before)
        after = bytearray(before)
        changes = []
        last_end = 0
        for entry, size, source_sha in sorted(entries, key=lambda row: (
                row[0]['section']['offset'], row[0]['section'].get('bank_offset', 0))):
            section = entry['section']
            original_section = sections[section['index']]
            assert all(section[key] == original_section[key] for key in original_section)
            start = section['offset'] + section.get('bank_offset', 0)
            end = start + size
            assert last_end <= start < end <= section['offset'] + section['size']
            last_end = end
            if source_sha:
                assert hashlib.sha256(before[start:end]).hexdigest() == source_sha
            payload = stage / entry['payload']
            assert hash_file(payload) == entry['sha256']
            data = payload.read_bytes()
            assert len(data) <= size
            after[start:end] = data.ljust(size, b'\0')
            changes.append({'section': section['index'], 'bank': section.get('bank'),
                            'offset': start, 'capacity': size, 'used': len(data),
                            'payload': entry['payload'], 'payload_sha256': entry['sha256']})
        assert len(after) == len(before) and emi_sections(after) == sections
        path = out / member
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(after)
        back = path.read_bytes()
        previous = 0
        for change in changes:
            start = change['offset']
            end = start + change['capacity']
            used_end = start + change['used']
            assert back[previous:start] == before[previous:start]
            assert hashlib.sha256(back[start:used_end]).hexdigest() == change['payload_sha256']
            assert not any(back[used_end:end])
            previous = end
        assert back[previous:] == before[previous:]
        members.append({'path': member, 'original_lba': location['lba'], 'size': len(back),
                        'original_sha256': hashlib.sha256(before).hexdigest(),
                        'candidate_sha256': hashlib.sha256(back).hexdigest(), 'changes': changes})
    reader.close()
    result = {'source_image_sha256': original['sha256'], 'stage_report_sha256': hash_file(stage / 'report.json'),
              'member_count': len(members), 'changed_ranges': sum(len(m['changes']) for m in members),
              'total_bytes': sum(m['size'] for m in members), 'members': members,
              'same_size_and_section_metadata': True, 'bytes_outside_ranges_verified': True,
              'engine_patch_installed': False, 'game_image_built': False, 'runtime_verified': False}
    save(out / 'manifest.json', result)
    print({key: value for key, value in result.items() if key != 'members'})


if __name__ == '__main__':
    main()
