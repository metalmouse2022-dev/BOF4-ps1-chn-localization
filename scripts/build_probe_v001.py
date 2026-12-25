"""Build a bounded Fusion Pixel 12px prototype from pristine sources.

Only INIT, AREAM000, AREAS001 font banks are supported by this prototype.
No executable hooks, file/section growth, emulator execution or source writes.
"""
import os
import hashlib
import json
import re
import struct
from pathlib import Path
import numpy as np
from PIL import Image,ImageDraw,ImageFont
from phase1_inventory import ROOT,save
from bof4_formats import RawImage,emi_sections
from extract_text import decode_jp,JP_CONTROL_LENGTHS,split_block,HIRAGANA,KATAKANA,JP_PUNCT,KANJI
from ps_font_atlas import pixels,retile
from phase2_offline_contracts import find,snapshot

FONT=Path(os.environ.get('BOF4_FONT_FUSION12', ROOT/'fonts/fusion-pixel-12px-monospaced-zh_hans.ttf'))
NAME='BOF4_SLPS02728_zhCN_probe_v001_fusion12'
SYNC=b'\0'+b'\xff'*10+b'\0'

def sha(data):return hashlib.sha256(data).hexdigest()

def cmap(path):
    """Read Unicode mappings from an sfnt format 4/12 cmap; no font fallback."""
    raw=path.read_bytes();n=struct.unpack_from('>H',raw,4)[0];table=None
    for i in range(n):
        tag,_,offset,size=struct.unpack_from('>4sIII',raw,12+i*16)
        if tag==b'cmap':table=raw[offset:offset+size]
    if table is None:raise ValueError('Font has no cmap')
    result={}
    for i in range(struct.unpack_from('>H',table,2)[0]):
        platform,encoding,start=struct.unpack_from('>HHI',table,4+i*8)
        if platform not in (0,3):continue
        fmt=struct.unpack_from('>H',table,start)[0]
        if fmt==12:
            for j in range(struct.unpack_from('>I',table,start+12)[0]):
                lo,hi,gid=struct.unpack_from('>III',table,start+16+j*12)
                for code in range(lo,hi+1):
                    if gid+code-lo:result[code]=gid+code-lo
        elif fmt==4:
            count=struct.unpack_from('>H',table,start+6)[0]//2
            ends=start+14;starts=ends+count*2+2;deltas=starts+count*2;offsets=deltas+count*2
            for j in range(count):
                lo=struct.unpack_from('>H',table,starts+j*2)[0];hi=struct.unpack_from('>H',table,ends+j*2)[0]
                delta=struct.unpack_from('>h',table,deltas+j*2)[0];offset=struct.unpack_from('>H',table,offsets+j*2)[0]
                for code in range(lo,hi+1):
                    gid=struct.unpack_from('>H',table,offsets+j*2+offset+(code-lo)*2)[0] if offset else code
                    gid=(gid+delta)&65535 if gid or not offset else 0
                    if gid:result[code]=gid
    return result

def raster(font,ch):
    im=Image.new('L',(12,12));ImageDraw.Draw(im).text((0,0),ch,font=font,fill=255)
    ink=np.array(im)>=128;out=np.zeros((12,12),np.uint8)
    out[1:,1:][ink[:-1,:-1]]=8
    out[ink]=1
    return out

def pack_texture(px,original_size):
    linear=(px[:,0::2]|(px[:,1::2]<<4)).astype(np.uint8)
    raw=retile(linear,2)[:original_size]
    assert len(raw)==original_size and np.array_equal(pixels(raw,2),px)
    return raw

def encode(text,codes):
    out=bytearray()
    for part in re.split(r'(<C:[0-9A-Fa-f]+>)',text):
        if part.startswith('<C:'):out.extend(bytes.fromhex(part[3:-1]));continue
        for c in part:
            code=codes[c]
            out.extend(code.to_bytes(2,'big') if code>255 else bytes([code]))
    return bytes(out)

