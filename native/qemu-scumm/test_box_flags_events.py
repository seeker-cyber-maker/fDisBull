from copy import deepcopy
import pytest
from box_flags_events import validate_box_flags_change,SceneInputError

def test_exact_flag_event_and_forgery():
 bank={'full':True,'version':2,'dialect':'classic'};raw={'schema':'fdisbull-scumm-full-actor-geometry-1','actor_geometry_sha256':'a'*64,'resource_view_id':99,'resource_sha256':'b'*64,'box_count':1};bound={'schema':'fdisbull-scumm-actor-geometry-snapshot-1','actor_geometry_sha256':'a'*64,'box_count':1}
 row={'opcode':0xb0,'bytes':'b02880','decoded':{'handler_id':71},'resolved_signed':[1,128]}
 change={'domain':'geometry','field':1,'subject':0,'value_kind':0,'before':0,'after':128,'source_id':99,'source_sha256':'b'*64}
 validate_box_flags_change(change,row,bank,raw,bound)
 for key,value in [('subject',True),('value_kind',False),('before',False),('after',127),('source_id',True),('source_sha256','c'*64)]:
  bad=deepcopy(change);bad[key]=value
  with pytest.raises(SceneInputError):validate_box_flags_change(bad,row,bank,raw,bound)
 for values in ([255,128],[256,128],[-1,128],[1,129],[True,128]):
  bad=deepcopy(row);bad['resolved_signed']=values
  with pytest.raises(SceneInputError):validate_box_flags_change(change,bad,bank,raw,bound)
 for blob in ('b02881','b0288000','302880'):
  bad=deepcopy(row);bad['bytes']=blob
  with pytest.raises(SceneInputError):validate_box_flags_change(change,bad,bank,raw,bound)
