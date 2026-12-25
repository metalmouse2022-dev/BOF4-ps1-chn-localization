"""Even 12x12 GPU packet-builder candidate; never executes/inserts game code."""
import argparse,hashlib,json,struct
from pathlib import Path
import capstone
from phase1_inventory import ROOT,save

def layout(size):
    return {12:(21,378),10:(25,500)}[size]

def packet(xy,index,shade,size=12):
    cols,capacity=layout(size)
    plane=index>>9;cell=index&511
    if not 0<=index<2048 or cell>=capacity:raise ValueError('Outside shared even atlas')
    if shade&0x02000000:raise ValueError('Transparent original foreground: skip packet')
    row,col=divmod(cell,cols);u=col*size;v=row*size
    clut=0x37b8+plane+(((shade>>24)&1)*64)
    return struct.pack('<5I',0x04000000,0x66000000|(shade&0xffffff),xy&0xffffffff,
        (clut<<16)|(v<<8)|u,(size<<16)|size)

def assemble(size=12):
    # a0=packet pointer, a1=packed XY, a2=index, a3=RGB24 + STP at bit24.
    # v0=20 if valid, 0 if rejected. Leaf routine: no stack or external calls.
    words=[];labels={};fixups=[]
    def i(op,rs,rt,imm):words.append(op<<26|rs<<21|rt<<16|(imm&65535))
    def r(rs,rt,rd,sh,fn):words.append(rs<<21|rt<<16|rd<<11|sh<<6|fn)
    def bz(rs,label):fixups.append((len(words),label));i(4,rs,0,0)
    i(11,6,2,2048);bz(2,'reject');i(12,6,8,511)
    cols,capacity=layout(size)
    i(11,8,2,capacity);bz(2,'reject');i(9,0,9,cols)
    r(0,7,2,25,2);fixups.append((len(words),'reject'));i(5,2,0,0);words.append(0)
    r(8,9,0,0,0x1b);r(0,0,8,0,0x10);r(0,0,9,0,0x12)
    # 12 = (2 + 1) * 4. 10 = (4 + 1) * 2.
    first,last=(1,2) if size==12 else (2,1)
    r(0,8,10,first,0);r(10,8,8,0,0x21);r(0,8,8,last,0)
    r(0,9,10,first,0);r(10,9,9,0,0x21);r(0,9,9,last,0)
    r(0,9,9,8,0);r(8,9,8,0,0x25)
    r(0,6,9,9,2);i(9,9,9,0x37b8)
    r(0,7,10,24,2);i(12,10,10,1);r(0,10,10,6,0);r(9,10,9,0,0x21)
    r(0,9,9,16,0);r(8,9,8,0,0x25)
    i(43,4,8,12);i(43,4,5,8)
    i(15,0,8,0x0400);i(43,4,8,0)
    r(0,7,8,8,0);r(0,8,8,8,2);i(15,0,9,0x6600);r(8,9,8,0,0x25);i(43,4,8,4)
    i(15,0,8,size);i(13,8,8,size);i(43,4,8,16)
    r(31,0,0,0,8);i(9,0,2,20)
    labels['reject']=len(words);r(31,0,0,0,8);r(0,0,2,0,0x21)
    for pos,label in fixups:words[pos]|=(labels[label]-pos-1)&65535
    return struct.pack('<'+str(len(words))+'I',*words)

