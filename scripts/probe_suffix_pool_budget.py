"""Rebuild staging text banks with lossless suffix sharing and original aliases.

No game writes. The optional one-byte alphabet remains an unimplemented
proposal; all output banks require the corresponding renderer/codec first.
"""
import argparse,hashlib,json,re,struct
from pathlib import Path
from collections import Counter
from phase1_inventory import ROOT,save
from extract_text import HIRAGANA,KATAKANA,JP_PUNCT
from probe_bitplane_font_capacity import encode_index
from translate_full_jp import TOKEN

def rebuild(block,values,share_suffix):
    table=bytes.fromhex(block['pointer_table_hex']);table_size=len(table)
    assert struct.unpack_from('<H',table)[0]==table_size
    first_pointer=struct.unpack_from('<H',table)[0]
    first=next(i for i,r in enumerate(block['rows']) if r['offset']==first_pointer)
    # Keep pointer 0 == table length: several tools/consumers use it as a count.
    anchor=values[first];pool=bytearray(anchor);stored=[(0,anchor)]
    locations={anchor:0};suffixes=0
    for value in sorted(set(values)-{anchor},key=lambda v:(-len(v),v)):
        parent=next(((off,data) for off,data in stored if share_suffix and data.endswith(value)),None)
        if parent:
            locations[value]=parent[0]+len(parent[1])-len(value);suffixes+=1
        else:
            locations[value]=len(pool);stored.append((len(pool),value));pool.extend(value)
    result=bytearray(table);result.extend(pool);rows=[]
    for row,value in zip(block['rows'],values):
        offset=table_size+locations[value]
        assert offset<=65535 and offset+len(value)<=len(result)
        for index in row['pointer_indices']:struct.pack_into('<H',result,index*2,offset)
        rows.append({'row_id':row['id'],'offset':offset,'length':len(value),
            'pointer_indices':row['pointer_indices'],'target_sha256':hashlib.sha256(value).hexdigest()})
    # Independently follow every rebuilt pointer and compare full target bytes.
    parsed_count=struct.unpack_from('<H',result)[0]//2
    assert parsed_count==block['pointer_count']
    for row,value in zip(block['rows'],values):
        addresses=[struct.unpack_from('<H',result,index*2)[0] for index in row['pointer_indices']]
        assert len(set(addresses))<=1,'Source alias group split'
        for address in addresses:
            assert table_size<=address<len(result)
            assert bytes(result[address:address+len(value)])==value,row['id']
    assert struct.unpack_from('<H',result)[0]==table_size
    return bytes(result),rows,suffixes

