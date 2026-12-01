#!/usr/bin/env python3
"""CPU-selected authored room scene; sole guest owner runs this fixture."""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import tempfile
from events3_composition import SceneInputError,compose_full_snapshot
from full_actor_composition import compose_full_actors
from object_context_composition import bind_object_context
from scene_composition import read_candidates
from test_native import QMP,expect,sha256_file
from test_object_inventory_native import setup,capture as inventory_capture,logical as inventory_logical
from text_context_composition import compose_text,text_snapshot_bytes

def create(base,version,class_mask):
    path,_=setup(base,version,'pickup_direct');cat=json.loads(path.read_bytes())
    code=bytes.fromhex('1a000700 1d0100')+bytes((class_mask,))+bytes.fromhex('0a00 500100 14014100 180800 29010007 14014200 00')
    cat['code_sha256']=sha256(code).hexdigest();cat['code_size']=len(code)
    cat['actor_context']['current_room']=2;cat['actor_context']['actors'][1]['room']=1;cat['actor_context']['ego_var']=0
    cat['text_context']={'plain_conversion_profile':True,'enhancements_disabled':True,'translation_disabled':True,'screen_width':320,'charset_initial':'zero','actor_to_print':0,'xpos':7,'ypos':8,'right':300,'center':True,'overhead':True}
    path.write_text(json.dumps(cat,sort_keys=True)+'\n');return path,code

def capture(q,path,code):
    state,bank,objects,ui=inventory_capture(q,path,code);raw=path.read_bytes()
    actors=compose_full_actors(code=code,catalog_bytes=raw,state=state,actors=json.loads(q.get('scumm-full-actors-json')))
    text=compose_text(catalog_bytes=raw,state=state,bank=bank,text=json.loads(q.get('scumm-full-text-json')))['text']
    return state,bank,objects,ui,actors,text

def logical(state,objects,ui,actors,text):
    scene=inventory_logical(state,objects,ui);scene.pop('vars')
    scene['actor_room']=actors['actors'][1]['room'];scene['current_room']=actors['context']['current_room']
    scene['text']={k:deepcopy(text[k]) for k in ('actor_to_print','xpos','ypos','right','center','overhead','has_source','charset_sha256','source','instruction_pc','text_start','text_size','source_slot','source_slot_generation')}
    return scene

def rejects(fn,label):
    try:fn()
    except (SceneInputError,ValueError):return
    raise AssertionError(label+' accepted')

