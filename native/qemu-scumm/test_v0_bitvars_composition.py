from copy import deepcopy
from hashlib import sha256
import json
import pytest
from v0_bitvars_composition import snapshot,compose_v0_bits,SceneInputError

def fixture():
 code=b'\0';h=lambda x:sha256(x).hexdigest();initial=[0]*512;initial[511]=99
 cat={'schema':'fdisbull-scumm-full-catalog-1','version':0,'dialect':'classic','variable_count':128,'code_size':1,'code_sha256':h(code),'bitvars_context':{'profile':'classic_int32_shift_1','initial':initial}}
 raw=json.dumps(cat).encode();ch=h(raw);state={'schema':'fdisbull-scumm-full-state-1','version':0,'dialect':'classic','variable_count':128,'status':3,'catalog_sha256':ch,'sha256':h(code),'code_sha256':h(code),'size':1,'epoch':1,'control_generation':2,'retired':3,'pc':1,'view_id':1,'bitvars_epoch':4,'bitvars_generation':5}
 values=initial.copy();values[1]=128;state['bitvars_sha256']=h(snapshot(values,4,5,ch));bits={'schema':'fdisbull-scumm-full-v0-bitvars-1','version':0,'dialect':'classic',**{k:state[k] for k in ('catalog_sha256','epoch','control_generation','retired','pc','view_id','bitvars_epoch','bitvars_generation','bitvars_sha256')},'values':values}
 bank={'full':True,'version':0,'dialect':'classic','variable_count':128,'catalog_sha256':ch,'sources':{('view',1):{'code':code,'resource_kind':0,'resource_id':0,'body_offset':0,'resource_sha256':h(code)}}};return raw,state,bits,bank

def test_snapshot_binding_and_tamper():
 raw,s,b,bank=fixture();assert len(snapshot(b['values'],4,5,s['catalog_sha256']))==598;assert compose_v0_bits(catalog_bytes=raw,state=s,bits=b,bank=bank)['values'][511]==99
 for kind in ('value','bool','version','epoch','generation','checkpoint','view','root','schema','status_bool','count_bool'):
  a=deepcopy(s);v=deepcopy(b);k=deepcopy(bank)
  if kind=='value':v['values'][511]=0
  elif kind=='bool':v['values'][0]=False
  elif kind=='version':v['version']=False
  elif kind=='epoch':v['bitvars_epoch']=0
  elif kind=='generation':v['bitvars_generation']+=1
  elif kind=='checkpoint':v['retired']+=1
  elif kind=='view':a['view_id']=v['view_id']=2
  elif kind=='root':k['sources'][('view',1)]['code']=b'X'
  elif kind=='status_bool':a['status']=True
  elif kind=='count_bool':k['variable_count']=True
  else:a['schema']='forged'
  with pytest.raises(SceneInputError):compose_v0_bits(catalog_bytes=raw,state=a,bits=v,bank=k)
