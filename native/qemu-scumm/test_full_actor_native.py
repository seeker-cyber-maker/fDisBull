#!/usr/bin/env python3
"""Independent full-actor vertical slice; sole guest owner runs."""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import tempfile
from events3_composition import compose_events3,load_full_view,load_full_scheduler_views
from full_actor_composition import compose_full_actors,SceneInputError
from scene_composition import read_candidates
from test_native import QMP,expect,sha256_file,CheckFailure
from test_full_scheduler_native import make_catalog,start_pass

def actor(i):
    return {'id':i,'sound':0,'talk_color':0,'speaking':0,'anim_repeat':0,'x':0,'y':0,
      'facing':0,'target_facing':0,'room':0,'moving':0,'costume':0,'visible':False,'ignore_turns':False,
      'need_redraw':False,'generation':0,'walkbox':0,'walk_dest_box':0,'walk_current_box':0,
      'walk_dest_x':0,'walk_dest_y':0,'walk_dest_dir':0,'walk_point3_x':0}

# Pinned script_v2.cpp:710-750,1083-1115; actor.cpp:850-899,1726-1780,2815-2868.
CASES=(
 ('v2_place_and_direction',2,bytes.fromhex('1301070113010505130009051e010a1401010b161101f900'),
  {'x':11,'y':22,'sound':7,'talk_color':5,'facing':90,'moving':0,'need_redraw':True},True,7),
 ('v1_walk_and_direction',1,bytes.fromhex('1301070113010505130009051e010a141101f900'),
  {'x':10,'y':20,'sound':7,'talk_color':5,'facing':90,'moving':0,'need_redraw':False},False,6),
 ('v0_offroom_animation',0,bytes.fromhex('1101050300'),
  {'x':0,'y':0,'sound':0,'talk_color':0,'facing':90,'moving':4,'anim_repeat':3,'need_redraw':False},False,2),
)

def context_rows():
    rows=[actor(i) for i in range(3)];rows[1].update(room=1,moving=4)
    return {'game':'other','maniac_v2_demo':False,'actor_count':3,'actors':rows,
            'room_known':True,'current_room':2,'ego_known':True,'ego_actor':1,
            'default_talk_color':0,'ego_positioned':False}

def negative_catalogs(binary):
    mutations=('missing_game','bad_game','missing_count','bad_count','duplicate','order',
               'bool_value','signed_range','unsigned_range','ego','malformed_row')
    code=b'\x00'
    for name in mutations:
        with tempfile.TemporaryDirectory(prefix='scumm-actor-invalid-') as tmp:
            context=context_rows();rows=context['actors']
            if name=='missing_game':del context['game']
            elif name=='bad_game':context['game']='unknown'
            elif name=='missing_count':del context['actor_count']
            elif name=='bad_count':context['actor_count']=0
            elif name=='duplicate':rows[1]['id']=0
            elif name=='order':rows[0],rows[1]=rows[1],rows[0]
            elif name=='bool_value':rows[1]['visible']=1
            elif name=='signed_range':rows[1]['x']=-32769
            elif name=='unsigned_range':rows[1]['costume']=256
            elif name=='ego':context['ego_actor']=3
            else:rows[1]='invalid'
            cat={'schema':'fdisbull-scumm-full-catalog-1','version':2,'dialect':'classic',
                 'code_sha256':sha256(code).hexdigest(),'code_size':1,'variable_count':128,
                 'cutscene_exit_key':-1,'game_hooks':'none','resources':[],'actor_context':context}
            path=Path(tmp)/'catalog.json';path.write_text(json.dumps(cat)+'\n')
            q=QMP(binary,2,code,10,full_catalog=path)
            try:
                with q:pass
            except CheckFailure as exc:
                if 'deadline' in str(exc) or 'SCUMM_FULL:' not in str(exc):raise
                expect(q.process.returncode if q.process else None,1,name+' startup rejection')
            else:raise AssertionError(name+' invalid actor context admitted')
    return list(mutations)

