"""Validate a catalog-authored room-owned checkpoint and its actor binding."""
from copy import deepcopy
from hashlib import sha256
import json
from events3_composition import SceneInputError, integer
from full_actor_composition import compose_full_actors
from actor_snapshot_v2_composition import compose_full_actors_v2

PROFILE='classic_dos_small_header_non_he_maniac_zak'
I32=('room_resource','room_object_count','palette_dirty_min','palette_dirty_max','palette_changed_counter')
U32=('entry_offset','exit_offset')
U8=('full_redraw','screen_effect_flag','new_effect','switch_effect','switch_effect2','shadow_present')
ARRAYS={'room_palette':(256,255),'shadow_palette':(256,255),'main_top':(81,65535),'main_bottom':(81,65535)}

def need(ok):
    if not ok:raise SceneInputError('invalid room-owned snapshot')

def validate_fields(row):
    need(type(row) is dict and set(row)==set(I32+U32+U8+tuple(ARRAYS)))
    for key in I32:need(integer(row[key],0 if key in ('room_resource','room_object_count') else -(1<<31),(1<<31)-1))
    for key in U32:need(integer(row[key],0,(1<<32)-1))
    for key in U8:need(integer(row[key],0,1 if key in ('full_redraw','screen_effect_flag','shadow_present') else 255))
    for key,(count,maximum) in ARRAYS.items():need(type(row[key]) is list and len(row[key])==count and all(integer(v,0,maximum) for v in row[key]))

def room_owned_bytes(row,version,epoch,generation,catalog_sha):
    validate_fields(row);need(integer(version,1,2) and integer(epoch,1,(1<<64)-1) and integer(generation,0,(1<<64)-1) and type(catalog_sha) is str and len(catalog_sha)==64 and all(c in '0123456789abcdef' for c in catalog_sha))
    data=b'RMO1'+bytes((version,1))+epoch.to_bytes(8,'little')+generation.to_bytes(8,'little')+catalog_sha.encode('ascii')
    data+=b''.join((row[k]&0xffffffff).to_bytes(4,'little') for k in I32+U32)+bytes(row[k] for k in U8)
    data+=bytes(row['room_palette'])+bytes(row['shadow_palette'])
    data+=b''.join(v.to_bytes(2,'little') for k in ('main_top','main_bottom') for v in row[k])
    need(len(data)==956);return data

def compose_room_owned(*,code,catalog_bytes,state,actors,room,bank=None):
    try:catalog=json.loads(catalog_bytes)
    except (ValueError,TypeError):raise SceneInputError('invalid room-owned catalog')
    need(type(catalog) is dict and type(state) is dict and type(actors) is dict and type(room) is dict)
    context=catalog.get('room_context');actor_context=catalog.get('actor_context');digest=sha256(catalog_bytes).hexdigest()
    need(type(context) is dict and context.get('profile')==PROFILE and context.get('game') in ('maniac','zak') and type(actor_context) is dict and actor_context.get('game')==context['game'] and integer(catalog.get('version'),1,2) and catalog.get('dialect')=='classic')
    need(set(context)==set(I32+U32+U8+tuple(ARRAYS)+('profile','game')))
    validate_fields({k:v for k,v in context.items() if k not in ('profile','game')})
    need(room.get('schema')=='fdisbull-scumm-full-room-owned-1' and room.get('catalog_sha256')==state.get('catalog_sha256')==digest and room.get('actor_state_sha256')==state.get('actor_state_sha256')==actors.get('actor_state_sha256'))
    for k in ('epoch','control_generation','retired','pc','view_id','room_owned_epoch','room_owned_generation'):
        need(type(room.get(k)) is int and type(state.get(k)) is int and room[k]==state[k])
    row=room.get('state');encoded=room_owned_bytes(row,catalog['version'],room['room_owned_epoch'],room['room_owned_generation'],digest)
    need(room.get('room_owned_sha256')==state.get('room_owned_sha256')==sha256(encoded).hexdigest())
    compose=compose_full_actors_v2 if actor_context.get('snapshot_version')==2 else compose_full_actors
    actor_packet=compose(code=code,catalog_bytes=catalog_bytes,state=state,actors=actors,bank=bank)
    need(actor_packet['context']['room_known'] is True and type(room.get('current_room')) is int and room['current_room']==actor_packet['context']['current_room'] and integer(room.get('room_owned_actor_room_generation'),0,(1<<64)-1) and room['room_owned_actor_room_generation']==state.get('room_owned_actor_room_generation') and type(state.get('room_owned_actor_room_generation')) is int)
    return {'schema':'fdisbull-scumm-room-owned-snapshot-1','state':deepcopy(row),'current_room':room['current_room'],'room_generation':room['room_owned_actor_room_generation'],'room_owned_sha256':room['room_owned_sha256'],'qualification':'catalog-authored logical room model; not a completed room transition'}
