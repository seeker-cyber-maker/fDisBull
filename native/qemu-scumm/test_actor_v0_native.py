#!/usr/bin/env python3
"""Independent synthetic Classic-v0 animation fixture; guest owner executes."""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import tempfile
from actor_v0_composition import compose_actor_v0
from events3_composition import load_full_view,compose_events3
from full_actor_composition import compose_full_actors
from resource_context_composition import bind_resource_context
from scene_composition import read_candidates
from test_full_actor_native import context_rows
from test_native import QMP,expect,sha256_file

def extra(i):
    return {'id':i,'costume':{'needs_init':False,'anim_type':[0]*16,'anim_counter':0,'sound_counter':0,'sound_pos':0,
            'stopped':0,'current':[65535]*16,'start':[7]*16,'end':[65535]*16,'frame':[65535]*16,
            'command':1,'new_command':2,'repeat_new':[5]*8,'flipped':[False]*8},
            'walk':{'queue':[255]*16,'index':0,'history':[],'new_box_entered':False}}

def fixture(base,name):
    # Command 4 has 8 independently chosen limbs; 0xff preserves limb 1.
    raw=bytearray(2200);raw[:2]=(2200).to_bytes(2,'little');raw[7]=16;raw[57:65]=bytes((0x81,0xff,2,0x83,4,5,6,7));raw[25+253*8:25+255*8]=bytes(range(16))
    if name=='malformed':raw[0]=127
    (base/'costume.bin').write_bytes(raw)
    code={'animate':bytes.fromhex('110104fe00'),'noop':bytes.fromhex('110104fe00'),
          'stop':bytes.fromhex('1101ff0000'),'offroom':bytes.fromhex('1101050300'),
          'variable_wide':bytes.fromhex('1a28ff5a28fe5101280100'),
          'missing_room':bytes.fromhex('1101040100'),'special_no_context':bytes.fromhex('1101fd0100'),
          'special_no_context_fe':bytes.fromhex('1101fe0100'),'malformed':bytes.fromhex('1101040100'),
          'walk_script':bytes.fromhex('1101ff0100'),'zero_costume':bytes.fromhex('110104fe00'),
          'alias_253':bytes.fromhex('1a28fd5101280100'),'alias_254':bytes.fromhex('1a28fe5101280100'),
          'alias_255':bytes.fromhex('1a28ff5101280100'),'alias_509':bytes.fromhex('1a28ff5a28fe5101280100'),
          'alias_510':bytes.fromhex('1a28ff5a28ff5101280100'),'alias_511':bytes.fromhex('1a28ff5a28ff5a28015101280100')}[name]
    ctx=context_rows();ctx['actors'][1].update(room=1 if name=='offroom' else 2,costume=5,facing=270,moving=4,anim_repeat=3)
    ctx['v0_state']=[extra(i) for i in range(3)]
    ctx['animation']=[{'id':i,'stand_frame':0,'walk_script':256 if name=='walk_script' and i==1 else 0} for i in range(3)]
    if name in ('missing_room','special_no_context','special_no_context_fe'):ctx['room_known']=False
    if name=='zero_costume':ctx['actors'][1]['costume']=0
    if name=='noop':ctx['v0_state'][1]['costume']['command']=4
    tables={k:{'count':6 if k=='costume' else 0,'bounds_known':True,'entries_complete':False,'rows':[]} for k in ('costume','room','script','sound')}
    tables['costume']['rows']=[{'id':5,'backing':'available','size':len(raw),'sha256':sha256(raw).hexdigest(),
        'path':'costume.bin','initial_resident':False,'initial_locked':True}]
    catalog={'schema':'fdisbull-scumm-full-catalog-1','version':0,'dialect':'classic','code_sha256':sha256(code).hexdigest(),
      'code_size':len(code),'variable_count':128,'cutscene_exit_key':-1,'game_hooks':'none','resources':[],
      'actor_context':ctx,'resource_context':{'schema':'fdisbull-scumm-full-resources-1','game':'other','tables':tables,'script_aliases':[]}}
    if name in ('special_no_context','special_no_context_fe'):del catalog['resource_context']
    path=base/'catalog.json';path.write_text(json.dumps(catalog,sort_keys=True)+'\n');return code,path,bytes(raw)

