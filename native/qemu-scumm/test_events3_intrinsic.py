from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sys
import pytest
from test_actor_elevation_composition import fixture
from test_events3_composition import Events3Tests
from events3_composition import compose_events3,load_full_view,SceneInputError

def test_intrinsic_catalog_counter_is_narrow():
    _,catalog,state,actors,snap=fixture();code=bytes.fromhex('470100');cat=json.loads(catalog);cat['code_sha256']=sha256(code).hexdigest();cat['code_size']=len(code);catalog=json.dumps(cat).encode();state.update(mask=0,sha256=sha256(code).hexdigest(),size=len(code),pc=3,catalog_sha256=sha256(catalog).hexdigest());bank=load_full_view(code,catalog,state);_,j,_=Events3Tests().fixture();r=j['records'][0];digest=sha256(code).hexdigest()
    j['control_generation']=state['control_generation'];r.update(channel=1,pc=0,next_pc=3,opcode=0x47,bytes='470100',scene_total=1,scene_staged=1,scene_stored=1,resolved_signed=[],has_destination=False,destination=0,destination_before=0,destination_after=0,writes=[],branch_taken=False,decoded={'op':'unimplemented','handler_id':52,'handler':'intrinsic','size':3,'next':3,'branch':0,'conditional':0,'subop':0,'payload_pc':0,'payload_size':0,'args':[]})
    r['source'].update(kind=3,id=1,resource_kind=0,resource_id=0,resource_sha256=digest,body_offset=0,body_size=3,code_sha256=digest);r['transfer'].update(active_kind=3,active_id=1,active_hash=digest,active_pc=3,has_caller=False)
    r['change']={'domain':'ui','field':5,'subject':0,'value_kind':0,'before':0xffffffff,'after':0,'source_id':0,'source_sha256':state['catalog_sha256'],'before_span':0,'before_size':0,'after_span':0,'after_size':0};j.update(eligible=[0,1],stored=[0,1])
    assert compose_events3(bank=bank,journal=j,scene=state)['witnesses'][0]['change']['field_name']=='object_redraw_count'
    for edit in ('handler','opcode','increment','source','field','subject'):
        bad=deepcopy(j);row=bad['records'][0];c=row['change']
        if edit=='handler':row['decoded']['handler_id']=51
        elif edit=='opcode':row['decoded']['handler_id']=53
        elif edit=='increment':c['after']=1
        elif edit=='source':c['source_sha256']='0'*64
        elif edit=='field':c['field']=6
        else:c['subject']=1
        with pytest.raises(SceneInputError):compose_events3(bank=bank,journal=bad,scene=state)
