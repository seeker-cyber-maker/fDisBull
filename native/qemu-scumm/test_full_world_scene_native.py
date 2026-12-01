#!/usr/bin/env python3
"""Authored CPU-driven object/actor/audio scene; guest owner executes."""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import tempfile
from audio_composition import compose_audio
from camera_composition import compose_camera
from full_actor_composition import compose_full_actors
from processor_scene import SceneInputError
from scene_composition import read_candidates
from test_full_actor_native import context_rows
from test_object_query_native import setup
from test_object_preposition_native import capture as object_capture
from test_native import QMP,expect,sha256_file

def create(base,class_mask):
    path,_,_,_=setup(base,'class_true',0x1d);cat=json.loads(path.read_bytes())
    code=bytes.fromhex('0b010003 1d0100')+bytes([class_mask])+bytes.fromhex('0b00 13010505 1c07 1230 180800 13010905 1c08 1250 00')
    cat['code_sha256']=sha256(code).hexdigest();cat['code_size']=len(code)
    cat['actor_context']=context_rows();cat['actor_context']['current_room']=2;cat['actor_context']['actors'][1]['room']=2
    cat['camera_context']={'current_x':200,'destination_x':200,'screen_start_strip':0,'left_trigger':10,'right_trigger':30,
      'mode':1,'follow_actor':0,'moving_to_actor':1,'screen_width':320,'room_width':0,'strip_count':0,
      'room_id':2,'room_generation':0,'room_known':False,'trigger_known':False,'strip_known':False,'strip_count_known':False,'snap_scroll':False}
    row={'sound':0,'offset':0,'channel':0,'flags':0,'freq':0,'pan':0,'volume':0}
    cat['audio_context']={'queue_pos':0,'last_sound':0,'cd_sound':0,'music_timer':0,'replacement_start':0,'external_uncertain':False,'queue':[deepcopy(row) for _ in range(10)]}
    path.write_text(json.dumps(cat,sort_keys=True)+'\n');return path,code

def capture(q,path,code):
    state,bank,obj=object_capture(q,path,code);data=path.read_bytes()
    actors=compose_full_actors(code=code,catalog_bytes=data,state=state,actors=json.loads(q.get('scumm-full-actors-json')))
    audio=compose_audio(catalog_bytes=data,state=state,audio=json.loads(q.get('scumm-full-audio-json')),bank=bank)
    camera=compose_camera(catalog_bytes=data,state=state,camera=json.loads(q.get('scumm-full-camera-json')),bank=bank,runtime=json.loads(q.get('scumm-runtime-json')))
    return state,bank,{'object':obj,'actors':actors,'audio':audio['audio'],'camera':camera['camera']}

def logical(packet):
    row=next(r for r in packet['object']['context']['rows'] if r['copy_kind']==0 and r['slot']==2)
    actor=packet['actors']['actors'][1];audio=packet['audio']
    return {'object_byte':row['preposition_byte'],'actor_room':actor['room'],'actor_talk':actor['talk_color'],
            'camera_current':packet['camera']['current_x'],'camera_destination':packet['camera']['destination_x'],'camera_mode':packet['camera']['mode'],
            'queue_pos':audio['queue_pos'],'queued_sound':audio['queue'][0]['sound'],
            'resources':packet['object']['resources']}

