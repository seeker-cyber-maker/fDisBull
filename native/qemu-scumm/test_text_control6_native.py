#!/usr/bin/env python3
"""Independent Classic actor-name substitution; guest owner executes.

Dependency/status expectations are provisional until the native control-6
adapter is integrated. No object-name override or nested-control expansion is
claimed. The initial absent actor-name table is an authored model state.
"""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import tempfile
from actor_names_composition import compose_actor_names
from events3_composition import load_full_scheduler_views,compose_events3
from scene_composition import read_candidates
from test_full_actor_native import context_rows
from test_full_scheduler_native import make_catalog,start_pass
from test_native import QMP,expect,sha256_file
from test_text_print_native import make as print_make,capture as print_capture,logical as print_logical,move
from test_dialog_narrator_native import make as narrator_make,capture as narrator_capture,logical as narrator_logical


def build(base,version,case,narrator=False):
    if narrator:path,_,_=narrator_make(base,version,'plain')
    else:path,_,_,_,_=print_make(base,version,'direct')
    cat=json.loads(path.read_bytes());cat.setdefault('actor_context',context_rows())
    actor=cat['actor_context'];actor.update(names_enabled=True,name_translation=False)
    name={'plain':b'Alex','at':b'A@B','empty':b'', 'nested':b'A\xff\x01','nested_vars':b'X\xff\x04\x0e\x00\xff\x07\x0e\x00','nested_recursive':b'X\xff\x05\x28\x00','nested_badvar':b'X\xff\x04\xff\xff'} .get(case,b'Alex')
    prefix=b''
    if case not in ('absent','no_names','zero','object'):
        prefix=bytes.fromhex('13010003')+name+b'\0'
    if case=='no_names':actor.pop('names_enabled');actor.pop('name_translation')
    if case=='indirect':prefix+=move(version,14,40)+move(version,40,1);selector=14
    elif case=='bad_indirect':prefix+=move(version,14,-1);selector=14
    else:
        value=0 if case=='zero' else 7 if case=='object' else -1 if case=='negative_actor' else 1
        prefix+=move(version,42,value);selector=42
    if case=='nested_vars':prefix+=move(version,14,40)+move(version,40,65)+move(version,15,0)
    pc=len(prefix);payload=bytes((6,selector,0));code=prefix+bytes((0x14,255 if narrator else 1))+payload+b'\0'
    cat.update(code_sha256=sha256(code).hexdigest(),code_size=len(code));path.write_text(json.dumps(cat,sort_keys=True)+'\n')
    rendered={'plain':b'Alex','at':b'AB','empty':b'','absent':b'','zero':b'','indirect':b'Alex','nested':b'A\xff\x01','nested_vars':b'X65('}.get(case)
    return path,code,pc,payload,rendered


def capture(q,path,code,narrator,names_enabled=True):
    if narrator:
        state,bank,audio,text,dialog,speech,journal=narrator_capture(q,path,code)
        logical=narrator_logical(audio,text,dialog,speech)
    else:
        state,bank,actors,text,journal=print_capture(q,path,code)
        logical={'text':print_logical(text),'actors':deepcopy(actors['actors'])};dialog=None
    names=None
    if names_enabled:names=compose_actor_names(catalog_bytes=path.read_bytes(),state=state,names=json.loads(q.get('scumm-full-actor-names-json')),bank=bank)['names']
    return state,bank,text,journal,logical,dialog,names


def cross_view(base):
    # Root starts child immediately; child owns name and root resumes PRINT.
    scripts={1:bytes.fromhex('4202 1a2a0100 1401062a00 00'),2:bytes.fromhex('13010003416c65780000')}
    path,_=make_catalog(base,scripts);cat=json.loads(path.read_bytes());actor=context_rows();actor.update(names_enabled=True,name_translation=False);cat['actor_context']=actor
    cat['text_context']={'plain_conversion_profile':True,'enhancements_disabled':True,'translation_disabled':True,'screen_width':320,'charset_initial':'zero','actor_to_print':0,'xpos':7,'ypos':8,'right':300,'center':True,'overhead':True}
    path.write_text(json.dumps(cat,sort_keys=True)+'\n');return path,scripts


