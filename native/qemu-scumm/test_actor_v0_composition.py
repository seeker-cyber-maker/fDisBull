import copy
import hashlib
import json
import pytest
from actor_v0_composition import v0_bytes,compose_actor_v0
from events3_composition import SceneInputError

def test_v0_snapshot_binding_and_tampering():
    cost={'needs_init':False,'anim_type':[0]*16,'anim_counter':0,'sound_counter':0,'sound_pos':0,'stopped':0,
          'current':[65535]*16,'start':[65535]*16,'end':[65535]*16,'frame':[65535]*16,
          'command':1,'new_command':2,'repeat_new':[-1]*8,'flipped':[False]*8}
    walk={'queue':[255]*16,'index':0,'history':[0,1],'new_box_entered':True}
    rows=[{'id':0,'costume':cost,'walk':walk}]
    catalog=json.dumps({'version':0,'dialect':'classic','actor_context':{'actor_count':1,'v0_state':rows}}).encode();ch=hashlib.sha256(catalog).hexdigest()
    v0={'schema':'fdisbull-scumm-full-actor-v0-1','catalog_sha256':ch,'actors':copy.deepcopy(rows),
        'epoch':1,'control_generation':2,'retired':3,'pc':4,'view_id':1}
    digest=hashlib.sha256(v0_bytes(v0)).hexdigest();v0['actor_v0_sha256']=digest
    state={k:v0[k] for k in ('catalog_sha256','epoch','control_generation','retired','pc','view_id','actor_v0_sha256')};state['status']=3
    actor={'source':{'catalog_sha256':ch,'view_id':1},'checkpoint':{k:state[k] for k in ('epoch','control_generation','retired','pc','status')},'actors':[{'id':0,'anim_repeat':-1}]}
    bank={'catalog_sha256':ch,'resource_context':{}}
    assert compose_actor_v0(catalog_bytes=catalog,state=state,v0=v0,bank=bank,actor_snapshot=actor)['anim_repeat']==[-1]
    for key in ('history','id','checkpoint','digest'):
        bad=copy.deepcopy(v0)
        if key=='history':bad['actors'][0]['walk']['history'][0]=2
        if key=='id':bad['actors'][0]['id']=False
        if key=='checkpoint':bad['epoch']=True
        if key=='digest':bad['actor_v0_sha256']='0'*64
        with pytest.raises(SceneInputError):compose_actor_v0(catalog_bytes=catalog,state=state,v0=bad,bank=bank,actor_snapshot=actor)
    stale=copy.deepcopy(actor);stale['checkpoint']['retired']=2
    with pytest.raises(SceneInputError):compose_actor_v0(catalog_bytes=catalog,state=state,v0=v0,bank=bank,actor_snapshot=stale)
