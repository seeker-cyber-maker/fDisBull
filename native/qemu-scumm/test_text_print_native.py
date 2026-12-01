#!/usr/bin/env python3
"""Private source-bound off-room PRINT checks; sole guest owner executes."""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import tempfile
from events3_composition import load_full_view,compose_events3
from full_actor_composition import compose_full_actors
from text_context_composition import compose_text
from scene_composition import read_candidates
from test_full_actor_native import context_rows
from test_native import QMP,expect,sha256_file,CheckFailure

def move(version,i,v):return bytes((0x1a,i))+int(v&((1<<(8 if version==0 else 16))-1)).to_bytes(1 if version==0 else 2,'little')
def add(version,i,v):return bytes((0x5a,i))+int(v&((1<<(8 if version==0 else 16))-1)).to_bytes(1 if version==0 else 2,'little')

def make(base,version,name):
    prefix=b'';actor=1
    if name=='variable' and version==0:prefix=move(version,40,255)+add(version,40,2)
    elif name=='variable':prefix=move(version,40,257)
    if name=='ego_wide':prefix=move(version,0,255)+add(version,0,2)
    if name=='bad_actor':actor=3
    if name=='narrator':actor=255
    if name=='ego_75':op=bytes((0x75,))
    elif name in ('ego','ego_wide'):op=bytes((0x0d if version==0 else 0xd8,))
    elif name=='variable':op=bytes((0x94,40))
    elif name in ('direct_2e','direct_ae'):op=bytes((0x2e if name=='direct_2e' else 0xae,actor))
    else:op=bytes((0x14,actor))
    payload=b'A\xc2@\x00' if name!='control' else b'A\x04\x07\x00'
    code=prefix+op+payload+b'\x00';pc=len(prefix);start=pc+len(op)
    actors=context_rows();actors['ego_var']=0
    if name=='in_room':actors['actors'][1]['room']=actors['current_room']
    if name=='room_unknown':actors['room_known']=False
    text={'plain_conversion_profile':True,'enhancements_disabled':True,'translation_disabled':True,'screen_width':320,
          'charset_initial':'zero','actor_to_print':0,'xpos':7,'ypos':8,'right':300,'center':True,'overhead':True}
    cat={'schema':'fdisbull-scumm-full-catalog-1','version':version,'dialect':'classic','code_sha256':sha256(code).hexdigest(),
       'code_size':len(code),'variable_count':128,'cutscene_exit_key':-1,'game_hooks':'none','resources':[],'actor_context':actors}
    if name!='missing':cat['text_context']=text
    path=base/'catalog.json';path.write_text(json.dumps(cat,sort_keys=True)+'\n');return path,code,pc,start,len(payload)

def capture(q,path,code):
    data=path.read_bytes();state=json.loads(q.get('scumm-full-state-json'));bank=load_full_view(code,data,state)
    actors=compose_full_actors(code=code,catalog_bytes=data,state=state,actors=json.loads(q.get('scumm-full-actors-json')))
    text=compose_text(catalog_bytes=data,state=state,text=json.loads(q.get('scumm-full-text-json')),bank=bank)['text'] if 'text_context' in json.loads(data) else None
    journal=compose_events3(bank=bank,journal=json.loads(q.get('scumm-events3-json')),scene=state)
    return state,bank,actors,text,journal

def logical(t):
    return None if t is None else {k:deepcopy(t[k]) for k in ('actor_to_print','xpos','ypos','right','center','overhead','has_source','charset_sha256','source','instruction_pc','text_start','text_size','source_slot','source_slot_generation')}

