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

def create(base,version,high_x):
    path,_=setup(base,version,'pickup_direct');cat=json.loads(path.read_bytes())
    raw=bytearray((base/'room.bin').read_bytes())
    for off,x in ((64,5),(96,high_x)):
        raw[off+4:off+6]=(7).to_bytes(2,'little');raw[off+11]=x
    (base/'room.bin').write_bytes(raw);room_hash=sha256(raw).hexdigest()
    cat['resource_context']['tables']['room']['rows'][0]['sha256']=room_hash
    ctx=cat['object_context'];ctx['global_object_count']=8
    for profile in ctx['room_sources']:profile['resource_sha256']=room_hash
    for row in ctx['rows']:
        row['object_id']=7;src=row['source'];src['resource_sha256']=room_hash
        src['span_sha256']=sha256(raw[src['offset']:src['offset']+src['size']]).hexdigest()
    cat['object_table_count']=8
    cat['objects']=[dict(id=i,kind='foreground',table_index=i,owner=15 if i==7 else 0,state=0) for i in range(8)]
    code=bytes.fromhex('1a000700 432807 482809000a00 500700 14014100 180800 29070007 14014200 00')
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
    scene['position_result']=state['vars'][40]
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
     for high_x in (9,8):
      baseline=None
      for mask in range(4):
       with tempfile.TemporaryDirectory(prefix='scumm-world-inventory-print-') as tmp:
        path,code=create(Path(tmp),version,high_x)
        with QMP(a.qemu,version,code,40,full_catalog=path) as q:
         q.set('scumm-observation-mask',mask);q.set('scumm-observation-capacity',4096)
         before,bank,initial,ui0,actors0,text0=capture(q,path,code);initial_text=json.loads(q.get('scumm-full-text-json'));initial_object=json.loads(q.get('scumm-full-object-context-json'))
         graph=read_candidates(q,bank);expect(before['retired'],0,'static graph before execution')
         branch=next(n['instruction'] for n in graph['nodes'] if n['source']['pc']==7)
         expect({e['pc'] for e in branch['successors'] if e['kind'] in ('true','false')},{13,23},'CPU branch alternatives')
         query=next(n['instruction'] for n in graph['nodes'] if n['source']['pc']==4)
         expect((query['opcode'],query['effect_domains'],query['effect_access'],query['subject_operand']),(0x43,['actor','object','resource','variable'],'write',1),'CPU position source facts')
         domains={(n['source']['pc'],d) for n in graph['nodes'] for d in n['instruction']['effect_domains']}
         expect({(4,'object'),(4,'resource'),(13,'object'),(16,'text'),(23,'object'),(27,'text')}<=domains,True,'both scene arms are source potentials')
         expect(graph['qualification']['reachability_proven'],False,'static potentials do not prove reachability')
         q.run();state,bank,objects,ui,actors,text=capture(q,path,code);actual=logical(state,objects,ui,actors,text);picked=high_x==9
         expect((state['status'],state['fault'],state['pc'],state['retired']),(3,0,len(code),7 if picked else 6),'selected scene completion')
         expect(state['vars'][40],high_x,'position value comes from highest local copy')
         expect((objects['objects'][7]['owner'],objects['objects'][7]['state'],objects['context']['inventory_ids'][0]),(7,10 if picked else 0,7 if picked else 0),'current owner, state and inventory')
         expect((actors['context']['current_room'],actors['actors'][1]['room'],actors['context']['ego_actor'],actors['qualification']['ego_binding']),(2,1,65535,{'mode':'variable','index':0,'value':7}),'off-room actor and unresolved full-width ego binding')
         if picked:
          local=next(r for r in objects['context']['rows'] if r['copy_kind']==0 and r['slot']==1);copy=next(r for r in objects['context']['rows'] if r['copy_kind']==1 and r['slot']==0)
          expect((copy['object_id'],copy['source_local_slot'],copy['source_offset'],copy['source_size'],copy['source_sha256'],copy['copy_sha256']),(7,1,64,16,local['source_sha256'],local['copy_sha256']),'current copied OBCD binds exact local source and bytes')
         letter=b'A' if picked else b'B';print_pc=16 if picked else 27
         expect((text['actor_to_print'],text['charset_sha256'],text['instruction_pc'],text['text_start'],text['text_size']),(1,sha256(letter+bytes(511)).hexdigest(),print_pc,print_pc+2,2),'selected private text state and exact source span')
         rows=objects['journal']['witnesses'];obs=objects['journal']['observation'];expect((obs['dropped'],obs['exhausted']),([0,0],False),'complete observation accounting')
         disasm=[r for r in rows if r['channel']==0];expect(len(disasm),state['retired'] if mask&1 else 0,'mask-bound retired history')
         if mask&1:
          decision=next(r for r in disasm if r['pc']==7)
          expect((decision['branch_taken'],decision['next_pc']),(not picked,23 if not picked else 13),'source branch polarity and successor')
          position=next(r for r in disasm if r['pc']==4)
          expect((position['opcode'],position['resolved_signed'][1]),(0x43,7),'retired source query operand')
          pcs={r['pc'] for r in disasm};expect((13 in pcs,16 in pcs,23 in pcs,27 in pcs),(picked,picked,not picked,not picked),'only selected branch retired')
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
          q.run();st,_,obj,u,act,txt=capture(q,path,code);expect((st['status'],st['fault'],st['pc'],st['retired']),(3,0,len(code),7 if picked else 6),reset+' replay terminal');expect(logical(st,obj,u,act,txt),actual,reset+' replays scene')
         results.append({'version':version,'dialect':'classic','high_local_x':high_x,'mask':mask,'code_hex':code.hex(),'code_sha256':sha256(code).hexdigest(),'outcome':'executed','status':state['status'],'fault':state['fault'],'retired':state['retired'],'graph':graph,'scene':actual,'witnesses':deepcopy(rows),'passed':True})
    expect(sha256_file(a.qemu),binary,'binary unchanged')
    with a.output.open('x') as f:json.dump({'schema':'fdisbull-world-position-inventory-print-native-1','binary_sha256':binary,'cases':results,'qualification':'authored room2 model; current logical state, not rendered pixels, historical room slots or complete history'},f,indent=2);f.write('\n')
if __name__=='__main__':main()
