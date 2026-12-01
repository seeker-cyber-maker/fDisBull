from copy import deepcopy
from hashlib import sha256
import json
import pytest
from events3_composition import compose_events3,SceneInputError
from v0_bitvars_composition import snapshot

def fixture():
 code=bytes.fromhex('1d01070100');h=lambda b:sha256(b).hexdigest();seed=[0]*512
 catalog={'schema':'fdisbull-scumm-full-catalog-1','version':0,'dialect':'classic','variable_count':128,'code_size':len(code),'code_sha256':h(code),'bitvars_context':{'profile':'classic_int32_shift_1','initial':seed}}
 raw=json.dumps(catalog).encode();ch=h(raw);values=seed.copy();values[1]=128
 state={'schema':'fdisbull-scumm-full-state-1','version':0,'dialect':'classic','variable_count':128,'status':3,'catalog_sha256':ch,'sha256':h(code),'code_sha256':h(code),'size':len(code),'epoch':1,'control_generation':2,'retired':1,'pc':4,'view_id':1,'mask':2,'bitvars_epoch':1,'bitvars_generation':1}
 state['bitvars_sha256']=h(snapshot(values,1,1,ch));bits={'schema':'fdisbull-scumm-full-v0-bitvars-1','version':0,'dialect':'classic',**{k:state[k] for k in ('catalog_sha256','epoch','control_generation','retired','pc','view_id','bitvars_epoch','bitvars_generation','bitvars_sha256')},'values':values}
 bank={'full':True,'version':0,'dialect':'classic','variable_count':128,'catalog_sha256':ch,'sources':{('view',1):{'code':code,'resource_kind':0,'resource_id':0,'body_offset':0,'resource_sha256':h(code)}}}
 source={'version':0,'dialect':'classic','kind':3,'id':1,'resource_kind':0,'resource_id':0,'resource_sha256':h(code),'body_offset':0,'body_size':len(code),'code_sha256':h(code)}
 transfer={'has_active':True,'active_kind':3,'active_id':1,'active_hash':h(code),'active_slot':0,'active_generation':0,'active_pc':4,'active_cpu_status':1,'active_has_slot':False,'active_slot_status':0,'active_runnable':True,'has_caller':False}
 change={'domain':'bitvars','field':1,'subject':1,'value_kind':0,'before':0,'after':128,'source_id':0,'source_sha256':ch,'before_span':0,'before_size':0,'after_span':0,'after_size':0}
 row={'sequence':1,'channel':1,'generation':2,'phase':0,'operation_id':1,'retired':1,'selected_mask':2,'scene_total':1,'scene_staged':1,'scene_stored':1,'scene_ordinal':0,'scene_truncated':False,'source':source,'slot':0,'slot_generation':0,'pc':0,'next_pc':4,'opcode':0x1d,'bytes':code[:4].hex(),'transfer':transfer,'resolved_signed':[1,7,1],'has_destination':False,'destination':0,'destination_before':0,'destination_after':0,'writes':[],'branch_taken':False,'decoded':{'op':'decoded_unimplemented','handler':'o_setBitVar','handler_id':136,'size':4,'next':4,'branch':-1,'conditional':0,'subop':0,'payload_pc':0,'payload_size':0,'args':[[0,1,1],[0,7,1],[0,1,1]]},'change':change}
 journal={'schema':'fdisbull-scumm-events-3','enabled':True,'coverage':'partial','epoch':1,'control_generation':2,'mask':2,'capacity':8,'count':1,'sequence':1,'eligible':[0,1],'stored':[0,1],'dropped':[0,0],'exhausted':False,'records':[row]}
 return raw,state,bits,bank,journal

def test_verb_style_independent_checkpoint_binding():
 raw,state,bits,bank,journal=fixture()
 change=compose_events3(bank=bank,journal=journal,scene=state,catalog_bytes=raw,bitvars=bits)['witnesses'][0]['change'];assert (change['after'],change['field_name'])==(128,'byte')
 with pytest.raises(SceneInputError):compose_events3(bank=bank,journal=journal,scene=state)
 with pytest.raises(SceneInputError):compose_events3(bank=bank,journal=journal,scene=state,bitvars=bits)
 for field,value in (('bitvars_sha256','0'*64),('pc',3),('bitvars_generation',2)):
  tampered=deepcopy(bits);tampered[field]=value
  with pytest.raises(SceneInputError):compose_events3(bank=bank,journal=journal,scene=state,catalog_bytes=raw,bitvars=tampered)

def test_direct_operand_cannot_be_forged_in_native_witness():
 raw,state,bits,bank,journal=fixture()
 for index,value in ((0,257),(1,263),(2,2)):
  bad=deepcopy(journal);bad['records'][0]['resolved_signed'][index]=value
  with pytest.raises(SceneInputError):compose_events3(bank=bank,journal=bad,scene=state,catalog_bytes=raw,bitvars=bits)
 for index in range(3):
  bad=deepcopy(journal);bad['records'][0]['decoded']['args'][index][1]^=1
  with pytest.raises(SceneInputError):compose_events3(bank=bank,journal=bad,scene=state,catalog_bytes=raw,bitvars=bits)
