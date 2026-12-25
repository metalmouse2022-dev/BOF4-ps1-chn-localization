"""Seal semantic samples and actual atlas budgets. Does not modify the game."""
import os
import json
import hashlib
from pathlib import Path
from collections import Counter
from PIL import Image,ImageDraw,ImageFont
from phase1_inventory import ROOT,save

FONT=Path(os.environ.get('BOF4_FONT_SANS', ROOT/'fonts/HarmonyOS_Sans_SC_Medium.ttf'))

def find(blocks,stem,section,pointer):
    b=next(x for x in blocks if Path(x['source']).stem==stem and x['section']['index']==section)
    r=next(x for x in b['rows'] if pointer in x['pointer_indices'])
    return b,r

def snapshot(b,r):
    return {'source':b['source'],'section':b['section'],'row_id':r['id'],
        'pointer_indices':r['pointer_indices'],'section_byte_offset':r['offset'],
        'raw_hex':r['raw_hex'],'sha256':hashlib.sha256(bytes.fromhex(r['raw_hex'])).hexdigest(),
        'text':r['text']}

def main():
    jp=json.loads((ROOT/'extracted/ps1_jp/text_blocks_phase2.json').read_text('utf-8'))
    pc=json.loads((ROOT/'pc_cn/text_blocks_unicode.json').read_text('utf-8'))
    samples=[
      ('npc','AREAS001',11,9,5,'Both explicitly welcome a traveller and ask whether this is their first visit to Sarai. Adjacent rows are a distinct portrait conversation and a repeated eating sound.'),
      ('main_story','AREAM000',10,8,1,'Same party-name variable 0400, portrait identity, place introduction and surrounding question about recovered memory.'),
      ('main_story','AREAM000',10,8,2,'Both ask whether the listener remembered anything, immediately following the town introduction. Same portrait and box controls.'),
      ('item_description','SGAMEN',9,7,13,'Same HP recovery effect, variable 0700 and numeric variable 0703. Adjacent entry is AP recovery with variable 0707.'),
      ('skill_description','SGAMEN',9,7,306,'Same small HP recovery, recipient variable 0700, attribute variable 0706 and reference target 1b40. Adjacent skills progress from medium to large healing.'),
    ]
    samples += [('menu','SGAMEN',8,6,p,'Japanese menu meaning and the original 16/24px PC glyphs were reviewed independently. All seven labels form the same menu group.') for p in range(3,10)]
    entries=[]
    for category,stem,js,cs,p,evidence in samples:
        jb,jr=find(jp,stem,js,p);cb,cr=find(pc,stem,cs,p)
        assert '<GLYPH:' not in jr['text'] and '<RAW:' not in jr['text']
        assert '<RAW:' not in cr['text']
        entries.append({'category':category,'ps1':snapshot(jb,jr),'pc':snapshot(cb,cr),
            'semantic_review':evidence,'matching_basis':['bilingual meaning','variables and reference targets','adjacent dialogue or effect context'],
            'status':'semantic_pair_reviewed','font_and_layout_approved':False,'automatic_injection_allowed':False})
    save(ROOT/'translations/representative_pairs_phase2.json',entries)
    lines=['# 代表性文本对照（语义核实，尚未回插）','',
        '两版原码、控制码、指针别名和字节位置保存在同名 JSON；本文只供阅读。PC 译文仍按约 95% 识别目标推进，尚未经整句润色。','']
    for e in entries:
        lines += [f"## {e['category']} · {Path(e['ps1']['source']).stem} · p{e['ps1']['pointer_indices'][0]}",
          '',f"日文：{e['ps1']['text']}",f"\nPC 中文：{e['pc']['text']}",'']
    (ROOT/'translations/代表性文本对照.md').write_text('\n'.join(lines),'utf-8')
    banks=json.loads((ROOT/'work/phase2/ps_font/font_banks.json').read_text('utf-8'))
    base=next(x for x in banks if x['source'].endswith('AREAS001.EMI'))
    banks=[x for x in banks if x['glyph_hashes'][:349]==base['glyph_hashes'][:349]]
    budgets=[]
    for b in banks:
        capacities={}
        for cell in (12,16,22):
            n=0
            for y in range(0,b['height']-cell+1,cell):
                for x in range(0,256-cell+1,cell):
                    if all((yy//32)*2+xx//128<b['bytes']//2048 for yy in (y,y+cell-1) for xx in (x,x+cell-1)):
                        n+=1
            capacities[str(cell)]=n
        budgets.append({'source':b['source'],'font_section':b['section']['index'],
          'payload_bytes':b['bytes'],'width_pixels':256,'height_pixels':b['height'],
          'vram_halfword_rectangle':[896,0,64,b['height']],
          'cell_capacities':capacities,'common_kanji_required':349,
          'direct_16px_replacement_fits_common_kanji':capacities['16']>=349,
          'direct_22px_replacement_fits_common_kanji':capacities['22']>=349})
    save(ROOT/'fonts/ps1_font_budget_phase2.json',{'banks':budgets,'source_font':str(FONT),
       'source_font_sha256':hashlib.sha256(FONT.read_bytes()).hexdigest(),
       'texture_cell_size_confirmed':12,'screen_advance_and_effect_scaling':'not runtime verified',
       'vram_texture_page':[896,0],'clut_y':240,
       'capacity_improves_22_to_16':True,'direct_swap_safe':False,
       'renderer_evidence':'work/phase2/ps_font/exe_mips.txt: 0x80145dd4..0x801466bc',
       'cache_or_second_page_budget':'not yet established; no claim of free VRAM or RAM'})
    # A real 16px raster preview, without cropping to a 12px cell or pretending this is a game capture.
    texts=['欢迎欢迎,旅行者','第一次来萨莱吗？','这里是萨莱镇哦。','你想起什么了吗？','道具  特能  装备  状态','更换顺序  设定  存档','HP回复  AP回复']
    font=ImageFont.truetype(str(FONT),16)
    im=Image.new('RGB',(320,192),'#202838');dr=ImageDraw.Draw(im)
    for i,t in enumerate(texts):dr.text((8,8+i*24),t,font=font,fill='white',stroke_width=0)
    im.resize((960,576),Image.Resampling.NEAREST).save(ROOT/'work/phase2/harmony16_offline_preview.png')
    probe=ROOT/'build/probe_v001/build_manifest.json'
    summary={'semantic_pairs':len(entries),'categories':dict(Counter(e['category'] for e in entries)),
        'font_banks':len(budgets),'budget_groups':dict(Counter(str(b['cell_capacities']) for b in budgets)),
        'source_font_size':16,'preview_is_game_capture':False,'test_image_created':probe.exists(),
        'prototype_manifest':str(probe) if probe.exists() else None,
        'font_status':'16px direct swap still cannot hold 349 cells. User-authorized Fusion Pixel 12px fallback is used by probe_v001 when present.'}
    save(ROOT/'work/phase2/contracts_report.json',summary);print(json.dumps(summary,ensure_ascii=False))

if __name__=='__main__':main()
