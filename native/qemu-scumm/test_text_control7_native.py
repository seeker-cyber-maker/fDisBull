#!/usr/bin/env python3
"""Authored Classic control-7 oracle; guest execution belongs to Studio.

Bounded failure mappings are provisional until the dispatcher exposes its
source-reviewed native integration contract.
"""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import tempfile
from scene_composition import read_candidates
from test_native import QMP,expect,sha256_file
from test_text_print_native import make as print_make,capture as print_capture,logical as print_logical,move
from test_dialog_narrator_native import make as narrator_make,capture as narrator_capture,logical as narrator_logical

def build(base,version,name,narrator=False):
    if narrator:path,_,_=narrator_make(base,version,'plain')
    else:path,_,_,_,_=print_make(base,version,'direct')
    cat=json.loads(path.read_bytes())
    values={'direct14':[(14,65),(15,64),(16,256)],'highbit':[(14,65),(15,0)],
            'multiple':[(14,65),(15,66),(16,0)],'negative':[(14,-255),(15,0)],
            'zero_byte':[(14,256),(15,65)],'contrast':[(14,40),(40,65),(15,0)],'low_ff':[(14,-1),(15,0)],'tail':[(14,65),(15,0)],
            'v0_literal':[]}[name]
    prefix=b''.join(move(version,k,v) for k,v in values)
    if name=='tail':prefix+=bytes.fromhex('14014c4f4e4700')
    payload={'direct14':bytes((7,14,0)),'highbit':bytes((0x87,14,0)),
             'multiple':bytes((7,14,7,14,0)),'negative':bytes((7,14,0)),
             'zero_byte':bytes((7,14,0)),'contrast':bytes((4,14,7,14,0)),'low_ff':bytes((7,14,0)),'tail':bytes((7,14,0)),
             'v0_literal':bytes((7,14,0))}[name]
    pc=len(prefix);code=prefix+bytes((0x14,255 if narrator else 1))+payload+b'\0'
    cat.update(code_sha256=sha256(code).hexdigest(),code_size=len(code));path.write_text(json.dumps(cat,sort_keys=True)+'\n')
    expected={'direct14':b'A','highbit':b'A ','multiple':b'ABAB','negative':b'\x01','zero_byte':b'','contrast':b'65(','low_ff':b'\xff','tail':b'A\0NG','v0_literal':b'\x07\x0e'}[name]
    return path,code,pc,payload,expected,len(values)+(name=='tail')

def snapshot(q,path,code,narrator):
    if narrator:
        state,bank,audio,text,dialog,speech,journal=narrator_capture(q,path,code)
        return state,bank,text,journal,narrator_logical(audio,text,dialog,speech),dialog
    state,bank,actors,text,journal=print_capture(q,path,code)
    return state,bank,text,journal,{'text':print_logical(text),'actors':deepcopy(actors['actors'])},None

