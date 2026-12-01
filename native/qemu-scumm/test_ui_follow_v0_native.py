#!/usr/bin/env python3
"""Bounded v0 room-zero camera/UI tests; sole guest owner executes."""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import tempfile
from camera_composition import compose_camera
from ui_composition import compose_ui
from full_actor_composition import compose_full_actors
from events3_composition import load_full_view,compose_events3
from test_full_actor_native import context_rows
from test_native import QMP,expect,sha256_file
from scene_composition import read_candidates

def create(base,name):
    prefix=bytes.fromhex('1a0101') if name=='follow_variable' else b''
    code=prefix+(bytes.fromhex('d201') if name=='follow_variable' else bytes.fromhex('1230') if name=='frame' else bytes.fromhex('5201'))+bytes.fromhex('1000')
    actors=context_rows();actors.update(current_room=0,ego_actor=1);actors['actors'][1].update(room=0,x=25,need_redraw=False);actors['actors'][2].update(room=0,need_redraw=False)
    cam={'current_x':200,'destination_x':200,'screen_start_strip':5,'left_trigger':10,'right_trigger':30,'mode':1,'follow_actor':0,'moving_to_actor':1,'screen_width':320,'room_width':640,'strip_count':40,'room_id':0,'room_generation':0,'room_known':True,'trigger_known':True,'strip_known':True,'strip_count_known':True,'snap_scroll':False}
    ui={'classic_hidden_profile':True,'background_needs_redraw':False,'strip_count':80,'screen_start_strip':5,'screen_end_strip':44,'object_draw_queue_count':0,'object_redraw_count':0,'object_strip_redraw_count':0,'mouse_over_box':3,'dirty_strips':[0]*80}
    cat={'schema':'fdisbull-scumm-full-catalog-1','version':0,'dialect':'classic','code_sha256':sha256(code).hexdigest(),'code_size':len(code),'variable_count':3,'cutscene_exit_key':-1,'game_hooks':'none','resources':[],'actor_context':actors,'camera_context':cam,'ui_context':ui}
    path=base/'catalog.json';path.write_text(json.dumps(cat,sort_keys=True)+'\n');return path,code,len(prefix)

def capture(q,path,code):
    data=path.read_bytes();state=json.loads(q.get('scumm-full-state-json'));bank=load_full_view(code,data,state);runtime=json.loads(q.get('scumm-runtime-json'))
    camera=json.loads(q.get('scumm-full-camera-json'));compose_camera(catalog_bytes=data,state=state,camera=camera,bank=bank,runtime=runtime)
    ui=compose_ui(catalog_bytes=data,state=state,ui=json.loads(q.get('scumm-full-ui-json')),camera=camera,runtime=runtime,bank=bank)['ui']
    actors=compose_full_actors(code=code,catalog_bytes=data,state=state,actors=json.loads(q.get('scumm-full-actors-json')))['actors']
    journal=compose_events3(bank=bank,journal=json.loads(q.get('scumm-events3-json')),scene=state)
    return state,bank,camera,ui,actors,journal,runtime

def logical(state,camera,ui,actors):
    return {'vars':deepcopy(state['vars']),'camera':{k:camera[k] for k in ('current_x','destination_x','screen_start_strip','mode','follow_actor','moving_to_actor')},
      'ui':{k:deepcopy(ui[k]) for k in ('mouse_over_box','screen_start_strip','screen_end_strip','dirty_strips')},'actors':deepcopy(actors)}