def main():
    p=argparse.ArgumentParser();p.add_argument('--qemu',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args()
    assert not a.output.resolve().is_relative_to(Path(__file__).resolve().parents[2]);binary=sha256_file(a.qemu);results=[]
    for class_mask in (1,4):
      baseline=None
      for mask in range(4):
       with tempfile.TemporaryDirectory(prefix='scumm-combined-scene-') as tmp:
        path,code=create(Path(tmp),class_mask)
        with QMP(a.qemu,2,code,40,full_catalog=path) as q:
         q.set('scumm-observation-mask',mask);q.set('scumm-observation-capacity',4096)
         before,bank,initial=capture(q,path,code);graph=read_candidates(q,bank)
         expect(before['retired'],0,'static parsing does not execute')
         branch=next(n['instruction'] for n in graph['nodes'] if n['source']['pc']==4)
         expect({e['pc'] for e in branch['successors'] if e['kind'] in ('true','false')},{10,21},'both CPU branch potentials')
         expect(graph['qualification']['reachability_proven'],False,'static reachability remains unproven')
         domains={(n['source']['pc'],d) for n in graph['nodes'] for d in n['instruction']['effect_domains']}
         expect({(0,'object'),(4,'object'),(10,'actor'),(14,'audio'),(16,'camera'),(21,'actor'),(25,'audio'),(27,'camera')} <= domains,True,'CPU scene potentials include both paths')
         q.run();state,bank,after=capture(q,path,code);actual=logical(after)
         expect((state['status'],state['fault'],state['pc'],state['retired']),(3,0,len(code),7 if class_mask==1 else 6),'selected path terminal')
         expect((actual['object_byte'],actual['actor_room'],actual['actor_talk'],actual['queue_pos'],actual['queued_sound'],actual['camera_current'],actual['camera_destination'],actual['camera_mode']),(0x72,2,5 if class_mask==1 else 9,1,7 if class_mask==1 else 8,200,384 if class_mask==1 else 640,3),'composed live scene')
         rows=after['object']['journal']['witnesses'];disasm=[r for r in rows if r['channel']==0]
         expect(len(disasm),state['retired'] if mask&1 else 0,'selected retirement history')
         if mask&1:
          pcs={r['pc'] for r in disasm};expect((10 in pcs,21 in pcs,16 in pcs,27 in pcs),(class_mask==1,class_mask!=1,class_mask==1,class_mask!=1),'unselected actor/camera arm not observed')
         bad_camera=json.loads(q.get('scumm-full-camera-json'));bad_camera['destination_x']+=1
         try:compose_camera(catalog_bytes=path.read_bytes(),state=state,camera=bad_camera,bank=bank)
         except SceneInputError:pass
         else:raise AssertionError('tampered camera snapshot accepted')
         bad_actor=json.loads(q.get('scumm-full-actors-json'));bad_actor['actors'][1]['x']+=1
         try:compose_full_actors(code=code,catalog_bytes=path.read_bytes(),state=state,actors=bad_actor)
         except SceneInputError:pass
         else:raise AssertionError('tampered actor snapshot accepted')
         stale=json.loads(q.get('scumm-full-audio-json'));stale['retired']+=1
         try:compose_audio(catalog_bytes=path.read_bytes(),state=state,audio=stale,bank=bank)
         except SceneInputError:pass
         else:raise AssertionError('stale audio checkpoint accepted')
         altered=json.loads(q.get('scumm-full-audio-json'));altered['queue'][0]['sound']+=1
         try:compose_audio(catalog_bytes=path.read_bytes(),state=state,audio=altered,bank=bank)
         except SceneInputError:pass
         else:raise AssertionError('tampered audio snapshot accepted')
         if baseline is None:baseline=deepcopy(actual)
         else:expect(actual,baseline,'mask-invariant composed state')
         for reset in ('software','system'):
          if reset=='software':q.set('scumm-restart',True)
          else:q.reset()
          _,_,restored=capture(q,path,code);expect(logical(restored),logical(initial),reset+' scene reset')
          q.run();_,_,replayed=capture(q,path,code);expect(logical(replayed),actual,reset+' scene replay')
         results.append({'class_mask':class_mask,'mask':mask,'code_hex':code.hex(),'code_sha256':sha256(code).hexdigest(),'graph':graph,'scene':actual,'witnesses':deepcopy(rows),'passed':True})
    expect(sha256_file(a.qemu),binary,'binary unchanged')
    with a.output.open('x') as f:json.dump({'schema':'fdisbull-world-scene-native-1','binary_sha256':binary,'cases':results,'qualification':'authored room2 model, CPU-selected path; no playback, rendering, historical-slot or room-width claim'},f,indent=2);f.write('\n')
if __name__=='__main__':main()
