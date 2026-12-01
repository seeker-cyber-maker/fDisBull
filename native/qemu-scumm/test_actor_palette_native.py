#!/usr/bin/env python3
"""Source-backed palette writes and reset through the full public profile."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import tempfile
from actor_palette_composition import compose_actor_palette
from events3_composition import compose_events3,load_full_view
from test_full_actor_native import context_rows
from test_native import QMP,expect,sha256_file

def main():
    p=argparse.ArgumentParser();p.add_argument('--qemu',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    args=p.parse_args();assert not args.output.resolve().is_relative_to(Path(__file__).resolve().parents[2])
    binary=sha256_file(args.qemu);results=[]
    # v1 selects palette index from actor, v2 consumes a byte index.
    cases=[('v1_direct',1,'1301070200',1,7,3,0,5,2),
           ('v2_direct',2,'130107020400',4,7,3,0,6,2),
           ('v2_variable',2,'1a280201530128020400',4,258,3,0,10,3),
           ('v2_truncated',2,'13010702',4,0,5,2,0,0)]
    for name,version,codehex,index,value,status,fault,pc,retired in cases:
        code=bytes.fromhex(codehex)
        for mask in range(4):
            with tempfile.TemporaryDirectory(prefix='scumm-palette-') as tmp:
                ctx=context_rows();ctx['palette']=[0]*(ctx['actor_count']*256)
                cat={'schema':'fdisbull-scumm-full-catalog-1','version':version,'dialect':'classic',
                     'code_sha256':sha256(code).hexdigest(),'code_size':len(code),'variable_count':128,
                     'cutscene_exit_key':-1,'game_hooks':'none','resources':[],'actor_context':ctx}
                path=Path(tmp)/'catalog.json';path.write_text(json.dumps(cat,sort_keys=True)+'\n');encoded=path.read_bytes()
                with QMP(args.qemu,version,code,10,full_catalog=path) as q:
                    q.set('scumm-observation-mask',mask);q.set('scumm-observation-capacity',4096);q.run()
                    state=json.loads(q.get('scumm-full-state-json'));pal=json.loads(q.get('scumm-full-actor-palette-json'))
                    expect((state['status'],state['fault'],state['pc'],state['retired']),(status,fault,pc,retired),name)
                    snapshot=compose_actor_palette(catalog_bytes=encoded,state=state,palette=pal)
                    expect(snapshot['values'][256+index],value,name+' value')
                    journal=compose_events3(bank=load_full_view(code,encoded,state),
                        journal=json.loads(q.get('scumm-events3-json')),scene=state)
                    if mask&2 and not fault:
                        rows=[r for r in journal['witnesses'] if r['channel']==1 and r['change']['domain']=='actor' and r['change']['field']==25]
                        assert rows and rows[0]['change']['subject']==256+index and rows[0]['change']['after']==value
                    q.set('scumm-restart',True);state=json.loads(q.get('scumm-full-state-json'))
                    pal=json.loads(q.get('scumm-full-actor-palette-json'))
                    expect(compose_actor_palette(catalog_bytes=encoded,state=state,palette=pal)['values'],ctx['palette'],'palette reset')
                results.append({'case':name,'version':version,'mask':mask,'passed':True})
    expect(sha256_file(args.qemu),binary,'binary unchanged')
    with args.output.open('x') as f:json.dump({'schema':'fdisbull-actor-palette-native-1','binary_sha256':binary,'cases':results},f,indent=2);f.write('\n')
if __name__=='__main__':main()
