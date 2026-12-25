"""Show compact source/draft pairs and apply explicit Codex review decisions.

The caller must actually read and judge every listed row before applying it.
There is deliberately no automatic accept-all command or API-review promotion.
"""
import argparse
import hashlib
import json
import re
from collections import Counter
from phase1_inventory import ROOT
from bof4_gemini import now,save
from translate_full_jp import CORPUS,DRAFT,TOKEN,ENGLISH,NUMBER,KANA,read,foreign_letters

REVIEW=CORPUS/'codex_review'

def source_units():
    edition=read(CORPUS/'source_edition.json')
    errata_path=CORPUS/'source_reading_errata.json'
    errata=read(errata_path)['units'] if errata_path.exists() else {}
    return {u['id']:{**u,**edition['units'][u['id']],
        **({'source':errata[u['id']]['source']} if u['id'] in errata else {})} for u in read(CORPUS/'units.json')}

def candidates(batch):
    d=read(DRAFT/(batch+'.json'))
    return {r['id']:r for r in d['valid']+d['rejected']}

def check(u,zh,english_additions=(),variable_only=False):
    errors=[];visible=TOKEN.sub('',zh)
    if TOKEN.findall(zh)!=u['protected_tokens']:errors.append('control_sequence')
    if '<' in visible or '>' in visible:errors.append('unrecognized_markup')
    if Counter(ENGLISH.findall(visible))!=Counter(u['english_tokens'])+Counter(english_additions):errors.append('english_changed')
    if Counter(NUMBER.findall(visible))!=Counter(u['numeric_tokens']):errors.append('numbers_changed')
    if KANA.search(visible):errors.append('remaining_kana')
    if foreign_letters(visible,u['source']):errors.append('unexpected_script')
    if '\n' in zh or '\r' in zh:errors.append('literal_newline')
    if not visible.strip() and TOKEN.sub('',u['source']).strip() and not variable_only:errors.append('empty')
    if re.search(r'\}\]\s*[,}]|"(?:id|zh|index|segments)"\s*:',visible):errors.append('serialization_fragment')
    return errors

def apply(decision_path):
    decisions=read(decision_path);units=source_units();batch=decisions['batch'];api=candidates(batch)
    path=REVIEW/(batch+'.json');prior=read(path) if path.exists() else {'entries':[]}
    existing={e['id']:e for e in prior['entries']}
    expected={u['id'] for u in read(CORPUS/'batches'/(batch+'.json'))['units']}
    for e in decisions['entries']:
        uid=e['id'];u=units[uid]
        assert uid in expected and (uid in api or e.get('manual')),'Missing API output requires explicit manual translation'
        if e.get('status')=='source_hold':
            existing[uid]={'id':uid,'status':'source_hold','reason':e['reason'],'source':u['source']};continue
        zh=e.get('zh',api.get(uid,{}).get('zh'))
        assert isinstance(zh,str)
        variable_only=e.get('approved_variable_only',False)
        if variable_only:
            assert TOKEN.sub('',u['source']).strip()=='が' and '<C:0700>' in u['source']
            assert not TOKEN.sub('',zh).strip(),'Variable-only exception cannot add prose'
        errors=check(u,zh,e.get('approved_english_additions',()),variable_only)
        if errors:raise ValueError(uid+': '+','.join(errors))
        reuse=None
        if e.get('reuse_from'):
            from review_source_equivalence import validate_record
            reuse=validate_record(e,units)
        existing[uid]={'id':uid,'source':u['source'],'source_sha256':hashlib.sha256(u['source'].encode()).hexdigest(),
          'raw_sha256':u['raw_sha256'],'zh':zh,'status':'codex_reviewed',
          'method':'Reused personally reviewed identical Japanese source with byte/glyph/control proof' if reuse else 'Codex manual translation' if e.get('manual') else 'API draft personally proofread/polished by Codex',
          'changed_from_api':zh!=api.get(uid,{}).get('zh'),'review_note':e.get('note','Source meaning, phrasing, variables and control sequence checked'),
          **({'term_status':e['term_status']} if e.get('term_status') else {}),
          **({'approved_english_additions':e['approved_english_additions']} if e.get('approved_english_additions') else {}),
          **({'approved_variable_only':True} if variable_only else {}),
          **({'reuse_from':e['reuse_from'],'source_equivalence':reuse} if reuse else {}),
          'first_reviewed_at':existing.get(uid,{}).get('first_reviewed_at') or existing.get(uid,{}).get('reviewed_at') or now().isoformat(),
          'reviewed_at':now().isoformat(),'insertion_validated':False}
    save(path,{'batch':batch,'source_edition':'jp-source-v4-20261110 + reviewed v5 errata','entries':list(existing.values())})
    print(json.dumps({'batch':batch,'reviewed':sum(e['status']=='codex_reviewed' for e in existing.values()),
       'source_hold':sum(e['status']=='source_hold' for e in existing.values())}))

def show(batch,start=0,limit=None):
    units=source_units();api=candidates(batch);spec=read(CORPUS/'batches'/(batch+'.json'))
    rows=spec['units'][start:start+limit if limit else None]
    for n,u in enumerate(rows,start):
        uid=u['id'];r=api.get(uid,{})
        print(json.dumps({'n':n,'id':uid,'jp':units[uid]['source'],'zh':r.get('zh'),
            'source_issue':r.get('source_issue') or None,'errors':r.get('issues')},ensure_ascii=False))

def main():
    import sys
    sys.stdout.reconfigure(encoding='utf-8')
    p=argparse.ArgumentParser();p.add_argument('batch',nargs='?');p.add_argument('--start',type=int,default=0)
    p.add_argument('--limit',type=int);p.add_argument('--apply',type=__import__('pathlib').Path);a=p.parse_args()
    if a.apply:apply(a.apply)
    else:show(a.batch,a.start,a.limit)

if __name__=='__main__':main()
