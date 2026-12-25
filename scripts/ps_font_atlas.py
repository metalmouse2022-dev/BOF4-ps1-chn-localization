"""Decode EMI type-3 32x32-halfword tiles and recover PS font cell evidence."""
import json
import hashlib
from pathlib import Path
import numpy as np
from PIL import Image,ImageDraw
from bof4_formats import RawImage
from phase1_inventory import ROOT,save

def untile(data,tiles_across):
    if not tiles_across or len(data)%2048:
        raise ValueError('Incomplete 32x32 halfword tile grid')
    rows=(len(data)//2048+tiles_across-1)//tiles_across
    out=np.zeros((rows*32,tiles_across*64),np.uint8)
    for index in range(len(data)//2048):
        y,x=divmod(index,tiles_across)
        out[y*32:(y+1)*32,x*64:(x+1)*64]=np.frombuffer(data[index*2048:(index+1)*2048],np.uint8).reshape(32,64)
    return out

def retile(data,tiles_across):
    return b''.join(data[y:y+32,x:x+64].tobytes() for y in range(0,data.shape[0],32) for x in range(0,tiles_across*64,64))

def pixels(data,tiles_across):
    b=untile(data,tiles_across)
    out=np.empty((b.shape[0],b.shape[1]*2),np.uint8)
    out[:,0::2]=b&15;out[:,1::2]=b>>4
    return out

def main():
    catalog=json.loads((ROOT/'work/phase1/ps1_emi_catalog.json').read_text('utf-8'))
    img=RawImage(next(ROOT.glob('*.img')))
    out=ROOT/'work/phase2/ps_font';out.mkdir(parents=True,exist_ok=True)
    known=(ROOT/'tools/upstream/bof4-text-extractor/kanji.src').read_text('utf-8').splitlines()
    all_glyphs={};banks=[]
    for entry in catalog:
        targets=[s for s in entry['sections'] if s['signature']=='0002001c']
        if not targets:continue
        data=img.read(entry['lba'],entry['size'])
        for section in targets:
            raw=data[section['offset']:section['offset']+section['size']]
            tiled=untile(raw,2)
            if retile(tiled,2)[:len(raw)]!=raw:raise ValueError('Texture tile round trip differs')
            px=pixels(raw,2);capacity=(px.shape[1]//12)*(px.shape[0]//12);glyphs=[]
            for index in range(capacity):
                x=index%21*12;y=index//21*12
                if any((yy//32)*2+xx//128>=len(raw)//2048 for yy in (y,y+11) for xx in (x,x+11)):
                    glyphs.append(None)
                    continue
                g=px[y:y+12,x:x+12]
                # Keep full 4bpp cell hash; no OCR or binary reduction for identity.
                key=hashlib.sha256(g.tobytes()).hexdigest()
                glyphs.append(key)
                if key not in all_glyphs:
                    all_glyphs[key]={'hash':key,'pixels_hex':g.tobytes().hex(),'known_labels':[],
                        'example':{'source':entry['path'],'section':section['index'],'code':f'{0x1200+index:04x}'}}
                if index<len(known) and known[index] not in all_glyphs[key]['known_labels']:
                    all_glyphs[key]['known_labels'].append(known[index])
            banks.append({'source':entry['path'],'section':section,'width':px.shape[1],'height':px.shape[0],
                'vram_x_halfwords':int.from_bytes(bytes.fromhex(section['signature']),'little')>>24<<5,
                'vram_y':0,'tiles_across':2,'bytes':len(raw),'cell_width':12,'cell_height':12,
                'columns':21,'capacity':sum(g is not None for g in glyphs),'ordinal_slots':capacity,'glyph_hashes':glyphs})
            if Path(entry['path']).stem in ['AREAS001','AREAM000','AREAD000','INIT']:
                Image.fromarray(255-(px&1)*255).resize((768,px.shape[0]*3),Image.Resampling.NEAREST).save(out/(Path(entry['path']).stem+'_untiled.png'))
    img.close()
    conflicts=[x for x in all_glyphs.values() if len(x['known_labels'])>1]
    save(out/'font_banks.json',banks)
    save(out/'unique_cells.json',list(all_glyphs.values()))
    report={'font_banks':len(banks),'unique_full_4bpp_cells':len(all_glyphs),
        'known_labels_conflicts':len(conflicts),'tile_roundtrip':True,
        'capacities':{str(c):sum(b['capacity']==c for b in banks) for c in sorted({b['capacity'] for b in banks})}}
    save(out/'report.json',report);print(json.dumps(report,ensure_ascii=False))

if __name__=='__main__':main()
