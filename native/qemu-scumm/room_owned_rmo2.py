"""Authored Amiga profile: checkpoint-bound logical state, not intake proof."""
from copy import deepcopy
from hashlib import sha256
import json
from room_owned_composition import (ARRAYS, I32, U32, U8, SceneInputError,
                                    room_owned_bytes, integer)
from full_actor_composition import compose_full_actors
from actor_snapshot_v2_composition import compose_full_actors_v2

PROFILE = 'classic_amiga_v2_small_header_non_he_maniac'
FIELDS = I32 + U32 + U8 + tuple(ARRAYS)

def need(condition):
    if not condition:
        raise SceneInputError('invalid RMO2 room-owned snapshot')

def encode_rmo2(row, version, epoch, generation, catalog_sha):
    need(type(row) is dict and set(row) == set(FIELDS + ('do_effect',)))
    need(type(version) is int and version == 2 and integer(row['do_effect'], 0, 1))
    base = room_owned_bytes({key: row[key] for key in FIELDS}, version, epoch, generation, catalog_sha)
    data = b'RMO2' + base[4:5] + b'\x02' + base[6:] + bytes((row['do_effect'],))
    need(len(data) == 957)
    return data

def compose_room_owned_rmo2(*, code, catalog_bytes, state, actors, room, bank=None):
    try:
        catalog = json.loads(catalog_bytes)
    except (ValueError, TypeError):
        raise SceneInputError('invalid room-owned catalog')
    need(type(catalog) is dict and type(state) is dict and type(actors) is dict and type(room) is dict)
    ctx = catalog.get('room_context'); actor_ctx = catalog.get('actor_context')
    digest = sha256(catalog_bytes).hexdigest()
    need(type(ctx) is dict and set(ctx) == set(FIELDS + ('do_effect', 'profile', 'game')) and
         ctx['profile'] == PROFILE and ctx['game'] == 'maniac' and type(actor_ctx) is dict and
         actor_ctx.get('game') == 'maniac' and type(catalog.get('version')) is int and
         catalog['version'] == 2 and catalog.get('dialect') == 'classic')
    encode_rmo2({k: ctx[k] for k in FIELDS + ('do_effect',)}, 2, 1, 0, digest)
    need(room.get('schema') == 'fdisbull-scumm-full-room-owned-2' and
         room.get('catalog_sha256') == state.get('catalog_sha256') == digest and
         room.get('actor_state_sha256') == state.get('actor_state_sha256') == actors.get('actor_state_sha256'))
    for key in ('epoch', 'control_generation', 'retired', 'pc', 'view_id', 'room_owned_epoch', 'room_owned_generation'):
        maximum = (1 << (32 if key in ('pc', 'view_id') else 64)) - 1
        minimum = 1 if key in ('epoch', 'view_id', 'room_owned_epoch') else 0
        need(integer(room.get(key), minimum, maximum) and integer(state.get(key), minimum, maximum) and room[key] == state[key])
    row = room.get('state')
    encoded = encode_rmo2(row, 2, room['room_owned_epoch'], room['room_owned_generation'], digest)
    need(room.get('room_owned_sha256') == state.get('room_owned_sha256') == sha256(encoded).hexdigest())
    compose = compose_full_actors_v2 if actor_ctx.get('snapshot_version') == 2 else compose_full_actors
    actor_packet = compose(code=code, catalog_bytes=catalog_bytes, state=state, actors=actors, bank=bank)
    need(actor_packet['context']['room_known'] is True and type(room.get('current_room')) is int and
         room['current_room'] == actor_packet['context']['current_room'] and
         integer(room.get('room_owned_actor_room_generation'), 0, (1 << 64)-1) and
         type(state.get('room_owned_actor_room_generation')) is int and
         room['room_owned_actor_room_generation'] == state['room_owned_actor_room_generation'])
    return {'schema': 'fdisbull-scumm-room-owned-snapshot-2', 'state': deepcopy(row),
            'current_room': room['current_room'], 'room_generation': room['room_owned_actor_room_generation'],
            'room_owned_sha256': room['room_owned_sha256'],
            'qualification': 'authored Amiga profile; original intake chain not established'}