C_SOURCE=r'''/* PSY-Q integration reference, written for this project.
 * See Sony Run-Time Library Reference: setSprt, setShadeTex, setRGB0.
 * Does not allocate VRAM, modify palettes, enqueue a packet or guess colour IDs.
 * Caller sets existing 4bpp CJK TPage at VRAM (896,0), preserving game ABR.
 * Two mask CLUT rows use source RGB5=(16,16,16), with STP=0 / STP=1.
 * Native source colour RGB5 is converted to RGB8 by shifting each channel 3.
 * Modulation then reproduces all 32 values per channel without quantization.
 * This file requires the user's PSY-Q SDK; no SDK binary/header is bundled.
 */
#include <sys/types.h>
#include <libgpu.h>

/* Caller-owned cache, 2048 bytes, 32-bit aligned. Initial capture only; keep
 * later changes current with the CPU-source mirror below. Do not read back
 * every glyph/frame. Capture before replacing native CJK textures.
 * Native game colour IDs point to CLUT (16*id,240), foreground index 1.
 * Native font pixels also contain antialias/shadow indices; these are not
 * recreated by the one-bit mask font. No game RAM location is assumed here.
 */
int bof4_cache_native_text_cluts(u_long *cache)
{
    RECT rect;
    setRECT(&rect, 0, 240, 1024, 1);
    DrawSync(0);
    StoreImage(&rect, cache);
    DrawSync(0);
    return 2048;
}

/* Preferred production update: call beside the ORIGINAL font-CLUT LoadImage
 * with its original RAM source, not beside arbitrary/new texture uploads.
 * Preconditions are the same valid in-VRAM RECT and packed source as LoadImage.
 * This adds no GPU commands or stalls, and mirrors partial/animated updates.
 * Game callsites and caller-owned cache placement are not installed here.
 */
void bof4_mirror_native_font_cluts(u_long *cache, const RECT *rect,
                                 const u_long *original_source)
{
    unsigned short *to=(unsigned short *)cache;
    const unsigned short *from=(const unsigned short *)original_source;
    int x;
    if(rect->y>240 || rect->y+rect->h<=240) return;
    from+=(240-rect->y)*rect->w;
    for(x=0; x<rect->w; ++x) to[rect->x+x]=from[x];
}

unsigned long bof4_native_text_shade(const u_long *cache, unsigned colour_id)
{
    const unsigned short *words=(const unsigned short *)cache;
    unsigned c=words[(colour_id&63u)*16u+1u];
    if(c==0u) return 0x02000000ul;  /* transparent BEFORE modulation */
    return ((c&31u)<<3) | (((c>>5)&31u)<<11) |
           (((c>>10)&31u)<<19) | ((c&0x8000u)<<9);
}

int bof4_cjk_even_sprt(SPRT *p, int x, int y, unsigned index,
                     unsigned long native_shade)
{
    unsigned cell=index&511u, plane=index>>9;
    unsigned u, v;
    if(index>=2048u || cell>=378u || (native_shade&0x02000000ul)) return 0;
    u=(cell%21u)*12u; v=(cell/21u)*12u;
    setSprt(p);
    setShadeTex(p, 0);       /* official texture modulation */
    setSemiTrans(p, 1);      /* keep existing ABE; STP remains in the CLUT */
    setRGB0(p, native_shade&255u, (native_shade>>8)&255u, (native_shade>>16)&255u);
    setXY0(p, x, y);
    setUV0(p, u, v);
    p->clut=(unsigned short)(0x37b8u+plane+(((native_shade>>24)&1u)*64u));
    setWH(p, 12, 12);
    return sizeof(*p);
}
'''

