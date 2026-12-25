"""Reviewed display-only abbreviations; full approved translations stay intact."""
import argparse,hashlib,json
from collections import defaultdict
from pathlib import Path
from phase1_inventory import ROOT,save
from review_translation_batch import source_units,check

CORPUS=ROOT/'translations/full_jp_v1'
PATH=CORPUS/'compact_display_forms.json'
sha=lambda s:hashlib.sha256(s.encode('utf-8')).hexdigest()

def load_forms(rows,document=None):
    if document is None:
        if not PATH.exists():return {}
        document=json.loads(PATH.read_text('utf-8'))
    forms=document['entries'];byid={r['id']:r for r in rows}
    units=source_units();reviews={r['id']:r for p in (CORPUS/'codex_review').glob('*.json')
        for r in json.loads(p.read_text('utf-8'))['entries'] if r['status']=='codex_reviewed'}
    for uid,e in forms.items():
        r=byid[uid];u=units[uid];meta=reviews.get(uid,{})
        assert e['source']==u['source'] and e['raw_sha256']==u['raw_sha256']
        assert e['full_translation_sha256']==sha(r['zh']) and e['full_translation']==r['zh']
        assert not check(u,e['short'],meta.get('approved_english_additions',()),meta.get('approved_variable_only',False)),uid
        if e.get('source_equivalence'):
            from review_source_equivalence import prove
            donor=e['source_equivalence']['donor_unit']
            assert prove(donor,uid,units)==e['source_equivalence']
            assert forms[donor]['short']==e['short'],'Equivalent display forms diverged'
    names={'items','weapons','armor','accessories','skills','key_items'};groups=defaultdict(list)
    for r in rows:
        if r['category'] in names:
            groups[r['category'],forms.get(r['id'],{}).get('short',r['zh'] or r['jp'])].append(r)
    for key,group in groups.items():
        if any(r['id'] in forms for r in group) and len({r['jp'] for r in group})>1:
            assert len({r['zh'] or r['jp'] for r in group})==1,('New abbreviation collision',key)
    return {uid:e['short'] for uid,e in forms.items()}

def apply(path):
    path=path.resolve();assert path.is_relative_to(ROOT)
    decisions=json.loads(path.read_text('utf-8'));rows=json.loads((CORPUS/'all_translation_status.json').read_text('utf-8'))
    byid={r['id']:r for r in rows};units=source_units()
    document=json.loads(PATH.read_text('utf-8')) if PATH.exists() else {'full_translations_preserved':True,'entries':{}}
    requested={e['id']:e for e in decisions['entries']}
    if decisions.get('reuse_proven_identical_names') or decisions.get('reuse_proven_identical_technical'):
        from review_source_equivalence import evidence_index,prove
        proof=evidence_index();names={'items','weapons','armor','accessories','skills','key_items'}
        eligible=names|({'system','battle'} if decisions.get('reuse_proven_identical_technical') else set())
        for donor,e in list(requested.items()):
            if byid[donor]['category'] not in eligible or donor not in proof:continue
            for uid,r in byid.items():
                if uid in requested or r['status']!='codex_reviewed' or r['category'] not in eligible:continue
                if (r['jp'],r['raw_sha256'],r['zh'])!=(byid[donor]['jp'],byid[donor]['raw_sha256'],byid[donor]['zh']):continue
                if uid in proof and proof[uid]['signature']==proof[donor]['signature']:
                    requested[uid]={'id':uid,'short':e['short'],'source_equivalence':prove(donor,uid,units)}
    for e in requested.values():
        uid=e['id'];r=byid[uid];u=units[uid]
        assert r['status']=='codex_reviewed' and isinstance(r['zh'],str)
        if e['short']==r['zh']:
            document['entries'].pop(uid,None);continue
        document['entries'][uid]={'source':u['source'],'raw_sha256':u['raw_sha256'],
          'full_translation':r['zh'],'full_translation_sha256':sha(r['zh']),'short':e['short'],
          'method':'Personally checked Japanese-source abbreviation; controls, meaning and identifiers retained',
          'decision_file':str(path.relative_to(ROOT)),'note':e.get('note','Reduce redundant phrasing; retain gameplay meaning'),
          **({'source_equivalence':e['source_equivalence']} if e.get('source_equivalence') else {})}
    load_forms(rows,document);save(PATH,document)
    print(json.dumps({'saved_display_forms':len(document['entries']),'full_translation_records_modified':False}))

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('decision',type=Path);a=p.parse_args();apply(a.decision)
