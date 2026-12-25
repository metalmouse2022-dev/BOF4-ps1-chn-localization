"""Strong per-string Japanese evidence for reusing an approved translation.

Independent of filenames, pointer order and bank layout. Every occurrence
must have identical source bytes, Unicode reading and per-glyph pixel hashes.
"""
import hashlib,json
from functools import lru_cache
from pathlib import Path
from phase1_inventory import ROOT

CORPUS=ROOT/'translations/full_jp_v1'

@lru_cache(maxsize=1)
def evidence_index():
    blocks=json.loads((ROOT/'extracted/ps1_jp/text_blocks_phase4.json').read_text('utf-8'))
    rows={r['id']:r for b in blocks for r in b['rows']}
    occurrences=json.loads((CORPUS/'occurrences.json').read_text('utf-8'))
    result={}
    for o in occurrences:
        row=rows[o['row_id']];tokens=row['tokens']
        if any(t['kind'] not in ('glyph','control') for t in tokens):continue
        if any(t['kind']=='glyph' and len(t['hex'])==4 and not t.get('glyph_sha256') for t in tokens):continue
        signature=hashlib.sha256(json.dumps([(t['kind'],t['hex'],t['text'],t.get('glyph_sha256'))
            for t in tokens],ensure_ascii=False,separators=(',',':')).encode()).hexdigest()
        result.setdefault(o['unit_id'],[]).append((o['row_id'],signature))
    # A unit with an unproved occurrence is ineligible, even if others match.
    totals={}
    for o in occurrences:totals[o['unit_id']]=totals.get(o['unit_id'],0)+1
    return {uid:{'signature':items[0][1],'rows':[r for r,s in items]}
        for uid,items in result.items()
        if len(items)==totals[uid] and len({s for r,s in items})==1}

def prove(a,b,units):
    ua,ub=units[a],units[b];e=evidence_index()
    assert ua['source']==ub['source'] and ua['raw_sha256']==ub['raw_sha256'],'Different source text or bytes'
    assert a in e and b in e and e[a]['signature']==e[b]['signature'],'Glyph/control evidence differs'
    held=set(json.loads((CORPUS/'source_display_policy.json').read_text('utf-8'))['all_display_mapping_unverified_ids'])
    assert a not in held and b not in held,'Unproved battle display mapping'
    assert '<RAW:' not in ua['source'] and '<GLYPH:' not in ua['source']
    return {'donor_unit':a,'recipient_unit':b,'raw_sha256':ua['raw_sha256'],
        'source_sha256':hashlib.sha256(ua['source'].encode()).hexdigest(),
        'glyph_control_fingerprint':e[a]['signature'],
        'donor_rows':e[a]['rows'],'recipient_rows':e[b]['rows']}

def direct_review(uid):
    for p in (CORPUS/'codex_review').glob('*.json'):
        for r in json.loads(p.read_text('utf-8'))['entries']:
            if r['id']==uid and r['status']=='codex_reviewed' and not r.get('reuse_from'):return r
    raise ValueError('No direct personal review for donor '+uid)

def validate_record(record,units,donor=None):
    source=donor or direct_review(record['reuse_from'])
    assert not source.get('reuse_from'),'Chained reuse is not allowed'
    proof=prove(source['id'],record['id'],units)
    assert record['zh']==source['zh'],'Reused translation differs from its personal review'
    for key in ('approved_english_additions','approved_variable_only'):
        assert record.get(key)==source.get(key),'Review exception not inherited exactly'
    return proof
