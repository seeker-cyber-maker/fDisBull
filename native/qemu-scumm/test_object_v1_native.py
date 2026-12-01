#!/usr/bin/env python3
"""Independent v1 Classic old-bundle object fixture; guest owner executes."""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import tempfile
from test_object_preposition_native import fixture,capture,logical
from test_object_query_native import setup
from test_native import QMP,expect,sha256_file
from scene_composition import read_candidates

def create(base,name):
    if name=='set_local':path,code=fixture(base,'local',0x0b);pc=0
    else:path,code,pc,_=setup(base,name,0x6c if name.startswith('get') else 0x1d)
    cat=json.loads(path.read_bytes());cat['version']=1;ctx=cat['object_context'];ctx['version']=1
    for row in ctx['rows']:row['source']['version']=1
    for profile in ctx['room_sources']:profile['version']=1
    path.write_text(json.dumps(cat,sort_keys=True)+'\n');return path,code,pc

def main():
    p=argparse.ArgumentParser();p.add_argument('--qemu',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args()
    assert not a.output.resolve().is_relative_to(Path(__file__).resolve().parents[2]);binary=sha256_file(a.qemu);results=[]
    for name in ('set_local','get_after_set','get_inventory','class_true','class_false','class_absent'):
     baseline=None
     for mask in range(4):
      with tempfile.TemporaryDirectory(prefix='scumm-v1-object-') as tmp:
       path,code,pc=create(Path(tmp),name)
       with QMP(a.qemu,1,code,30,full_catalog=path) as q:
        q.set('scumm-observation-mask',mask);q.set('scumm-observation-capacity',4096)
        _,bank,initial=capture(q,path,code);graph=read_candidates(q,bank)
        node=next(n['instruction'] for n in graph['nodes'] if n['source']['pc']==pc)
        expect(node['opcode'],0x0b if name=='set_local' else 0x6c if name.startswith('get') else 0x1d,'v1 exact CPU opcode')
        q.run();state,bank,packet=capture(q,path,code)
        expected={'set_local':2,'get_after_set':3,'get_inventory':2,'class_true':4,'class_false':3,'class_absent':3}[name]
        expect((state['status'],state['fault'],state['pc'],state['retired']),(3,0,len(code),expected),'v1 object terminal')
        if name in ('get_after_set','get_inventory'):expect(state['vars'][50],3,'v1 source preposition')
        if name.startswith('class'):expect(state['vars'][50],1 if name=='class_true' else 2,'v1 class branch')
        if name in ('set_local','get_after_set'):
         row=next(r for r in packet['context']['rows'] if r['copy_kind']==0 and r['slot']==2)
         expect((row['preposition_byte'],row['source_version']),(0x72,1),'v1 mutable source-bound local OBCD')
        rows=packet['journal']['witnesses'];disasm=[r for r in rows if r['channel']==0]
        expect(len(disasm),expected if mask&1 else 0,'exact v1 retired history')
        if mask&1:
         row=next(r for r in disasm if r['pc']==pc);expect((row['source']['version'],row['opcode']),(1,node['opcode']),'v1 source/handler witness')
        if mask&2 and name in ('set_local','get_after_set'):
         change=next(r['change'] for r in rows if r['channel']==1 and r['change']['domain']=='object' and r['change']['field']==18)
         expect((change['before'],change['after'],change['object_target']['source_version']),(0x52,0x72,1),'v1 exact copy mutation provenance')
        current=logical(packet)
        if baseline is None:baseline=deepcopy(current)
        else:expect(current,baseline,'v1 mask invariant')
        for reset in ('software','system'):
         if reset=='software':q.set('scumm-restart',True)
         else:q.reset()
         _,_,restored=capture(q,path,code);expect(logical(restored),logical(initial),reset+' restores v1 source copy')
         q.run();_,_,replayed=capture(q,path,code);expect(logical(replayed),current,reset+' v1 replay')
        results.append({'case':name,'version':1,'dialect':'classic','mask':mask,'code_hex':code.hex(),'code_sha256':sha256(code).hexdigest(),'outcome':'executed','status':state['status'],'fault':state['fault'],'retired':state['retired'],'witnesses':deepcopy(rows),'passed':True})
    expect(sha256_file(a.qemu),binary,'binary unchanged')
    with a.output.open('x') as f:json.dump({'schema':'fdisbull-object-v1-native-1','binary_sha256':binary,'cases':results},f,indent=2);f.write('\n')
if __name__=='__main__':main()
