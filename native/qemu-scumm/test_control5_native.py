#!/usr/bin/env python3
"""Authored v1/v2 control-5 native oracle; Studio owns guest execution.

Provisional: getter, missing-authority reasons and name-source generations await
native integration. No historical name read or mutable rtVerb lifecycle claim.
"""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sys
import tempfile

# A frozen native closure keeps all host modules beside this driver.
# The authored source location uses the isolated composer and native modules.
HERE=Path(__file__).resolve().parent
if (HERE/'test_native.py').is_file():
    sys.path.insert(0,str(HERE))
else:
    ROOT=HERE.parents[2]
    sys.path[:0]=[str(ROOT/'source/native/qemu-scumm'),str(ROOT/'verification/object-verification/verb-authority')]
from verb_composition import compose_verbs,U16,U8,COORD
from test_text_print_native import make as print_make,capture,logical,move,add
from test_native import QMP,expect,sha256_file
from scene_composition import read_candidates
from events3_composition import load_full_scheduler_views,compose_events3
from text_context_composition import compose_text
from test_full_scheduler_native import make_catalog,start_pass


def build(base,version,case):
    path,_,_,_,_=print_make(base,version,'direct')
    cat=json.loads(path.read_bytes())
    if case=='mixed':cat['actor_context'].update(names_enabled=True,name_translation=False)
    rows=[{'slot':i,**{k:0 for k in U16+U8},'name_pc':0,'name_size':0,'source':None} for i in range(100)]
    comp=[{'slot':i,**{k:0 for k in COORD},'background_color':0} for i in range(100)]
    for row in comp:row['old_left']=-1
    prefix=b''
    value={'zero':0,'nonmatch':8,'negative':-1,'wide':32767,'slot0':7,'zero_no_table':0}.get(case,7)
    if case in ('indirect','indirect15','indirect16'):
        selector={'indirect':14,'indirect15':15,'indirect16':16}[case];prefix=move(version,selector,40)+move(version,40,7)
    elif case in ('badvar','badvar_no_table'):prefix=move(version,14,-1);selector=14
    else:
        prefix=move(version,40,value);selector=40
        if case=='wide':prefix+=add(version,40,32767)+add(version,40,3)
    if case=='mixed':prefix=bytes.fromhex('13010003416c657800')+move(version,40,7)+move(version,42,1)
    pc=len(prefix);payload=bytes((5,selector,6,42,0)) if case=='mixed' else bytes((5,selector,0));code=prefix+b'\x14\x01'+payload+b'\0'
    names={0:b'ZERO',1:b'First',2:b'Second',3:b'Third'}
    if case=='nested_vars':names[1]=b'X\xff\x04\x0e\x00\xff\x07\x0e\x00'
    if case=='recursive':names[1]=b'X\xff\x05\x28\x00'
    if case=='at':names[1]=b'A@B'
    if case=='nested_vars':
        prefix=move(version,14,50)+move(version,50,65)+move(version,15,0)+move(version,40,7)
        pc=len(prefix);code=prefix+b'\x14\x01'+payload+b'\0'
    for slot,name in names.items():
        offset=len(code);code+=name+b'\0'
        rows[slot].update(id=7,name_pc=offset,name_size=len(name),mode=0)
    rows[1]['type']=1 if case=='skip_type' else 0
    rows[1]['saveid']=1 if case=='skip_save' else 0
    if case=='slot0':
        for row in rows[1:]:row['id']=0
    h=sha256(code).hexdigest()
    for row in rows:
        if row['name_size']:
            row['source']={'view_id':1,'slot_generation':0,'code_sha256':h}
    if case=='missing_name':rows[1].update(name_pc=0,name_size=0,source=None)
    if case not in ('missing_table','zero_no_table','badvar_no_table'):
        cat['verb_context']={'profile':'classic_view_backed_1','game':'other','game_version':version,'demo':False,'charset':1,'highlight_color':14,'italian_language':False,'italian_text_fix_enabled':False,'name_translation_known':True,'name_translation_enabled':False,'verb_mouse_over':0,'rows':rows,'complement':comp}
    cat.update(code_sha256=h,code_size=len(code));path.write_text(json.dumps(cat,sort_keys=True)+'\n')
    rendered={'zero':b'','zero_no_table':b'','missing_name':b'','nonmatch':b'','negative':b'','wide':b'','slot0':b'','indirect':b'First','indirect15':b'First','indirect16':b'First','skip_type':b'Second','skip_save':b'Second','at':b'AB','nested_vars':b'X652','mixed':b'FirstAlex'}.get(case,b'First')
    return path,code,pc,payload,rendered



def child_catalog(base):
    path,root,pc,payload,rendered=build(base,2,'plain')
    original=json.loads(path.read_bytes());child=b'Child\0';scripts={1:root,2:child}
    path,_=make_catalog(base,scripts);catalog=json.loads(path.read_bytes())
    for key in ('actor_context','text_context','verb_context'):catalog[key]=original[key]
    row=catalog['verb_context']['rows'][1]
    row.update(name_pc=0,name_size=5,source={'view_id':2,'slot_generation':0,'code_sha256':sha256(child).hexdigest()})
    path.write_text(json.dumps(catalog,sort_keys=True)+'\n')
    return path,scripts,pc


