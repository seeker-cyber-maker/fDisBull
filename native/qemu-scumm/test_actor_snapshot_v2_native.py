#!/usr/bin/env python3
"""Versioned actor snapshot and uint16 costume getter public-interface tests."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import tempfile
from actor_snapshot_v2_composition import compose_full_actors_v2
from full_actor_composition import compose_full_actors
from test_full_actor_native import context_rows
from test_native import QMP,expect,sha256_file,CheckFailure

def main():
    p=argparse.ArgumentParser();p.add_argument('--qemu',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    args=p.parse_args();assert not args.output.resolve().is_relative_to(Path(__file__).resolve().parents[2])
    binary=sha256_file(args.qemu);result=[];code=bytes.fromhex('71280100')
    for profile in (1,2):
        for value in (0,255,256,65535):
            for mask in range(4):
                with tempfile.TemporaryDirectory(prefix='scumm-costume-width-') as tmp:
                    ctx=context_rows();ctx['actors'][1]['costume']=value
                    if profile==2:ctx['snapshot_version']=2
                    cat={'schema':'fdisbull-scumm-full-catalog-1','version':2,'dialect':'classic',
                         'code_sha256':sha256(code).hexdigest(),'code_size':len(code),'variable_count':128,
                         'cutscene_exit_key':-1,'game_hooks':'none','resources':[],'actor_context':ctx}
                    path=Path(tmp)/'catalog.json';path.write_text(json.dumps(cat,sort_keys=True)+'\n');encoded=path.read_bytes()
                    q=QMP(args.qemu,2,code,10,full_catalog=path)
                    if profile==1 and value>255:
                        try:
                            with q:pass
                        except CheckFailure as exc:
                            if 'deadline' in str(exc) or 'SCUMM_FULL:' not in str(exc):raise
                            expect(q.process.returncode if q.process else None,1,'v1 rejects wide initial costume')
                        else:raise AssertionError('v1 admitted wide costume')
                    else:
                        with q:
                            q.set('scumm-observation-mask',mask);q.run()
                            state=json.loads(q.get('scumm-full-state-json'));actor=json.loads(q.get('scumm-full-actors-json'))
                            expect((state['status'],state['retired'],state['vars'][40]),(3,2,value),'costume read')
                            fn=compose_full_actors_v2 if profile==2 else compose_full_actors
                            expect(fn(code=code,catalog_bytes=encoded,state=state,actors=actor)['actors'][1]['costume'],value,'snapshot')
                            q.set('scumm-restart',True);state=json.loads(q.get('scumm-full-state-json'))
                            actor=json.loads(q.get('scumm-full-actors-json'))
                            expect(fn(code=code,catalog_bytes=encoded,state=state,actors=actor)['actors'][1]['costume'],value,'reset')
                    result.append({'profile':profile,'value':value,'mask':mask,'passed':True})
    expect(sha256_file(args.qemu),binary,'binary unchanged')
    with args.output.open('x') as f:json.dump({'schema':'fdisbull-actor-snapshot-v2-native-1','binary_sha256':binary,'cases':result},f,indent=2);f.write('\n')
if __name__=='__main__':main()