def main():
    p=argparse.ArgumentParser();p.add_argument('--qemu',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args()
    assert not a.output.resolve().is_relative_to(Path(__file__).resolve().parents[2]);binary=sha256_file(a.qemu);results=[]
    for version in (1,2):
     for class_mask in (1,4):
      baseline=None
      for mask in range(4):
       with tempfile.TemporaryDirectory(prefix='scumm-world-inventory-print-') as tmp:
        path,code=create(Path(tmp),version,class_mask)
        with QMP(a.qemu,version,code,40,full_catalog=path) as q:
         q.set('scumm-observation-mask',mask);q.set('scumm-observation-capacity',4096)
         before,bank,initial,ui0,actors0,text0=capture(q,path,code);initial_text=json.loads(q.get('scumm-full-text-json'));initial_object=json.loads(q.get('scumm-full-object-context-json'))
         graph=read_candidates(q,bank);expect(before['retired'],0,'static graph before execution')
         branch=next(n['instruction'] for n in graph['nodes'] if n['source']['pc']==4)
         expect({e['pc'] for e in branch['successors'] if e['kind'] in ('true','false')},{10,20},'CPU branch alternatives')
         domains={(n['source']['pc'],d) for n in graph['nodes'] for d in n['instruction']['effect_domains']}
         expect({(4,'object'),(10,'object'),(13,'text'),(20,'object'),(24,'text')}<=domains,True,'both scene arms are source potentials')
         expect(graph['qualification']['reachability_proven'],False,'static potentials do not prove reachability')
         q.run();state,bank,objects,ui,actors,text=capture(q,path,code);actual=logical(state,objects,ui,actors,text);picked=class_mask==1
         expect((state['status'],state['fault'],state['pc'],state['retired']),(3,0,len(code),6 if picked else 5),'selected scene completion')
         expect((objects['objects'][1]['owner'],objects['objects'][1]['state'],objects['context']['inventory_ids'][0]),(7,10 if picked else 0,1 if picked else 0),'current owner, state and inventory')
         expect((actors['context']['current_room'],actors['actors'][1]['room'],actors['context']['ego_actor'],actors['qualification']['ego_binding']),(2,1,65535,{'mode':'variable','index':0,'value':7}),'off-room actor and unresolved full-width ego binding')
         if picked:
          local=next(r for r in objects['context']['rows'] if r['copy_kind']==0 and r['slot']==1);copy=next(r for r in objects['context']['rows'] if r['copy_kind']==1 and r['slot']==0)
          expect((copy['object_id'],copy['source_local_slot'],copy['source_offset'],copy['source_size'],copy['source_sha256'],copy['copy_sha256']),(1,1,64,16,local['source_sha256'],local['copy_sha256']),'current copied OBCD binds exact local source and bytes')
         letter=b'A' if picked else b'B';print_pc=13 if picked else 24
         expect((text['actor_to_print'],text['charset_sha256'],text['instruction_pc'],text['text_start'],text['text_size']),(1,sha256(letter+bytes(511)).hexdigest(),print_pc,print_pc+2,2),'selected private text state and exact source span')
         rows=objects['journal']['witnesses'];obs=objects['journal']['observation'];expect((obs['dropped'],obs['exhausted']),([0,0],False),'complete observation accounting')
         disasm=[r for r in rows if r['channel']==0];expect(len(disasm),state['retired'] if mask&1 else 0,'mask-bound retired history')
         if mask&1:
          pcs={r['pc'] for r in disasm};expect((10 in pcs,13 in pcs,20 in pcs,24 in pcs),(picked,picked,not picked,not picked),'only selected branch retired')
         if mask&2:
          changes=[r['change'] for r in rows if r['channel']==1];expect(any(x['domain']=='text' and x['field']==7 for x in changes),True,'typed selected text source event')
          if picked:expect(any(x['domain']=='object' and x['field']==20 for x in changes),True,'source-bound inventory copy event')
         raw=path.read_bytes();bad_text=json.loads(q.get('scumm-full-text-json'));bad_text['charset_sha256']='0'*64
         rejects(lambda:compose_text(catalog_bytes=raw,state=state,text=bad_text,bank=bank),'altered text')
         rejects(lambda:compose_text(catalog_bytes=raw,state=state,text=initial_text,bank=bank),'mixed text checkpoint')
         forged=json.loads(q.get('scumm-full-text-json'));forged['source']['code_sha256']='f'*64;forged['text_sha256']=sha256(text_snapshot_bytes(forged)).hexdigest();forged_state=deepcopy(state);forged_state['text_sha256']=forged['text_sha256']
         rejects(lambda:compose_text(catalog_bytes=raw,state=forged_state,text=forged,bank=bank),'forged source with recomputed digest')
         snapshot=compose_full_snapshot(code=code,catalog_bytes=raw,state=state,objects=json.loads(q.get('scumm-full-objects-json')))
         altered=json.loads(q.get('scumm-full-object-context-json'));altered['rows'][0]['preposition_byte']^=1
         rejects(lambda:bind_object_context(catalog_bytes=raw,state=state,object_context=altered,bank=bank,object_snapshot=snapshot),'altered object')
         rejects(lambda:bind_object_context(catalog_bytes=raw,state=state,object_context=initial_object,bank=bank,object_snapshot=snapshot),'mixed object checkpoint')
         bad_actor=json.loads(q.get('scumm-full-actors-json'));bad_actor['actors'][1]['room']=2
         rejects(lambda:compose_full_actors(code=code,catalog_bytes=raw,state=state,actors=bad_actor),'altered actor')
         if baseline is None:baseline=deepcopy(actual)
         else:expect(actual,baseline,'logical scene independent of capture mask')
         original=logical(before,initial,ui0,actors0,text0)
         for reset in ('software','system'):
          if reset=='software':q.set('scumm-restart',True)
          else:q.reset()
          st,_,obj,u,act,txt=capture(q,path,code);expect((st['pc'],st['retired'],st['status'],st['fault']),(0,0,0,0),reset+' initial checkpoint');expect(logical(st,obj,u,act,txt),original,reset+' restores scene')
          q.run();st,_,obj,u,act,txt=capture(q,path,code);expect((st['status'],st['fault'],st['pc'],st['retired']),(3,0,len(code),6 if picked else 5),reset+' replay terminal');expect(logical(st,obj,u,act,txt),actual,reset+' replays scene')
         results.append({'version':version,'dialect':'classic','class_mask':class_mask,'mask':mask,'code_hex':code.hex(),'code_sha256':sha256(code).hexdigest(),'outcome':'executed','status':state['status'],'fault':state['fault'],'retired':state['retired'],'graph':graph,'scene':actual,'witnesses':deepcopy(rows),'passed':True})
    expect(sha256_file(a.qemu),binary,'binary unchanged')
    with a.output.open('x') as f:json.dump({'schema':'fdisbull-world-inventory-print-native-1','binary_sha256':binary,'cases':results,'qualification':'authored room2 model; current logical state, not rendered pixels, historical room slots or complete history'},f,indent=2);f.write('\n')
if __name__=='__main__':main()
