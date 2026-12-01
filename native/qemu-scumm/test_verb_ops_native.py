#!/usr/bin/env python3
"""Independent bounded v1/v2 verbOps oracle; provisional, no guest owner here.

No-draw requires hidden verb UI, actual oldRect.left=-1 and no active
post-operation draw; deletion models the admitted view-backed name only and
makes no general mutable rtVerb lifecycle claim.
"""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sys
import tempfile
HERE=Path(__file__).resolve().parent
if (HERE/'test_native.py').is_file():sys.path.insert(0,str(HERE))
else:
 ROOT=HERE.parents[2];sys.path[:0]=[str(ROOT/'source/native/qemu-scumm'),str(ROOT/'verification/object-verification/verb-authority'),str(ROOT/'verification/object-verification/verb-control5')]
from verb_composition import compose_verbs
from test_control5_native import build as c5_build
from test_text_print_native import logical,move,add
from events3_composition import load_full_view,load_full_scheduler_views,compose_events3,SceneInputError
from full_actor_composition import compose_full_actors
from text_context_composition import compose_text
from test_native import QMP,expect,sha256_file
from scene_composition import read_candidates
from test_full_scheduler_native import make_catalog,start_pass


def capture(q,path,code):
 raw=path.read_bytes();catalog=json.loads(raw);state=q.state();bank=load_full_view(code,raw,state)
 actors=compose_full_actors(code=code,catalog_bytes=raw,state=state,actors=json.loads(q.get('scumm-full-actors-json')))
 text=compose_text(catalog_bytes=raw,state=state,text=json.loads(q.get('scumm-full-text-json')),bank=bank)['text']
 verbs=json.loads(q.get('scumm-full-verbs-json')) if 'verb_context' in catalog else None
 journal=json.loads(q.get('scumm-events3-json'))
 kwargs={'catalog_bytes':raw,'verbs':verbs} if verbs is not None else {}
 composed=compose_events3(bank=bank,journal=journal,scene=state,**kwargs)
 if verbs is not None and any(r.get('channel')==1 and r.get('change',{}).get('domain')=='verb' for r in journal['records']):
  for kind in ('missing','tamper'):
   bad=deepcopy(verbs);bad['verb_table_sha256']='0'*64
   try:compose_events3(bank=bank,journal=journal,scene=state,**({} if kind=='missing' else {'catalog_bytes':raw,'verbs':bad}))
   except SceneInputError:pass
   else:raise AssertionError(kind+' verb checkpoint accepted')
 return state,bank,actors,text,composed

def build(base,version,case):
 path,old,pc,_,_=c5_build(base,version,'plain');cat=json.loads(path.read_bytes());prefix=old[:pc]
 if case in ('mode_off','mode_saved'):op=bytes.fromhex('7aff0700')
 elif case=='mode_zero_id':op=bytes.fromhex('7aff0001')
 elif case=='mode_slot0':op=bytes.fromhex('7aff6301')
 elif case=='mode_draw':op=bytes.fromhex('7aff0701')
 elif case in ('delete','delete_saved'):op=bytes.fromhex('7a0000')
 elif case=='delete_variable':prefix+=move(version,50,0);op=bytes.fromhex('fa0032')
 elif case=='bad_variable':prefix+=move(version,50,-1);op=bytes.fromhex('fa0032')
 elif case=='delete_bad_index':op=bytes.fromhex('7a0063')
 elif case=='delete_last':op=bytes.fromhex('7a0062')
 elif case=='delete_wide':prefix+=move(version,50,32767)+add(version,50,32767)+add(version,50,2);op=bytes.fromhex('fa0032')
 elif case=='badvar_no_context':op=bytes.fromhex('fa00ff');del cat['verb_context']
 elif case=='delete_old_rect':op=bytes.fromhex('7a0000');cat['verb_context']['complement'][1]['old_left']=0
 elif case=='no_context':op=bytes.fromhex('7aff0700');del cat['verb_context']
 else:raise ValueError(case)
 if case in ('delete_saved','mode_saved'):cat['verb_context']['rows'][1]['saveid']=1
 if case in ('mode_off','delete','delete_saved','delete_variable'):cat['verb_context']['rows'][1]['mode']=1
 if case=='mode_saved':cat['verb_context']['rows'][2]['mode']=1
 if case=='delete_last':cat['verb_context']['rows'][99].update(id=77,mode=1)
 start=len(prefix);delta=len(prefix)-pc+len(op);code=prefix+op+old[pc:];digest=sha256(code).hexdigest()
 if 'verb_context' in cat:
  for row in cat['verb_context']['rows']:
   if row['source'] is not None:row['name_pc']+=delta;row['source']['code_sha256']=digest
 cat.update(code_size=len(code),code_sha256=digest);path.write_text(json.dumps(cat,sort_keys=True)+'\n')
 return path,code,start,start+len(op)