def main():
    p=argparse.ArgumentParser();p.add_argument('--qemu',type=Path,required=True);p.add_argument('--output',type=Path,required=True);args=p.parse_args()
    assert not args.output.resolve().is_relative_to(Path(__file__).resolve().parents[2]);binary=sha256_file(args.qemu);cases=[]
    contexts=[(v,n,False) for v in (1,2) for n in ('direct14','highbit','multiple','negative','zero_byte','contrast','low_ff','tail')]
    contexts += [(0,'v0_literal',False)]+[(v,'direct14',True) for v in (1,2)]
    for version,name,narrator in contexts:
      baseline=None
      for mask in range(4):
       with tempfile.TemporaryDirectory(prefix='scumm-control7-') as tmp:
        path,code,pc,payload,expected,prefixes=build(Path(tmp),version,name,narrator)
        with QMP(args.qemu,version,code,160,full_catalog=path) as q:
         q.set('scumm-observation-mask',mask);q.set('scumm-observation-capacity',4096)
         initial,bank,text0,_,before,dialog0=snapshot(q,path,code,narrator);graph=read_candidates(q,bank)
         expect(any(n['source']['pc']==pc and 'text' in n['instruction']['effect_domains'] for n in graph['nodes']),True,'CPU PRINT potential')
         q.run();state,bank,text,journal,actual,dialog=snapshot(q,path,code,narrator)
         expect((state['status'],state['fault'],state['pc'],state['retired']),(3,0,len(code),prefixes+2),'source completion')
         # Tail case overwrites A,NUL while bytes N,G from previous LONG persist.
         raw=expected+bytes(512-len(expected))
         expect((text['charset_sha256'],text['instruction_pc'],text['text_start'],text['text_size']),(sha256(raw).hexdigest(),pc,pc+2,len(payload)),'converted bytes and source span')
         if narrator:
          count=len(expected);expect((dialog['message']['have_msg'],dialog['message']['talk_delay'],state['vars'][7]),(1,60+6*count,count),'logical narrator message')
         obs=journal['observation'];rows=journal['witnesses'];expect((obs['dropped'],obs['exhausted']),([0,0],False),'complete capture')
         insns=[x for x in rows if x['channel']==0];expect(len(insns),state['retired'] if mask&1 else 0,'retired instructions')
         if mask&1:expect(next(x for x in insns if x['pc']==pc)['source']['code_sha256'],sha256(code).hexdigest(),'bound PRINT witness')
         if baseline is None:baseline=deepcopy(actual)
         else:expect(actual,baseline,'mask invariance')
         for reset in ('software','system'):
          if reset=='software':q.set('scumm-restart',True)
          else:q.reset()
          _,_,_,_,restored,_=snapshot(q,path,code,narrator);expect(restored,before,reset+' initial state')
          q.run();again,_,_,_,replayed,_=snapshot(q,path,code,narrator);expect((again['status'],replayed),(3,actual),reset+' replay')
         cases.append(dict(case=name,narrator=narrator,version=version,dialect='classic',mask=mask,code_hex=code.hex(),code_sha256=sha256(code).hexdigest(),outcome='executed',status=state['status'],fault=state['fault'],retired=state['retired'],witnesses=deepcopy(rows),passed=True))
    # These are native bounded protections; the source loop does not itself
    # establish equivalent fault precedence. Error mapping remains provisional.
    for version in (1,2):
     for failure in ('overrun','capacity'):
      for mask in range(4):
       with tempfile.TemporaryDirectory(prefix='scumm-control7-limit-') as tmp:
        path,_,_,_,_,_=build(Path(tmp),version,'direct14');cat=json.loads(path.read_bytes())
        writes=[(127,65)] if failure=='overrun' else [(i,65) for i in range(14,127)]+[(127,0)]
        prefix=b''.join(move(version,k,v) for k,v in writes)+bytes.fromhex('14014c4f4e4700')
        payload=bytes((7,127,0)) if failure=='overrun' else bytes((7,14))*5+b'\0'
        pc=len(prefix);code=prefix+bytes((0x14,1))+payload+b'\0'
        cat.update(code_sha256=sha256(code).hexdigest(),code_size=len(code));path.write_text(json.dumps(cat,sort_keys=True)+'\n')
        with QMP(args.qemu,version,code,200,full_catalog=path) as q:
         q.set('scumm-observation-mask',mask);q.set('scumm-observation-capacity',4096)
         initial,_,text0,_,before,_=snapshot(q,path,code,False);q.run();state,bank,text,journal,actual,_=snapshot(q,path,code,False)
         expect((state['status'],state['fault'],state['pc'],state['retired']),(5,5 if failure=='overrun' else 14,pc,len(writes)+1),'native bounded protection')
         expect((text['charset_sha256'],text['instruction_pc']),(sha256(b'LONG'+bytes(508)).hexdigest(),len(writes)*4),'failed expansion preserves previous text')
         obs=journal['observation'];rows=journal['witnesses'];expect((obs['dropped'],obs['exhausted']),([0,0],False),'no capture loss')
         expect(len([r for r in rows if r['channel']==0]),state['retired'] if mask&1 else 0,'failed expansion not retired')
         for reset in ('software','system'):
          if reset=='software':q.set('scumm-restart',True)
          else:q.reset()
          _,_,_,_,restored,_=snapshot(q,path,code,False);expect(restored,before,reset+' reset')
          q.run();again,_,_,_,replayed,_=snapshot(q,path,code,False);expect((again['status'],again['fault'],replayed),(5,state['fault'],actual),reset+' fault replay')
         cases.append(dict(case=failure,version=version,dialect='classic',mask=mask,code_hex=code.hex(),code_sha256=sha256(code).hexdigest(),outcome='fault',status=state['status'],fault=state['fault'],retired=state['retired'],witnesses=deepcopy(rows),passed=True,qualification='native bounded protection; source fault precedence not asserted'))
    expect(sha256_file(args.qemu),binary,'binary unchanged')
    with args.output.open('x') as f:json.dump(dict(schema='fdisbull-text-control7-native-1',binary_sha256=binary,cases=cases),f,indent=2);f.write('\n')
if __name__=='__main__':main()