def controls(raw):return [t['hex'] for t in decode_jp(raw) if t['kind']=='control']

def replace_bank(original,block,replacements,shift,relocations=None):
    rows=[];relocated=0
    for row in block['rows']:
        p=row['pointer_indices'][0];raw=bytes.fromhex(row['raw_hex'])
        if p in replacements:new=replacements[p]
        else:
            new=bytearray()
            for token in decode_jp(raw):
                h=bytes.fromhex(token['hex'])
                if len(h)==2 and h[0] in (0x12,0x13) and int.from_bytes(h,'big')>=0x135d:
                    index=int.from_bytes(h,'big')-0x1200
                    target=relocations[index]+0x1200 if relocations is not None else int.from_bytes(h,'big')+shift
                    h=target.to_bytes(2,'big');relocated+=1
                new.extend(h)
            new=bytes(new)
        assert controls(new)==controls(raw),'Control sequence changed'
        rows.append((row,new))
    output=bytearray(bytes.fromhex(block['pointer_table_hex']));positions={}
    for row,new in rows:
        for index in row['pointer_indices']:positions[index]=len(output)
        output.extend(new)
    if len(output)>len(original):raise ValueError(f"Text bank grew: {block['source']} {len(output)}>{len(original)}")
    padding=len(original)-len(output)
    for index,offset in positions.items():struct.pack_into('<H',output,index*2,offset)
    output.extend(b'\0'*(len(original)-len(output)))
    check=split_block(output)
    assert check['pointer_count']==block['pointer_count']
    for row,new in rows:
        r=next(r for r in check['rows'] if row['pointer_indices'][0] in r['pointer_indices'])
        assert r['pointer_indices']==row['pointer_indices']
        assert bytes.fromhex(r['raw_hex']).startswith(new)
        expected=new+(b'\0'*padding if row is block['rows'][-1] else b'')
        assert bytes.fromhex(r['raw_hex'])==expected,(block['source'],row['pointer_indices'])
    return bytes(output),relocated,padding

# CD-ROM Mode 2 Form 1 EDC/ECC. Original-sector equality is required before use.
EDC=[];F=[];B=[0]*256
for i in range(256):
    v=i
    for _ in range(8):v=(v>>1)^(0xd8018001 if v&1 else 0)
    EDC.append(v)
    v=(i<<1)^(0x11d if i&128 else 0);F.append(v);B[i^v]=i

def ecc(src,major,minor,mult,inc):
    result=bytearray(major*2);size=major*minor
    for i in range(major):
        index=(i>>1)*mult+(i&1);a=b=0
        for _ in range(minor):
            v=src[index];index=(index+inc)%size;a^=v;b^=v;a=F[a]
        a=B[F[a]^b];result[i]=a;result[i+major]=a^b
    return result

def checksum_sector(raw):
    r=bytearray(raw)
    if len(r)!=2352 or r[:12]!=SYNC or r[15]!=2 or r[16:20]!=r[20:24] or r[18]&32:
        raise ValueError('Patch target is not Mode 2 Form 1')
    e=0
    for v in r[16:2072]:e=(e>>8)^EDC[(e^v)&255]
    struct.pack_into('<I',r,2072,e);header=r[12:16];r[12:16]=b'\0'*4
    r[2076:2248]=ecc(r[12:2076],86,24,2,86)
    r[2248:2352]=ecc(r[12:2248],52,43,86,88)
    r[12:16]=header
    return bytes(r)