def main():
 p=argparse.ArgumentParser();p.add_argument('--qemu',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args()
 assert not a.output.resolve().is_relative_to(Path(__file__).resolve().parents[2]);binary=sha256_file(a.qemu);results=[]
 for version in (0,1,2):
  for name in ('direct','direct_2e','direct_ae','variable','ego','ego_75','ego_wide','in_room','room_unknown','control','narrator','bad_actor','missing'):
   if name=='ego_wide' and version!=0:continue
   if name in ('direct_2e','direct_ae','ego_75') and version!=0:continue
   baseline=None
   for mask in range(4):
    with tempfile.TemporaryDirectory(prefix='scumm-text-print-') as tmp:
     path,code,pc,start,size=make(Path(tmp),version,name)
     def check(actual,expected,label):
      expect(actual,expected,f'{name}/version={version}/mask={mask}: {label}')
     with QMP(a.qemu,version,code,30,full_catalog=path) as q:
      q.set('scumm-observation-mask',mask);q.set('scumm-observation-capacity',4096)
      initial,initial_bank,a0,t0,_=capture(q,path,code)
      graph=read_candidates(q,initial_bank);node=next(n for n in graph['nodes'] if n['source']['pc']==pc);ins=node['instruction']
      check((ins['effect_domains'],ins['effect_access']),(['text','actor','ui','audio','variable','script','resource']+(['verb'] if version else []),'write'),'print potential effects')
      target=None if name in ('ego','ego_75','ego_wide') else 0
      details=[{'domain':'text','access':'write','condition':'print_text'},{'domain':'actor','access':'read','condition':'actor_room','target_operand':target},{'domain':'actor','access':'write','condition':'in_room_actor_talk','target_operand':target},{'domain':'ui','access':'write','condition':'talk_display_or_restore'},{'domain':'audio','access':'write','condition':'stop_talk_sound'},{'domain':'variable','access':'write','condition':'talk_message_variables'}]
      if version:details.extend([{'domain':'variable','access':'read','condition':'string_controls_4_5_6_7'},{'domain':'verb','access':'read','condition':'name_control_5'},{'domain':'resource','access':'read','condition':'verb_name_source'},{'domain':'actor','access':'read','condition':'name_control_6'},{'domain':'resource','access':'read','condition':'actor_name_source'}])
      details.extend([{'domain':'script','access':'write','condition':'actor_talk_script'},{'domain':'resource','access':'read_write','condition':'talk_animation_resource'}])
      check(ins['effect_details'],details,'print source metadata')
      check(any(c['anchor']['pc']==pc for c in graph['scene_candidates']),True,'scene candidate at print PC')
      q.run();state,bank,actors,text,journal=capture(q,path,code)
      prefix=2 if name in ('ego_wide','variable') and version==0 else 1 if name=='variable' and version else 0
      negative=name in ('in_room','room_unknown','narrator','bad_actor','missing')
      expected=(5,6,pc,prefix) if name=='bad_actor' else (6,0,pc,prefix) if negative else (3,0,len(code),prefix+2)
      check((state['status'],state['fault'],state['pc'],state['retired']),expected,'off-room print boundary')
      if negative:
       reasons={'in_room':'text_in_room_talk_required','room_unknown':'text_actor_context_required','control':'text_control_required','narrator':'text_narrator_required','missing':'text_profile_required'}
       if name!='bad_actor':check(state['blocked_reason'],reasons[name],'precise print dependency')
       check((logical(text),actors['actors']),(logical(t0),a0['actors']),'failed print preserves text/actor')
      else:
       check((text['actor_to_print'],text['xpos'],text['ypos'],text['right'],text['center'],text['overhead']),(1,0,0,319,False,False),'slot assignments')
       expected_text=(b'A\x04\x07' if version==0 else b'A0') if name=='control' else b'AB '
       check((text['charset_sha256'],text['text_start'],text['text_size'],text['instruction_pc']),(sha256(expected_text+bytes(512-len(expected_text))).hexdigest(),start,size,pc),'private converted text and exact source span')
       check((text['source']['kind'],text['source']['view_id'],text['source']['code_sha256']),(3,1,sha256(code).hexdigest()),'full source provenance')
      rows=journal['witnesses'];check((journal['observation']['dropped'],journal['observation']['exhausted']),([0,0],False),'no observation loss');disasm=[r for r in rows if r['channel']==0]
      check(len(disasm),state['retired'] if mask&1 else 0,'exact retirement evidence')
      if mask&1 and not negative:
       row=next(r for r in disasm if r['pc']==pc);check(row['source']['code_sha256'],sha256(code).hexdigest(),'print source')
       if name=='variable':check(row['resolved_signed'][0],257,'actual resolved actor operand')
       if name=='ego_wide':check(state['vars'][0],257,'full-width ego narrows on assignment')
      if negative:check(all(r['pc']!=pc for r in disasm),True,'failed effect unretired')
      changes=[r['change'] for r in rows if r['channel']==1 and r['pc']==pc and r['change']['domain']=='text']
      if negative or not mask&2:check(changes,[],'no unsupported text scene changes')
      else:
       check([(x['field'],x['before'],x['after']) for x in changes if x['field']!=7],[(1,0,1),(2,7,0),(3,8,0),(4,300,319),(5,1,0),(6,1,0),(8,t0['text_generation'],text['text_generation'])],'ordered text scalar changes')
       check([x['field'] for x in changes],[1,2,3,4,5,6,7,8],'source text event order')
       span=changes[6];check((span['before_source_id'],span['before_source_sha256'],span['before_span'],span['before_size'],span['before_text_slot'],span['before_text_slot_generation']),(0,'',0,0,0,0),'empty prior text source')
       check((span['after_source_id'],span['after_source_sha256'],span['after_span'],span['after_size'],span['after_text_slot'],span['after_text_slot_generation']),(text['source']['view_id'],text['source']['code_sha256'],start,size,text['source_slot'],text['source_slot_generation']),'text span and slot identity')
       check((span['before_content_sha256'],span['after_content_sha256']),(t0['charset_sha256'],text['charset_sha256']),'private charset content digests')
      current=logical(text)
      if baseline is None:baseline=deepcopy(current)
      else:check(current,baseline,'mask invariant text snapshot')
      for reset in ('software','system'):
       if reset=='software':q.set('scumm-restart',True)
       else:q.reset()
       _,_,_,restored,_=capture(q,path,code);check(logical(restored),logical(t0),reset+' restores initial text')
       q.run();_,_,_,replayed,_=capture(q,path,code);check(logical(replayed),current,reset+' text replay')
      results.append({'case':name,'version':version,'dialect':'classic','mask':mask,'code_hex':code.hex(),'code_sha256':sha256(code).hexdigest(),'outcome':'fault' if name=='bad_actor' else 'dependency' if negative else 'executed','status':state['status'],'fault':state['fault'],'retired':state['retired'],'witnesses':deepcopy(rows),'passed':True})
 for version in (0,1,2):
  for mask in range(4):
   with tempfile.TemporaryDirectory(prefix='scumm-text-truncated-') as tmp:
    path,_,_,_,_=make(Path(tmp),version,'direct');code=bytes((0x14,1,65));cat=json.loads(path.read_text());cat['code_sha256']=sha256(code).hexdigest();cat['code_size']=len(code);path.write_text(json.dumps(cat,sort_keys=True)+'\n')
    def check_truncated(actual,expected,label):
     expect(actual,expected,f'truncated/version={version}/mask={mask}: {label}')
    with QMP(a.qemu,version,code,30,full_catalog=path) as q:
     q.set('scumm-observation-mask',mask);q.set('scumm-observation-capacity',4096);_,_,before_actor,before_text,_=capture(q,path,code);q.run();state,_,actors,text,journal=capture(q,path,code)
     check_truncated((state['status'],state['fault'],state['pc'],state['retired']),(5,2,0,0),'truncated print faults atomically')
     check_truncated((logical(text),actors['actors']),(logical(before_text),before_actor['actors']),'truncated print preserves state')
     check_truncated((journal['witnesses'],journal['observation']['dropped'],journal['observation']['exhausted']),([],[0,0],False),'truncated print has no retirement or loss')
     for reset in ('software','system'):
      if reset=='software':q.set('scumm-restart',True)
      else:q.reset()
      q.run();again,_,again_actor,again_text,_=capture(q,path,code);check_truncated((again['status'],again['fault'],again['retired'],logical(again_text),again_actor['actors']),(5,2,0,logical(before_text),before_actor['actors']),reset+' truncated replay')
     results.append({'case':'truncated','version':version,'dialect':'classic','mask':mask,'code_hex':code.hex(),'code_sha256':sha256(code).hexdigest(),'outcome':'fault','status':state['status'],'fault':state['fault'],'retired':0,'witnesses':[],'passed':True})
 admissions=[]
 for version in (0,1,2):
  with tempfile.TemporaryDirectory(prefix='scumm-text-profile-') as tmp:
   path,code,_,_,_=make(Path(tmp),version,'direct');cat=json.loads(path.read_text());cat['text_context']['translation_disabled']=False;path.write_text(json.dumps(cat,sort_keys=True)+'\n');q=QMP(a.qemu,version,code,30,full_catalog=path)
   try:
    with q:pass
   except CheckFailure as exc:
    reason='SCUMM_FULL: text conversion profile unavailable'
    if 'deadline' in str(exc) or reason not in str(exc):raise
    expect(q.process.returncode if q.process else None,1,'invalid text profile rejected')
   else:raise AssertionError('invalid text profile admitted')
   admissions.append({'case':'invalid_profile','version':version,'dialect':'classic','code_hex':code.hex(),'code_sha256':sha256(code).hexdigest(),'reason':reason,'outcome':'admission_rejected','passed':True})
 expect(sha256_file(a.qemu),binary,'binary unchanged')
 with a.output.open('x') as f:json.dump({'schema':'fdisbull-text-print-native-2','converted_controls':[4,7],'binary_sha256':binary,'qualification':'authored off-room logical state; no guest text bytes, speech or rendering in snapshots','cases':results,'admission_rejections':admissions},f,indent=2);f.write('\n')
if __name__=='__main__':main()