def pending_and_child(binary):
    results=[]
    for mask in range(4):
        with tempfile.TemporaryDirectory(prefix='scumm-actor-child-') as tmp:
            base=Path(tmp);scripts={1:bytes.fromhex('420200'),2:bytes.fromhex('1301070100')}
            path,views=make_catalog(base,scripts);cat=json.loads(path.read_bytes());cat['actor_context']=context_rows()
            path.write_text(json.dumps(cat,sort_keys=True)+'\n');encoded=path.read_bytes()
            with QMP(binary,2,scripts[1],10,full_catalog=path) as q:
                q.set('scumm-observation-mask',mask);q.set('scumm-observation-capacity',4096);start_pass(q)
                state=json.loads(q.get('scumm-full-state-json'));actors=json.loads(q.get('scumm-full-actors-json'))
                resources=json.loads(q.get('scumm-full-resources-json'))
                bank=load_full_scheduler_views(root_code=scripts[1],catalog_bytes=encoded,state=state,
                    resources=resources,root_view_id=1,script_bytes={2:scripts[2]})
                packet=compose_full_actors(code=scripts[1],catalog_bytes=encoded,state=state,actors=actors,bank=bank)
                expect(packet['actors'][1]['sound'],7,'child actor mutation')
                journal=compose_events3(bank=bank,journal=json.loads(q.get('scumm-events3-json')),scene=state)
                if mask&2:
                    effects=[r for r in journal['witnesses'] if r['channel']==1 and r['change']['domain']=='actor']
                    assert effects and all(r['source']['resource_id']==2 and
                        r['source']['code_sha256']==sha256(scripts[2]).hexdigest() for r in effects)
                q.set('scumm-restart',True)
                state=json.loads(q.get('scumm-full-state-json'));actors=json.loads(q.get('scumm-full-actors-json'))
                resources=json.loads(q.get('scumm-full-resources-json'))
                bank=load_full_scheduler_views(root_code=scripts[1],catalog_bytes=encoded,state=state,
                    resources=resources,root_view_id=1,script_bytes={2:scripts[2]})
                restored=compose_full_actors(code=scripts[1],catalog_bytes=encoded,state=state,actors=actors,bank=bank)
                expect(restored['actors'],context_rows()['actors'],'scheduler actor reset')
            results.append({'case':'child_actor_source','mask':mask,'passed':True})
        with tempfile.TemporaryDirectory(prefix='scumm-actor-pending-') as tmp:
            code=bytes.fromhex('130107020100');context=context_rows()
            cat={'schema':'fdisbull-scumm-full-catalog-1','version':2,'dialect':'classic',
                 'code_sha256':sha256(code).hexdigest(),'code_size':len(code),'variable_count':128,
                 'cutscene_exit_key':-1,'game_hooks':'none','resources':[],'actor_context':context}
            path=Path(tmp)/'catalog.json';path.write_text(json.dumps(cat,sort_keys=True)+'\n');encoded=path.read_bytes()
            with QMP(binary,2,code,10,full_catalog=path) as q:
                q.set('scumm-observation-mask',mask);q.set('scumm-observation-capacity',4096)
                before=json.loads(q.get('scumm-full-actors-json'));q.run()
                state=json.loads(q.get('scumm-full-state-json'));after=json.loads(q.get('scumm-full-actors-json'))
                expect((state['pc'],state['retired'],state['status']),(0,0,6),'unsupported palette is unretired')
                expect((state['blocked_reason'],state['pending_actor_needs']),
                       ('actor_palette_context_required',64),'palette dependency identity')
                expect(after['actors'],before['actors'],'pending actor snapshot unchanged')
                compose_full_actors(code=code,catalog_bytes=encoded,state=state,actors=after)
            results.append({'case':'palette_pending','mask':mask,'passed':True})
    return results