def main(version=1):
    JP_CONTROL_LENGTHS.update({3:1,8:1,10:2,17:1})
    jp=json.loads((ROOT/'extracted/ps1_jp/text_blocks_phase2.json').read_text('utf-8'))
    pc=json.loads((ROOT/'pc_cn/text_blocks_unicode.json').read_text('utf-8'))
    review=json.loads((ROOT/'translations/ps_glyph_review.json').read_text('utf-8'))
    common=[review['global_corrections'].get(f'{0x1200+i:04x}',c) for i,c in enumerate(KANJI)]
    specs=[
      ('npc','AREAS001',11,9,5,'「欢迎旅人<C:01>初来萨莱？<C:00>','Welcome repeated once; travel greeting and first visit retained.'),
      ('main_story','AREAM000',10,8,1,'<C:0C06><C:17C140>「‥<C:0400><C:01>这里是萨莱。<C:00>','Town suffix and sentence particle omitted; place and party variable retained.'),
      ('main_story','AREAM000',10,8,2,'<C:0C06><C:178040>「想起什么了吗？<C:00>','Recipient pronoun omitted; complete memory question retained.'),
      ('item_description','SGAMEN',9,7,13,'<C:0700>的HP回复<C:0703><C:00>','PC recovery wording; original variable order and values retained.'),
      ('skill_description','SGAMEN',9,7,306,'<C:0700>的HP稍微回复<C:0706>魔法<C:01><C:191B40>','PC small recovery meaning and both variables/reference retained.'),
      ('menu_description','SGAMEN',8,6,10,'使用、整理道具<C:00>','PC menu help shortened without changing the operation.'),
    ]
    labels=['道具','特能','装备','状态','更换顺序','设定','存档']
    specs += [('menu','SGAMEN',8,6,p,label+'<C:00>','Original PC menu glyphs reviewed in phase 1.') for p,label in zip(range(3,10),labels)]
    if version==2:
        opening={
          2:'天明、砂船<C:00>',3:'行入大砂漠。<C:00>',
          9:'<C:0C05><C:174100>「大哥、流星！<C:00>',
          11:'<C:0C05><C:17C240>「会‥<C:0B>一定会。<C:00>',
          17:'<C:0C04><C:17C240>「何事！？<C:1630>',
          18:'<C:178341>「竜！？<C:00>',
          20:'<C:0C06><C:178400>「大哥、来了！<C:00>'}
        for p,target in opening.items():
            specs.append(('opening','AREAE023',17,13,p,target,'Opening sandship/meteor sequence: bilingual meaning and speaker/control context reviewed. p2/p3 are a grouped sentence, not individual pointer matches.'))
        yes={0:('8A','82'),2:('88','82'),14:('87','81'),54:('89','81')}
        startup={p:f'<C:0C{box}><C:14{sel}0C82>是<C:01>否<C:00>' for p,(box,sel) in yes.items()}
        startup.update({
          3:'卡检查中<C:00>',4:'存档检查中<C:00>',8:'卡未初期化<C:00>',
          9:'卡未初期化<C:01>要初期化吗？<C:00>',10:'真要初期化吗？<C:00>',
          11:'初期化中‥不要抜卡<C:00>',12:'初期化終了<C:00>',
          19:'選卡读档<C:00>',20:'選存档<C:00>',21:'要读档吗？<C:00>',
          22:'读档中‥不要抜卡<C:00>',23:'读档終了<C:00>',24:'不可開存档<C:00>',
          25:'無本作<C:1505>存档<C:00>',28:'無存档<C:00>',
          33:'選卡存档<C:00>',34:'選存档<C:00>',35:'要存档吗？<C:00>',
          36:'存档中‥不要抜卡<C:00>',37:'存档終了<C:00>',39:'卡中無空間<C:00>',
          144:'设定<C:00>',146:'画面<C:00>',150:'視点<C:00>',151:'方向<C:00>',
          152:'文字<C:00>',153:'音<C:00>',159:'手動<C:00>',160:'自動<C:00>',
          161:'正常<C:00>',162:'反向<C:00>',173:'調整画面<C:00>',
          175:'全设定初期化吗？<C:00>',180:'更换文字速度<C:00>',
          181:'更换音设定<C:00>',182:'BGM調整<C:00>',183:'SE調整<C:00>',
          184:'全设定初期化終了<C:00>',
          185:'方向上下:選定<C:01><C:050A><C:1500><C:06>:決定<C:01><C:050A><C:1501><C:06>:设定終了<C:00>',
          186:'方向上下:選定<C:01>方向左右:更换设定<C:01><C:050A><C:1501><C:06>:取消<C:00>',
          213:'‥取消<C:00>',214:'‥前行<C:00>',215:'‥返回<C:00>',
          217:'<C:0503><C:1509><C:0700><C:150A><C:06>可以吗？<C:00>',
          219:'消字<C:00>',220:'回前画面<C:00>',221:'名字決定<C:00>',
          222:'人名入力<C:00>',223:'<C:0701>的別名<C:00>'})
        for p,target in startup.items():
            specs.append(('startup_ui','START',7,5,p,target,'Reviewed startup/card/settings/name-entry meaning. Readable existing kanji retained; PC wording shortened. Original icons, English and variable controls retained.'))
    allchars=set(''.join(re.sub(r'<C:[^>]+>','',s[5]) for s in specs))
    chars=set(''.join(re.sub(r'<C:[^>]+>','',s[5]) for s in specs if s[1]!='START'))
    single={chr(c):c for c in range(0x20,0x5e)}
    single.update({ch:code for code,ch in JP_PUNCT.items()})
    single.update({ch:0x5e+i for i,ch in enumerate(HIRAGANA)})
    single.update({ch:0xae+i for i,ch in enumerate(KATAKANA)})
    single['…']=0x5b
    codes={c:0x1200+i for i,c in reversed(list(enumerate(common)))};codes.update(single)
    added=sorted(chars-codes.keys());shift=len(added)
    assert 349+shift<=378,'INIT common font capacity exceeded'
    codes.update({c:0x135d+i for i,c in enumerate(added)})
    start_added=sorted(allchars-codes.keys());start_codes=dict(codes)
    start_codes.update({c:0x135d+shift+i for i,c in enumerate(start_added)})
    assert 349+shift+len(start_added)<=378,('INIT startup font capacity exceeded',shift,start_added)
    font=ImageFont.truetype(str(FONT),12);coverage=cmap(FONT)
    assert all(ord(c) in coverage for c in allchars),'Missing required character in selected font'
    records=[];bybank={}
    for cat,stem,js,cs,p,target,reason in specs:
        jb,jr=find(jp,stem,js,p);cb,cr=find(pc,stem,cs,p)
        raw=encode(target,start_codes if stem=='START' else codes)
        assert controls(raw)==[t['hex'] for t in jr['tokens'] if t['kind']=='control'],(stem,p,controls(raw),[t['hex'] for t in jr['tokens'] if t['kind']=='control'])
        bybank.setdefault((stem,js),{})[p]=raw
        records.append({'category':cat,'ps1':snapshot(jb,jr),'pc':snapshot(cb,cr),'target':target,
            'compiled_hex':raw.hex(),'compiled_bytes':len(raw),'old_span_bytes':jr['byte_length'],
            'adaptation':reason,'semantic_review':True,'control_sequence_preserved':True})
        if stem=='AREAE023' and p in (2,3):
            records[-1]['semantic_group']={'ps1':[snapshot(*find(jp,stem,17,k)) for k in (2,3)],
                'pc':[snapshot(*find(pc,stem,13,k)) for k in (2,3)],
                'reason':'The sandship subject moves between p2 and p3 in the PC version. Both entries are reviewed and translated as one sentence.'}
    catalog=json.loads((ROOT/'work/phase1/ps1_emi_catalog.json').read_text('utf-8'))
    image_path=next(ROOT.glob('*.img'));reader=RawImage(image_path)
    resources={};font_receipts=[];banks=[]
    name=NAME if version==1 else NAME.replace('v001','v002')
    out=ROOT/f'build/probe_v{version:03d}';out.mkdir(parents=True,exist_ok=True)
    if (out/(name+'.img')).exists():raise FileExistsError('Existing prototype is immutable; choose a new version')
    scene_stems=['AREAM000','AREAS001']+(['AREAE023'] if version==2 else [])
    for stem in ['INIT']+scene_stems+['SGAMEN']+(['START'] if version==2 else []):
        e=next(x for x in catalog if Path(x['path']).stem==stem)
        original=reader.read(e['lba'],e['size']);data=bytearray(original)
        if stem=='INIT' or stem in scene_stems:
            section=next(s for s in e['sections'] if s['signature']=='0002001c')
            size=section['size'];raw=original[section['offset']:section['offset']+size];px=pixels(raw,2);before=px.copy()
            local=set()
            for b in jp:
                if b['source']!=e['path']:continue
                for row in b['rows']:
                    local.update(int(t['hex'],16)-0x1200 for t in row['tokens'] if len(t['hex'])==4 and t['hex'][:2] in ('12','13') and t['kind'] in ('glyph','unresolved_glyph') and int(t['hex'],16)>=0x135d)
            capacity=21*(px.shape[0]//12)
            for index in sorted(local,reverse=True):
                dest=index+shift
                if dest>=capacity:raise ValueError(f'{stem}: insufficient scene font capacity')
                y,x=divmod(index,21);dy,dx=divmod(dest,21)
                px[dy*12:dy*12+12,dx*12:dx*12+12]=before[y*12:y*12+12,x*12:x*12+12]
                assert np.array_equal(px[dy*12:dy*12+12,dx*12:dx*12+12],before[y*12:y*12+12,x*12:x*12+12])
            replaced=[];missing=[]
            font_chars=common+added+(start_added if stem=='INIT' else [])
            for index,c in enumerate(font_chars):
                if ord(c) not in coverage:
                    missing.append(c);continue
                y,x=divmod(index,21);px[y*12:y*12+12,x*12:x*12+12]=raster(font,c);replaced.append(c)
            updated=pack_texture(px,size);data[section['offset']:section['offset']+size]=updated
            Image.fromarray(255-(px&1)*255).resize((768,px.shape[0]*3),Image.Resampling.NEAREST).save(out/(stem+'_font_preview.png'))
            font_receipts.append({'source':e['path'],'section':section['index'],'payload_bytes':size,
                'old_sha256':sha(raw),'new_sha256':sha(updated),'common_cells':349,'new_cells':shift+(len(start_added) if stem=='INIT' else 0),
                'local_cells_relocated':len(local),'highest_used_cell':max([len(font_chars)-1]+[i+shift for i in local]),
                'capacity':capacity,'all_local_pixel_hashes_preserved':True,'missing_non_sample_characters':missing})
            if stem=='INIT':
                # Latin/punctuation/kana live at (code-0x20)%21*12, y=64+row*12.
                # This is the same font as Chinese, including dynamic party-name kana.
                s=e['sections'][0];assert s['signature']=='0002001e'
                kp=pixels(original[s['offset']:s['offset']+s['size']],2)
                for code in range(0x20,0xff):
                    token=decode_jp(bytes([code]))
                    if len(token)!=1 or token[0]['kind']!='glyph':continue
                    c=token[0]['text']
                    if len(c)!=1 or ord(c) not in coverage:continue
                    y,x=divmod(code-0x20,21);kp[64+y*12:76+y*12,x*12:x*12+12]=raster(font,c)
                data[s['offset']:s['offset']+s['size']]=pack_texture(kp,s['size'])
        for b in jp:
            if b['source']!=e['path']:continue
            key=(stem,b['section']['index']);changes=bybank.get(key,{})
            if not changes and stem not in scene_stems:continue
            s=b['section'];old=original[s['offset']:s['offset']+s['size']]
            new,relocated,padding=replace_bank(old,b,changes,shift if stem in scene_stems else 0)
            data[s['offset']:s['offset']+s['size']]=new
            banks.append({'source':e['path'],'section':s['index'],'size':s['size'],'translated_pointers':list(changes),
                'relocated_local_tokens':relocated,'padding_bytes':padding,'pointers_and_aliases_verified':True})
        assert len(data)==len(original) and emi_sections(data)==emi_sections(original)
        target=out/(stem+'.EMI');target.write_bytes(data)
        resources[e['path']]={'entry':e,'original':original,'updated':bytes(data),'output':str(target)}
    reader.close()
    # Form 1 changes only. Original checksums must match this implementation.
    sector_updates={};sector_log=[]
    with image_path.open('rb') as source:
        for path,r in resources.items():
            e=r['entry']
            for offset in range(0,e['size'],2048):
                a=r['original'][offset:offset+2048];b=r['updated'][offset:offset+2048]
                if a==b:continue
                lba=e['lba']+offset//2048;source.seek(lba*2352);old=source.read(2352)
                assert checksum_sector(old)==old,f'Original EDC/ECC mismatch at {lba}'
                new=bytearray(old);new[24:24+len(b)]=b;new=checksum_sector(new)
                assert checksum_sector(new)==new
                sector_updates[lba]=new
                sector_log.append({'lba':lba,'source':path,'old_sha256':sha(old),'new_sha256':sha(new)})
    output=out/(name+'.img')
    if output.exists():raise FileExistsError('Prototype already exists; do not overwrite a tested artifact')
    original_hash=hashlib.sha256();new_hash=hashlib.sha256();mode2_count=0
    with image_path.open('rb') as src,output.open('xb') as dest:
        for lba in range(image_path.stat().st_size//2352):
            raw=src.read(2352);original_hash.update(raw)
            if raw[:12]!=SYNC or raw[15]!=2:raise ValueError('Cannot generate a single Mode 2 cue for this source')
            mode2_count+=1;new=sector_updates.get(lba,raw);dest.write(new);new_hash.update(new)
    manifest=json.loads((ROOT/'original/source_manifest.json').read_text('utf-8'))
    assert original_hash.hexdigest()==manifest['image']['sha256']
    cue=out/(name+'.cue');cue.write_text(f'FILE "{output.name}" BINARY\n  TRACK 01 MODE2/2352\n    INDEX 01 00:00:00\n','ascii')
    # A glyph-faithful offline preview drawn from exactly the generated font cells.
    previews=Image.new('RGB',(384,len(records)*40),'#18202b');dr=ImageDraw.Draw(previews)
    for n,r in enumerate(records):
        text=re.sub(r'<C:[^>]+>',' ',r['target']);dr.text((4,n*40),f"{r['category']} p{r['ps1']['pointer_indices'][0]}",fill='white')
        dr.text((4,n*40+15),text,font=font,fill='white')
    previews.resize((768,len(records)*80),Image.Resampling.NEAREST).save(out/'offline_text_preview.png')
    receipt={'name':name,'image':str(output),'cue':str(cue),'size':output.stat().st_size,
      'original_sha256':original_hash.hexdigest(),'image_sha256':new_hash.hexdigest(),
      'font':str(FONT),'font_sha256':sha(FONT.read_bytes()),'font_size':12,'font_family':font.getname(),
      'new_characters':added,'new_character_count':shift,'startup_only_characters':start_added,'translated_rows':len(records),
      'font_banks':font_receipts,'text_banks':banks,'changed_sector_count':len(sector_updates),
      'all_source_sectors_mode2':mode2_count,'source_checksums_match':True,'generated_checksums_match':True,
      'exe_changed':False,'file_sizes_changed':False,'section_metadata_changed':False,
      'supported_font_contexts':['INIT']+scene_stems,
      'runtime_tested':False,'emulator_launched':False,
      'limitation':'Bounded prototype: global translated menu/item/skill text needs a patched font context. START-only extra characters use INIT. Other scene fonts are not populated with Chinese.'}
    save(out/'build_manifest.json',receipt);save(out/'translations.json',records);save(out/'sector_changes.json',sector_log)
    print(json.dumps(receipt,ensure_ascii=False))

if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser();parser.add_argument('--version',type=int,choices=(1,2),default=1)
    main(parser.parse_args().version)
