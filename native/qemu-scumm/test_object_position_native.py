#!/usr/bin/env python3
"""Source-authored object X/Y native checks; execution is owned by Studio.

Bad destination is the bounded native prevalidation policy, not a claim about
source-engine fault precedence. Matrix: 14 v0 and 34 each v1/v2 cases, each
with four observation masks (328 guest contexts).
"""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import tempfile

from scene_composition import read_candidates
from test_full_actor_native import context_rows
from test_native import QMP, expect, sha256_file
from test_object_preposition_native import fixture as base_fixture
from test_object_inventory_native import capture, logical

DETAILS = [
    {'domain':'actor','access':'read','condition':'actor_or_owner_position','target_operand':1},
    {'domain':'object','access':'read','condition':'object_position','target_operand':1},
    {'domain':'resource','access':'read','condition':'object_obcd_position','target_operand':1},
    {'domain':'variable','access':'write','condition':'query_result','target_operand':0},
]
V0_DETAILS = [{'domain':'actor','access':'read','condition':'typed_actor_position','target_operand':1},
              {'domain':'variable','access':'write','condition':'query_result','target_operand':0}]
ZERO_DETAILS = [{'domain':'variable','access':'write','condition':'query_result','target_operand':0}]

def move(version,index,value):
    return bytes((0x1a,index,value & 255)) if version==0 else bytes((0x1a,index))+int(value & 65535).to_bytes(2,'little')

def setup(base,version,name,axis,variable=False):
    path,_=base_fixture(base,'local',0x0b)
    cat=json.loads(path.read_bytes()); raw=bytearray((base/'room.bin').read_bytes())
    for off,x,y in ((64,5,3),(96,9,7)):
        raw[off+4:off+6]=(7).to_bytes(2,'little');raw[off+11]=x;raw[off+12]=y
    (base/'room.bin').write_bytes(raw);digest=sha256(raw).hexdigest()
    cat['resource_context']['tables']['room']['rows'][0]['sha256']=digest
    ctx=cat['object_context'];ctx['version']=version;ctx['global_object_count']=8
    for profile in ctx['room_sources']:
        profile['version']=version;profile['resource_sha256']=digest
    for row in ctx['rows']:
        row['object_id']=7;src=row['source'];src['version']=version;src['resource_sha256']=digest
        src['span_sha256']=sha256(raw[src['offset']:src['offset']+src['size']]).hexdigest()
    cat['object_table_count']=8
    cat['objects']=[dict(id=i,kind='foreground',table_index=i,owner=15 if i==7 else 0,state=0) for i in range(8)]
    actor=context_rows();actor['actors'][0].update(x=7,y=-8,room=2);actor['actors'][1].update(x=-7,y=9,room=2)
    actor['current_room']=2;cat['actor_context']=actor
    if name.startswith('inventory'):
        ctx['rows']=[deepcopy(ctx['rows'][0])];ctx['rows'][0].update(copy_kind=1,slot=0)
        ctx['inventory_ids']=[7];cat['objects'][7]['owner']=1
        if name=='inventory_offroom':actor['actors'][1]['room']=1
        if name=='inventory_unknown_room':actor['room_known']=False
        if name=='inventory_incomplete':ctx['inventory_complete']=False
    if name=='local_incomplete':ctx['local_complete']=False
    if name=='notfound':ctx['rows']=[];ctx['room_sources']=[]
    if name=='no_object':cat.pop('object_context')
    if name in ('no_actor','zero_no_actor','negative_no_actor','v0_wide_no_actor','bad_destination'):cat.pop('actor_context')
    if version==0:cat.pop('object_context',None)
    operand=1 if name=='actor' else 0 if name in ('zero_no_actor','v0_actor0') else 7
    prefix=b''
    if name in ('negative_no_actor','wide_positive','v0_wide_no_actor'):
        variable=True
        if name=='negative_no_actor':
            prefix=move(version,50,1)+(bytes((0x3a,50,2)) if version==0 else bytes.fromhex('3a320200'))
        elif version==0:prefix=move(version,50,255)+bytes((0x5a,50,2))
        else:prefix=bytes.fromhex('1a32ff7f5a32ff7f5a320300')
        operand=50
    elif variable:prefix=move(version,50,operand);operand=50
    opcode=({0:(0x47,0x27),1:(0x43,0x23),2:(0x43,0x23)}[version][axis]) | (0x80 if variable else 0)
    dest=255 if name=='bad_destination' else 40
    instruction=bytes((opcode,dest,operand));code=prefix+instruction+b'\0'
    cat.update(version=version,code_sha256=sha256(code).hexdigest(),code_size=len(code))
    path.write_text(json.dumps(cat,sort_keys=True)+'\n');return path,code,opcode,len(prefix)

def cases(version):
    if version==0:
        return [(n,a,v) for n in ('v0_actor0','actor','negative_no_actor','v0_wide_no_actor','bad_destination') for a in (0,1) for v in ((False,True) if n in ('v0_actor0','actor') else (False,))]
    return [(n,a,v) for n in ('local','actor','zero_no_actor','inventory','inventory_offroom','inventory_unknown_room','inventory_incomplete','local_incomplete','notfound','no_object','no_actor','negative_no_actor','wide_positive','bad_destination') for a in (0,1) for v in ((False,True) if n in ('local','actor','zero_no_actor') else (False,))]

