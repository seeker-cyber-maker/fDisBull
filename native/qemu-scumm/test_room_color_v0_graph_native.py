#!/usr/bin/env python3
"""V0 aliases are other handlers; static parsing only, no retirement credit."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import tempfile
from events3_composition import load_full_view
from scene_composition import read_candidates
from test_native import QMP,expect,sha256_file

def main():
    p=argparse.ArgumentParser();p.add_argument('--qemu',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args();assert not a.output.resolve().is_relative_to(Path(__file__).resolve().parents[2]);binary=sha256_file(a.qemu)
    registry=(Path(__file__).parent/'overlay/target/scumm/handler_registry.inc').read_text().split('const uint16_t scumm_pinned_handler_ids[3][256] = {',1)[1].split('};',1)[0];tables=[[int(x) for x in re.findall(r'\d+',r)] for r in re.findall(r'\{([^{}]+)\}',registry)]
    expect((len(tables),len(tables[0]),46 in tables[0]),(3,256,False),'v0 registry has no ROOMOPS dispatch');cases=[]
    for opcode,code,handler,domains in ((0x33,bytes.fromhex('330100'),127,['resource']),(0x73,bytes.fromhex('73280100'),116,['object','variable']),(0xb3,bytes.fromhex('b30100'),143,['resource']),(0xf3,bytes.fromhex('f3283200'),116,['object','control','variable'])):
        cat={'schema':'fdisbull-scumm-full-catalog-1','version':0,'dialect':'classic','code_sha256':sha256(code).hexdigest(),'code_size':len(code),'variable_count':128,'cutscene_exit_key':-1,'game_hooks':'none','resources':[]}
        with tempfile.TemporaryDirectory(prefix='room-color-v0-graph-') as tmp:
            path=Path(tmp)/'catalog.json';path.write_text(json.dumps(cat,sort_keys=True)+'\n')
            with QMP(a.qemu,0,code,8,full_catalog=path) as q:
                state=json.loads(q.get('scumm-full-state-json'));graph=read_candidates(q,load_full_view(code,path.read_bytes(),state));node=next(n['instruction'] for n in graph['nodes'] if n['source']['pc']==0)
                expect((node['opcode'],node['handler_id'],node['effect_domains']),(opcode,handler,domains),'v0 original dispatch metadata');expect(state['retired'],0,'static parse does not retire')
                cases.append(dict(version=0,dialect='classic',opcode=opcode,code_hex=code.hex(),code_sha256=sha256(code).hexdigest(),graph=graph,passed=True))
    expect(sha256_file(a.qemu),binary,'binary unchanged')
    with a.output.open('x') as f:json.dump(dict(schema='fdisbull-room-color-v0-graph-1',binary_sha256=binary,cases=cases,qualification='static source metadata; no execution or opcode credit'),f,indent=2);f.write('\n')
if __name__=='__main__':main()