def dynamic_ego(binary):
    code=bytes.fromhex('1a00020001010b1601020c1700');results=[]
    for mask in range(4):
        with tempfile.TemporaryDirectory(prefix='scumm-actor-ego-') as tmp:
            ctx=context_rows();ctx['ego_var']=0
            cat={'schema':'fdisbull-scumm-full-catalog-1','version':2,'dialect':'classic',
                 'code_sha256':sha256(code).hexdigest(),'code_size':len(code),'variable_count':128,
                 'cutscene_exit_key':-1,'game_hooks':'none','resources':[],'actor_context':ctx}
            path=Path(tmp)/'catalog.json';path.write_text(json.dumps(cat,sort_keys=True)+'\n');encoded=path.read_bytes()
            with QMP(binary,2,code,10,full_catalog=path) as q:
                q.set('scumm-observation-mask',mask);q.set('scumm-step-budget',2)
                initial=json.loads(q.get('scumm-full-state-json'));expect(initial['vars'][0],1,'ego var initialized')
                q.run();state=json.loads(q.get('scumm-full-state-json'));a=json.loads(q.get('scumm-full-actors-json'))
                packet=compose_full_actors(code=code,catalog_bytes=encoded,state=state,actors=a)
                expect((state['vars'][0],packet['context']['ego_actor'],packet['context']['ego_positioned']),
                       (2,2,False),'old ego placement does not position new ego')
                q.run();state=json.loads(q.get('scumm-full-state-json'));a=json.loads(q.get('scumm-full-actors-json'))
                packet=compose_full_actors(code=code,catalog_bytes=encoded,state=state,actors=a)
                expect(packet['context']['ego_positioned'],True,'new ego placement marks positioned')
                q.set('scumm-restart',True);reset=json.loads(q.get('scumm-full-state-json'))
                expect(reset['vars'][0],1,'ego var reset')
            results.append({'case':'dynamic_ego_var','mask':mask,'passed':True})
    return results

def ego_writes(binary):
    # Wider values must never alias actor 1 or 2 through a low-word cast.
    prefixes=(('range',bytes.fromhex('26000102'),2,False),
              ('random',bytes.fromhex('160002'),2,True),
              ('negative',bytes.fromhex('1a00ffff'),-1,False),
              ('wide',bytes.fromhex('1a00ff7f5a00ff7f5a000300'),65537,False))
    result=[]
    for name,prefix,value,service in prefixes:
        code=prefix+bytes.fromhex('01010b1601020c1700')
        for mask in range(4):
            with tempfile.TemporaryDirectory(prefix='scumm-actor-ego-write-') as tmp:
                ctx=context_rows();ctx['ego_var']=0
                cat={'schema':'fdisbull-scumm-full-catalog-1','version':2,'dialect':'classic',
                     'code_sha256':sha256(code).hexdigest(),'code_size':len(code),'variable_count':128,
                     'cutscene_exit_key':-1,'game_hooks':'none','resources':[],'actor_context':ctx}
                path=Path(tmp)/'catalog.json';path.write_text(json.dumps(cat,sort_keys=True)+'\n');encoded=path.read_bytes()
                with QMP(binary,2,code,10,full_catalog=path) as q:
                    q.set('scumm-observation-mask',mask);q.run()
                    if service:
                        pending=json.loads(q.get('scumm-full-pending-json'))
                        expect(pending['pending'],True,'random ego pending')
                        q.set('scumm-full-random-reply',json.dumps({'id':pending['id'],'epoch':pending['epoch'],'value':2}))
                        q.run()
                    state=json.loads(q.get('scumm-full-state-json'));a=json.loads(q.get('scumm-full-actors-json'))
                    packet=compose_full_actors(code=code,catalog_bytes=encoded,state=state,actors=a)
                    expect((state['vars'][0],a['ego_var'],a['ego_var_value'],packet['context']['ego_positioned']),
                           (value,0,value,value==2),name+' full-width ego binding')
                    q.set('scumm-restart',True);expect(json.loads(q.get('scumm-full-state-json'))['vars'][0],1,name+' reset')
                result.append({'case':'ego_'+name,'mask':mask,'passed':True})
    return result

