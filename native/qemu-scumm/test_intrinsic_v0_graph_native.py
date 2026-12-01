#!/usr/bin/env python3
"""Static v0 source graph regression; sole guest owner runs, no execution."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys
import tempfile

def main():
    p=argparse.ArgumentParser();p.add_argument('--source',type=Path,required=True);p.add_argument('--qemu',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args();sys.path.insert(0,str(a.source/'native/qemu-scumm'))
    from test_native import QMP,expect,sha256_file
    from events3_composition import load_full_view
    from scene_composition import read_candidates
    binary=sha256_file(a.qemu);cases=[]
    for opcode in (0x17,0x57,0x97,0xd7):
        implicit=bool(opcode&0x40);code=bytes((opcode,0)) if implicit else bytes((opcode,1,0));digest=sha256(code).hexdigest()
        cat={'schema':'fdisbull-scumm-full-catalog-1','version':0,'dialect':'classic','code_sha256':digest,'code_size':len(code),'variable_count':128,'cutscene_exit_key':-1,'game_hooks':'none','resources':[]}
        with tempfile.TemporaryDirectory(prefix='intrinsic-v0-static-') as tmp:
            path=Path(tmp)/'catalog.json';path.write_text(json.dumps(cat,sort_keys=True)+'\n')
            with QMP(a.qemu,0,code,8,full_catalog=path) as q:
                state=json.loads(q.get('scumm-full-state-json'));graph=read_candidates(q,load_full_view(code,path.read_bytes(),state));node=next(n['instruction'] for n in graph['nodes'] if n['source']['pc']==0)
                expect((node['opcode'],node['size'],len(node['args']),node['effect_domains'],node['effect_access'],node['subject_operand'],node['execution_support']),(opcode,1 if implicit else 2,0 if implicit else 1,['unknown'],'unknown',None,'pending'),'v0 untouched intrinsic graph')
                expect(state['retired'],0,'static only');cases.append(dict(version=0,dialect='classic',opcode=opcode,code_hex=code.hex(),code_sha256=digest,graph=graph,passed=True))
    expect(sha256_file(a.qemu),binary,'binary unchanged')
    with a.output.open('x') as f:json.dump(dict(schema='fdisbull-intrinsic-v0-graph-1',binary_sha256=binary,cases=cases,qualification='static source metadata only, no execution'),f,indent=2);f.write('\n')
if __name__=='__main__':main()
