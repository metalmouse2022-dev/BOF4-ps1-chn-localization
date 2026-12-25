"""Build and verify a new full-corpus image from the preserved JP disc."""

import argparse
from collections import Counter
import hashlib
from pathlib import Path
import shutil

from bof4_formats import RawImage, emi_sections
from build_probe_v001 import checksum_sector
from phase1_inventory import ROOT, save
from stage_full_even10 import hash_file, read


SECTOR = 2352
PAYLOAD = 2048
EXE = 'SLPS_027.28'


def sha(data):
    return hashlib.sha256(data).hexdigest()


def prepare(source, resource_dir, engine_dir):
    resource_report = read(resource_dir / 'manifest.json')
    assert resource_report['source_image_sha256'] == source['sha256']
    engine_report = read(engine_dir / 'verification.json')
    host_report = read(engine_dir / 'host_verification.json')
    exe = (engine_dir / f'{EXE}.candidate').read_bytes()
    assert sha(exe) == engine_report['sha256'] == host_report['engine_sha256']
    assert host_report['loader_transition_checks'] >= 7 and host_report['native_variable_and_name_checks'] >= 7
    assert host_report['palette_upload_checks'] >= 2 and host_report['polygon_texture_and_budget_checks'] >= 30
    stage = ROOT / 'work/full_even10_20261111_v3'
    stage_report = read(stage / 'report.json')
    stage_check = read(stage / 'independent_verification.json')
    assert hash_file(stage / 'report.json') == resource_report['stage_report_sha256']
    assert stage_check['all_text_banks_fit'] and stage_check['font_payload_hashes_verified'] == 296
    assert stage_report['non_font_textures_preserved'] == ['BIN/WORLD/AREAD143.EMI']

    reader = RawImage(ROOT / source['path'])
    updates = {}
    member_hashes = {}
    sector_counts = Counter()
    try:
        catalog = reader.catalog()
        files = {item['path']: item for item in catalog}
        plan = [(row['path'], row) for row in resource_report['members']] + [(EXE, None)]
        for name, row in plan:
            item = files[name]
            original = reader.read(item['lba'], item['size'])
            if row is None:
                assert original == (ROOT / f'work/phase2/{EXE}.original').read_bytes()
                candidate = exe
            else:
                assert item['lba'] == row['original_lba'] and sha(original) == row['original_sha256']
                candidate = (resource_dir / name).read_bytes()
                assert sha(candidate) == row['candidate_sha256']
                assert emi_sections(original) == emi_sections(candidate)
            assert len(candidate) == len(original) == item['size']
            member_hashes[name] = sha(candidate)
            for offset in range(0, len(original), PAYLOAD):
                old = original[offset:offset + PAYLOAD]
                new = candidate[offset:offset + PAYLOAD]
                if old == new:
                    continue
                lba = item['lba'] + offset // PAYLOAD
                assert lba not in updates
                reader.handle.seek(lba * SECTOR)
                sector = reader.handle.read(SECTOR)
                assert sector[24:24 + len(old)] == old
                updated = bytearray(sector)
                updated[24:24 + len(new)] = new
                updates[lba] = checksum_sector(updated)
                sector_counts[name] += 1
    finally:
        reader.close()
    assert updates and len(member_hashes) == len(plan)
    return updates, catalog, member_hashes, sector_counts, stage_report, stage_check


def write_image(source, pending, updates):
    original = ROOT / source['path']
    source_digest = hashlib.sha256()
    total = source['size'] // SECTOR
    with original.open('rb') as before, pending.open('xb') as target:
        for first in range(0, total, 256):
            data = before.read(SECTOR * 256)
            source_digest.update(data)
            for n in range(len(data) // SECTOR):
                offset = n * SECTOR
                target.write(updates.get(first + n, data[offset:offset + SECTOR]))
        assert not before.read(1)
    assert source_digest.hexdigest() == source['sha256']
    assert pending.stat().st_size == source['size']

    result_digest = hashlib.sha256()
    with original.open('rb') as before, pending.open('rb') as after:
        for first in range(0, total, 256):
            old = before.read(SECTOR * 256)
            new = after.read(SECTOR * 256)
            assert len(old) == len(new) and len(new) % SECTOR == 0
            result_digest.update(new)
            for n in range(len(old) // SECTOR):
                offset = n * SECTOR
                old_sector = old[offset:offset + SECTOR]
                new_sector = new[offset:offset + SECTOR]
                replacement = updates.get(first + n)
                if replacement is None:
                    assert new_sector == old_sector
                else:
                    assert new_sector == replacement and new_sector != old_sector
                    assert checksum_sector(new_sector) == new_sector
        assert not before.read(1) and not after.read(1)
    return result_digest.hexdigest(), total


def verify_members(path, catalog, expected):
    reader = RawImage(path)
    try:
        assert reader.catalog() == catalog
        for item in catalog:
            name = item['path']
            if name in expected:
                actual = reader.read(item['lba'], item['size'])
                assert sha(actual) == expected[name], name
    finally:
        reader.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('engine', type=Path)
    parser.add_argument('resources', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    out = args.output.resolve()
    assert out.is_relative_to(ROOT / 'build') and not out.exists()
    source = read(ROOT / 'original/source_manifest.json')['image']
    assert shutil.disk_usage(ROOT).free > source['size']
    updates, catalog, hashes, counts, stage, check = prepare(source, args.resources, args.engine)
    out.mkdir(exist_ok=False)
    stem = 'BOF4_SLPS02728_zhCN_full_v010'
    pending = out / f'{stem}.img.pending'
    image = out / f'{stem}.img'
    cue = out / f'{stem}.cue'
    image_sha, compared = write_image(source, pending, updates)
    verify_members(pending, catalog, hashes)
    pending.rename(image)
    cue.write_text(f'FILE "{image.name}" BINARY\n  TRACK 01 MODE2/2352\n    INDEX 01 00:00:00\n', 'ascii')
    report = {'build_version': 10, 'image': str(image), 'cue': str(cue), 'image_sha256': image_sha,
              'source_image_sha256': source['sha256'], 'image_bytes': image.stat().st_size,
              'compared_sectors': compared, 'changed_sectors': len(updates),
              'changed_sector_edc_ecc_verified': len(updates), 'iso_directory_unchanged': True,
              'read_back_members': len(hashes), 'font_atlases': stage['font_payloads'],
              'text_banks': stage['text_banks'], 'text_spans': check['full_stream_spans_verified'],
              'pointer_references': check['pointer_references_verified'],
              'preserved_raw_spans': check['raw_rows_verified'], 'engine_sha256': hashes[EXE],
              'engine_report': str(args.engine / 'host_verification.json'),
              'resource_report': str(args.resources / 'manifest.json'),
              'full_corpus_reinserted': True, 'runtime_tested': False}
    save(out / 'build_manifest.json', report)
    save(out / 'member_verification.json', {'members_sha256': hashes, 'changed_sectors_per_member': counts})
    print(report)


if __name__ == '__main__':
    main()