def main():
 p=argparse.ArgumentParser();p.add_argument('--qemu',type=Path,required=True);p.add_argument('--output',type=Path,required=True);args=p.parse_args()
 assert not args.output.resolve().is_relative_to(Path(__file__).resolve().parents[2]);binary=sha256_file(args.qemu);cases=[]
 for version in (1,2):
  for case in ('plain','at','empty','absent','zero','indirect','bad_indirect','negative_actor','object','nested','nested_vars','nested_recursive','nested_badvar','no_names'):
   for narrator in ((False,True) if case=='plain' else (False,)):
    baseline=None
    for mask in range(4):
     with tempfile.TemporaryDirectory(prefix='scumm-control6-') as tmp:
      path,code,pc,payload,rendered=build(Path(tmp),version,case,narrator);enabled=case!='no_names'
      with QMP(args.qemu,version,code,40,full_catalog=path) as q:
       q.set('scumm-observation-mask',mask);q.set('scumm-observation-capacity',4096)
       before,bank,t0,_,initial,d0,n0=capture(q,path,code,narrator,enabled);graph=read_candidates(q,bank)
       node=next(n['instruction'] for n in graph['nodes'] if n['source']['pc']==pc)
       details=node['effect_details'];expect([x for x in details if x.get('condition') in ('string_controls_4_5_6_7','name_control_5','verb_name_source','name_control_6','actor_name_source')],[{'domain':'variable','access':'read','condition':'string_controls_4_5_6_7'},{'domain':'verb','access':'read','condition':'name_control_5'},{'domain':'resource','access':'read','condition':'verb_name_source'},{'domain':'actor','access':'read','condition':'name_control_6'},{'domain':'resource','access':'read','condition':'actor_name_source'}],'name control source facts')
       q.run();state,bank,text,journal,actual,dialog,names=capture(q,path,code,narrator,enabled)
       failure=case in ('bad_indirect','negative_actor','object','nested_recursive','nested_badvar','no_names');fault=5 if case in ('bad_indirect','nested_badvar') else 6 if case=='negative_actor' else 0;status=5 if fault else 6 if failure else 3
       prefix=(1 if case not in ('absent','no_names','zero','object') else 0)+(2 if case=='indirect' else 1)+(3 if case=='nested_vars' else 0)
       expect((state['status'],state['fault'],state['pc'],state['retired']),(status,fault,pc if failure else len(code),prefix if failure else prefix+2),'terminal')
       if failure:
        if not fault:expect(state['blocked_reason'],'text_control_required' if case=='nested_recursive' else 'text_name_context_required','precise unresolved name')
        expect(print_logical(text),print_logical(t0),'failed conversion preserves text')
       else:
        expected=rendered+bytes(512-len(rendered))
        expect((text['charset_sha256'],text['instruction_pc'],text['text_start'],text['text_size']),(sha256(expected).hexdigest(),pc,pc+2,len(payload)),'resolved name and source')
        if narrator:expect((dialog['message']['have_msg'],state['vars'][7]),(1,len(rendered)),'narrator logical count')
       if names is not None and case not in ('absent','zero','object'):
        entry=names[1];expect((entry['present'],entry['source']['view_id'],entry['source']['code_sha256'],entry['start']),(True,1,sha256(code).hexdigest(),4),'actor name owns source view')
       rows=journal['witnesses'];expect((journal['observation']['dropped'],journal['observation']['exhausted']),([0,0],False),'observer intact')
       expect(len([r for r in rows if r['channel']==0]),state['retired'] if mask&1 else 0,'retirement witnesses')
       if baseline is None:baseline=deepcopy(actual)
       else:expect(actual,baseline,'mask invariance')
       for reset in ('software','system'):
        if reset=='software':q.set('scumm-restart',True)
        else:q.reset()
        _,_,_,_,reset_state,_,reset_names=capture(q,path,code,narrator,enabled);expect(reset_state,initial,reset+' initial state')
        if enabled:expect(reset_names[1]['present'],False,reset+' actor name reset')
        q.run();again,_,_,_,replayed,_,_=capture(q,path,code,narrator,enabled);expect((again['status'],again['fault'],replayed),(status,fault,actual),reset+' replay')
       cases.append(dict(case=case,narrator=narrator,version=version,dialect='classic',mask=mask,code_hex=code.hex(),code_sha256=sha256(code).hexdigest(),outcome='fault' if fault else 'dependency' if failure else 'executed',status=status,fault=fault,retired=state['retired'],witnesses=deepcopy(rows),passed=True))
 # Cross-view scheduler case is authored separately below; it binds the name's
 # child source, not the root PRINT view, before comparing the private digest.
 for mask in range(4):
  with tempfile.TemporaryDirectory(prefix='scumm-control6-views-') as tmp:
   path,scripts=cross_view(Path(tmp));raw=path.read_bytes();root=scripts[1]
   with QMP(args.qemu,2,root,30,full_catalog=path) as q:
    q.set('scumm-observation-mask',mask);q.set('scumm-observation-capacity',4096);start_pass(q);state=q.state()
    resources=json.loads(q.get('scumm-full-resources-json'));bank=load_full_scheduler_views(root_code=root,catalog_bytes=raw,state=state,resources=resources,root_view_id=1,script_bytes={2:scripts[2]})
    names=compose_actor_names(catalog_bytes=raw,state=state,names=json.loads(q.get('scumm-full-actor-names-json')),bank=bank)['names'];entry=names[1]
    from text_context_composition import compose_text
    text=compose_text(catalog_bytes=raw,state=state,text=json.loads(q.get('scumm-full-text-json')),bank=bank)['text']
    expect((entry['source']['view_id'],entry['source']['code_sha256'],text['source']['view_id'],text['charset_sha256']),(2,sha256(scripts[2]).hexdigest(),1,sha256(b'Alex'+bytes(508)).hexdigest()),'name child view and PRINT root view')
    expect((state['status'],state['fault'],state['retired']),(3,0,6),'nested child completion')
    journal=compose_events3(bank=bank,journal=json.loads(q.get('scumm-events3-json')),scene=state);rows=journal['witnesses']
    expect(len([r for r in rows if r['channel']==0]),6 if mask&1 else 0,'cross-view retirements')
    for reset in ('software','system'):
     if reset=='software':q.set('scumm-restart',True)
     else:q.reset()
     initial=q.state();reset_resources=json.loads(q.get('scumm-full-resources-json'))
     reset_bank=load_full_scheduler_views(root_code=root,catalog_bytes=raw,state=initial,resources=reset_resources,root_view_id=1,script_bytes={2:scripts[2]})
     reset_names=compose_actor_names(catalog_bytes=raw,state=initial,names=json.loads(q.get('scumm-full-actor-names-json')),bank=reset_bank)['names']
     reset_text=compose_text(catalog_bytes=raw,state=initial,text=json.loads(q.get('scumm-full-text-json')),bank=reset_bank)['text']
     expect((reset_names[1]['present'],reset_text['has_source'],reset_text['charset_sha256']),(False,False,sha256(bytes(512)).hexdigest()),reset+' cleared name and text')
     start_pass(q);again=q.state();expect((again['status'],again['fault'],again['retired']),(3,0,6),reset+' cross-view replay')
     replay_resources=json.loads(q.get('scumm-full-resources-json'));replay_bank=load_full_scheduler_views(root_code=root,catalog_bytes=raw,state=again,resources=replay_resources,root_view_id=1,script_bytes={2:scripts[2]})
     replay_name=compose_actor_names(catalog_bytes=raw,state=again,names=json.loads(q.get('scumm-full-actor-names-json')),bank=replay_bank)['names'][1]
     replay_text=compose_text(catalog_bytes=raw,state=again,text=json.loads(q.get('scumm-full-text-json')),bank=replay_bank)['text']
     expect((replay_name['source']['view_id'],replay_name['source']['code_sha256'],replay_text['source']['view_id'],replay_text['charset_sha256']),(2,sha256(scripts[2]).hexdigest(),1,sha256(b'Alex'+bytes(508)).hexdigest()),reset+' replay source binding')
    cases.append(dict(case='child_name_root_print',version=2,dialect='classic',mask=mask,code_hex=root.hex(),code_sha256=sha256(root).hexdigest(),outcome='executed',status=state['status'],fault=state['fault'],retired=state['retired'],witnesses=deepcopy(rows),passed=True))
 expect(sha256_file(args.qemu),binary,'binary unchanged')
 with args.output.open('x') as f:json.dump(dict(schema='fdisbull-text-control6-native-1',binary_sha256=binary,cases=cases,qualification='current source-bound actor-name and text snapshots; historical per-control selector/name-view provenance is not established'),f,indent=2);f.write('\n')
if __name__=='__main__':main()
