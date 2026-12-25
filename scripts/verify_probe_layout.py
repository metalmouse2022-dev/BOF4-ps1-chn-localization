"""Relative line budgets including identical per-line dynamic variables."""
import argparse
import json
from extract_text import decode_jp,JP_CONTROL_LENGTHS
from phase1_inventory import ROOT,save

def metrics(raw):
    lines=[{'base_cells':0,'variables':[]}]
    for t in decode_jp(raw):
        h=bytes.fromhex(t['hex'])
        if t['kind']=='control':
            if h==b'\x01':lines.append({'base_cells':0,'variables':[]})
            elif h==b'\x02':lines.append({'base_cells':0,'variables':[]})
            elif h[0] in (3,4,7,9):lines[-1]['variables'].append(t['hex'])
        elif t['kind'] in ('glyph','unresolved_glyph'):lines[-1]['base_cells']+=1
        else:raise ValueError(('Unresolved layout opcode',t))
    return lines

def main(version):
    JP_CONTROL_LENGTHS.update({3:1,8:1,10:2,17:1})
    out=ROOT/f'build/probe_v{version:03d}'
    entries=json.loads((out/'translations.json').read_text('utf-8'));rows=[]
    for e in entries:
        before=metrics(bytes.fromhex(e['ps1']['raw_hex']));after=metrics(bytes.fromhex(e['compiled_hex']))
        assert len(before)==len(after)
        for a,b in zip(before,after):
            assert b['base_cells']<=a['base_cells'] and b['variables']==a['variables'],(e['ps1']['row_id'],before,after)
        rows.append({'source':e['ps1']['row_id'],'original':before,'patched':after})
    save(out/'layout_verification.json',{'passed':True,'rows':rows,'font_cell_size':12,
       'no_base_line_grows':True,'dynamic_variables_unchanged_per_line':True,
       'runtime_effect_scaling_verified':False,'note':'Relative 12px base-grid only. Runtime effects, selection and actual glyph advances require approved emulator testing.'})
    print('Base-grid line checks passed:',len(rows))

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--version',type=int,choices=(1,2,3,4,5,6),default=2)
    main(parser.parse_args().version)