def capture(q,code,path):
    data=path.read_bytes();state=json.loads(q.get('scumm-full-state-json'));bank=load_full_view(code,data,state)
    if 'resource_context' in json.loads(data):
        bank,resources=bind_resource_context(catalog_bytes=data,state=state,bank=bank,wrapper=json.loads(q.get('scumm-full-resource-context-json')))
    else:resources={'resources':[]}
    actor=compose_full_actors(code=code,catalog_bytes=data,state=state,actors=json.loads(q.get('scumm-full-actors-json')))
    v0=compose_actor_v0(catalog_bytes=data,state=state,v0=json.loads(q.get('scumm-full-actor-v0-json')),bank=bank,actor_snapshot=actor)
    journal=compose_events3(bank=bank,journal=json.loads(q.get('scumm-events3-json')),scene=state)
    return state,bank,{'actor':actor['actors'][1],'v0':v0['actors'][1], 'resources':resources['resources'],'journal':journal}

def main():
    p=argparse.ArgumentParser();p.add_argument('--qemu',type=Path,required=True);p.add_argument('--output',type=Path,required=True);args=p.parse_args()
    assert not args.output.resolve().is_relative_to(Path(__file__).resolve().parents[2]);binary=sha256_file(args.qemu);results=[]
    for name in ('animate','noop','stop','offroom','variable_wide','missing_room','special_no_context','special_no_context_fe','malformed','walk_script','zero_costume','alias_253','alias_254','alias_255','alias_509','alias_510','alias_511'):
        baseline=None
        for mask in range(4):
            with tempfile.TemporaryDirectory(prefix='scumm-v0-actor-') as tmp:
                code,path,_=fixture(Path(tmp),name)
                with QMP(args.qemu,0,code,20,full_catalog=path) as q:
                    q.set('scumm-observation-mask',mask);q.set('scumm-observation-capacity',4096)
                    initial,bank,before=capture(q,code,path);graph=read_candidates(q,bank)
                    node=next(n['instruction'] for n in graph['nodes'] if n['instruction']['opcode'] in (0x11,0x51))
                    expect(node['effect_domains'],['actor','resource'],'CPU static effect domains')
                    expect(next(d['condition'] for d in node['effect_details'] if d['domain']=='resource'),'costume_decode','conditional asset effect')
                    q.run();state,bank,after=capture(q,code,path)
                    expected_retired=0 if name in ('missing_room','walk_script','malformed') else 5 if name=='alias_511' else 4 if name in ('variable_wide','alias_509','alias_510') else 3 if name in ('alias_253','alias_254','alias_255') else 2
                    expected_status=6 if name in ('missing_room','walk_script') else 5 if name=='malformed' else 3
                    expect((state['status'],state['pc'],state['retired'],state['fault']),
                           (expected_status,0 if expected_status!=3 else len(code),expected_retired,8 if name=='malformed' else 0),name+' exact terminal')
                    expect(after['journal']['observation']['exhausted'],False,'observer payload accepted')
                    expect(after['journal']['observation']['dropped'],[0,0],'no observation loss')
                    disasm=[r for r in after['journal']['witnesses'] if r['channel']==0]
                    expect(len(disasm),expected_retired if mask&1 else 0,'DISASM retirement count')
                    a=after['actor'];c=after['v0']['costume'];resource=after['resources'][0] if after['resources'] else None
                    if name in ('animate','noop','stop'):
                        expect((a['anim_repeat'],a['facing'],resource['resident']),(-1 if name=='stop' else -2,270,1),name+' actor/load')
                        if name=='stop':expect(a['moving'],2,'v0 stop moving')
                        if name!='noop':
                            repeat=-1 if name=='stop' else -2
                            expect((c['command'],c['frame'][:8],c['start'][:8],c['flipped'],c['repeat_new']),
                                   (4,[1,65535,2,3,4,5,6,7],[65535,7,7,65535,7,7,7,7],
                                    [True,False,False,True,False,False,False,False],
                                    [repeat,5,repeat,repeat,repeat,repeat,repeat,repeat]),name+' all limb effects')
                        else:expect(c['frame'],before['v0']['costume']['frame'],'same-command no mutation')
                    elif name=='offroom':expect((a['anim_repeat'],a['facing'],resource['resident']),(3,90,0),'offroom command')
                    elif name in ('missing_room','walk_script'):
                        expect((state['pc'],state['retired'],a['anim_repeat'],resource['resident']),(0,0,3,0),'dependency nonretiring')
                    elif name=='malformed':
                        expect((state['fault'],state['pc'],state['retired'],a['anim_repeat'],resource['resident']),(8,0,0,3,0),'malformed asset faults atomically')
                    elif name in ('special_no_context','special_no_context_fe','alias_253','alias_254'):
                        expect((a['anim_repeat'],resource['resident'] if resource else None),(1,None if name in ('special_no_context','special_no_context_fe') else 0),'special command skips resource')
                        expect(a['speaking'],128 if name in ('alias_254','special_no_context_fe') else 0,'special speaking')
                    elif name=='alias_255':expect((a['anim_repeat'],a['moving'],resource['resident']),(-1,2,1),'variable FF stop')
                    elif name=='zero_costume':expect((a['anim_repeat'],resource['resident']),(-2,0),'costume0 skips load')
                    else:
                        expected=511 if name=='alias_511' else 510 if name=='alias_510' else 509
                        expect((a['anim_repeat'],a['moving'],resource['resident'],c['new_command']),(1,4,1,expected&255),'wide value is not special')
                    if expected_status!=3:expect({k:after[k] for k in ('actor','v0','resources')},{k:before[k] for k in ('actor','v0','resources')},'failure atomicity')
                    scene_rows=[r for r in after['journal']['witnesses'] if r['channel']==1]
                    if not mask&2:expect(scene_rows,[],'no scene history when disabled')
                    rows=[r for r in scene_rows if r['change']['domain']=='actor']
                    if mask&2 and name=='stop':
                        repeat=[(r['change']['before'],r['change']['after']) for r in rows if r['change']['field']==17]
                        expect(repeat,[(3,0),(0,-1)],'both source-ordered repeat writes')
                    snap=deepcopy({k:after[k] for k in ('actor','v0','resources')})
                    if baseline is None:baseline=snap
                    else:expect(snap,baseline,name+' mask invariance')
                    witnesses=deepcopy(after['journal']['witnesses'])
                    for reset_kind in ('software','system'):
                        if reset_kind=='software':q.set('scumm-restart',True)
                        else:q.reset()
                        _,_,reset=capture(q,code,path)
                        expect({k:reset[k] for k in ('actor','v0','resources')},{k:before[k] for k in ('actor','v0','resources')},name+' '+reset_kind+' reset')
                        if reset_kind=='software':q.run()
            results.append({'case':name,'mask':mask,'version':0,'dialect':'classic','code_hex':code.hex(),
                            'code_sha256':sha256(code).hexdigest(),'outcome':'executed' if expected_status==3 else 'fault' if expected_status==5 else 'dependency',
                            'status':expected_status,'retired':expected_retired,'witnesses':witnesses,'passed':True})
    expect(sha256_file(args.qemu),binary,'binary unchanged')
    with args.output.open('x') as out:json.dump({'schema':'fdisbull-v0-actor-native-1','binary_sha256':binary,'cases':results},out,indent=2);out.write('\n')
if __name__=='__main__':main()
