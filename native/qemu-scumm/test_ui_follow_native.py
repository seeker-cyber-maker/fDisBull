#!/usr/bin/env python3
"""Authored hidden UI / camera follow and explicit frame-input tests.
The guest owner executes this driver; no pixels or playback are claimed.
"""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import tempfile
from camera_composition import compose_camera
from ui_composition import compose_ui
from test_actor_geometry_native import catalog as geometry_catalog,room_bytes,capture as geometry_capture
from test_native import QMP,expect,sha256_file
from scene_composition import read_candidates

def move(i,v):return bytes((0x1a,i))+int(v&65535).to_bytes(2,'little')
def setup(base,version,name):
    init=move(23,160)+move(24,480)+(b'' if name=='missing_var26' else move(26,9))
    if name=='follow_variable':init+=move(40,1)
    is_frame=name.startswith('frame')
    instruction=move(50,1) if name=='frame_substep' else (bytes.fromhex('1264') if name=='frame_clamp' else bytes.fromhex('121a') if name=='frame_align' else bytes.fromhex('1230')) if is_frame else bytes.fromhex('52ff') if name in ('invalid_actor','invalid_actor_missing_ui') else bytes.fromhex('d228') if name=='follow_variable' else bytes.fromhex('5200') if name=='follow_actor0' else bytes.fromhex('5201')
    code=init+instruction+bytes.fromhex('8000')
    raw=bytearray(room_bytes(empty=True));raw[4:6]=(640).to_bytes(2,'little')
    path=geometry_catalog(base,version,code,bytes(raw));cat=json.loads(path.read_bytes())
    cat['actor_context']['actors'][1].update(room=3 if name in ('cross_room','cross_room_missing_ui') else 4,x=50 if name=='follow_outside' else 25,need_redraw=False)
    cat['actor_context']['actors'][2].update(room=4,x=10,need_redraw=False)
    if name=='follow_actor0':cat['actor_context']['actors'][0].update(room=4,x=25,need_redraw=False)
    cat['camera_context']={'current_x':200,'destination_x':200,'screen_start_strip':5,'left_trigger':10,'right_trigger':30,
      'mode':1,'follow_actor':0,'moving_to_actor':1,'screen_width':320,'room_width':640,'strip_count':40,'room_id':4,
      'room_generation':2,'room_known':True,'trigger_known':True,'strip_known':True,'strip_count_known':True,'snap_scroll':False}
    if name=='follow_same':cat['camera_context']['follow_actor']=1
    if name=='frame_snap':cat['camera_context']['snap_scroll']=True
    if name in ('frame_align','frame_substep'):cat['camera_context']['current_x']=201
    if name=='frame_substep':cat['camera_context'].update(destination_x=205,moving_to_actor=0)
    if name=='missing_var26':cat['variable_count']=25
    if name not in ('missing_ui','invalid_actor_missing_ui','cross_room_missing_ui'):cat['ui_context']={'classic_hidden_profile':True,'background_needs_redraw':False,'strip_count':80,
      'screen_start_strip':5,'screen_end_strip':44,'object_draw_queue_count':0,'object_redraw_count':0,
      'object_strip_redraw_count':0,'mouse_over_box':3,'dirty_strips':[0]*80}
    path.write_text(json.dumps(cat,sort_keys=True)+'\n');return path,code,len(init)

def capture(q,path,code):
    state,bank,packet=geometry_capture(q,code,path);data=path.read_bytes();runtime=json.loads(q.get('scumm-runtime-json'))
    camera=json.loads(q.get('scumm-full-camera-json'));compose_camera(catalog_bytes=data,state=state,camera=camera,bank=bank,runtime=runtime)
    ui=None
    if 'ui_context' in json.loads(data):
        ui=compose_ui(catalog_bytes=data,state=state,ui=json.loads(q.get('scumm-full-ui-json')),camera=camera,runtime=runtime,bank=bank)['ui']
    return state,bank,packet,camera,ui,runtime

def projection(state,packet,camera,ui):
    return {'vars':deepcopy(state['vars']),'actors':deepcopy(packet['actors']),
            'camera':{k:camera[k] for k in ('current_x','destination_x','screen_start_strip','mode','follow_actor','moving_to_actor')},
            'ui':None if ui is None else {k:deepcopy(ui[k]) for k in ('mouse_over_box','screen_start_strip','screen_end_strip','dirty_strips','background_needs_redraw')}}