def main():
    p=argparse.ArgumentParser();p.add_argument('--qemu',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    args=p.parse_args();assert not args.output.resolve().is_relative_to(Path(__file__).resolve().parents[2])
    result=[];binary=sha256_file(args.qemu)
    for name,version,code,expected,ego_positioned,retired in CASES:
        baseline=None
        for mask in range(4):
            with tempfile.TemporaryDirectory(prefix='scumm-actor-') as tmp:
                path=Path(tmp)/'catalog.json';initial=[actor(i) for i in range(3)]
                initial[1].update(room=1,moving=4)
                context={'game':'other','maniac_v2_demo':False,'actor_count':3,'actors':initial,
                    'room_known':True,'current_room':2,'ego_known':True,'ego_actor':1,
                    'default_talk_color':0,'ego_positioned':False}
                cat={'schema':'fdisbull-scumm-full-catalog-1','version':version,'dialect':'classic',
                    'code_sha256':sha256(code).hexdigest(),'code_size':len(code),'variable_count':128,
                    'cutscene_exit_key':-1,'game_hooks':'none','resources':[],'actor_context':context}
                path.write_text(json.dumps(cat,sort_keys=True)+'\n');encoded=path.read_bytes()
                with QMP(args.qemu,version,code,10,full_catalog=path) as q:
                    q.set('scumm-observation-mask',mask);q.set('scumm-observation-capacity',4096)
                    initial_state=json.loads(q.get('scumm-full-state-json'))
                    graph=read_candidates(q,load_full_view(code,encoded,initial_state))
                    decoded=[n for n in graph['nodes'] if n['instruction']['opcode'] in (0x13,0x1e,0x01,0x11)]
                    assert decoded and all(n['instruction']['effect_domains']==(['actor','resource'] if n['instruction']['opcode']==0x11 or
                        (version in (1,2) and n['instruction']['opcode']==0x1e) else ['actor']) and n['instruction']['effect_access']=='write' and
                        n['instruction']['subject_operand']==0 for n in decoded)
                    for n in decoded:
                        if n['instruction']['opcode']==0x11:
                            expect(n['instruction']['effect_details'],[
                                {'domain':'actor','access':'write','condition':'actor_valid'},
                                {'domain':'resource','access':'read_write','condition':'costume_decode'}],
                                'native conditional actor/resource effects')
                        if version in (1,2) and n['instruction']['opcode']==0x1e:
                            expect(n['instruction']['effect_details'],[
                                {'domain':'actor','access':'write','condition':'actor_valid'},
                                {'domain':'resource','access':'read','condition':'geometry_adjust'}],
                                'native conditional actor/geometry effects')
                    assert len(graph['scene_candidates'])>=len(decoded)
                    actor_pcs={n['source']['pc'] for n in decoded}
                    assert all(c['effect_access']=='write' for c in graph['scene_candidates'] if c['anchor']['pc'] in actor_pcs)
                    q.run()
                    state=json.loads(q.get('scumm-full-state-json'));actors=json.loads(q.get('scumm-full-actors-json'))
                    expect((state['status'],state['pc'],state['retired']),(3,len(code),retired),name+' completion')
                    packet=compose_full_actors(code=code,catalog_bytes=encoded,state=state,actors=actors)
                    for field,value in expected.items():expect(packet['actors'][1][field],value,name+' '+field)
                    expect(packet['context']['ego_positioned'],ego_positioned,name+' ego positioned')
                    logical={'actors':packet['actors'],'context':packet['context']}
                    if baseline is None:baseline=logical
                    else:expect(logical,baseline,'actor state mask invariance')
                    bad=deepcopy(actors);bad['actors'][1]['x']+=1
                    try:compose_full_actors(code=code,catalog_bytes=encoded,state=state,actors=bad)
                    except SceneInputError:pass
                    else:raise AssertionError('altered actor snapshot accepted')
                    journal=compose_events3(bank=load_full_view(code,encoded,state),
                        journal=json.loads(q.get('scumm-events3-json')),scene=state)
                    if mask&2:
                        assert any(r['channel']==1 and r['change']['domain']=='actor' for r in journal['witnesses'])
                    q.set('scumm-restart',True);reset=json.loads(q.get('scumm-full-state-json'))
                    reset_actors=json.loads(q.get('scumm-full-actors-json'))
                    restored=compose_full_actors(code=code,catalog_bytes=encoded,state=reset,actors=reset_actors)
                    expect(restored['actors'],initial,'actor initial state restored')
                    expect(restored['context']['ego_positioned'],False,'ego reset')
                result.append({'case':name,'version':version,'mask':mask,'code_sha256':sha256(code).hexdigest(),'passed':True})
    result.extend(pending_and_child(args.qemu));result.extend(dynamic_ego(args.qemu));result.extend(ego_writes(args.qemu))
    rejections=negative_catalogs(args.qemu)
    expect(sha256_file(args.qemu),binary,'binary unchanged')
    with args.output.open('x') as f:json.dump({'schema':'fdisbull-scumm-full-actor-receipt-1',
       'binary_sha256':binary,'cases':result,'startup_rejections':rejections},f,indent=2);f.write('\n')

if __name__=='__main__':main()
