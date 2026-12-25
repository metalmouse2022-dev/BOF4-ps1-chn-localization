"""Expand the early probe using personally reviewed text and remaining budgets.

Selection is mechanical only after Codex semantic review. No unreviewed API
candidate, truncation, font approximation or resource growth is permitted.
"""
import argparse
import copy
import hashlib
import json
import re
from collections import Counter
from pathlib import Path
from phase1_inventory import ROOT,save
from phase2_offline_contracts import snapshot
from extract_text import KANJI,JP_PUNCT,HIRAGANA,KATAKANA,JP_CONTROL_LENGTHS
from build_probe_v001 import encode
from build_probe_v003 import main as build
from review_translation_batch import source_units,check
from verify_probe_layout import metrics

NAME='BOF4_SLPS02728_zhCN_probe_v006_early_expanded'

# Personally checked opening short forms. Full readings/translations remain in
# the corpus; these omit only exclamations and use readily understood kanji.
OPENING_SHORT={
 '<C:170100>「あ‥、<C:0B>だいじょうぶです<C:01>兄さま‥！<C:00>':'<C:170100>「‥<C:0B>我无事<C:01>大哥‥！<C:00>',
 '<C:174200>「つかまってろ！<C:1620>':'<C:174200>「別放手！<C:1620>',
 '<C:178341>「ダメだ！　当たる！<C:1620>':'<C:178341>「要撞上了！<C:1620>'}

def display_form(text):
    # Reuse the game's punctuation cells. The full natural translation remains
    # unchanged in codex_review; only this bounded display form is normalized.
    for a,b in [('……','‥'),('…','‥'),('，','、'),('：',':'),('（','('),('）',')'),('“','「'),('”','」'),(' ','　')]:
        text=text.replace(a,b)
    return text

