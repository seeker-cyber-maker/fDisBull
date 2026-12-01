#!/usr/bin/env python3
"""Independent full-profile getOwner checks; guest launch belongs to Studio.

Invalid destination is native prevalidation, not source fault precedence.
V0 command-object absence is a bounded native dependency boundary.
No OBCD, resource or actor context is supplied.
"""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import tempfile
from events3_composition import load_full_view,compose_full_snapshot,compose_events3
from scene_composition import read_candidates
from test_native import QMP,expect,sha256_file,CheckFailure

OWNER={'domain':'object','access':'read','condition':'object_owner','target_operand':1}
FALLBACK={'domain':'control','access':'read','condition':'zero_object_command_fallback'}
WRITE={'domain':'variable','access':'write','condition':'query_result','target_operand':0}

def move(v,i,x):return bytes((0x1a,i))+int(x& (255 if v==0 else 65535)).to_bytes(1 if v==0 else 2,'little')
def add(v,i,x):return bytes((0x5a,i))+int(x& (255 if v==0 else 65535)).to_bytes(1 if v==0 else 2,'little')
def build(base,version,name,variable):
    value=0 if name in ('zero','v0_command','v0_zero_no_table') else 3 if name=='owner255' else 65535 if name=='signed_direct' else 1
    prefix=b''
    if name in ('negative','negative_no_table'):prefix=move(version,50,1)+bytes((0x3a,50,2)) if version==0 else move(version,50,-1);variable=True
    elif name=='wide':prefix=move(version,50,255)+add(version,50,2) if version==0 else move(version,50,32767)+add(version,50,32767)+add(version,50,3);variable=True
    elif name=='past_end':value=4
    if variable and not prefix:prefix=move(version,50,value)
    opcode=(0xf3 if variable else 0x73) if version==0 else (0x90 if variable else 0x10)
    arg=bytes((50,)) if variable else value.to_bytes(1 if version==0 else 2,'little')
    dest=255 if name=='bad_destination' else 40;pc=len(prefix);code=prefix+bytes((opcode,dest))+arg+b'\0'
    cat={'schema':'fdisbull-scumm-full-catalog-1','version':version,'dialect':'classic','code_sha256':sha256(code).hexdigest(),'code_size':len(code),'variable_count':128,'cutscene_exit_key':40 if name=='hook' else -1,'game_hooks':'none','resources':[],
         'object_table_count':4,'copy_protection':True,'objects':[{'id':i,'kind':'foreground','table_index':i,'owner':o,'state':0} for i,o in enumerate((9,4,15,255))]}
    if name in ('no_table','negative_no_table','v0_zero_no_table'):
        cat.pop('object_table_count');cat.pop('objects');cat.pop('copy_protection')
    elif name=='empty_table':cat.update(object_table_count=0,objects=[])
    path=base/'catalog.json';path.write_text(json.dumps(cat,sort_keys=True)+'\n');return path,code,pc,opcode

def bind_objects_input(catalog,state,packet):
    # The generic composer models count-zero as objects=None. Validate the
    # actual zero-row getter here; catalog presence still distinguishes a
    # declared empty authority from an omitted table for the guest oracle.
    count=catalog.get('object_table_count',0)
    if count:return packet
    expect((packet.get('schema'),packet.get('catalog_sha256'),packet.get('count'),packet.get('objects'),packet.get('object_table_sha256')),
           ('fdisbull-scumm-full-objects-1',state['catalog_sha256'],0,[],sha256(b'').hexdigest()),'empty object getter')
    expect(type(packet.get('count')),int,'empty object count type')
    for k in ('epoch','control_generation','retired','pc','view_id'):
        expect(type(packet.get(k)),int,'empty object checkpoint type '+k);expect(packet[k],state[k],'empty object checkpoint '+k)
    return None

def capture(q,path,code):
    raw=path.read_bytes();catalog=json.loads(raw);state=json.loads(q.get('scumm-full-state-json'));bank=load_full_view(code,raw,state)
    packet=json.loads(q.get('scumm-full-objects-json'));obj_input=bind_objects_input(catalog,state,packet)
    objects=compose_full_snapshot(code=code,catalog_bytes=raw,state=state,objects=obj_input)
    journal=compose_events3(bank=bank,journal=json.loads(q.get('scumm-events3-json')),scene=state)
    return state,bank,objects['scaffold']['objects'],journal