def child_catalog(base):
 path,root,pc,print_pc=build(base,2,'delete');original=json.loads(path.read_bytes());child=b'Child\0';scripts={1:root,2:child}
 path,_=make_catalog(base,scripts);cat=json.loads(path.read_bytes())
 for key in ('actor_context','text_context','verb_context'):cat[key]=original[key]
 cat['verb_context']['rows'][1].update(name_pc=0,name_size=5,source={'view_id':2,'slot_generation':0,'code_sha256':sha256(child).hexdigest()})
 path.write_text(json.dumps(cat,sort_keys=True)+'\n');return path,scripts,pc,print_pc

def child_capture(q,path,scripts):
 raw=path.read_bytes();state=q.state();resources=json.loads(q.get('scumm-full-resources-json'))
 bank=load_full_scheduler_views(root_code=scripts[1],catalog_bytes=raw,state=state,resources=resources,root_view_id=1,script_bytes={2:scripts[2]})
 raw_verbs=json.loads(q.get('scumm-full-verbs-json'));verbs=compose_verbs(catalog_bytes=raw,state=state,verbs=raw_verbs,bank=bank)
 raw_text=json.loads(q.get('scumm-full-text-json'));text=compose_text(catalog_bytes=raw,state=state,text=raw_text,bank=bank)['text']
 journal=compose_events3(bank=bank,journal=json.loads(q.get('scumm-events3-json')),scene=state,catalog_bytes=raw,verbs=raw_verbs)
 return state,bank,verbs,text,journal,resources,raw_verbs,raw_text

