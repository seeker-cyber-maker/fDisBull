#!/usr/bin/env python3
"""Independent CPU camera fixtures; only the guest owner executes this driver."""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import tempfile
from camera_composition import compose_camera
from events3_composition import load_full_view,compose_events3
from scene_composition import read_candidates
from test_actor_geometry_native import catalog as geometry_catalog,room_bytes
from test_native import QMP,expect,sha256_file,CheckFailure

def move(version,i,v):return bytes((0x1a,i))+int(v&((1<<(8 if version==0 else 16))-1)).to_bytes(1 if version==0 else 2,'little')
def add(version,i,v):return bytes((0x5a,i))+int(v&((1<<(8 if version==0 else 16))-1)).to_bytes(1 if version==0 else 2,'little')

def make(base,version,name,opcode):
    scroll=name.startswith('scroll');init=b'';operand=48
    if version:
        init=move(version,23,100 if scroll else 160)+move(version,24,600 if scroll else 200 if name=='set_back' else 480)
    if name in ('pan_variable','set_variable','wide','negative','bad_var'):
        init+=move(version,40,255 if version==0 and name=='wide' else -1 if name=='negative' else 32767 if name=='wide' else 48)
        if name=='wide':init+=add(version,40,255 if version==0 else 32767)+add(version,40,3)
        operand=255 if name=='bad_var' else 40
    if scroll:
        init+=move(version,40,10)+move(version,41,100)
        op=bytes((opcode,40 if opcode&0x80 else 10,41 if opcode&0x40 else 100,1))
    else:op=bytes((opcode,operand if opcode&0x80 else 100 if name in ('set','set_back') else 48))
    code=init+op+b'\x00';pc=len(init)
    camera={'current_x':200,'destination_x':200,'screen_start_strip':0,'left_trigger':10,'right_trigger':30,
      'mode':1,'follow_actor':0,'moving_to_actor':1,'screen_width':320,'room_width':640,'strip_count':40,
      'room_id':4,'room_generation':2,'room_known':True,'trigger_known':True,'strip_known':True,'strip_count_known':True,'snap_scroll':False}
    if scroll:
        raw=bytearray(room_bytes(empty=True));raw[4:6]=(640).to_bytes(2,'little')
        path=geometry_catalog(base,version,code,bytes(raw));cat=json.loads(path.read_bytes())
    else:
        cat={'schema':'fdisbull-scumm-full-catalog-1','version':version,'dialect':'classic','code_sha256':sha256(code).hexdigest(),
          'code_size':len(code),'variable_count':128,'cutscene_exit_key':-1,'game_hooks':'none','resources':[]}
        path=base/'catalog.json'
    if name=='scroll_wrong_room':camera['room_id']=5
    if name=='scroll_wrong_generation':camera['room_generation']=3
    if name=='scroll_wrong_width':camera['room_width']=641
    if name=='scroll_nonresident':cat['resource_context']['tables']['room']['rows'][0]['initial_resident']=False
    if name!='missing':cat['camera_context']=camera
    path.write_text(json.dumps(cat,sort_keys=True)+'\n');return path,code,pc

def capture(q,path,code):
    data=path.read_bytes();state=json.loads(q.get('scumm-full-state-json'));bank=load_full_view(code,data,state)
    snap=compose_camera(catalog_bytes=data,state=state,camera=json.loads(q.get('scumm-full-camera-json')),bank=bank,runtime=json.loads(q.get('scumm-runtime-json')))['camera'] if 'camera_context' in json.loads(data) else None
    journal=compose_events3(bank=bank,journal=json.loads(q.get('scumm-events3-json')),scene=state)
    return state,bank,snap,journal

def logical(s):
    return None if s is None else {k:s[k] for k in ('current_x','destination_x','screen_start_strip','left_trigger','right_trigger','mode','follow_actor','moving_to_actor')}