def main():
    ap=argparse.ArgumentParser();ap.add_argument('--qemu',type=Path,required=True);ap.add_argument('--output',type=Path,required=True);a=ap.parse_args();assert not a.output.resolve().is_relative_to(Path(__file__).resolve().parents[2]);binary=sha256_file(a.qemu);cases=[]
    for version in (0,1,2):
     for name,variable in [('direct',False),('variable',True),('zero',False),('zero',True),('hook',False),('owner255',False),('negative',True),('negative_no_table',True),('wide',True),('past_end',False),('bad_destination',False),('no_table',False),('empty_table',False)]+([('v0_zero_no_table',False)] if version==0 else [])+([] if version==0 else [('signed_direct',False)]):
      actual_name='v0_command' if version==0 and name=='zero' else name;baseline=None
      for mask in range(4):
       with tempfile.TemporaryDirectory(prefix='scumm-owner-getter-') as tmp:
        path,code,pc,opcode=build(Path(tmp),version,actual_name,variable)
        with QMP(a.qemu,version,code,20,full_catalog=path) as q:
         q.set('scumm-observation-mask',mask);q.set('scumm-observation-capacity',4096)
         initial,bank,initial_objects,_=capture(q,path,code);graph=read_candidates(q,bank);insn=next(n['instruction'] for n in graph['nodes'] if n['source']['pc']==pc)
         fallback=version==0 and (variable or actual_name in ('v0_command','v0_zero_no_table'));details=[OWNER]+([FALLBACK] if fallback else [])+[WRITE];domains=['object']+(['control'] if fallback else [])+['variable']
         expect((insn['effect_domains'],insn['effect_access'],insn['subject_operand'],insn['effect_details']),(domains,'write',1,details),'source getter facts')
         candidate=next(c for c in graph['scene_candidates'] if c['anchor']['pc']==pc);expect((candidate['effect_domains'],candidate['effect_details']),(domains,details),'source scene candidate')
         q.run();state,bank,objects,journal=capture(q,path,code);prefix=3 if name=='wide' and version else 2 if name in ('negative','negative_no_table','wide') and version==0 else 1 if variable else 0
         failure=name in ('negative','negative_no_table','wide','past_end','bad_destination','signed_direct','no_table','empty_table') or actual_name in ('v0_command','v0_zero_no_table');status=6 if actual_name in ('v0_command','v0_zero_no_table','no_table') else 5 if failure else 3;fault=5 if name=='bad_destination' else 13 if failure and status==5 else 0
         expect((state['status'],state['fault'],state['pc'],state['retired']),(status,fault,pc if failure else len(code),prefix if failure else prefix+2),'getter terminal')
         if failure:expect(state['vars'][40],initial['vars'][40],'failed getter preserves destination')
         else:expect(state['vars'][40],9 if name=='zero' else 27 if name=='hook' else 255 if name=='owner255' else 4,'owner/result hook')
         if name in ('negative','negative_no_table','wide'):expect(state['vars'][50],-1 if name in ('negative','negative_no_table') else 257 if version==0 else 65537,'full signed operand')
         if status==6:expect(state['blocked_reason'],'object_command_object_required' if actual_name in ('v0_command','v0_zero_no_table') else 'object_owner_table_required','precise owner dependency')
         expect(objects,initial_objects,'owner table unchanged')
         expect((journal['observation']['dropped'],journal['observation']['exhausted']),([0,0],False),'no observation loss')
         rows=journal['witnesses'];disasm=[x for x in rows if x['channel']==0];expect(len(disasm),state['retired'] if mask&1 else 0,'exact retired witnesses')
         if variable and mask&1 and not failure:expect(next(r for r in disasm if r['pc']==pc)['resolved_signed'][1],state['vars'][50],'resolved owner witness')
         logical=(deepcopy(state['vars']),deepcopy(objects));baseline=logical if baseline is None else baseline;expect(logical,baseline,'mask invariant state')
         for reset in ('software','system'):
          if reset=='software':q.set('scumm-restart',True)
          else:q.reset()
          restored,_,reset_objects,_=capture(q,path,code);expect((restored['vars'],reset_objects),(initial['vars'],initial_objects),reset+' state')
          q.run();again,_,replayed,_=capture(q,path,code);expect((again['status'],again['fault'],again['vars'],replayed),(status,fault,logical[0],logical[1]),reset+' replay')
         cases.append(dict(case=actual_name,variable=variable,version=version,dialect='classic',mask=mask,code_hex=code.hex(),code_sha256=sha256(code).hexdigest(),outcome='dependency' if status==6 else 'fault' if status==5 else 'executed',status=status,fault=fault,pc=state['pc'],retired=state['retired'],destination=state['vars'][40],source_variable=state['vars'][50],owners=deepcopy(objects),table_authority='omitted' if name in ('no_table','negative_no_table','v0_zero_no_table') else 'authored_empty' if name=='empty_table' else 'authored_rows',blocked_reason=state['blocked_reason'],witnesses=deepcopy(rows),passed=True))
    admissions=[]
    for version in (1,2):
     with tempfile.TemporaryDirectory(prefix='scumm-owner-oversize-') as tmp:
      path,code,_,_=build(Path(tmp),version,'direct',False);catalog=json.loads(path.read_bytes())
      catalog['object_table_count']=65536
      catalog['objects']=[{'id':i,'kind':'foreground','table_index':i,'owner':4 if i==1 else 0,'state':0} for i in range(65536)]
      path.write_text(json.dumps(catalog,sort_keys=True,separators=(',',':'))+'\n');raw=path.read_bytes()
      assert len(raw)>2097152
      q=QMP(a.qemu,version,code,20,full_catalog=path)
      try:
       with q:pass
      except CheckFailure as exc:
       reason='SCUMM file must be regular and have size 1..2097152'
       if 'deadline' in str(exc) or reason not in str(exc):raise
      else:raise AssertionError('oversize owner catalog admitted')
      admissions.append(dict(case='oversize_profile',version=version,dialect='classic',outcome='admission_rejected',catalog_size=len(raw),catalog_sha256=sha256(raw).hexdigest(),code_hex=code.hex(),code_sha256=sha256(code).hexdigest(),reason=reason,passed=True))
    expect(sha256_file(a.qemu),binary,'binary unchanged')
    with a.output.open('x') as f:json.dump(dict(schema='fdisbull-object-owner-getter-native-1',binary_sha256=binary,cases=cases,admission_rejections=admissions,unqualified_boundaries=[{'case':'65536_row_owner_profile','classification':'portable_only','reason':'explicit rows exceed native catalog size limit','portable_fixture':'verification/object-verification/owner-getter/test_object_owner_query.c'}],qualification='native destination prevalidation; v0 command-object authority not supplied'),f,indent=2);f.write('\n')
if __name__=='__main__':main()