def main():
 p=argparse.ArgumentParser();p.add_argument('--qemu',required=True,type=Path);p.add_argument('--output',required=True,type=Path);args=p.parse_args();binary=sha256_file(args.qemu);cases=[]
 for version in (1,2):
  for case in ('mode_off','mode_saved','mode_zero_id','mode_slot0','mode_draw','delete','delete_saved','delete_variable','delete_last','delete_wide','bad_variable','badvar_no_context','delete_bad_index','delete_old_rect','no_context'):
   baseline=None
   for mask in range(4):
    with tempfile.TemporaryDirectory(prefix='scumm-verbops-') as tmp:
     path,code,pc,print_pc=build(Path(tmp),version,case);raw=path.read_bytes()
     with QMP(args.qemu,version,code,40,full_catalog=path) as q:
      q.set('scumm-observation-mask',mask);q.set('scumm-observation-capacity',4096)
      initial,bank,actors,t0,_=capture(q,path,code);graph=read_candidates(q,bank)
      ins=next(n['instruction'] for n in graph['nodes'] if n['source']['pc']==pc)
      expect((ins['opcode'],ins['handler_id']),(code[pc],65),'canonical verbOps')
      expect(ins['execution_support'],'context_required' if case in ('no_context','badvar_no_context') else 'conditional','verb authority execution support')
      mode=code[pc+1]==255;details=[{'domain':'verb','access':'read_write','condition':'verb_slot','target_operand':1},{'domain':'ui','access':'write','condition':'verb_redraw_hover'}]
      if not mode:details.append({'domain':'resource','access':'write','condition':'verb_name_resource','target_operand':1})
      expect((ins['effect_domains'],ins['effect_access'],ins['subject_operand'],ins['effect_details']),(['verb','ui']+([] if mode else ['resource']),'write',1,details),'verbOps static potential metadata')
      present=case not in ('no_context','badvar_no_context');v0=compose_verbs(catalog_bytes=raw,state=initial,verbs=json.loads(q.get('scumm-full-verbs-json')),bank=bank) if present else None
      q.run();state,bank,actors,text,journal=capture(q,path,code);raw_verbs=json.loads(q.get('scumm-full-verbs-json')) if present else None
      raw_text=json.loads(q.get('scumm-full-text-json'))
      current=compose_verbs(catalog_bytes=raw,state=state,verbs=raw_verbs,bank=bank) if present else None
      fault=case in ('bad_variable','badvar_no_context','delete_bad_index','delete_wide');dep=case in ('mode_draw','delete_old_rect','no_context');status=5 if fault else 6 if dep else 3
      before_count=4 if case=='delete_wide' else 2 if case in ('delete_variable','bad_variable') else 1
      expect((state['status'],state['fault'],state['pc'],state['retired']),(status,5 if case=='badvar_no_context' else 9 if fault else 0,pc if dep or fault else print_pc+6,before_count if dep or fault else before_count+3),'verbOps and PRINT boundary')
      if dep:expect(state['blocked_reason'],{'mode_draw':'verb_draw_required','delete_old_rect':'verb_draw_required','no_context':'verb_context_required'}[case],'precise verb dependency')
      if case=='delete_wide':expect(state['vars'][50],65536,'wide selector preserved')
      if dep or fault:
       expect(logical(text),logical(t0),'uncommitted verb operation preserves text')
       if present:expect((current['rows'],current['complement']),(v0['rows'],v0['complement']),'uncommitted operation preserves verb state')
      else:
       row=current['rows'][1];second=current['rows'][2];expect(second['id'],7,'duplicate retained')
       if case=='delete_last':
        expect((current['rows'][99]['id'],current['rows'][99]['mode']),(0,0),'last selector deletes slot99');expected=b'First'
       elif case.startswith('delete'):
        expect((row['id'],row['mode'],row['saveid'],row['source'],row['name_pc'],row['name_size']),(0,0,0,None,0,0),'real selected name nuke and deletion')
        expected=b'Second'
       else:
        expect(row['id'],7,'mode preserves id');expect(row['mode'],0 if case=='mode_off' else v0['rows'][1]['mode'],'selected mode only')
        if case=='mode_slot0':expect(current['rows'][0]['mode'],1,'no-match reserved slot')
        if case=='mode_zero_id':expect(current['rows'][4]['mode'],1,'zero ID matches first ordinary empty slot')
        expected=b'Second' if case=='mode_saved' else b'First'
       expect(text['charset_sha256'],sha256(expected+bytes(512-len(expected))).hexdigest(),'later C5 first physical name')
      actual=(logical(text),None if current is None else (current['rows'],current['complement']))
      if baseline is None:baseline=deepcopy(actual)
      else:expect(actual,baseline,'mask invariance')
      obs=journal['observation'];expect((obs['dropped'],obs['exhausted']),([0,0],False),'no observation loss');w=journal['witnesses'];expect(len([x for x in w if x['channel']==0]),state['retired'] if mask&1 else 0,'retired witnesses')
      changes=[x['change'] for x in w if x['channel']==1 and x['pc']==pc and x['change']['domain']=='verb']
      if mask&2 and not (fault or dep):
       expected_fields={'mode_off':[11],'mode_saved':[11],'mode_zero_id':[11],'mode_slot0':[11],'delete':[1,11,15],'delete_saved':[1,11,15,4],'delete_variable':[1,11,15],'delete_last':[1,11]}.get(case,[])
       expect([x['field'] for x in changes],expected_fields,'source ordered verb changes')
       for change in changes:
        if change['field'] in (1,4,11):
         key={1:'id',4:'saveid',11:'mode'}[change['field']];slot=change['subject']
         expect((change['before'],change['after'],change['source_id'],change['source_sha256']),(v0['rows'][slot][key],current['rows'][slot][key],0,sha256(raw).hexdigest()),'exact catalog-bound scalar transition')
       if case=='mode_off':expect([(x['before'],x['after']) for x in changes],[(1,0)],'actual mode transition')
       if case in ('delete','delete_saved','delete_variable'):
        expect((changes[0]['before'],changes[0]['after'],changes[1]['before'],changes[1]['after']),(7,0,1,0),'id and mode deletion order')
        name=changes[2];source=v0['rows'][1]['source'];expect((name['before_source_id'],name['before_source_sha256'],name['before_span'],name['before_size'],name['before_verb_slot_generation']),(source['view_id'],source['code_sha256'],v0['rows'][1]['name_pc'],v0['rows'][1]['name_size'],source['slot_generation']),'removed name provenance')
       if case=='delete_saved':expect((changes[3]['before'],changes[3]['after']),(1,0),'saveid cleared last')
      else:expect(changes,[],'no verb SCENE without capture or retirement')
      for reset in ('software','system'):
       if reset=='software':q.set('scumm-restart',True)
       else:q.reset()
       rs,rb,_,rt,_=capture(q,path,code);expect(logical(rt),logical(t0),reset+' text')
       if present:
        restored=compose_verbs(catalog_bytes=raw,state=rs,verbs=json.loads(q.get('scumm-full-verbs-json')),bank=rb);expect((restored['rows'],restored['complement']),(v0['rows'],v0['complement']),reset+' verb seeds')
       q.run();replay,rbank,_,rt,_=capture(q,path,code);expect((replay['status'],replay['pc'],replay['retired'],logical(rt)),(state['status'],state['pc'],state['retired'],logical(text)),reset+' replay')
       if present:
        again=compose_verbs(catalog_bytes=raw,state=replay,verbs=json.loads(q.get('scumm-full-verbs-json')),bank=rbank);expect((again['rows'],again['complement']),(current['rows'],current['complement']),reset+' verb replay')
      cases.append({'case':case,'version':version,'dialect':'classic','mask':mask,'code_hex':code.hex(),'code_sha256':sha256(code).hexdigest(),'catalog_sha256':sha256(raw).hexdigest(),'outcome':'fault' if fault else 'dependency' if dep else 'executed','status':state['status'],'fault':state['fault'],'pc':state['pc'],'retired':state['retired'],'graph':graph,'state':deepcopy(state),'verbs':raw_verbs,'text':raw_text,'observation':deepcopy(obs),'witnesses':deepcopy(w)})
 for mask in range(4):
  with tempfile.TemporaryDirectory(prefix='scumm-verbops-child-') as tmp:
   path,scripts,pc,print_pc=child_catalog(Path(tmp));raw=path.read_bytes()
   with QMP(args.qemu,2,scripts[1],40,full_catalog=path) as q:
    q.set('scumm-observation-mask',mask);q.set('scumm-observation-capacity',4096)
    err=q.command('qom-get',{'path':q.cpu_path,'property':'scumm-runtime-json'},error=True)
    expect(err.get('desc'),'SCUMM_FULL: legacy runtime schema unavailable for view-backed verbs','legacy runtime rejects child-backed authority')
    initial,bank,verbs,t0,_,resources,_,_=child_capture(q,path,scripts);graph=read_candidates(q,bank)
    expect((verbs['rows'][1]['source']['view_id'],verbs['rows'][1]['source']['code_sha256']),(2,sha256(scripts[2]).hexdigest()),'child name initially admitted after getter error')
    start_pass(q);state,bank,current,text,journal,resources,raw_verbs,raw_text=child_capture(q,path,scripts)
    expect((state['status'],state['fault'],state['retired'],text['source']['view_id'],text['charset_sha256']),(3,0,4,1,sha256(b'Second'+bytes(506)).hexdigest()),'root deletes child name then C5 uses duplicate')
    expect((current['rows'][1]['id'],current['rows'][1]['source'],current['rows'][2]['id']),(0,None,7),'child source deleted, duplicate retained')
    w=journal['witnesses'];changes=[x['change'] for x in w if x['channel']==1 and x['pc']==pc and x['change']['domain']=='verb']
    if mask&2:
     expect([x['field'] for x in changes],[1,11,15],'child delete source order');expect([(x['before'],x['after']) for x in changes[:2]],[(7,0),(1,0)],'child delete scalar values');name=changes[2]
     expect((name['before_source_id'],name['before_source_sha256'],name['before_span'],name['before_size'],name['before_verb_slot_generation']),(2,sha256(scripts[2]).hexdigest(),0,5,0),'child name removal identity')
    else:expect(changes,[],'child no SCENE without mask')
    expect((journal['observation']['dropped'],journal['observation']['exhausted']),([0,0],False),'child journal loss');expect(len([x for x in w if x['channel']==0]),4 if mask&1 else 0,'child retired witnesses')
    for reset in ('software','system'):
     if reset=='software':q.set('scumm-restart',True)
     else:q.reset()
     _,_,reset_verbs,reset_text,_,_,_,_=child_capture(q,path,scripts);expect((reset_verbs['rows'],logical(reset_text)),(verbs['rows'],logical(t0)),reset+' child reset')
     start_pass(q);again,_,replay,retext,_,_,_,_=child_capture(q,path,scripts);expect((again['status'],again['fault'],replay['rows'][1]['source'],retext['charset_sha256']),(3,0,None,sha256(b'Second'+bytes(506)).hexdigest()),reset+' child replay')
    cases.append({'case':'delete_child_name','version':2,'dialect':'classic','mask':mask,'code_hex':scripts[1].hex(),'code_sha256':sha256(scripts[1]).hexdigest(),'catalog_sha256':sha256(raw).hexdigest(),'outcome':'executed','status':state['status'],'fault':state['fault'],'pc':state['pc'],'retired':state['retired'],'graph':graph,'state':deepcopy(state),'verbs':raw_verbs,'text':raw_text,'resources':resources,'script_code_hex':{str(k):v.hex() for k,v in scripts.items()},'observation':deepcopy(journal['observation']),'witnesses':deepcopy(w)})
 expect(sha256_file(args.qemu),binary,'binary unchanged')
 with args.output.open('x') as f:json.dump({'schema':'fdisbull-verbops-nodraw-native-1','binary_sha256':binary,'cases':cases,'qualification':'authored hidden UI and view-backed names; no active draw or general rtVerb lifecycle'},f,indent=2);f.write('\n')
if __name__=='__main__':main()
