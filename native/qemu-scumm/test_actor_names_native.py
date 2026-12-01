#!/usr/bin/env python3
"""Source-bound actor name replacement and nonretiring truncation."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import tempfile
from actor_names_composition import compose_actor_names
from events3_composition import compose_events3,load_full_scheduler_views,load_full_view
from test_full_actor_native import context_rows
from test_full_scheduler_native import make_catalog,start_pass
from test_native import QMP,expect,sha256_file

def main():
    p=argparse.ArgumentParser();p.add_argument('--qemu',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    args=p.parse_args();assert not args.output.resolve().is_relative_to(Path(__file__).resolve().parents[2])
    binary=sha256_file(args.qemu);results=[]
    # Both names start at PC 0 in different immutable global-script views.
    # The root name includes an embedded-zero escape payload.
    scripts={1:bytes.fromhex('1301000341ff04002a00420200'),2:bytes.fromhex('13010003420000')}
    for mask in range(4):
        with tempfile.TemporaryDirectory(prefix='scumm-actor-names-') as tmp:
            path,views=make_catalog(Path(tmp),scripts);cat=json.loads(path.read_bytes());ctx=context_rows()
            ctx.update(names_enabled=True,name_translation=False);cat['actor_context']=ctx
            path.write_text(json.dumps(cat,sort_keys=True)+'\n');encoded=path.read_bytes()
            with QMP(args.qemu,2,scripts[1],10,full_catalog=path) as q:
                q.set('scumm-observation-mask',mask);q.set('scumm-observation-capacity',4096);start_pass(q)
                state=q.state();names=json.loads(q.get('scumm-full-actor-names-json'))
                resources=json.loads(q.get('scumm-full-resources-json'))
                bank=load_full_scheduler_views(root_code=scripts[1],catalog_bytes=encoded,state=state,
                    resources=resources,root_view_id=1,script_bytes={2:scripts[2]})
                packet=compose_actor_names(catalog_bytes=encoded,state=state,names=names,bank=bank)
                entry=packet['names'][1];expect((entry['source']['view_id'],entry['instruction_pc'],entry['start'],entry['size']),
                                               (2,0,4,2),'child name owns its immutable view')
                journal=compose_events3(bank=bank,journal=json.loads(q.get('scumm-events3-json')),scene=state)
                changes=[r['change'] for r in journal['witnesses'] if r['channel']==1 and
                         r['change']['domain']=='actor' and r['change']['field']==8]
                if mask&2:
                    expect(len(changes),2,'name changes captured')
                    expect((changes[0]['before_size'],changes[0]['after_source_id'],changes[0]['after_size']),
                           (0,1,6),'root name from empty')
                    expect((changes[1]['before_source_id'],changes[1]['after_source_id'],changes[1]['after_size']),
                           (1,2,2),'child replaces name with distinct source')
                else:expect(changes,[],'scene mask')
                q.set('scumm-restart',True);state=q.state();names=json.loads(q.get('scumm-full-actor-names-json'))
                resources=json.loads(q.get('scumm-full-resources-json'))
                bank=load_full_scheduler_views(root_code=scripts[1],catalog_bytes=encoded,state=state,
                    resources=resources,root_view_id=1,script_bytes={2:scripts[2]})
                expect(compose_actor_names(catalog_bytes=encoded,state=state,names=names,bank=bank)['names'][1]['present'],False,'name reset')
            results.append({'case':'same_pc_distinct_view','mask':mask,'passed':True})
        with tempfile.TemporaryDirectory(prefix='scumm-name-truncated-') as tmp:
            code=bytes.fromhex('13010003ff0400');ctx=context_rows();ctx.update(names_enabled=True,name_translation=False)
            cat={'schema':'fdisbull-scumm-full-catalog-1','version':2,'dialect':'classic','code_size':len(code),
                 'code_sha256':sha256(code).hexdigest(),'variable_count':128,'cutscene_exit_key':-1,
                 'game_hooks':'none','resources':[],'actor_context':ctx}
            path=Path(tmp)/'catalog.json';path.write_text(json.dumps(cat,sort_keys=True)+'\n');encoded=path.read_bytes()
            with QMP(args.qemu,2,code,10,full_catalog=path) as q:
                q.set('scumm-observation-mask',mask);q.run();state=q.state()
                expect((state['status'],state['fault'],state['pc'],state['retired']),(5,2,0,0),'truncated name is atomic')
                names=json.loads(q.get('scumm-full-actor-names-json'))
                bank=load_full_view(code,encoded,state)
                expect(compose_actor_names(catalog_bytes=encoded,state=state,names=names,bank=bank)['names'][1]['present'],False,'truncated name absent')
            results.append({'case':'truncated_name','mask':mask,'passed':True})
        with tempfile.TemporaryDirectory(prefix='scumm-long-name-') as tmp:
            code=bytes.fromhex('13010003')+b'A'*600+b'\x00\x00'
            ctx=context_rows();ctx.update(names_enabled=True,name_translation=False)
            cat={'schema':'fdisbull-scumm-full-catalog-1','version':2,'dialect':'classic','code_size':len(code),
                 'code_sha256':sha256(code).hexdigest(),'variable_count':128,'cutscene_exit_key':-1,
                 'game_hooks':'none','resources':[],'actor_context':ctx}
            path=Path(tmp)/'catalog.json';path.write_text(json.dumps(cat,sort_keys=True)+'\n');encoded=path.read_bytes()
            with QMP(args.qemu,2,code,10,full_catalog=path) as q:
                q.set('scumm-observation-mask',mask);q.set('scumm-observation-capacity',4096);q.run();state=q.state()
                expect((state['status'],state['retired'],state['pc']),(3,2,len(code)),'long name executes')
                bank=load_full_view(code,encoded,state);names=json.loads(q.get('scumm-full-actor-names-json'))
                entry=compose_actor_names(catalog_bytes=encoded,state=state,names=names,bank=bank)['names'][1]
                expect((entry['start'],entry['size']),(4,601),'long exact source span')
                packet=compose_events3(bank=bank,journal=json.loads(q.get('scumm-events3-json')),scene=state)
                rows=[r for r in packet['witnesses'] if r['channel']==0]
                if mask&1:expect(rows[0]['bytes'],code[:-1].hex(),'long instruction exact disassembly')
                else:expect(rows,[],'masked long disassembly')
            results.append({'case':'long_name','mask':mask,'passed':True})
    expect(sha256_file(args.qemu),binary,'binary unchanged')
    with args.output.open('x') as f:json.dump({'schema':'fdisbull-actor-names-native-1','binary_sha256':binary,'cases':results},f,indent=2);f.write('\n')
if __name__=='__main__':main()
