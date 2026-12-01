"""Join CPU-parsed room effects to checkpoint-bound current room state."""
from copy import deepcopy
from hashlib import sha256
from room_owned_composition import compose_room_owned,SceneInputError
from events3_composition import compose_events3
from full_actor_composition import compose_full_actors
from actor_snapshot_v2_composition import compose_full_actors_v2
import json

def compose_room_scene(*,code,catalog_bytes,state,actors,room,bank,graph,journal):
    if not (type(state) is dict and type(bank) is dict and type(bank.get('sources')) is dict and type(state.get('view_id')) is int and ('view',state['view_id']) in bank['sources']):raise SceneInputError('invalid room scene source')
    source=bank['sources'][('view',state['view_id'])]
    if not (type(source.get('code')) is bytes and type(graph) is dict and graph.get('schema')=='fdisbull-scumm-native-candidates-1' and type(graph.get('source')) is dict and graph['source'].get('kind')=='view' and type(graph['source'].get('id')) is int and graph['source']['id']==state['view_id'] and graph['source'].get('code_sha256')==sha256(source['code']).hexdigest() and type(graph.get('scene_candidates')) is list and type(graph.get('qualification')) is dict and graph['qualification'].get('native_decode') is True and graph['qualification'].get('execution_observed') is False):raise SceneInputError('invalid room scene graph')
    current=compose_room_owned(code=code,catalog_bytes=catalog_bytes,state=state,actors=actors,room=room,bank=bank if bank.get('scheduler') else None)
    config=json.loads(catalog_bytes)['actor_context']
    compose_actor=compose_full_actors_v2 if config.get('snapshot_version')==2 else compose_full_actors
    actor_packet=compose_actor(code=code,catalog_bytes=catalog_bytes,state=state,actors=actors,bank=bank if bank.get('scheduler') else None)
    observed=compose_events3(bank=bank,journal=journal,scene=state,catalog_bytes=catalog_bytes,actors=actors,room=room)
    return {'schema':'fdisbull-scumm-room-scene-1','checkpoint':{k:state[k] for k in ('epoch','control_generation','retired','pc','status','view_id')},'room':current,'actors':actor_packet['actors'],'scene_candidates':deepcopy(graph['scene_candidates']),'observed':observed,'qualification':{'static_routes':'potential','state':'current_native_snapshot','history_complete':False,'rendered':False}}
