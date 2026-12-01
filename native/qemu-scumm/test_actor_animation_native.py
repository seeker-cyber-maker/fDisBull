#!/usr/bin/env python3
"""Independent v1/v2 asset-free stop-animation and dependency boundaries."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import tempfile
from full_actor_composition import compose_full_actors
from test_full_actor_native import context_rows
from test_native import QMP,expect,sha256_file,CheckFailure

def main():
    p=argparse.ArgumentParser();p.add_argument('--qemu',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    args=p.parse_args();assert not args.output.resolve().is_relative_to(Path(__file__).resolve().parents[2])
    binary=sha256_file(args.qemu);results=[]
    for version in (1,2):
        for case in ('direct','variable','no_change','missing_context','walk_script','redirect_frame','in_room_costume'):
            for mask in range(4):
                prefix=bytes.fromhex('1a28fc00') if case=='variable' else b''
                code=prefix+(bytes.fromhex('510128') if case=='variable' else bytes.fromhex('1101fc'))+b'\x00'
                ctx=context_rows();ctx['actors'][1]['moving']=0 if case=='no_change' else 5
                if case!='missing_context':
                    ctx['animation']=[{'id':i,'stand_frame':3,'walk_script':0} for i in range(3)]
                if case=='walk_script':ctx['animation'][1]['walk_script']=8
                if case=='redirect_frame':ctx['animation'][1]['stand_frame']=56
                if case=='in_room_costume':ctx['actors'][1].update(room=2,costume=9)
                blocked=case in ('missing_context','walk_script','redirect_frame','in_room_costume')
                with tempfile.TemporaryDirectory(prefix='scumm-actor-animation-') as tmp:
                    cat={'schema':'fdisbull-scumm-full-catalog-1','version':version,'dialect':'classic',
                         'code_sha256':sha256(code).hexdigest(),'code_size':len(code),'variable_count':128,
                         'cutscene_exit_key':-1,'game_hooks':'none','resources':[],'actor_context':ctx}
                    path=Path(tmp)/'catalog.json';path.write_text(json.dumps(cat,sort_keys=True)+'\n');encoded=path.read_bytes()
                    with QMP(args.qemu,version,code,10,full_catalog=path) as q:
                        q.set('scumm-observation-mask',mask);before=json.loads(q.get('scumm-full-actors-json'));q.run()
                        state=json.loads(q.get('scumm-full-state-json'));after=json.loads(q.get('scumm-full-actors-json'))
                        if blocked:
                            expect((state['status'],state['pc'],state['retired']),(6,len(prefix),int(bool(prefix))),case+' nonretiring')
                            expect(after['actors'],before['actors'],case+' no partial actor mutation')
                        else:
                            expect((state['status'],state['pc'],state['retired']),(3,len(code),3 if prefix else 2),case+' completes')
                            packet=compose_full_actors(code=code,catalog_bytes=encoded,state=state,actors=after)
                            expect(packet['actors'][1]['moving'],0,case+' movement stopped')
                        q.set('scumm-restart',True);after=json.loads(q.get('scumm-full-actors-json'))
                        expect(after['actors'],ctx['actors'],case+' reset')
                results.append({'case':case,'version':version,'mask':mask,'passed':True})
    for dialect in ('c64','nes'):
        for version in (1,2):
            for mask in range(4):
                with tempfile.TemporaryDirectory(prefix='scumm-actor-animation-dialect-') as tmp:
                    code=bytes.fromhex('1101fc00');ctx=context_rows()
                    ctx['animation']=[{'id':i,'stand_frame':3,'walk_script':0} for i in range(3)]
                    cat={'schema':'fdisbull-scumm-full-catalog-1','version':version,'dialect':dialect,
                         'code_sha256':sha256(code).hexdigest(),'code_size':len(code),'variable_count':128,
                         'cutscene_exit_key':-1,'game_hooks':'none','resources':[],'actor_context':ctx}
                    path=Path(tmp)/'catalog.json';path.write_text(json.dumps(cat,sort_keys=True)+'\n')
                    with QMP(args.qemu,version,code,10,full_catalog=path) as q:
                        q.set('scumm-observation-mask',mask);before=json.loads(q.get('scumm-full-actors-json'));q.run()
                        state=json.loads(q.get('scumm-full-state-json'));after=json.loads(q.get('scumm-full-actors-json'))
                        expect((state['status'],state['pc'],state['retired'],state['pending_actor_needs']),
                               (6,0,0,1),dialect+' animation dependency')
                        expect(after['actors'],before['actors'],dialect+' actor unchanged')
                    results.append({'case':'dialect_dependency','version':version,'dialect':dialect,'mask':mask,'passed':True})
    with tempfile.TemporaryDirectory(prefix='scumm-actor-animation-invalid-') as tmp:
        code=b'\x00';ctx=context_rows();ctx['animation']=[{'id':0,'stand_frame':3,'walk_script':0},'bad',
                                                           {'id':2,'stand_frame':3,'walk_script':0}]
        cat={'schema':'fdisbull-scumm-full-catalog-1','version':2,'dialect':'classic',
             'code_sha256':sha256(code).hexdigest(),'code_size':len(code),'variable_count':128,
             'cutscene_exit_key':-1,'game_hooks':'none','resources':[],'actor_context':ctx}
        path=Path(tmp)/'catalog.json';path.write_text(json.dumps(cat,sort_keys=True)+'\n')
        q=QMP(args.qemu,2,code,10,full_catalog=path)
        try:
            with q:pass
        except CheckFailure as exc:
            if 'deadline' in str(exc) or 'SCUMM_FULL:' not in str(exc):raise
            expect(q.process.returncode if q.process else None,1,'malformed animation row startup exit')
        else:raise AssertionError('non-object animation row admitted')
        results.append({'case':'malformed_animation_row','passed':True})
    expect(sha256_file(args.qemu),binary,'binary unchanged')
    with args.output.open('x') as f:json.dump({'schema':'fdisbull-actor-animation-native-1','binary_sha256':binary,'cases':results},f,indent=2);f.write('\n')
if __name__=='__main__':main()
