from copy import deepcopy
from hashlib import sha256
import json
import pytest
from actor_elevation_composition import compose_actor_elevation,compose_actor_elevation_scene,elevation_bytes,SceneInputError
from test_full_actor_composition import ActorSnapshotTests

def fixture():
    code,catalog,state,actors=ActorSnapshotTests().fixture();cat=json.loads(catalog);cat['actor_context']['elevation']=[0,1234]
    catalog=json.dumps(cat).encode();state['catalog_sha256']=actors['catalog_sha256']=sha256(catalog).hexdigest()
    state['actor_elevation_epoch']=4;state['actor_elevation_generation']=7
    values=[-2147483648,2147483647];digest=sha256(elevation_bytes(values)).hexdigest();state['actor_elevation_sha256']=digest
    snap=dict(schema='fdisbull-scumm-full-actor-elevation-1',catalog_sha256=state['catalog_sha256'],values=values,actor_elevation_sha256=digest,actor_state_sha256=state['actor_state_sha256'],**{k:state[k] for k in ('epoch','control_generation','retired','pc','view_id','actor_elevation_epoch','actor_elevation_generation')})
    return code,catalog,state,actors,snap

def compose(parts):
    code,catalog,state,actors,snap=parts;return compose_actor_elevation(code=code,catalog_bytes=catalog,state=state,actors=actors,elevation=snap)

def test_elevation_and_rejections():
    parts=fixture();assert compose(parts)['values']==[-2147483648,2147483647]
    for mutation in ('value','bool','epoch','generation','actor_digest','actor_row','catalog_initial'):
        code,catalog,state,actors,snap=deepcopy(parts)
        if mutation=='value':snap['values'][1]=0
        elif mutation=='bool':snap['values'][0]=True
        elif mutation=='epoch':snap['actor_elevation_epoch']+=1
        elif mutation=='generation':snap['actor_elevation_generation']+=1
        elif mutation=='actor_digest':snap['actor_state_sha256']='0'*64
        elif mutation=='actor_row':actors['actors'][0]['x']=2
        else:
            cat=json.loads(catalog);cat['actor_context']['elevation']=[0,True];catalog=json.dumps(cat).encode()
            state['catalog_sha256']=actors['catalog_sha256']=snap['catalog_sha256']=sha256(catalog).hexdigest()
        with pytest.raises(SceneInputError):compose((code,catalog,state,actors,snap))

def test_elevation_event_requires_bound_checkpoint():
    from events3_composition import compose_events3,load_full_view
    from test_events3_composition import Events3Tests
    code,catalog,state,actors,snap=fixture();state['mask']=0
    _,journal,_=Events3Tests().fixture();row=journal['records'][0];digest=sha256(code).hexdigest()
    journal['control_generation']=state['control_generation'];row.update(channel=1,pc=0,next_pc=1,opcode=0,bytes='00',scene_total=1,scene_staged=1,scene_stored=1,resolved_signed=[],has_destination=False,destination=0,destination_before=0,destination_after=0,writes=[],branch_taken=False,decoded={'op':'stop','handler_id':1,'handler':'stop','size':1,'next':1,'branch':0,'conditional':0,'subop':0,'payload_pc':0,'payload_size':0,'args':[]})
    row['source'].update(kind=3,id=1,resource_kind=0,resource_id=0,resource_sha256=digest,body_offset=0,body_size=1,code_sha256=digest)
    row['transfer'].update(active_kind=3,active_id=1,active_hash=digest,active_pc=1,has_caller=False)
    row['change']={'domain':'actor','field':46,'subject':1,'value_kind':1,'before':-128,'after':127,'source_id':0,'source_sha256':state['catalog_sha256'],'before_span':0,'before_size':0,'after_span':0,'after_size':0}
    journal.update(eligible=[0,1],stored=[0,1]);bank=load_full_view(code,catalog,state)
    def run(j=journal,s=state,a=actors,e=snap,include=True):
        return compose_events3(bank=bank,journal=j,scene=s,**({'catalog_bytes':catalog,'actors':a,'elevation':e} if include else {}))
    assert run()['witnesses'][0]['change']['field_name']=='elevation'
    graph={'schema':'fdisbull-scumm-native-candidates-1','source':{'kind':'view','id':1,'code_sha256':digest},'scene_candidates':[],'qualification':{'native_decode':True,'execution_observed':False}}
    def joined(g=graph,b=bank):return compose_actor_elevation_scene(code=code,catalog_bytes=catalog,state=state,actors=actors,elevation=snap,bank=b,graph=g,journal=journal)
    assert joined()['actors'][1]['elevation']==2147483647
    for bad in ('view','hash'):
        g=deepcopy(graph);g['source']['id' if bad=='view' else 'code_sha256']=2 if bad=='view' else '0'*64
        with pytest.raises(SceneInputError):joined(g)
    with pytest.raises(SceneInputError):run(include=False)
    for mutation in ('subject','value_kind','overflow','source','checkpoint','actor_digest','value_digest'):
        j=deepcopy(journal);s=deepcopy(state);a=deepcopy(actors);e=deepcopy(snap);change=j['records'][0]['change']
        if mutation=='subject':change['subject']=2
        elif mutation=='value_kind':change['value_kind']=0
        elif mutation=='overflow':change['after']=1<<31
        elif mutation=='source':change['source_sha256']='0'*64
        elif mutation=='checkpoint':e['retired']+=1
        elif mutation=='actor_digest':e['actor_state_sha256']='0'*64
        else:e['values'][1]-=1
        with pytest.raises(SceneInputError):run(j,s,a,e)