def main():
    p=argparse.ArgumentParser();p.add_argument('--qemu',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args()
    assert not a.output.resolve().is_relative_to(Path(__file__).resolve().parents[2]);binary=sha256_file(a.qemu);results=[]
    for name in ('follow_direct','follow_variable','frame'):
     baseline=None
     for mask in range(4):
      with tempfile.TemporaryDirectory(prefix='scumm-v0-follow-') as tmp:
       path,code,pc=create(Path(tmp),name)
       with QMP(a.qemu,0,code,30,full_catalog=path) as q:
        q.set('scumm-observation-mask',mask);q.set('scumm-observation-capacity',4096)
        before,bank,c0,u0,a0,_,runtime=capture(q,path,code);expect(runtime['control']['user_state']&0x60,0,'live hidden UI')
        graph=read_candidates(q,bank);node=next(n['instruction'] for n in graph['nodes'] if n['source']['pc']==pc)
        expect(node['opcode'],0xd2 if name=='follow_variable' else 0x12 if name=='frame' else 0x52,'exact v0 opcode')
        q.run();state,bank,camera,ui,actors,journal,_=capture(q,path,code)
        expect((state['status'],state['fault'],state['retired'],state['pc']),(4,0,3 if name=='follow_variable' else 2,len(code)-1),'v0 paused after yield')
        if name!='frame':
         expect((camera['mode'],camera['follow_actor'],ui['mouse_over_box'],actors[1]['need_redraw'],actors[2]['need_redraw']),(2,1,-1,True,True),'v0 room0 hidden follow')
         expect(len(state['vars']),3,'v0 hidden path requires no VAR26')
        else:
         epoch=camera['camera_epoch'];q.set('scumm-full-camera-frame',json.dumps({'epoch':epoch,'id':1}))
         state,bank,camera,ui,actors,journal,_=capture(q,path,code)
         expect((state['vars'][2],camera['current_x'],camera['screen_start_strip'],ui['screen_start_strip'],ui['screen_end_strip']),(25,200,5,5,44),'v0 room0 frame only synchronizes pre-move position')
         frame_rows=[r for r in journal['witnesses'] if r['phase']==5]
         if mask&2:
          expect([(r['change']['domain'],r['change']['field']) for r in frame_rows],[('camera',10)],'v0 room0 frame sync has no movement')
          expect(all(r['camera_frame']=={'epoch':epoch,'id':1} and r['channel']==1 and 'opcode' not in r for r in frame_rows),True,'v0 nonretiring input witness')
         else:expect(frame_rows,[],'scene-disabled v0 frame')
         before_bad=logical(state,camera,ui,actors)
         for bad in ({'epoch':epoch,'id':1},{'epoch':epoch-1,'id':2},{'epoch':epoch,'id':True}):
          q.set('scumm-full-camera-frame',json.dumps(bad),error=True)
          rejected,_,rc,ru,ra,_,_=capture(q,path,code)
          expect((logical(rejected,rc,ru,ra),rejected['last_camera_frame_id']),(before_bad,1),'invalid v0 frame is atomic')
        disasm=[r for r in journal['witnesses'] if r['channel']==0];expect(len(disasm),state['retired'] if mask&1 else 0,'v0 retirement history')
        if mask&1:expect(next(r['opcode'] for r in disasm if r['pc']==pc),node['opcode'],'executed exact v0 alias')
        current=logical(state,camera,ui,actors)
        if baseline is None:baseline=deepcopy(current)
        else:expect(current,baseline,'v0 mask invariant')
        witnesses=deepcopy(journal['witnesses'])
        for reset in ('software','system'):
         if reset=='software':q.set('scumm-restart',True)
         else:q.reset()
         s,_,c,u,aa,_,_=capture(q,path,code);expect(logical(s,c,u,aa),logical(before,c0,u0,a0),reset+' v0 initial state')
         q.run()
         if name=='frame':
          resumed,_,c,u,aa,_,_=capture(q,path,code);next_id=resumed['last_camera_frame_id']+1
          expect(c['camera_epoch']>epoch,True,reset+' advances camera epoch')
          q.set('scumm-full-camera-frame',json.dumps({'epoch':c['camera_epoch'],'id':next_id}))
          replay,_,c,u,aa,_,_=capture(q,path,code)
          expect((replay['last_camera_frame_id'],replay['vars'][2],c['current_x'],u['screen_start_strip']),(next_id,25,200,5),reset+' v0 frame replay')
          epoch=c['camera_epoch']
        results.append({'case':name,'version':0,'dialect':'classic','mask':mask,'code_hex':code.hex(),'code_sha256':sha256(code).hexdigest(),'outcome':'executed','status':state['status'],'retired':state['retired'],'witnesses':witnesses,'passed':True})
    expect(sha256_file(a.qemu),binary,'binary unchanged')
    with a.output.open('x') as f:json.dump({'schema':'fdisbull-ui-follow-v0-native-1','binary_sha256':binary,'qualification':'authored room0 model; no nonzero room geometry or rendering claim','cases':results},f,indent=2);f.write('\n')
if __name__=='__main__':main()