def expected(name,axis):
    if name=='local':return (9,28)[axis]
    if name in ('actor','inventory'):return (-7,9)[axis]
    if name=='v0_actor0':return (7,-8)[axis]
    if name in ('zero_no_actor','negative_no_actor'):return 0
    if name in ('inventory_offroom','notfound','wide_positive'):return -1
    return None

def main():
    ap=argparse.ArgumentParser();ap.add_argument('--qemu',type=Path,required=True);ap.add_argument('--output',type=Path,required=True);args=ap.parse_args()
    assert not args.output.resolve().is_relative_to(Path(__file__).resolve().parents[2])
    binary=sha256_file(args.qemu);results=[]
    for version in (0,1,2):
      for name,axis,variable in cases(version):
       baseline=None
       for mask in range(4):
        with tempfile.TemporaryDirectory(prefix='scumm-position-') as tmp:
         path,code,opcode,query_pc=setup(Path(tmp),version,name,axis,variable)
         with QMP(args.qemu,version,code,20,full_catalog=path) as q:
          q.set('scumm-observation-mask',mask);q.set('scumm-observation-capacity',4096)
          initial,bank,before,ui=capture(q,path,code);graph=read_candidates(q,bank)
          node=next(n['instruction'] for n in graph['nodes'] if n['instruction']['pc']==query_pc)
          if version and name=='zero_no_actor' and not variable:
           expect((node['effect_domains'],node['effect_access'],node['subject_operand'],node['effect_details']),(['variable'],'write',0,ZERO_DETAILS),'zero metadata')
          elif version:
           expect((node['effect_domains'],node['effect_access'],node['subject_operand'],node['effect_details']),(['actor','object','resource','variable'],'write',1,DETAILS),'position metadata')
          else:
           expect((node['effect_domains'],node['effect_access'],node['subject_operand'],node['effect_details']),(['actor','variable'],'write',1,V0_DETAILS),'v0 position metadata')
          q.run();state,bank,after,after_ui=capture(q,path,code)
          fail=name in ('inventory_unknown_room','inventory_incomplete','local_incomplete','no_object','no_actor','bad_destination','v0_wide_no_actor')
          status=5 if name in ('bad_destination','v0_wide_no_actor') else 6 if fail else 3
          fault=5 if name=='bad_destination' else 6 if name=='v0_wide_no_actor' else 0
          prefixes=3 if name=='wide_positive' else 2 if name in ('negative_no_actor','v0_wide_no_actor') else 1 if variable else 0
          expect((state['status'],state['fault'],state['retired'],state['pc']),(status,fault,prefixes if fail else prefixes+2,query_pc if fail else len(code)),'terminal')
          if not fail:expect(state['vars'][40],expected(name,axis),'actual coordinate')
          else:
           expect(state['vars'][40],initial['vars'][40],'failed query preserves destination')
           expect(after['objects'],before['objects'],'failed query preserves objects')
           expect(after['context'],before['context'],'failed query preserves object context')
           expect(after['resources'],before['resources'],'failed query preserves resources')
          if name=='local':
           row=next(r for r in after['context']['rows'] if r['copy_kind']==0 and r['slot']==2)
           expect((row['object_id'],row['source_offset'],row['source_size']),(7,96,16),'selected local source')
          if name in ('negative_no_actor','wide_positive','v0_wide_no_actor'):expect(state['vars'][50],-1 if name=='negative_no_actor' else 257 if version==0 else 65537,'full operand')
          if name in ('inventory_unknown_room','inventory_incomplete','local_incomplete','no_object'):
           reason='object_position_room_context_required' if name=='inventory_unknown_room' else 'object_position_context_required'
           needs={'inventory_unknown_room':2,'inventory_incomplete':16,'local_incomplete':8,'no_object':4}[name]
           expect((state['blocked_reason'],state['pending_position_needs'],state['pending_actor_needs']),(reason,needs,0),'position dependency')
          expect(after['journal']['observation']['exhausted'],False,'observer accepted');expect(after['journal']['observation']['dropped'],[0,0],'no journal drops')
          disasm=[r for r in after['journal']['witnesses'] if r['channel']==0]
          expect(len(disasm),state['retired'] if mask&1 else 0,'retired witnesses')
          if mask&1 and not fail:
           insn=next(r for r in disasm if r['pc']==query_pc)
           if variable:expect(insn['resolved_signed'][1],state['vars'][50],'full-width resolved witness')
          snapshot=logical(state,after,after_ui)
          if baseline is None:baseline=snapshot
          else:expect(snapshot,baseline,'mask invariant')
          witnesses=deepcopy(after['journal']['witnesses'])
          for reset in ('software','system'):
           if reset=='software':q.set('scumm-restart',True)
           else:q.reset()
           restored,rbank,packet,rui=capture(q,path,code)
           expect(logical(restored,packet,rui),logical(initial,before,ui),reset+' reset')
           q.run();replayed,_,packet,rui=capture(q,path,code)
           expect(logical(replayed,packet,rui),snapshot,reset+' replay')
         results.append(dict(case=name,axis='x' if axis==0 else 'y',opcode=opcode,mask=mask,version=version,dialect='classic',code_hex=code.hex(),code_sha256=sha256(code).hexdigest(),outcome='fault' if status==5 else 'dependency' if status==6 else 'executed',status=status,fault=fault,retired=state['retired'],witnesses=witnesses,passed=True))
    expect(sha256_file(args.qemu),binary,'binary unchanged')
    with args.output.open('x') as out:json.dump(dict(schema='fdisbull-object-position-native-1',binary_sha256=binary,cases=results),out,indent=2);out.write('\n')
if __name__=='__main__':main()