def main():
    p=argparse.ArgumentParser();p.add_argument('--qemu',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args()
    assert not a.output.resolve().is_relative_to(Path(__file__).resolve().parents[2]);binary=sha256_file(a.qemu);results=[];admission_rejections=[]
    for version in (0,1,2):
     cases=[('pan',0x12),('pan_variable',0x92),('set',0x32),('set_back',0x32),('set_variable',0xb2),('wide',0x92),('negative',0x92),('missing',0x12),('bad_var',0x92)]
     if not version:cases=[c for c in cases if c[0]!='set_back']
     if version:cases += [('scroll',op) for op in (0x33,0x73,0xb3,0xf3)]+[(n,0x33) for n in ('scroll_wrong_room','scroll_wrong_generation','scroll_wrong_width')]
     for name,opcode in cases:
      baseline=None
      for mask in range(4):
       with tempfile.TemporaryDirectory(prefix='scumm-camera-') as tmp:
        path,code,pc=make(Path(tmp),version,name,opcode)
        with QMP(a.qemu,version,code,40,full_catalog=path) as q:
         q.set('scumm-observation-mask',mask);q.set('scumm-observation-capacity',4096)
         _,bank,initial,_=capture(q,path,code);graph=read_candidates(q,bank)
         resource_before=json.loads(q.get('scumm-full-resource-context-json'))['state'] if name.startswith('scroll') else None
         node=next(n['instruction'] for n in graph['nodes'] if n['source']['pc']==pc)
         expect(node['opcode'],opcode,'CPU exact camera alias')
         expect(node['effect_domains'],['camera','variable'] if name.startswith('scroll') else ['camera'],'CPU camera potential')
         q.run();state,_,snap,journal=capture(q,path,code);failed=name in ('missing','bad_var','scroll_wrong_room','scroll_wrong_generation','scroll_wrong_width')
         prefix=(pc//3 if version==0 else pc//4)
         expect((state['status'],state['fault'],state['pc'],state['retired']),((6,0,pc,prefix) if name in ('missing','scroll_wrong_room','scroll_wrong_generation','scroll_wrong_width') else (5,5,pc,prefix) if name=='bad_var' else (3,0,len(code),prefix+2)),'camera terminal')
         if name in ('missing','scroll_wrong_room','scroll_wrong_generation','scroll_wrong_width'):
          expect(state['blocked_reason'],'camera_context_required','camera dependency')
          if name!='missing':
           expect((state['vars'][23],state['vars'][24],state['pending_camera_needs']),(100,600,4),'room gate preserves bounds')
           expect(json.loads(q.get('scumm-full-resource-context-json'))['state'],resource_before,'room gate preserves resources')
         if name in ('pan','pan_variable'):expect((snap['current_x'],snap['destination_x'],snap['mode'],snap['moving_to_actor']),(200,384,3,0),'pan destination')
         if name=='wide':expect((state['vars'][40],snap['destination_x']),((513 if version==0 else 65537),4104 if version==0 else 8),'full-width input then signed16 narrowing')
         if name=='negative':expect((state['vars'][40],snap['destination_x']),((255 if version==0 else -1),2040 if version==0 else -8),'signed input interpretation')
         if name=='set':expect((snap['current_x'],snap['destination_x'],snap['mode'],snap['moving_to_actor']),(800 if version==0 else 480,800,1,0),'set bounds')
         if name=='set_back':expect((snap['current_x'],snap['destination_x'],snap['mode'],snap['moving_to_actor']),(200,800,1,0),'clamp returns to initial current')
         if name=='set_variable':expect((snap['current_x'],snap['destination_x'],snap['mode'],snap['moving_to_actor']),(384,384,1,0),'variable set')
         if name=='scroll':expect((state['vars'][23],state['vars'][24]),(160,480),'scroll changes both bounds')
         if failed:expect(logical(snap),logical(initial),'failure leaves camera intact')
         if snap is not None:expect(json.loads(q.get('scumm-runtime-json'))['control']['camera_mode'],snap['mode'],'runtime exposes authoritative camera mode')
         rows=journal['witnesses'];disasm=[r for r in rows if r['channel']==0];effects=[r['change'] for r in rows if r['channel']==1 and r['pc']==pc and r['change']['domain']=='camera']
         expect(len(disasm),state['retired'] if mask&1 else 0,'camera retirement witnesses')
         expect((journal['observation']['exhausted'],journal['observation']['dropped']),(False,[0,0]),'observer no loss')
         if failed:expect(all(r['pc']!=pc for r in disasm),True,'failed effect unretired')
         if mask&1 and not failed:
          row=next(r for r in disasm if r['pc']==pc);expect(row['opcode'],opcode,'retired exact alias')
          if name=='wide':expect(row['resolved_signed'][0],513 if version==0 else 65537,'full-width resolved operand')
          if name=='scroll':expect(row['implicit_writes'],[{'index':23,'before':100,'after':160},{'index':24,'before':600,'after':480}],'ordered direct scroll writes')
         if snap is not None:
          expect(snap['generation'],initial['generation']+(0 if failed or name=='scroll' else 1),'camera generation follows actual state mutation')
         if mask&2 and not failed:
          generation=(7,initial['generation'],initial['generation']+1)
          changes=[(e['field'],e['before'],e['after']) for e in effects]
          if name in ('pan','pan_variable'):
           expect(changes,[(2,200,384),(4,1,3),(6,1,0),generation],'source ordered pan')
          if name=='set':
           expected=[(1,200,800),(2,200,800)]
           if version:expected.append((1,800,480))
           expect(changes,expected+[(6,1,0),generation],'source ordered set and clamp')
          if name=='set_back':
           expect(changes,[(1,200,800),(2,200,800),(1,800,200),(6,1,0),generation],'intermediate returns to initial')
          if name=='set_variable':
           expect(changes,[(1,200,384),(2,200,384),(6,1,0),generation],'source ordered variable set')
          if name=='scroll':expect(changes,[(8,100,160),(9,600,480)],'source ordered direct scroll writes')
         current=logical(snap)
         if baseline is None:baseline=deepcopy(current)
         else:expect(current,baseline,'camera mask invariance')
         previous=snap
         for reset in ('software','system'):
          if reset=='software':q.set('scumm-restart',True)
          else:q.reset()
          _,_,restored,_=capture(q,path,code);expect(logical(restored),logical(initial),reset+' camera reset')
          if restored is not None:
           expect(restored['generation']>previous['generation'],True,reset+' advances camera generation')
           expect(restored['camera_epoch']>previous['camera_epoch'],True,reset+' advances camera epoch')
          q.run();replayed,_,again,_=capture(q,path,code);expect(logical(again),current,reset+' camera replay')
          expect((replayed['status'],replayed['fault']),(state['status'],state['fault']),reset+' terminal')
          if again is not None:
           expect(again['camera_epoch'],restored['camera_epoch'],reset+' replay keeps epoch')
           expect(again['generation'],restored['generation']+(0 if failed or name=='scroll' else 1),reset+' replay generation')
          previous=again
         results.append({'case':name,'opcode':opcode,'version':version,'dialect':'classic','mask':mask,'code_hex':code.hex(),'code_sha256':sha256(code).hexdigest(),'outcome':'dependency' if name in ('missing','scroll_wrong_room','scroll_wrong_generation','scroll_wrong_width') else 'fault' if name=='bad_var' else 'executed','status':state['status'],'fault':state['fault'],'retired':state['retired'],'witnesses':deepcopy(rows),'passed':True})
    # Geometry admission requires a resident source. Reject before execution,
    # rather than mislabeling this malformed catalog as a runtime dependency.
    for version in (1,2):
     with tempfile.TemporaryDirectory(prefix='scumm-camera-nonresident-') as tmp:
      path,code,_=make(Path(tmp),version,'scroll_nonresident',0x33)
      q=QMP(a.qemu,version,code,40,full_catalog=path)
      try:
       with q:pass
      except CheckFailure as exc:
       reason='SCUMM_FULL: geometry room resource unavailable'
       if 'deadline' in str(exc) or reason not in str(exc):raise
       expect(q.process.returncode if q.process else None,1,'nonresident geometry admission rejection')
      else:raise AssertionError('nonresident geometry accepted')
      admission_rejections.append({'case':'scroll_nonresident','version':version,'dialect':'classic','code_hex':code.hex(),'code_sha256':sha256(code).hexdigest(),'reason':reason,'outcome':'admission_rejected','passed':True})
    expect(len(results),160,'executed/dependency guest contexts')
    expect(len(admission_rejections),2,'separate admission rejections')
    expect(sha256_file(a.qemu),binary,'binary unchanged')
    with a.output.open('x') as f:json.dump({'schema':'fdisbull-camera-native-1','binary_sha256':binary,'cases':results,'admission_rejections':admission_rejections},f,indent=2);f.write('\n')
if __name__=='__main__':main()
