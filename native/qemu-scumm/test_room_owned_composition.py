from copy import deepcopy
from hashlib import sha256
import json
import pytest
from room_owned_composition import compose_room_owned,room_owned_bytes,SceneInputError,PROFILE,I32,U32,U8,ARRAYS
from test_full_actor_composition import ActorSnapshotTests

def fixture():
    code,catalog,state,actors=ActorSnapshotTests().fixture();cat=json.loads(catalog)
    row={k:0 for k in I32+U32+U8};row.update({k:[0]*n for k,(n,_) in ARRAYS.items()});row['main_top'][0]=65535
    cat['room_context']=dict(profile=PROFILE,game='maniac',**row);catalog=json.dumps(cat).encode();digest=sha256(catalog).hexdigest()
    state['catalog_sha256']=actors['catalog_sha256']=digest;state.update(room_owned_epoch=3,room_owned_generation=2,room_owned_actor_room_generation=4)
    state['room_owned_sha256']=sha256(room_owned_bytes(row,2,3,2,digest)).hexdigest()
    room=dict(schema='fdisbull-scumm-full-room-owned-1',catalog_sha256=digest,actor_state_sha256=actors['actor_state_sha256'],state=deepcopy(row),current_room=2,room_owned_actor_room_generation=4,room_owned_sha256=state['room_owned_sha256'],**{k:state[k] for k in ('epoch','control_generation','retired','pc','view_id','room_owned_epoch','room_owned_generation')})
    return code,catalog,state,actors,room

def test_room_owned_snapshot_and_tamper():
    code,catalog,state,actors,room=fixture()
    def compose(s=state,a=actors,r=room,c=catalog):return compose_room_owned(code=code,catalog_bytes=c,state=s,actors=a,room=r)
    assert compose()['state']['main_top'][0]==65535
    for key in ('palette','checkpoint','actor','generation','room','bool','catalog_game'):
        s=deepcopy(state);a=deepcopy(actors);r=deepcopy(room);c=catalog
        if key=='palette':r['state']['room_palette'][2]=1
        elif key=='checkpoint':r['retired']+=1
        elif key=='actor':a['actors'][1]['x']+=1
        elif key=='generation':r['room_owned_actor_room_generation']+=1
        elif key=='room':r['current_room']+=1
        elif key=='bool':r['state']['full_redraw']=True
        else:
            cat=json.loads(c);cat['room_context']['game']='zak';c=json.dumps(cat).encode();s['catalog_sha256']=a['catalog_sha256']=r['catalog_sha256']=sha256(c).hexdigest()
        with pytest.raises(SceneInputError):compose(s,a,r,c)

def test_room_scene_rejects_stale_and_forged_graph():
    from events3_composition import load_full_view
    from room_owned_scene_composition import compose_room_scene
    from test_events3_composition import Events3Tests
    code,catalog,state,actors,room=fixture();state['mask']=0;bank=load_full_view(code,catalog,state)
    _,journal,_=Events3Tests().fixture();journal.update(epoch=state['epoch'],control_generation=state['control_generation'],mask=0,count=0,sequence=0,eligible=[0,0],stored=[0,0],dropped=[0,0],records=[])
    graph={'schema':'fdisbull-scumm-native-candidates-1','source':{'kind':'view','id':1,'code_sha256':sha256(code).hexdigest()},'scene_candidates':[],'qualification':{'native_decode':True,'execution_observed':False}}
    def run(g=graph,r=room):return compose_room_scene(code=code,catalog_bytes=catalog,state=state,actors=actors,room=r,bank=bank,graph=g,journal=journal)
    assert run()['room']['state']['main_top'][0]==65535
    for what in ('hash','id','retired'):
        g=deepcopy(graph);r=deepcopy(room)
        if what=='hash':g['source']['code_sha256']='0'*64
        elif what=='id':g['source']['id']=True
        else:r['retired']+=1
        with pytest.raises(SceneInputError):run(g,r)
