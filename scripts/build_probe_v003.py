"""Japanese-led menu revision with shared UI and per-context glyph allocations.

Preserves v001/v002; never runs the game. PC OCR is not a source for new entries.
"""
import hashlib
import json
import re
from pathlib import Path
import numpy as np
from PIL import Image,ImageDraw,ImageFont
from phase1_inventory import ROOT,save
from bof4_formats import RawImage,emi_sections
from extract_text import JP_CONTROL_LENGTHS,decode_jp,KANJI,HIRAGANA,KATAKANA,JP_PUNCT
from build_probe_v001 import cmap,raster,pack_texture,encode,controls,replace_bank,checksum_sector,sha,SYNC,FONT
from phase2_offline_contracts import snapshot

NAME='BOF4_SLPS02728_zhCN_probe_v003_menu_retranslated'

def main(records_override=None,version=3,name=NAME,recycled_common=None):
    JP_CONTROL_LENGTHS.update({3:1,8:1,10:2,17:1})
    out=ROOT/f'build/probe_v{version:03d}';out.mkdir(parents=True,exist_ok=True)
    output=out/(name+'.img')
    if output.exists():raise FileExistsError('Do not overwrite an existing prototype')
    jp=json.loads((ROOT/'extracted/ps1_jp/text_blocks_phase2.json').read_text('utf-8'))
    old=json.loads((ROOT/'build/probe_v002/translations.json').read_text('utf-8'))
    blocks={(Path(b['source']).stem,b['section']['index']):b for b in jp}
    decisions=json.loads((ROOT/'translations/ps_glyph_review.json').read_text('utf-8'))
    common=[decisions['global_corrections'].get(f'{0x1200+i:04x}',c) for i,c in enumerate(KANJI)]
    reclaimed=[]
    for index,char in (recycled_common or {}).items():
        reclaimed.append({'index':index,'code':f'{0x1200+index:04x}','old_character':common[index],'new_character':char})
        common[index]=char
    records={}
    for entry in old:
        stem=Path(entry['ps1']['source']).stem;key=(stem,entry['ps1']['section']['index'],entry['ps1']['pointer_indices'][0])
        records[key]={**entry,'translation_basis':'legacy_v002_not_retranslated'}
        if stem=='START':
            records[key]['target']=entry['target'].replace('设定','设置').replace('吗？','？').replace('更换','调整')
    def put(stem,section,p,target,reason):
        block=blocks[(stem,section)];row=next(r for r in block['rows'] if p in r['pointer_indices'])
        assert controls(encode_controls_only(target))==controls(bytes.fromhex(row['raw_hex']))
        records[(stem,section,p)]={'category':'menu_retranslated' if stem=='SGAMEN' else 'startup_retranslated',
           'ps1':snapshot(block,row),'target':target,'translation_basis':'japanese_original_only',
           'adaptation':reason,'semantic_review':True,'control_sequence_preserved':True}
    # Four setting commands and their values, independently translated from Japanese.
    simple={
      'ゲーム設定':'游戏设置','ボタン設定':'按键设置','スクリーン':'画面调整','初期化':'重置',
      '振動機能':'振動','ダッシュ':'奔跑','カメラ':'镜头','方向キー':'方向键',
      'メッセージ':'文字速度','サウンド':'声音','コンパス':'指南针',
      'マニュアル':'手動','オート':'自動','ノーマル':'正常','リバース':'反向',
      'おそい':'慢','ふつう':'中','はやい':'快','ステレオ':'立体声','モノラル':'単声道'}
    complex_targets={
      171:'调整游戏设置<C:00>',
      172:'调整按键设置<C:01><C:1507>当前设置:<C:0700><C:00>',
      173:'调整画面<C:00>',
      174:'重置全部设置<C:01><C:1507>按键、画面同時重置<C:00>',
      175:'重置全部设置？<C:00>',
      178:'调整镜头方向<C:00>',
      180:'调整文字速度<C:00>',181:'调整声音设置<C:00>',
      182:'BGM调整<C:00>',183:'SE调整<C:00>',184:'全部设置重置終了<C:00>'}
    title=blocks[('START',7)]
    # Match exact source bytes for the camp's parallel copy, not pointer order.
    parallel={r['raw_hex']:r['pointer_indices'][0] for r in blocks[('SGAMEN',8)]['rows']}
    for r in title['rows']:
        p=r['pointer_indices'][0];source=r['text']
        target=simple.get(source.removesuffix('<C:00>'))
        if target is not None:target+='<C:00>'
        if p in complex_targets:target=complex_targets[p]
        if target is None:continue
        reason='Japanese setting function/value reviewed; readable 動/単 retained within the same Fusion font. No PC OCR text used.'
        put('START',7,p,target,reason)
        if r['raw_hex'] in parallel:put('SGAMEN',8,parallel[r['raw_hex']],target,reason+' Parallel source bytes are identical.')
    for p,text in zip(range(3,10),['道具','技能','装备','状态','编队','设置','存档']):
        put('SGAMEN',8,p,text+'<C:00>','Japanese menu meaning reviewed: 並びかえ changes formation/order; 特能 covers learned abilities.')
    put('SGAMEN',8,10,'使用、整理道具<C:00>','アイテムの使用・整理などを おこないます; shortened without changing operations.')
    put('SGAMEN',9,13,'<C:0700>恢复<C:0703>HP<C:00>','Recipient and recovery amount preserved; natural Chinese verb order, HP unchanged.')
    put('SGAMEN',9,306,'<C:0700>HP恢复(小)<C:0706>魔法<C:01><C:191B40>','小回復 expressed explicitly as recovery (small); element variable and reference target preserved.')
    # A second opening resource contains precisely the same full text and font.
    original_fonts=json.loads((ROOT/'work/phase2/ps_font/font_banks.json').read_text('utf-8'))
    font_by_stem={Path(f['source']).stem:f for f in original_fonts}
    a=blocks[('AREAE023',17)];b=blocks[('AREAE030',12)]
    assert a['sha256']==b['sha256'] and font_by_stem['AREAE023']['glyph_hashes']==font_by_stem['AREAE030']['glyph_hashes']
    for key,r in list(records.items()):
        if key[0]=='AREAE023':
            p=key[2];row=next(x for x in b['rows'] if p in x['pointer_indices'])
            records[('AREAE030',12,p)]={**r,'ps1':snapshot(b,row),
              'duplication_evidence':'Full original text-bank SHA and all original glyph hashes equal AREAE023; not a filename/order assumption.'}
    if records_override is not None:
        # Later bounded probes reuse the verified packing pipeline, supplying
        # an entirely explicit, independently reviewed Japanese-source table.
        records=records_override
    # Only shared UI characters consume the same slots in every supported field.
    visible=lambda text:set(re.sub(r'<C:[^>]+>','',text))
    single={chr(c):c for c in range(0x20,0x5e)}
    single.update({ch:code for code,ch in JP_PUNCT.items()})
    single.update({ch:0x5e+i for i,ch in enumerate(HIRAGANA)})
    single.update({ch:0xae+i for i,ch in enumerate(KATAKANA)});single['…']=0x5b
    base={c:0x1200+i for i,c in reversed(list(enumerate(common)))};base.update(single)
    shared=sorted(set().union(*(visible(r['target']) for k,r in records.items() if k[0]=='SGAMEN'))-base.keys())
    shared_codes={**base,**{c:0x135d+i for i,c in enumerate(shared)}}
    contexts=['INIT','AREAE015','AREAE016','AREAE017','AREAE023','AREAE030','AREAM000','AREAS001']
    extras={};codebooks={}
    for context in contexts:
        source='START' if context=='INIT' else context
        needed=set().union(*(visible(r['target']) for k,r in records.items() if k[0]==source))
        extras[context]=sorted(needed-shared_codes.keys())
        codebooks[context]={**shared_codes,**{c:0x135d+len(shared)+i for i,c in enumerate(extras[context])}}
    print('Allocation',json.dumps({'shared':shared,'extras':extras},ensure_ascii=False),flush=True)
    font=ImageFont.truetype(str(FONT),12);coverage=cmap(FONT)
    bybank={}
    for key,r in records.items():
        stem,section,p=key;context='INIT' if stem=='START' else stem
        codes=shared_codes if stem=='SGAMEN' else codebooks[context]
        assert all(ord(c) in coverage for c in visible(r['target']))
        raw=encode(r['target'],codes)
        assert controls(raw)==controls(bytes.fromhex(r['ps1']['raw_hex']))
        r.update({'compiled_hex':raw.hex(),'compiled_bytes':len(raw),'old_span_bytes':len(bytes.fromhex(r['ps1']['raw_hex']))})
        bybank.setdefault((stem,section),{})[p]=raw
    catalog=json.loads((ROOT/'work/phase1/ps1_emi_catalog.json').read_text('utf-8'))
    image_path=next(ROOT.glob('*.img'));reader=RawImage(image_path)
    resources={};fonts=[];banks=[]
    for stem in contexts+['START','SGAMEN']:
        e=next(x for x in catalog if Path(x['path']).stem==stem)
        original=reader.read(e['lba'],e['size']);data=bytearray(original)
        shift=len(shared)+len(extras.get(stem,[]));relocations={}
        if stem in contexts:
            s=next(s for s in e['sections'] if s['signature']=='0002001c');raw=original[s['offset']:s['offset']+s['size']]
            px=pixels_for(raw);before=px.copy();slots=font_by_stem[stem]['glyph_hashes'];capacity=len(slots)
            local=set()
            for block in jp:
                if block['source']!=e['path']:continue
                for row in block['rows']:
                    local.update(int(t['hex'],16)-0x1200 for t in row['tokens'] if len(t['hex'])==4 and t['hex'][:2] in ('12','13') and t['kind'] in ('glyph','unresolved_glyph') and int(t['hex'],16)>=0x135d)
            assert all(slots[i] is not None for i in range(349+shift)),(stem,shift)
            available=[i for i in range(349+shift,capacity) if slots[i] is not None]
            assert len(available)>=len(local),(stem,len(local),len(available))
            relocations=dict(zip(sorted(local),available))
            required=max([348+shift]+list(relocations.values()))
            for i,dest in relocations.items():
                y,x=divmod(i,21);dy,dx=divmod(dest,21)
                px[dy*12:dy*12+12,dx*12:dx*12+12]=before[y*12:y*12+12,x*12:x*12+12]
            for i,c in enumerate(common+shared+extras[stem]):
                assert ord(c) in coverage
                y,x=divmod(i,21);px[y*12:y*12+12,x*12:x*12+12]=raster(font,c)
            updated=pack_texture(px,s['size']);data[s['offset']:s['offset']+s['size']]=updated
            fonts.append({'source':e['path'],'section':s['index'],'payload_bytes':s['size'],'capacity':sum(x is not None for x in slots),
              'ordinal_slots':len(slots),'used_cells':349+shift+len(local),
              'highest_used_cell':required,'local_code_shift':shift,'new_cells':shift,'local_cells_relocated':len(local),
              'local_cell_relocations':relocations,
              'old_sha256':sha(raw),'new_sha256':sha(updated),'all_local_pixel_hashes_preserved':True})
            if stem=='INIT':
                s=e['sections'][0];assert s['signature']=='0002001e'
                kp=pixels_for(original[s['offset']:s['offset']+s['size']])
                for code in range(0x20,0xff):
                    t=decode_jp(bytes([code]))
                    if len(t)==1 and t[0]['kind']=='glyph' and len(t[0]['text'])==1 and ord(t[0]['text']) in coverage:
                        y,x=divmod(code-0x20,21);kp[64+y*12:76+y*12,x*12:x*12+12]=raster(font,t[0]['text'])
                data[s['offset']:s['offset']+s['size']]=pack_texture(kp,s['size'])
        for block in jp:
            if block['source']!=e['path']:continue
            changes=bybank.get((stem,block['section']['index']),{})
            if not changes and stem not in contexts[1:]:continue
            s=block['section'];assert 'bank' not in s
            original_bank=original[s['offset']:s['offset']+s['size']]
            new,relocated,padding=replace_bank(original_bank,block,changes,shift if stem in contexts[1:] else 0,
                relocations if stem in contexts[1:] else None)
            data[s['offset']:s['offset']+s['size']]=new
            banks.append({'source':e['path'],'section':s['index'],'size':s['size'],'translated_pointers':list(changes),
               'local_code_shift':shift if stem in contexts[1:] else 0,'relocated_local_tokens':relocated,'padding_bytes':padding})
            banks[-1]['local_cell_relocations']=relocations if stem in contexts[1:] else {}
        assert len(data)==len(original) and emi_sections(data)==emi_sections(original)
        (out/(stem+'.EMI')).write_bytes(data)
        resources[e['path']]={'entry':e,'original':original,'updated':bytes(data)}
    reader.close()
    updates={};log=[]
    with image_path.open('rb') as f:
        for path,r in resources.items():
            e=r['entry']
            for offset in range(0,e['size'],2048):
                a=r['original'][offset:offset+2048];b=r['updated'][offset:offset+2048]
                if a==b:continue
                lba=e['lba']+offset//2048;f.seek(lba*2352);original=f.read(2352)
                assert checksum_sector(original)==original
                changed=bytearray(original);changed[24:24+len(b)]=b;changed=checksum_sector(changed)
                assert checksum_sector(changed)==changed
                updates[lba]=changed;log.append({'lba':lba,'source':path,'old_sha256':sha(original),'new_sha256':sha(changed)})
    old_hash=hashlib.sha256();new_hash=hashlib.sha256()
    with image_path.open('rb') as src,output.open('xb') as dst:
        for lba in range(image_path.stat().st_size//2352):
            raw=src.read(2352);assert raw[:12]==SYNC and raw[15]==2
            old_hash.update(raw);changed=updates.get(lba,raw);dst.write(changed);new_hash.update(changed)
    assert old_hash.hexdigest()==json.loads((ROOT/'original/source_manifest.json').read_text('utf-8'))['image']['sha256']
    cue=out/(name+'.cue');cue.write_text(f'FILE "{output.name}" BINARY\n  TRACK 01 MODE2/2352\n    INDEX 01 00:00:00\n','ascii')
    manifest={'name':name,'image':str(output),'cue':str(cue),'size':output.stat().st_size,
      'original_sha256':old_hash.hexdigest(),'image_sha256':new_hash.hexdigest(),
      'font':str(FONT),'font_sha256':sha(FONT.read_bytes()),'font_size':12,
      'reclaimed_common_slots':reclaimed,
      'new_characters':shared,'new_character_count':len(shared),'context_extra_characters':extras,
      'translated_rows':len(records),'japanese_retranslated_rows':sum(r['translation_basis']=='japanese_original_only' for r in records.values()),
      'font_banks':fonts,'text_banks':banks,'changed_sector_count':len(updates),'supported_font_contexts':contexts,
      'exe_changed':False,'file_sizes_changed':False,'section_metadata_changed':False,
      'source_checksums_match':True,'generated_checksums_match':True,'runtime_tested':False,'emulator_launched':False,
      'limitation':('Only listed contexts support this UI glyph set. Every target in this bounded probe is Japanese-source reviewed; this is not the full translation.' if records_override is not None else
      'Only listed contexts support this UI glyph set. New menu text is Japanese-led; retained v002 narrative is marked legacy, not certified as retranslated.')}
    save(out/'build_manifest.json',manifest);save(out/'translations.json',list(records.values()));save(out/'sector_changes.json',log)
    print(json.dumps({'name':name,'image':str(output),'cue':str(cue),'image_sha256':manifest['image_sha256'],
        'translated_rows':len(records),'new_menu_rows':manifest['japanese_retranslated_rows'],
        'changed_sectors':len(updates),'font_contexts':contexts},ensure_ascii=False))

def encode_controls_only(text):
    # Compare control sequences before building a font codebook.
    return b''.join(bytes.fromhex(s) for s in re.findall(r'<C:([0-9A-Fa-f]+)>',text))

def pixels_for(raw):
    from ps_font_atlas import pixels
    return pixels(raw,2)

if __name__=='__main__':main()