def main():
    p=argparse.ArgumentParser();p.add_argument('--qemu',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args()
    assert not a.output.resolve().is_relative_to(Path(__file__).resolve().parents[2]);binary=sha256_file(a.qemu);results=[]
    for version in (1,2):
     for name in ('follow','follow_same','follow_actor0','follow_outside','follow_variable','cross_room','invalid_actor','missing_ui','cross_room_missing_ui','invalid_actor_missing_ui','missing_var26','frame','frame_snap','frame_clamp','frame_align','frame_substep'):
      baseline=None
      for mask in range(4):
       with tempfile.TemporaryDirectory(prefix='scumm-ui-follow-') as tmp:
        path,code,pc=setup(Path(tmp),version,name)
        with QMP(a.qemu,version,code,30,full_catalog=path) as q:
         q.set('scumm-observation-mask',mask);q.set('scumm-observation-capacity',4096)
         before,bank,initial,c0,u0,runtime=capture(q,path,code)
         expect(runtime['control']['user_state']&0x60,0,'inventory and sentence live UI hidden')
         graph=read_candidates(q,bank);node=next(n['instruction'] for n in graph['nodes'] if n['source']['pc']==pc)
         if not name.startswith('frame'):
          expect(node['effect_domains'],['camera','actor','ui','resource'],'follow CPU effect domains')
          expect(node['effect_details'],[{'domain':'camera','access':'write','condition':'actor_valid'},
            {'domain':'actor','access':'read','condition':'actor_valid','target_operand':0},
            {'domain':'actor','access':'write','condition':'same_room_redraw','target_operand':None},
            {'domain':'ui','access':'write','condition':'inventory_script_ex'},
            {'domain':'resource','access':'read','condition':'room_geometry'}],'CPU conditional follow effects')
         q.run();state,bank,packet,camera,ui,_=capture(q,path,code);negative=name in ('cross_room','missing_ui','missing_var26','invalid_actor','cross_room_missing_ui','invalid_actor_missing_ui');is_frame=name.startswith('frame')
         prefix=pc//4
         expect((state['status'],state['fault'],state['pc'],state['retired']),(5,6,pc,prefix) if name in ('invalid_actor','invalid_actor_missing_ui') else (6,0,pc,prefix) if negative else (4,0,len(code)-1,prefix+2),'follow/frame script boundary')
         if negative:
          if name not in ('invalid_actor','invalid_actor_missing_ui'):expect(state['blocked_reason'],'camera_room_transition_required' if name in ('cross_room','cross_room_missing_ui') else 'camera_ui_required' if name=='missing_var26' else 'camera_context_required','follow dependency')
          if name=='missing_var26':expect(state['pending_camera_needs'],4,'VAR26 required before hidden sentence return')
          if name in ('cross_room','cross_room_missing_ui'):expect((state['camera_target_room'],state['pending_camera_needs']),(3,4),'exact cross-room dependency')
          expect((logical_camera(camera),ui['mouse_over_box'] if ui else None),(logical_camera(c0),u0['mouse_over_box'] if u0 else None),'failed follow atomic')
          expect((packet['actors'],packet['resources']),(initial['actors'],initial['resources']),'failed follow preserves actors and resources')
         elif not is_frame:
          expect((camera['mode'],camera['follow_actor'],camera['moving_to_actor'],ui['mouse_over_box'],state['vars'][26]),(2,0 if name=='follow_actor0' else 1,0,-1,9),'hidden UI follow state')
          if name=='follow_variable' and mask&1:
           witness=next(r for r in packet['journal']['witnesses'] if r['channel']==0 and r['pc']==pc)
           expect((witness['opcode'],witness['resolved_signed'][0]),(0xd2,1),'variable follow source and full resolved value')
          expect((packet['actors'][1]['need_redraw'],packet['actors'][2]['need_redraw']),(True,True),'same-room actors marked redraw')
          if name=='follow_actor0':expect(packet['actors'][0]['need_redraw'],False,'actor zero excluded from redraw loop')
          expect((camera['current_x'],camera['destination_x']),(400,400) if name=='follow_outside' else (200,200),'trigger-dependent follow positioning')
          if mask&2:
           effects=[r['change'] for r in packet['journal']['witnesses'] if r['channel']==1 and r['pc']==pc]
           ordered=[(e['domain'],e['field'],e['subject']) for e in effects]
           start=[('camera',4,0)]+([] if name in ('follow_same','follow_actor0') else [('camera',5,0)])
           if name=='follow_outside':start += [('camera',1,0),('camera',2,0)]
           expect(ordered,start+[('actor',15,1),('actor',15,2),('ui',1,0),('ui',4,0),('camera',6,0),('camera',7,0)],'source-ordered follow, redraw and hidden UI')
           hover=next(e for e in effects if e['domain']=='ui' and e['field']==1)
           expect((hover['before'],hover['after']),(3,-1),'hidden inventory clears hover')
         else:
          expected_before=(201,205,0) if name=='frame_substep' else (201,208,0) if name=='frame_align' else (200,800 if name=='frame_clamp' else 384,0)
          expect((camera['current_x'],camera['destination_x'],state['vars'][2]),expected_before,'pan before frame')
          epoch=camera['camera_epoch'];frame={'epoch':epoch,'id':1}
          q.set('scumm-full-camera-frame',json.dumps(frame));state,bank,packet,camera,ui,_=capture(q,path,code)
          x,start=(384,28) if name=='frame_snap' else (200,5) if name=='frame_substep' else (208,6)
          expect((state['pc'],state['retired'],state['vars'][2],camera['current_x'],camera['screen_start_strip'],ui['screen_start_strip'],ui['screen_end_strip']),(len(code)-1,5,25,x,start,start,start+39),'frame commits pre-move VAR2 and viewport')
          if name=='frame_clamp':expect(camera['destination_x'],480,'frame clamps destination')
          snapshot=projection(state,packet,camera,ui)
          for bad in (frame,{'epoch':epoch-1,'id':2},{'epoch':epoch,'id':True},{'epoch':epoch,'id':2,'extra':0}):
           q.set('scumm-full-camera-frame',json.dumps(bad),error=True)
           s,_,p2,c2,u2,_=capture(q,path,code);expect(projection(s,p2,c2,u2),snapshot,'rejected frame is atomic')
           expect(s['last_camera_frame_id'],1,'rejected input does not consume ID')
          events=packet['journal']['witnesses'];frame_rows=[r for r in events if r['phase']==5]
          if mask&2:
           expect(bool(frame_rows),True,'frame SCENE rows')
           expect(all(r['channel']==1 and r['camera_frame']==frame and not any(k in r for k in ('opcode','bytes','decoded')) for r in frame_rows),True,'source-bound nonretiring input')
           change=[(r['change']['domain'],r['change']['field']) for r in frame_rows]
           expect(('camera',10) in change,True,'pre-move position variable effect')
           if name!='frame_substep':expect(('ui',2) in change and ('ui',3) in change,True,'viewport effects')
           if name in ('frame_align','frame_substep'):
            cur=[(r['change']['before'],r['change']['after']) for r in frame_rows if r['change']['domain']=='camera' and r['change']['field']==1]
            expect(cur,[(201,200),(200,208),(208,200)] if name=='frame_substep' else [(201,200),(200,208)],'ordered alignment and independent steps')
          else:expect(frame_rows,[],'disabled scene has no frame history')
         current=projection(state,packet,camera,ui)
         if baseline is None:baseline=deepcopy(current)
         else:expect(current,baseline,'mask invariant live state')
         witnesses=deepcopy(packet['journal']['witnesses'])
         for reset in ('software','system'):
          if reset=='software':q.set('scumm-restart',True)
          else:q.reset()
          s,_,p2,c2,u2,_=capture(q,path,code);expect(projection(s,p2,c2,u2),projection(before,initial,c0,u0),reset+' restores initial state')
          expect(c2['camera_epoch']>c0['camera_epoch'],True,reset+' advances epoch')
          q.run()
          if is_frame:
           rs,_,_,rc,_,_=capture(q,path,code);next_id=rs['last_camera_frame_id']+1
           q.set('scumm-full-camera-frame',json.dumps({'epoch':rc['camera_epoch'],'id':next_id}))
           fs,_,_,fc,fu,_=capture(q,path,code)
           expect((fs['last_camera_frame_id'],fs['vars'][2],fc['current_x'],fu['screen_start_strip']),(next_id,25,x,start),reset+' frame replay')
         results.append({'case':name,'version':version,'dialect':'classic','mask':mask,'code_hex':code.hex(),'code_sha256':sha256(code).hexdigest(),'outcome':'fault' if name=='invalid_actor' else 'dependency' if negative else 'executed','status':state['status'],'retired':state['retired'],'witnesses':witnesses,'passed':True})
    expect(sha256_file(a.qemu),binary,'binary unchanged')
    with a.output.open('x') as f:json.dump({'schema':'fdisbull-ui-follow-native-1','binary_sha256':binary,'cases':results},f,indent=2);f.write('\n')

def logical_camera(c):return {k:c[k] for k in ('current_x','destination_x','screen_start_strip','mode','follow_actor','moving_to_actor')}
if __name__=='__main__':main()
