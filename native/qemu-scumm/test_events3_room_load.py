from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import json
import sys
import pytest
from test_room_owned_composition import fixture
from test_events3_composition import Events3Tests
from room_owned_composition import room_owned_bytes
from events3_composition import compose_events3,load_full_view,SceneInputError

def test_room_load_checkpoint_and_forgery():
    _,catalog,state,actors,room=fixture();code=bytes.fromhex('7200');cat=json.loads(catalog);cat['code_sha256']=sha256(code).hexdigest();cat['code_size']=2;catalog=json.dumps(cat).encode();h=sha256(catalog).hexdigest()
    state.update(mask=0,sha256=sha256(code).hexdigest(),size=2,pc=2,catalog_sha256=h);actors['catalog_sha256']=h;actors['pc']=2;room['catalog_sha256']=h;room['pc']=2
    digest=sha256(room_owned_bytes(room['state'],2,room['room_owned_epoch'],room['room_owned_generation'],h)).hexdigest();room['room_owned_sha256']=state['room_owned_sha256']=digest
    bank=load_full_view(code,catalog,state);_,j,_=Events3Tests().fixture();r=j['records'][0];d=sha256(code).hexdigest();j['control_generation']=state['control_generation']
    r.update(channel=1,pc=0,next_pc=2,opcode=0x72,bytes=code.hex(),scene_total=1,scene_staged=1,scene_stored=1,resolved_signed=[0],has_destination=False,destination=0,destination_before=0,destination_after=0,writes=[],branch_taken=False,decoded={'op':'unimplemented','handler_id':94,'handler':'loadRoom','size':2,'next':2,'branch':0,'conditional':0,'subop':0,'payload_pc':0,'payload_size':0,'args':[[0,0,1]]})
    r['source'].update(kind=3,id=1,resource_kind=0,resource_id=0,resource_sha256=d,body_offset=0,body_size=2,code_sha256=d);r['transfer'].update(active_kind=3,active_id=1,active_hash=d,active_pc=2,has_caller=False)
    r['change']={'domain':'room','field':5,'subject':0,'value_kind':0,'before':0,'after':1,'source_id':0,'source_sha256':h,'before_span':0,'before_size':0,'after_span':0,'after_size':0};j.update(eligible=[0,1],stored=[0,1])
    def run(journal=j,s=state,a=actors,rm=room):return compose_events3(bank=bank,journal=journal,scene=s,catalog_bytes=catalog,actors=a,room=rm)
    assert run()['witnesses'][0]['change']['field_name']=='full_redraw'
    # Variable operands retain full signed width: only a byte-range value can
    # equal the engine's uint8 current-room authority at event time.
    variable_code=bytes.fromhex('f232');variable_catalog=json.loads(catalog);variable_catalog['code_sha256']=sha256(variable_code).hexdigest();variable_catalog=json.dumps(variable_catalog).encode();vh=sha256(variable_catalog).hexdigest()
    vs=deepcopy(state);vs.update(sha256=sha256(variable_code).hexdigest(),catalog_sha256=vh);va=deepcopy(actors);va['catalog_sha256']=vh;vr=deepcopy(room);vr['catalog_sha256']=vh;vr['room_owned_sha256']=vs['room_owned_sha256']=sha256(room_owned_bytes(vr['state'],2,vr['room_owned_epoch'],vr['room_owned_generation'],vh)).hexdigest()
    vb=load_full_view(variable_code,variable_catalog,vs);vj=deepcopy(j);rw=vj['records'][0];rw.update(opcode=0xf2,bytes=variable_code.hex(),resolved_signed=[2]);rw['decoded']['args']=[[1,50,1]];rw['source'].update(resource_sha256=vs['sha256'],code_sha256=vs['sha256']);rw['transfer']['active_hash']=vs['sha256'];rw['change']['source_sha256']=vh
    def vrun():return compose_events3(bank=vb,journal=vj,scene=vs,catalog_bytes=variable_catalog,actors=va,room=vr)
    assert vrun()['witnesses'][0]['change']['field_name']=='full_redraw'
    rw['resolved_signed']=[65536]
    with pytest.raises(SceneInputError):vrun()
    for key in ('missing','index','value','source','handler','operand','epoch','actor','digest','bool'):
        x=deepcopy(j);s=deepcopy(state);a=deepcopy(actors);rm=deepcopy(room);row=x['records'][0];v=row['change']
        if key=='missing':rm=None
        elif key=='index':v['subject']=12
        elif key=='value':v['after']=0
        elif key=='source':v['source_sha256']='0'*64
        elif key=='handler':row['decoded']['handler_id']=46
        elif key=='operand':row['decoded']['args'][0][1]=9
        elif key=='epoch':rm['room_owned_epoch']+=1
        elif key=='actor':a['actors'][1]['x']+=1
        elif key=='digest':rm['state']['room_palette'][0]+=1
        else:v['subject']=True
        with pytest.raises(SceneInputError):run(x,s,a,rm)
