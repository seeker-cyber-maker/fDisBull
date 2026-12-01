"""Strict provisional actor elevation + common actor checkpoint composition."""
from copy import deepcopy
from hashlib import sha256
import json
from events3_composition import SceneInputError,integer
from full_actor_composition import compose_full_actors
from actor_snapshot_v2_composition import compose_full_actors_v2

def need(ok):
    if not ok:raise SceneInputError('invalid actor elevation snapshot')

def elevation_bytes(values):
    need(type(values) is list and 1<=len(values)<=256 and all(integer(v,-(1<<31),(1<<31)-1) for v in values))
    return len(values).to_bytes(4,'little')+b''.join((v&0xffffffff).to_bytes(4,'little') for v in values)

def compose_actor_elevation(*,code,catalog_bytes,state,actors,elevation,bank=None):
    catalog=json.loads(catalog_bytes);ctx=catalog.get('actor_context');digest=sha256(catalog_bytes).hexdigest()
    need(type(ctx) is dict and integer(catalog.get('version'),1,2) and catalog.get('dialect') in ('classic','nes','c64') and
         integer(ctx.get('actor_count'),1,256) and type(ctx.get('elevation')) is list and len(ctx['elevation'])==ctx['actor_count'] and
         all(integer(v,-(1<<31),(1<<31)-1) for v in ctx['elevation']) and
         type(actors) is dict and type(elevation) is dict and elevation.get('schema')=='fdisbull-scumm-full-actor-elevation-1' and
         elevation.get('catalog_sha256')==state.get('catalog_sha256')==digest and
         all(type(elevation.get(k)) is int and type(state.get(k)) is int and elevation[k]==state[k]
             for k in ('epoch','control_generation','retired','pc','view_id','actor_elevation_epoch','actor_elevation_generation')) and
         integer(elevation.get('actor_elevation_epoch'),1,(1<<64)-1) and integer(elevation.get('actor_elevation_generation'),0,(1<<64)-1))
    values=elevation.get('values');need(type(values) is list and len(values)==ctx['actor_count'])
    value_hash=sha256(elevation_bytes(values)).hexdigest()
    need(elevation.get('actor_elevation_sha256')==state.get('actor_elevation_sha256')==value_hash and
         elevation.get('actor_state_sha256')==state.get('actor_state_sha256')==actors.get('actor_state_sha256'))
    compose=compose_full_actors_v2 if ctx.get('snapshot_version')==2 else compose_full_actors
    actor_packet=compose(code=code,catalog_bytes=catalog_bytes,state=state,actors=actors,bank=bank)
    return {'schema':'fdisbull-scumm-actor-elevation-snapshot-1','values':deepcopy(values),
            'actor_elevation_sha256':value_hash,'actor_state_sha256':state['actor_state_sha256'],
            'actors':actor_packet['actors'],'qualification':'current checkpoint; rendering and execution history not established'}

def compose_actor_elevation_scene(*,code,catalog_bytes,state,actors,elevation,bank,graph,journal):
    """Join CPU-derived static candidates with current validated state/events.

    Static routes remain potentials; current snapshots do not prove history.
    The caller obtains `graph` from read_candidates at the admitted source.
    """
    from events3_composition import compose_events3
    need(type(state) is dict and type(bank) is dict and type(bank.get('sources')) is dict and
         type(state.get('view_id')) is int and ('view',state['view_id']) in bank['sources'] and
         type(bank['sources'][('view',state['view_id'])].get('code')) is bytes)
    need(type(graph) is dict and graph.get('schema')=='fdisbull-scumm-native-candidates-1' and
         type(graph.get('source')) is dict and graph['source'].get('kind')=='view' and
         graph['source'].get('id')==state.get('view_id') and
         graph['source'].get('code_sha256')==sha256(bank['sources'][('view',state['view_id'])]['code']).hexdigest() and
         type(graph.get('scene_candidates')) is list and type(graph.get('qualification')) is dict and
         graph['qualification'].get('native_decode') is True and graph['qualification'].get('execution_observed') is False)
    current=compose_actor_elevation(code=code,catalog_bytes=catalog_bytes,state=state,actors=actors,elevation=elevation,bank=bank if bank.get('scheduler') else None)
    observed=compose_events3(bank=bank,journal=journal,scene=state,catalog_bytes=catalog_bytes,actors=actors,elevation=elevation)
    joined=[]
    for actor,value in zip(current['actors'],current['values']):
        item=deepcopy(actor);item['elevation']=value;joined.append(item)
    return {'schema':'fdisbull-scumm-elevation-scene-1','catalog_sha256':state['catalog_sha256'],
            'checkpoint':{k:state[k] for k in ('epoch','control_generation','retired','pc','status','view_id')},
            'actors':joined,'scene_candidates':deepcopy(graph['scene_candidates']),
            'observed':observed,'qualification':{'static_routes':'potential','state':'current_native_snapshot',
            'history_complete':False,'rendered':False}}