def main():
    p=argparse.ArgumentParser();p.add_argument('snapshot',type=Path);p.add_argument('output',type=Path)
    p.add_argument('--singlebyte-proposal',type=Path);a=p.parse_args()
    directory=a.snapshot.resolve()/'preflight';output=a.output.resolve()
    assert output.is_relative_to((ROOT/'work').resolve())
    output.mkdir(parents=True,exist_ok=False)
    read=lambda f:json.loads(f.read_text('utf-8'))
    plans=read(directory/'candidate_bank_plans.json');maps=read(directory/'codebooks.json')
    summary=read(directory/'summary.json');short_proposal=read(a.singlebyte_proposal or directory/'common_singlebyte_proposal.json')
    assert short_proposal['input_candidate_sha256']==hashlib.sha256((directory/'candidate_bank_plans.json').read_bytes()).hexdigest()
    assert summary['input_status_sha256']==hashlib.sha256((ROOT/'translations/full_jp_v1/all_translation_status.json').read_bytes()).hexdigest()
    if 'input_compact_forms_sha256' in summary:
        assert summary['input_compact_forms_sha256']==hashlib.sha256((ROOT/'translations/full_jp_v1/compact_display_forms.json').read_bytes()).hexdigest()
    blocks=read(ROOT/'extracted/ps1_jp/text_blocks_phase4.json')
    native={chr(c):bytes((c,)) for c in range(0x20,0x5e)}
    native.update({ch:bytes((n,)) for n,ch in JP_PUNCT.items()})
    native.update({ch:bytes((0x5e+i,)) for i,ch in enumerate(HIRAGANA)})
    native.update({ch:bytes((0xae+i,)) for i,ch in enumerate(KATAKANA)})
    common={c:encode_index(i) for c,i in zip(maps['global_characters'],maps['global_raw_indices'])}
    short={ch:bytes((code,)) for ch,code in zip(short_proposal['selected_characters'],
        short_proposal.get('singlebyte_codes',range(0x5e,0xff)))}
    reports=[];original_rows=0;original_pointers=0
    for n,(plan,block) in enumerate(zip(plans,blocks)):
        assert (plan['bank']['source'],plan['bank']['section'])==(block['source'],block['section'])
        targets={e['row_id']:e for e in plan['entries']};context=maps['contexts'][block['source']]
        book={**common,**{c:encode_index(i) for c,i in zip(context['local_characters'],context['local_raw_indices'])},**native}
        old_values=[bytes.fromhex(r['raw_hex']) for r in block['rows']]
        # Check the pooling mechanism against every original byte span too.
        rebuilt,_,_=rebuild(block,old_values,True)
        assert len(rebuilt)<=plan['bank']['original_bytes']
        original_rows+=len(old_values);original_pointers+=block['pointer_count']
        values=[];compact=[]
        for row in block['rows']:
            e=targets.get(row['id'])
            if e is None:values.append(bytes.fromhex(row['raw_hex']));compact.append(values[-1]);continue
            assert hashlib.sha256(bytes.fromhex(row['raw_hex'])).hexdigest()==e['source_raw_sha256']
            if e.get('preserve_raw_bytes'):
                assert e['compiled_hex']==row['raw_hex']
                values.append(bytes.fromhex(row['raw_hex']));compact.append(values[-1]);continue
            regular=bytearray();onebyte=bytearray()
            for part in re.split(r'(<(?:C|RAW):[0-9A-Fa-f]+>)',e['target']):
                if not part:continue
                if part.startswith(('<C:','<RAW:')):
                    data=bytes.fromhex(part.split(':')[1][:-1]);regular.extend(data);onebyte.extend(data)
                else:
                    for ch in part:regular.extend(book[ch]);onebyte.extend(short.get(ch,book[ch]))
            assert regular.hex()==e['compiled_hex'],e['row_id']
            values.append(bytes(regular));compact.append(bytes(onebyte))
        base={'source':block['source'],'section':block['section'],'original_bytes':plan['bank']['original_bytes'],'variants':{}}
        for label,items in [('threebyte',values),('singlebyte_proposal',compact)]:
            exact,_,_=rebuild(block,items,False)
            pooled,rowmap,count=rebuild(block,items,True)
            assert len(pooled)<=len(exact)
            name=f'{n:03d}_{label}'
            path=output/(name+'.bin');path.write_bytes(pooled)
            save(output/(name+'_pointers.json'),{'source':block['source'],'section':block['section'],
                'original_pointer_table_size':block['pointer_table_size'],'rows':rowmap})
            base['variants'][label]={'payload':str(path.relative_to(ROOT)),'bytes':len(pooled),
                'exact_only_bytes_with_first_pointer_anchored':len(exact),'suffix_saved_bytes':len(exact)-len(pooled),
                'reused_proper_suffixes':count,'excess':max(0,len(pooled)-base['original_bytes']),
                'sha256':hashlib.sha256(pooled).hexdigest()}
        reports.append(base)
    totals={}
    for label in ('threebyte','singlebyte_proposal'):
        variants=[r['variants'][label] for r in reports]
        totals[label]={'over_budget_banks':sum(v['excess']>0 for v in variants),
            'total_excess_bytes':sum(v['excess'] for v in variants),
            'total_suffix_saved_bytes':sum(v['suffix_saved_bytes'] for v in variants),
            'largest_excess_bytes':max(v['excess'] for v in variants)}
    approved={'codex_reviewed','codex_reviewed_existing','retain_original_readable_or_english',
        'retain_original_battle_display','retain_original_user_deferred'}
    pending=sorted({e['status'] for plan in plans for e in plan['entries'] if e['status'] not in approved})
    report={'experiment_only':True,'game_image_modified':False,'font_slots_actually_reclaimed':0,
        'runtime_verified':False,'includes_nonapproved_candidates':bool(pending),
        'nonapproved_candidate_statuses':pending,
        'input_status_sha256':summary['input_status_sha256'],'input_candidate_sha256':short_proposal['input_candidate_sha256'],
        'original_raw_spans_verified':original_rows,'original_pointer_references_verified':original_pointers,
        'first_pointer_equals_table_size_preserved':True,'all_source_alias_groups_preserved':True,
        'all_target_byte_sequences_read_back':True,'totals':totals,'banks':reports,
        'remaining':['Renderer/codec not integrated','Single-byte kana-slot consumers not cleared',
            *(['Unapproved source/display candidates'] if pending else []),
            'Resource/RAM growth for overflowing banks']}
    save(output/'report.json',report)
    print(json.dumps({k:v for k,v in report.items() if k not in ('banks','remaining')},ensure_ascii=False))

if __name__=='__main__':main()