def prepare():
    JP_CONTROL_LENGTHS.update({3:1,8:1,10:2,17:1})
    corpus=ROOT/'translations/full_jp_v1'
    manifest=json.loads((ROOT/'build/probe_v005/build_manifest.json').read_text('utf-8'))
    old=json.loads((ROOT/'build/probe_v005/translations.json').read_text('utf-8'))
    records={r['ps1']['row_id']:copy.deepcopy(r) for r in old};original_ids=set(records)
    units=source_units()
    reviewed={r['id']:r for p in (corpus/'codex_review').glob('*.json')
        for r in json.loads(p.read_text('utf-8'))['entries'] if r['status']=='codex_reviewed'}
    blocks=json.loads((ROOT/'extracted/ps1_jp/text_blocks_phase4.json').read_text('utf-8'))
    byrow={r['id']:(b,r) for b in blocks for r in b['rows']}
    corrections=json.loads((ROOT/'translations/ps_glyph_review.json').read_text('utf-8'))['global_corrections']
    common=[corrections.get(f'{0x1200+i:04x}',c) for i,c in enumerate(KANJI)]
    recycled={r['index']:r['new_character'] for r in manifest['reclaimed_common_slots']}
    for i,ch in recycled.items():common[i]=ch
    single={chr(c):c for c in range(0x20,0x5e)}
    single.update({ch:code for code,ch in JP_PUNCT.items()})
    single.update({ch:0x5e+i for i,ch in enumerate(HIRAGANA)})
    single.update({ch:0xae+i for i,ch in enumerate(KATAKANA)});single['…']=0x5b
    base={c:0x1200+i for i,c in reversed(list(enumerate(common)))};base.update(single)
    shared={**base,**{ch:0x135d+i for i,ch in enumerate(manifest['new_characters'])}}
    known={ctx:set(shared)|set(manifest['context_extra_characters'][ctx]) for ctx in manifest['supported_font_contexts']}
    known['SGAMEN']=set(shared)
    free={Path(f['source']).stem:f['capacity']-f['used_cells'] for f in manifest['font_banks']};free['SGAMEN']=0
    bank_budget={(b['source'],b['section']):b['padding_bytes'] for b in manifest['text_banks']}
    pending=[];rejected=Counter();added=[]
    for o in json.loads((corpus/'occurrences.json').read_text('utf-8')):
        rid=o['row_id'];stem=Path(o['source']).stem;ctx='INIT' if stem=='START' else stem
        if rid in records or ctx not in known or o['unit_id'] not in reviewed:continue
        r=reviewed[o['unit_id']];u=units[o['unit_id']];b,row=byrow[rid]
        shortened=stem in ('AREAE023','AREAE030') and u['source'] in OPENING_SHORT
        text=display_form(OPENING_SHORT[u['source']] if shortened else r['zh'])
        if (o['source'],b['section']['index']) not in bank_budget or 'bank' in b['section']:continue
        assert hashlib.sha256(bytes.fromhex(row['raw_hex'])).hexdigest()==r['raw_sha256']==u['raw_sha256']
        assert row['text']==r['source']==u['source']
        if '<RAW:' in text or '<GLYPH:' in text:rejected['opaque_source']+=1;continue
        assert not check(u,text,r.get('approved_english_additions',()),r.get('approved_variable_only',False))
        chars=set(re.sub(r'<C:[^>]+>','',text))
        # Temporary valid double-byte cells measure length only, never exported.
        codes={**shared,**{c:0x1200 for c in chars-set(shared)}}
        encoded=encode(text,codes);before=metrics(bytes.fromhex(row['raw_hex']));after=metrics(encoded)
        if len(before)!=len(after) or any(y['base_cells']>x['base_cells'] or y['variables']!=x['variables'] for x,y in zip(before,after)):
            rejected['relative_line_budget']+=1;continue
        pending.append({'occurrence':o,'review':r,'block':b,'row':row,'target':text,'chars':chars,
            'context':ctx,'bank':(o['source'],b['section']['index']),'delta':len(encoded)-len(bytes.fromhex(row['raw_hex'])),
            'adaptation':'Codex Japanese-reviewed opening short form; no plot fact removed; readable kanji/native punctuation.' if shortened else
                'Personally reviewed Japanese source; native punctuation normalization only; original cell/byte budgets checked.'})
    while True:
        eligible=[p for p in pending if len(p['chars']-known[p['context']])<=free[p['context']]
            and p['delta']<=bank_budget.get(p['bank'],0)]
        if not eligible:break
        chosen=min(eligible,key=lambda p:(len(p['chars']-known[p['context']]),p['delta']>0,p['delta'],p['row']['id']))
        pending.remove(chosen);p=chosen;ctx=p['context'];new=p['chars']-known[ctx]
        free[ctx]-=len(new);known[ctx]|=new;bank_budget[p['bank']]-=p['delta']
        b,row=p['block'],p['row'];o=p['occurrence']
        records[row['id']]={'category':'early_expanded' if ctx not in ('INIT','SGAMEN') else 'system_expanded',
            'ps1':snapshot(b,row),'target':p['target'],'translation_basis':'japanese_original_only',
            'full_translation_unit_id':o['unit_id'],'full_translation':p['review']['zh'],
            'semantic_review':True,'control_sequence_preserved':True,
            'adaptation':p['adaptation'],
            'source_context_sha256':o['context_sha256']}
        added.append({'row_id':row['id'],'unit_id':o['unit_id'],'context':ctx,'jp':row['text'],
            'full_zh':p['review']['zh'],'probe_zh':p['target'],'new_glyphs':sorted(new),'byte_delta':p['delta'],'adaptation':p['adaptation']})
    rejected['remaining_font_or_bank_budget']=len(pending)
    plan={'base_version':5,'translated_rows':len(records),'new_rows':len(added),
        'new_rows_by_context':dict(Counter(r['context'] for r in added)),
        'font_cells_remaining':free,'bank_bytes_remaining':{f'{a}:s{b:02d}':n for (a,b),n in bank_budget.items()},
        'not_selected_reasons':dict(rejected),'new_entries':added,'rare_shape_substitution_enabled':False,
        'unchanged_existing_targets':all(records[r['ps1']['row_id']]['target']==r['target'] for r in old)}
    assert original_ids<=records.keys() and plan['unchanged_existing_targets']
    save(ROOT/'translations/retranslation/probe_v006_expansion.json',plan)
    final={(Path(r['ps1']['source']).stem,r['ps1']['section']['index'],r['ps1']['pointer_indices'][0]):r for r in records.values()}
    print(json.dumps({k:v for k,v in plan.items() if k not in ('new_entries','bank_bytes_remaining')},ensure_ascii=False))
    return final,recycled

if __name__=='__main__':
    import sys
    sys.stdout.reconfigure(encoding='utf-8')
    parser=argparse.ArgumentParser();parser.add_argument('--prepare-only',action='store_true');args=parser.parse_args()
    if (ROOT/'build/probe_v006'/(NAME+'.img')).exists():raise FileExistsError('Preserve the existing v006 image and its frozen plan')
    records,recycled=prepare()
    if not args.prepare_only:build(records_override=records,version=6,name=NAME,recycled_common=recycled)
