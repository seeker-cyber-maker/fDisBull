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

def test_room_color_checkpoint_and_forgery():
    _,catalog,state,actors,room=fixture();code=bytes.fromhex('330a0be2');cat=json.loads(catalog);cat['code_sha256']=sha256(code).hexdigest();cat['code_size']=4;catalog=json.dumps(cat).encode();h=sha256(catalog).hexdigest()
    state.update(mask=0,sha256=sha256(code).hexdigest(),size=4,pc=4,catalog_sha256=h);actors['catalog_sha256']=h;actors['pc']=4;room['catalog_sha256']=h;room['pc']=4
    digest=sha256(room_owned_bytes(room['state'],2,room['room_owned_epoch'],room['room_owned_generation'],h)).hexdigest();room['room_owned_sha256']=state['room_owned_sha256']=digest
    bank=load_full_view(code,catalog,state);_,j,_=Events3Tests().fixture();r=j['records'][0];d=sha256(code).hexdigest();j['control_generation']=state['control_generation']
    r.update(channel=1,pc=0,next_pc=4,opcode=0x33,bytes=code.hex(),scene_total=1,scene_staged=1,scene_stored=1,resolved_signed=[10,11,226],has_destination=False,destination=0,destination_before=0,destination_after=0,writes=[],branch_taken=False,decoded={'op':'unimplemented','handler_id':46,'handler':'roomOps','size':4,'next':4,'branch':0,'conditional':0,'subop':2,'payload_pc':0,'payload_size':0,'args':[[0,10,1],[0,11,1],[0,226,1]]})
    r['source'].update(kind=3,id=1,resource_kind=0,resource_id=0,resource_sha256=d,body_offset=0,body_size=4,code_sha256=d);r['transfer'].update(active_kind=3,active_id=1,active_hash=d,active_pc=4,has_caller=False)
    r['change']={'domain':'room','field':4,'subject':11,'value_kind':0,'before':0,'after':10,'source_id':0,'source_sha256':h,'before_span':0,'before_size':0,'after_span':0,'after_size':0};j.update(eligible=[0,1],stored=[0,1])
    def run(journal=j,s=state,a=actors,rm=room):return compose_events3(bank=bank,journal=journal,scene=s,catalog_bytes=catalog,actors=a,room=rm)
    assert run()['witnesses'][0]['change']['field_name']=='palette_entry'
    redraw=deepcopy(j);redraw['records'][0]['change'].update(field=5,subject=0,before=0,after=1)
    assert run(redraw)['witnesses'][0]['change']['field_name']=='full_redraw'
    redraw['records'][0]['change']['after']=2
    with pytest.raises(SceneInputError):run(redraw)
    for key in ('missing','index','value','source','selector','operand','epoch','actor','digest','bool'):
        x=deepcopy(j);s=deepcopy(state);a=deepcopy(actors);rm=deepcopy(room);row=x['records'][0];v=row['change']
        if key=='missing':rm=None
        elif key=='index':v['subject']=12
        elif key=='value':v['after']=11
        elif key=='source':v['source_sha256']='0'*64
        elif key=='selector':row['decoded']['subop']=1
        elif key=='operand':row['decoded']['args'][0][1]=9
        elif key=='epoch':rm['room_owned_epoch']+=1
        elif key=='actor':a['actors'][1]['x']+=1
        elif key=='digest':rm['state']['room_palette'][0]+=1
        else:v['subject']=True
        with pytest.raises(SceneInputError):run(x,s,a,rm)
