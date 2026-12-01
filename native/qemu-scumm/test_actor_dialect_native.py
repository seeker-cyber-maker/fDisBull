#!/usr/bin/env python3
"""Independent bounded early screen/costume-set dialect fixtures."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import tempfile
from test_native import QMP,expect,sha256_file
from events3_composition import load_full_view,compose_events3
from scene_composition import read_candidates

def main():
    p=argparse.ArgumentParser();p.add_argument('--qemu',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    args=p.parse_args();assert not args.output.resolve().is_relative_to(Path(__file__).resolve().parents[2])
    binary=sha256_file(args.qemu);results=[]
    cases=(('v0_screen_prepare',0,'classic',bytes.fromhex('6e00'),1,3,2),
           ('v1_classic_costume_set',1,'classic',bytes.fromhex('ab00'),1,3,2),
           ('v2_classic_costume_set',2,'classic',bytes.fromhex('ab00'),1,3,2),
           ('v1_c64_costume_set',1,'c64',bytes.fromhex('ab7f00'),2,3,2),
           ('v2_c64_costume_set',2,'c64',bytes.fromhex('ab7f00'),2,3,2),
           ('v1_nes_costume_set',1,'nes',bytes.fromhex('ab7f00'),2,6,0),
           ('v2_nes_costume_set',2,'nes',bytes.fromhex('ab7f00'),2,6,0))
    for name,version,dialect,code,width,status,retired in cases:
        for mask in range(4):
            with tempfile.TemporaryDirectory(prefix='scumm-actor-dialect-') as tmp:
                cat={'schema':'fdisbull-scumm-full-catalog-1','version':version,'dialect':dialect,
                     'code_sha256':sha256(code).hexdigest(),'code_size':len(code),'variable_count':128,
                     'cutscene_exit_key':-1,'game_hooks':'none','resources':[]}
                path=Path(tmp)/'catalog.json';path.write_text(json.dumps(cat,sort_keys=True)+'\n');encoded=path.read_bytes()
                with QMP(args.qemu,version,code,10,full_catalog=path) as q:
                    q.set('scumm-observation-mask',mask);q.set('scumm-observation-capacity',4096)
                    initial=q.state();bank=load_full_view(code,encoded,initial);graph=read_candidates(q,bank)
                    first=next(n['instruction'] for n in graph['nodes'] if n['source']['pc']==0)
                    expect((first['size'],first['bytes']),(width,code[:width].hex()),name+' CPU decode framing')
                    if status==3:expect((first['effect_domains'],first['effect_access']),(['none'],'none'),name+' source no-op effect')
                    q.run();state=q.state();expect((state['status'],state['retired']),(status,retired),name+' terminal')
                    if status==6:expect(state['pc'],0,'NES dependency is nonretiring')
                    else:expect(state['pc'],len(code),'fallthrough executes stop')
                    expect(state['vars'],initial['vars'],'no-op leaves variables unchanged')
                    journal=compose_events3(bank=bank,journal=json.loads(q.get('scumm-events3-json')),scene=state)
                    rows=[r for r in journal['witnesses'] if r['channel']==0]
                    if mask&1:
                        expect(len(rows),retired,'masked retirement count')
                        if rows:expect(rows[0]['bytes'],code[:width].hex(),'exact opcode extent')
                    else:expect(rows,[],'disabled disassembly')
                results.append({'case':name,'version':version,'dialect':dialect,'mask':mask,'passed':True})
    for dialect in ('c64','nes'):
        for mask in range(4):
            code=b'\xab'
            with tempfile.TemporaryDirectory(prefix='scumm-actor-dialect-truncated-') as tmp:
                cat={'schema':'fdisbull-scumm-full-catalog-1','version':2,'dialect':dialect,
                     'code_sha256':sha256(code).hexdigest(),'code_size':1,'variable_count':128,
                     'cutscene_exit_key':-1,'game_hooks':'none','resources':[]}
                path=Path(tmp)/'catalog.json';path.write_text(json.dumps(cat,sort_keys=True)+'\n')
                with QMP(args.qemu,2,code,10,full_catalog=path) as q:
                    q.set('scumm-observation-mask',mask);q.run();state=q.state()
                    expect((state['status'],state['fault'],state['pc'],state['retired']),
                           (5,2,0,0),dialect+' truncated operand faults before retirement')
                    expect(json.loads(q.get('scumm-events3-json'))['records'],[],dialect+' no retired records')
                results.append({'case':'truncated_costume_set','version':2,'dialect':dialect,'mask':mask,'passed':True})
    expect(sha256_file(args.qemu),binary,'binary unchanged')
    with args.output.open('x') as f:json.dump({'schema':'fdisbull-actor-dialect-native-1','binary_sha256':binary,'cases':results},f,indent=2);f.write('\n')
if __name__=='__main__':main()