def main():
    p=argparse.ArgumentParser();p.add_argument('output',type=Path)
    p.add_argument('--glyph-size',type=int,choices=(10,12),default=12);a=p.parse_args();out=a.output.resolve()
    size=a.glyph_size;cols,capacity=layout(size)
    assert out.is_relative_to(ROOT/'work');out.mkdir(parents=True,exist_ok=False)
    binary=assemble(size);cs=capstone.Cs(capstone.CS_ARCH_MIPS,capstone.CS_MODE_MIPS32|capstone.CS_MODE_LITTLE_ENDIAN)
    ins=list(cs.disasm(binary,0));assert len(ins)*4==len(binary)
    (out/'cjk_even_packet_builder.bin').write_bytes(binary)
    (out/'cjk_even_packet_builder.asm').write_text('\n'.join(f'{i.address:04x} {i.bytes.hex()} {i.mnemonic} {i.op_str}' for i in ins)+'\n','utf-8')
    c_source=C_SOURCE.replace('cell>=378u',f'cell>={capacity}u').replace('21u',f'{cols}u')
    c_source=c_source.replace('*12u',f'*{size}u').replace('setWH(p, 12, 12)',f'setWH(p, {size}, {size})')
    (out/'bof4_cjk_even_psyq.c').write_text(c_source,'utf-8')
    tests=[]
    for plane in range(4):
        for cell in range(capacity):
            idx=plane*512+cell
            for shade in (0xf8f8f8,0x0000f8,0x00f800,0xf80000,0x787878,0x1f8f8f8):
                data=packet(0x00200010,idx,shade,size);header,cmd,xy,uv,wh=struct.unpack('<5I',data)
                u=uv&255;v=(uv>>8)&255;clut=uv>>16
                assert header==0x04000000 and len(data)==20 and cmd>>24==0x66
                assert cmd&0xffffff==shade&0xffffff and not ((cmd>>24)&1) and ((cmd>>24)&2)
                assert not (u&1 or v&1 or (wh&65535)&1 or (wh>>16)&1)
                assert u+size<=256 and v+size<=222 and clut==0x37b8+plane+(((shade>>24)&1)*64)
                assert (v//size)*cols+u//size==cell
            tests.append(idx)
    for c in range(32768):
        rgb5=[(c>>shift)&31 for shift in (0,5,10)]
        rgb8=[v<<3 for v in rgb5]
        # Sony formula with an RGB5=16 mask: T8=128, RGB8 top five bits only.
        assert [((128*(v&248))//128)>>3 for v in rgb8]==rgb5
    for index in (capacity,511,512+capacity,2048,-1):
        try:packet(0,index,0x808080,size)
        except ValueError:pass
        else:raise AssertionError(index)
    try:packet(0,0,0x02000000,size)
    except ValueError:pass
    else:raise AssertionError('Transparent source colour was rendered as black')
    assert struct.unpack('<5I',packet(0,0,0x01000000,size))[3]>>16==0x37f8
    # Inspect the leaf binary independently: no calls, no stack writes,
    # and writes confined to the five standard SPRT halfwords/words.
    writes=[];branches=[]
    for off in range(0,len(binary),4):
        w=struct.unpack_from('<I',binary,off)[0];op=w>>26
        assert op!=3,'Unexpected external call'
        if op==43:
            assert (w>>21)&31==4 and w&65535 in (0,4,8,12,16);writes.append(w&65535)
        if op in (4,5):
            target=off+4+4*struct.unpack('<h',struct.pack('<H',w&65535))[0]
            assert 0<=target<len(binary);branches.append(target)
    assert sorted(writes)==[0,4,8,12,16]
    receipt={'candidate_only':True,'game_image_modified':False,'runtime_verified':False,
      'cpu_or_gpu_code_executed':False,'mips_builder_bytes':len(binary),'mips_leaf_no_stack_or_calls':True,
      'mips_packet_write_offsets':writes,'mips_reject_branch_targets':branches,
      'builder_sha256':hashlib.sha256(binary).hexdigest(),'glyph_rectangle':[size,size],
      'uv_step':[size,size],'all_uv_and_sizes_even':True,'advance_width':12,
      'shared_cells_per_plane':capacity,'shared_glyph_capacity':capacity*4,'packet_bytes':20,
      'exhaustive_reference_packet_cases':len(tests)*6,'rgb5_colours_proved_by_modulation_formula':32768,'gpu_opcode':'0x66',
      'standard_colour_route':'SPRT + setShadeTex(0) + setRGB0; RGB128 neutral; ABE separate from modulation',
      'colour_cases':['white','red','green','blue','grey','native_STP'],
      'clut_codes_opaque':[hex(0x37b8+p) for p in range(4)],
      'clut_codes_STP':[hex(0x37f8+p) for p in range(4)],
      'mask_foreground_rgb15':'0x4210','mask_foreground_STP':'0xc210',
      'proposed_native_colour_cache_bytes':2048,'native_clut_rectangle':[0,240,1024,1],
      'native_colour_0000':'skip primitive; caller retains 12px advance',
      'native_colour_8000':'draw semitransparent black, not transparent',
      'palette_refresh_strategy':'One initial StoreImage/DrawSync; mirror original CPU palette LoadImage sources for later/animated updates, not per-frame GPU readback.',
      'official_reference':'https://psx.arthus.net/sdk/Psy-Q/DOCS/LibRef47.pdf#page=346',
      'sdk_c_compiled':False,'unresolved':['Native palette-cache update hook and caller-owned 2048-byte RAM reservation are not installed.',
        'SDK C adapter uses original foreground palette index 1; native edge/shadow pixels are not reproduced.',
        'MIPS builder has not been executed or installed; it does not queue or select TPage.',
        'Atlas must use a matching even layout and fit capacity; no glyph truncation allowed.',
        'Other text decoder/reveal consumers and runtime visual acceptance remain separate.']}
    save(out/'verification.json',receipt)
    print(json.dumps({k:receipt[k] for k in ('mips_builder_bytes','shared_glyph_capacity','all_uv_and_sizes_even','exhaustive_reference_packet_cases','runtime_verified')}))

if __name__=='__main__':main()
