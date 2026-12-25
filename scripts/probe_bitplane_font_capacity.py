"""Offline packing experiment only; does not modify a game or executable.

Fusion12 CJK ink fits an 11x11 rectangle after removing the blank first row
and last column. Four independent one-bit masks may share each 4bpp texel.
This proves storage and lossless ink recovery, not a working PS1 renderer.
"""
import hashlib,json
import struct
from collections import defaultdict,Counter
from pathlib import Path
import numpy as np
from PIL import Image,ImageDraw,ImageFont
from phase1_inventory import ROOT,save
from translate_full_jp import TOKEN
from extract_text import KANJI,HIRAGANA,KATAKANA,JP_PUNCT
from build_probe_v001 import FONT,cmap,pack_texture
from build_probe_v006 import display_form
from ps_font_atlas import pixels

OUT=ROOT/'work/full_font_engine/bitplane_capacity'

def slots_for(size,height):
    # The first 460 cells are identical in every font. Larger payloads can use
    # two bottom rows. Order the left halves first so 30/32 KiB agree too.
    base=[(x,y) for y in range(0,220,11) for x in range(0,246,11)]
    extra=[(x,y) for left,right in ((0,121),(121,253)) for y in (231,242) for x in range(left,right,11)]
    return [(x,y) for x,y in base+extra
            if y+10<height
            if all((yy//32)*2+xx//128<size//2048 for yy in (y,y+10) for xx in (x,x+10))]

def allocate_codes(count,slots):
    # Fixed stride 512 makes each shared character use the same raw code,
    # texture coordinates and plane in every context. Physical holes are not
    # mistaken for capacity; extra rows are used only by backed payloads.
    available=[(plane*512+cell,plane,cell) for cell_range in (range(460),range(460,len(slots)))
               for plane in range(4) for cell in cell_range]
    assert count<=len(available)
    return available[:count]

def encode_index(index):
    assert 0<=index<2048
    if index<504:return (0x1200+index).to_bytes(2,'big')
    return bytes((0x13,0xf8+(index>>8),index&255))

def decode_index(data):
    assert len(data) in (2,3)
    if len(data)==2:return int.from_bytes(data,'big')-0x1200
    assert data[0]==0x13 and 0xf8<=data[1]<=0xff
    return ((data[1]-0xf8)<<8)|data[2]

def main():
    OUT.mkdir(parents=True,exist_ok=True)
    status=ROOT/'translations/full_jp_v1/all_translation_status.json'
    rows=json.loads(status.read_text('utf-8'));byid={r['id']:r for r in rows}
    from compact_display_forms import load_forms
    compact=load_forms(rows)
    occ=json.loads((ROOT/'translations/full_jp_v1/occurrences.json').read_text('utf-8'))
    banks=json.loads((ROOT/'work/phase2/ps_font/font_banks.json').read_text('utf-8'))
    corrections=json.loads((ROOT/'translations/ps_glyph_review.json').read_text('utf-8'))['global_corrections']
    legacy=[corrections.get(f'{0x1200+i:04x}',c) for i,c in enumerate(KANJI)]
    native_single={chr(c) for c in range(0x20,0x5e)}|set(HIRAGANA)|set(KATAKANA)|set(JP_PUNCT.values())
    def atlas_chars(s):return set(TOKEN.sub('',display_form(s or '')))-native_single
    global_chars=set(legacy);scene=defaultdict(set);frequency=Counter()
    for o in occ:
        r=byid[o['unit_id']]
        if r.get('preserve_raw_bytes'):continue
        text=compact.get(r['id'],r['zh'] or r['jp'])
        chars=atlas_chars(text);scene[o['source']]|=chars
        frequency.update(c for c in TOKEN.sub('',display_form(text)) if c in chars)
        # Include battle, return/shop/message resources, not only category=system.
        if '/WORLD/' not in o['source']:global_chars|=chars
    global_order=legacy+sorted(global_chars-set(legacy),key=lambda c:(-frequency[c],c))
    all_chars=global_chars|set().union(*scene.values());coverage=cmap(FONT)
    missing=sorted(c for c in all_chars if ord(c) not in coverage)
    font=ImageFont.truetype(str(FONT),12);ink={};outside=[]
    for ch in sorted(all_chars-set(missing)):
        im=Image.new('L',(12,12));ImageDraw.Draw(im).text((0,0),ch,font=font,fill=255)
        full=np.asarray(im)>=128
        if full[0,:].any() or full[:,11].any():outside.append(ch)
        compact=full[1:12,:11];restored=np.zeros_like(full);restored[1:12,:11]=compact
        if not np.array_equal(restored,full):continue
        ink[ch]=compact.astype(np.uint8)
    # Every possible stored nibble must isolate exactly the selected bit.
    for plane in range(4):
        palette=np.array([1 if n&(1<<plane) else 0 for n in range(16)],dtype=np.uint8)
        assert all(palette[n]==((n>>plane)&1) for n in range(16))
    for index in range(2048):assert decode_index(encode_index(index))==index
    reports=[];worst={}
    for b in banks:
        if b['glyph_hashes'][:349]!=banks[0]['glyph_hashes'][:349]:continue
        order=global_order+sorted(scene[b['source']]-global_chars,key=lambda c:(-frequency[c],c))
        slots=slots_for(b['bytes'],b['height']);capacity=len(slots)*4
        report={'source':b['source'],'original_bytes':b['bytes'],'native_cells':b['capacity'],
                'compact_cells_per_plane':len(slots),'four_plane_capacity':capacity,
                'characters_including_legacy349':len(order),'fits_storage':len(order)<=capacity,
                'headroom':capacity-len(order)}
        reports.append(report)
        if b['bytes'] not in worst or len(order)>len(worst[b['bytes']][1]):worst[b['bytes']]=(b,order)
    prototypes=[]
    if not missing and not outside:
        for size,(b,order) in sorted(worst.items()):
            slots=slots_for(size,b['height']);px=np.zeros((b['height'],256),np.uint8)
            allocation=allocate_codes(len(order),slots)
            for (raw_index,plane,cell),ch in zip(allocation,order):
                x,y=slots[cell]
                assert plane<4
                px[y:y+11,x:x+11]|=ink[ch]<<plane
            palette_words=[0x7fff if n&(1<<plane) else 0 for plane in range(4) for n in range(16)]
            palette_bytes=struct.pack('<64H',*palette_words)
            packed=np.frombuffer(palette_bytes,dtype=np.uint8)
            px[223,0::2]=packed&15;px[223,1::2]=packed>>4
            payload=pack_texture(px,size);decoded=pixels(payload,2)
            clut_bytes=(decoded[223,0::2]|(decoded[223,1::2]<<4)).tobytes()
            assert clut_bytes==palette_bytes
            for (raw_index,plane,cell),ch in zip(allocation,order):
                assert decode_index(encode_index(raw_index))==raw_index
                x,y=slots[cell]
                actual=(decoded[y:y+11,x:x+11]>>plane)&1
                assert np.array_equal(actual,ink[ch]),(b['source'],ch)
            path=OUT/f'experiment_{size}.bin';path.write_bytes(payload)
            prototypes.append({'source':b['source'],'payload':str(path.relative_to(ROOT)),
                'bytes':len(payload),'sha256':hashlib.sha256(payload).hexdigest(),
                'all_characters_roundtrip':len(order)})
            save(OUT/f'experiment_{size}_map.json',{'characters':order,'slots':slots,
                'raw_indices':[a[0] for a in allocation],
                'screen_y_offset':1,'advance_width':12,'packed_rectangle':[11,11],
                'plane_formula':'raw_index >> 9','cell_formula':'raw_index & 511',
                'clut_vram_halfwords':[896,223,64,1],
                'clut_codes':[hex((223<<6)+56+p) for p in range(4)],
                'native_compatible_2byte_indices':[0,503],
                'extended_3byte_examples':{str(i):encode_index(i).hex() for i in (504,511,512,1023,1535,2041)}})
    result={'experiment_only':True,'game_image_modified':False,'executable_patched':False,
        'font':str(FONT),'font_sha256':hashlib.sha256(FONT.read_bytes()).hexdigest(),
        'source_status_sha256':hashlib.sha256(status.read_bytes()).hexdigest(),
        'source_compact_forms_sha256':hashlib.sha256((ROOT/'translations/full_jp_v1/compact_display_forms.json').read_bytes()).hexdigest()
            if (ROOT/'translations/full_jp_v1/compact_display_forms.json').exists() else None,
        'includes_unreviewed_drafts_for_estimation':True,'runtime_residency_verified':False,
        'global_scope':'All non-WORLD source occurrences, including battle/name/system; original 349 indices reserved',
        'font_size':12,'advance_width_unchanged':12,'compact_ink_rectangle':[11,11],
        'all_examined_characters':len(all_chars),'missing_font_characters':missing,
        'ink_outside_compact_rectangle':outside,'global_order_count':len(global_order),
        'plane_palette_truth_table_passed':True,'banks':reports,'prototypes':prototypes,
        'uniform_shared_base_capacity_all_banks':1840,'extended_codec_roundtrips':2048,
        'capacity_by_payload_bytes':{str(size):len(slots_for(size,b['height']))*4 for size,(b,order) in worst.items()},
        'clut_storage_bytes':128,'clut_stored_inside_existing_font_row':223,
        'unresolved':['Requires verified renderer/decoder hooks and code-space/RAM bounds.',
            'One-bit masks do not preserve the previous separate shadow pixels.',
            'Four mask CLUTs fit in reserved font row 223; renderer colour modulation and actual resource consumers remain unverified.',
            'Extended three-byte escape in formerly invalid 13 F8..FF range is only a proposal; all consumers must be audited.',
            'No emulator/runtime validation performed.']}
    save(OUT/'report.json',result)
    print(json.dumps({'banks':len(reports),'storage_overflows':sum(not r['fits_storage'] for r in reports),
        'all_characters':len(all_chars),'missing':missing,'ink_outside':outside,
        'min_headroom':min(r['headroom'] for r in reports),'prototypes':prototypes},ensure_ascii=False))

if __name__=='__main__':main()