def child_capture(q,path,scripts):
    raw=path.read_bytes();state=q.state();resources=json.loads(q.get('scumm-full-resources-json'))
    bank=load_full_scheduler_views(root_code=scripts[1],catalog_bytes=raw,state=state,resources=resources,root_view_id=1,script_bytes={2:scripts[2]})
    verbs=compose_verbs(catalog_bytes=raw,state=state,verbs=json.loads(q.get('scumm-full-verbs-json')),bank=bank)
    text=compose_text(catalog_bytes=raw,state=state,text=json.loads(q.get('scumm-full-text-json')),bank=bank)['text']
    journal=compose_events3(bank=bank,journal=json.loads(q.get('scumm-events3-json')),scene=state)
    return state,bank,verbs,text,journal

def main():
    p=argparse.ArgumentParser();p.add_argument('--qemu',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args();binary=sha256_file(a.qemu);cases=[]
    for version in (1,2):
      for case in ('plain','zero','zero_no_table','nonmatch','negative','wide','slot0','indirect','indirect15','indirect16','skip_type','skip_save','at','nested_vars','mixed','recursive','badvar','badvar_no_table','missing_table','missing_name'):
       baseline=None
       for mask in range(4):
        with tempfile.TemporaryDirectory(prefix='control5-') as tmp:
         path,code,pc,payload,rendered=build(Path(tmp),version,case)
         with QMP(a.qemu,version,code,40,full_catalog=path) as q:
          q.set('scumm-observation-mask',mask);q.set('scumm-observation-capacity',4096)
          initial,bank,actors,t0,_=capture(q,path,code);graph=read_candidates(q,bank)
          ins=next(n['instruction'] for n in graph['nodes'] if n['source']['pc']==pc)
          expect(ins['effect_domains'],['text','actor','ui','audio','variable','script','resource','verb'],'PRINT domains')
          expect([x for x in ins['effect_details'] if x.get('condition') in ('string_controls_4_5_6_7','name_control_5','verb_name_source')],[{'domain':'variable','access':'read','condition':'string_controls_4_5_6_7'},{'domain':'verb','access':'read','condition':'name_control_5'},{'domain':'resource','access':'read','condition':'verb_name_source'}],'PRINT verb source facts')
          v0=None
          if case not in ('missing_table','zero_no_table','badvar_no_table'):v0=compose_verbs(catalog_bytes=path.read_bytes(),state=initial,verbs=json.loads(q.get('scumm-full-verbs-json')),bank=bank)
          q.run();state,bank,actors,text,journal=capture(q,path,code)
          raw_verbs=None if v0 is None else json.loads(q.get('scumm-full-verbs-json'));raw_text=json.loads(q.get('scumm-full-text-json'))
          if case=='wide':expect(state['vars'][40],65537,'full-width selector remains untruncated')
          fault=5 if case in ('badvar','badvar_no_table') else 0;dep=case in ('recursive','missing_table');status=5 if fault else 6 if dep else 3
          prefix=4 if case=='nested_vars' else 3 if case in ('wide','mixed') else 2 if case in ('indirect','indirect15','indirect16') else 1
          expect((state['status'],state['fault'],state['pc'],state['retired']),(status,fault,pc if dep or fault else pc+len(payload)+3,prefix if dep or fault else prefix+2),'control 5 terminal')
          if dep or fault:
           expect(logical(text),logical(t0),'failed expansion preserves text')
           if dep:expect(state['blocked_reason'],'text_control_required' if case=='recursive' else 'text_name_context_required','precise missing authority')
          else:expect((text['charset_sha256'],text['instruction_pc']),(sha256(rendered+bytes(512-len(rendered))).hexdigest(),pc),'expanded text and PRINT source')
          if v0 is not None:
           current=compose_verbs(catalog_bytes=path.read_bytes(),state=state,verbs=json.loads(q.get('scumm-full-verbs-json')),bank=bank)
           expect((current['rows'],current['complement']),(v0['rows'],v0['complement']),'readonly verb authority')
          actual=logical(text)
          if baseline is None:baseline=deepcopy(actual)
          else:expect(actual,baseline,'mask invariance')
          obs=journal['observation'];expect((obs['dropped'],obs['exhausted']),([0,0],False),'no witness loss')
          witnesses=journal['witnesses'];expect(len([w for w in witnesses if w['channel']==0]),state['retired'] if mask&1 else 0,'retired witnesses')
          last_epochs=None if raw_verbs is None else (raw_verbs['verb_table_epoch'],raw_verbs['verb_table_generation'],raw_verbs['verb_complement_epoch'],raw_verbs['verb_complement_generation'])
          for reset in ('software','system'):
           if reset=='software':q.set('scumm-restart',True)
           else:q.reset()
           rs,rb,_,rt,_=capture(q,path,code);expect(logical(rt),logical(t0),reset+' text reset')
           if v0 is not None:
            reset_raw=json.loads(q.get('scumm-full-verbs-json'));now=tuple(reset_raw[k] for k in ('verb_table_epoch','verb_table_generation','verb_complement_epoch','verb_complement_generation'))
            expect(all(a>b for a,b in zip(now,last_epochs)),True,reset+' authority counters advance');last_epochs=now
            rv=compose_verbs(catalog_bytes=path.read_bytes(),state=rs,verbs=reset_raw,bank=rb)
            expect((rv['rows'],rv['complement']),(v0['rows'],v0['complement']),reset+' verb seeds')
           q.run();replay,rbank,_,rt,_=capture(q,path,code);expect((replay['status'],replay['fault'],logical(rt)),(status,fault,actual),reset+' replay')
           if v0 is not None:
            rv=compose_verbs(catalog_bytes=path.read_bytes(),state=replay,verbs=json.loads(q.get('scumm-full-verbs-json')),bank=rbank)
            expect((rv['rows'],rv['complement']),(v0['rows'],v0['complement']),reset+' replay readonly authority')
          cases.append({'case':case,'version':version,'dialect':'classic','mask':mask,'code_hex':code.hex(),'code_sha256':sha256(code).hexdigest(),'outcome':'fault' if fault else 'dependency' if dep else 'executed','status':status,'fault':fault,'pc':state['pc'],'retired':state['retired'],'catalog_sha256':sha256(path.read_bytes()).hexdigest(),'graph':graph,'state':deepcopy(state),'text':raw_text,'verbs':raw_verbs,'observation':deepcopy(obs),'witnesses':deepcopy(witnesses)})
    # Resource view 2 supplies an immutable name while root view 1 executes PRINT.
    for mask in range(4):
      with tempfile.TemporaryDirectory(prefix='control5-child-') as tmp:
       path,scripts,pc=child_catalog(Path(tmp))
       with QMP(a.qemu,2,scripts[1],40,full_catalog=path) as q:
        q.set('scumm-observation-mask',mask);q.set('scumm-observation-capacity',4096)
        initial,bank,verbs,t0,_=child_capture(q,path,scripts)
        graph=read_candidates(q,bank);expect(any(n['source']['pc']==pc and n['source']['kind']=='view' and n['source']['id']==1 for n in graph['nodes']),True,'root PRINT graph')
        start_pass(q);state,bank,current,text,journal=child_capture(q,path,scripts)
        raw_verbs=json.loads(q.get('scumm-full-verbs-json'));raw_text=json.loads(q.get('scumm-full-text-json'));raw_resources=json.loads(q.get('scumm-full-resources-json'))
        expect((state['status'],state['fault'],state['retired']),(3,0,3),'root completion')
        expect((current['rows'][1]['source']['view_id'],current['rows'][1]['source']['code_sha256'],text['source']['view_id'],text['charset_sha256']),(2,sha256(scripts[2]).hexdigest(),1,sha256(b'Child'+bytes(507)).hexdigest()),'child name and root text identity')
        witnesses=journal['witnesses'];expect(len([w for w in witnesses if w['channel']==0]),3 if mask&1 else 0,'child source retired witnesses')
        expect((journal['observation']['dropped'],journal['observation']['exhausted']),([0,0],False),'child journal loss')
        for reset in ('software','system'):
         if reset=='software':q.set('scumm-restart',True)
         else:q.reset()
         _,_,reset_verbs,reset_text,_=child_capture(q,path,scripts)
         expect((reset_verbs['rows'],logical(reset_text)),(verbs['rows'],logical(t0)),reset+' authority reset')
         start_pass(q);again,_,again_verbs,again_text,_=child_capture(q,path,scripts)
         expect((again['status'],again['fault'],again_verbs['rows'][1]['source']['view_id'],again_text['charset_sha256']),(3,0,2,sha256(b'Child'+bytes(507)).hexdigest()),reset+' child replay')
        cases.append({'case':'child_name_root_print','version':2,'dialect':'classic','mask':mask,'code_hex':scripts[1].hex(),'code_sha256':sha256(scripts[1]).hexdigest(),'outcome':'executed','status':state['status'],'fault':state['fault'],'pc':state['pc'],'retired':state['retired'],'catalog_sha256':sha256(path.read_bytes()).hexdigest(),'graph':graph,'state':deepcopy(state),'text':raw_text,'verbs':raw_verbs,'resources':raw_resources,'script_code_hex':{str(k):v.hex() for k,v in scripts.items()},'observation':deepcopy(journal['observation']),'witnesses':deepcopy(witnesses)})
    expect(sha256_file(a.qemu),binary,'binary unchanged')
    with a.output.open('x') as f:json.dump({'schema':'fdisbull-text-control5-native-2','binary_sha256':binary,'cases':cases,'qualification':'authored readonly verb authority; known absent first matching name expands empty; no historical name-read provenance'},f,indent=2);f.write('\n')
if __name__=='__main__':main()
