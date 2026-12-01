#!/usr/bin/env python3
"""Validate a current source/checkpoint-bound full-actor snapshot.

The digest is the public little-endian FullActor v1 encoding, independently
reconstructed here. It binds current state, not visibility or rendered pixels.
"""
from copy import deepcopy
from hashlib import sha256
import json
from events3_composition import SceneInputError,integer,load_full_view

BYTE_FIELDS=('talk_color','speaking','room','moving','costume','walkbox','walk_dest_box','walk_current_box')
WORD_FIELDS=('sound','facing','target_facing')
SIGNED_FIELDS=('x','y','walk_dest_x','walk_dest_y','walk_dest_dir','walk_point3_x')
BOOL_FIELDS=('visible','ignore_turns','need_redraw')

def need(condition,message):
    if not condition:raise SceneInputError(message)

def actor_bytes(snapshot):
    need(type(snapshot) is dict and type(snapshot.get('actors')) is list and 1<=len(snapshot['actors'])<=256,
         'invalid actor snapshot')
    count=len(snapshot['actors']);version=snapshot.get('version');dialect=snapshot.get('dialect')
    need(integer(version,0,2) and dialect in ('classic','nes','c64') and
         type(snapshot.get('room_known')) is bool and integer(snapshot.get('current_room'),0,255) and
         type(snapshot.get('ego_known')) is bool and integer(snapshot.get('ego_actor'),0,65535) and
         integer(snapshot.get('default_talk_color'),0,255) and type(snapshot.get('ego_positioned')) is bool,
         'invalid actor global context')
    encode=lambda value,size,signed=False:int(value).to_bytes(size,'little',signed=signed)
    out=bytearray((1,version,{'classic':0,'nes':1,'c64':2}[dialect]));out+=encode(count,2)
    out+=bytes((snapshot['room_known'],snapshot['current_room'],snapshot['ego_known']))
    out+=encode(snapshot['ego_actor'],2)+bytes((snapshot['default_talk_color'],snapshot['ego_positioned']))
    for index,row in enumerate(snapshot['actors']):
        need(type(row) is dict and type(row.get('id')) is int and row['id']==index and
             all(integer(row.get(k),0,255) for k in BYTE_FIELDS) and
             all(integer(row.get(k),0,65535) for k in WORD_FIELDS) and
             all(integer(row.get(k),-32768,32767) for k in SIGNED_FIELDS) and
             integer(row.get('anim_repeat'),-128,127) and integer(row.get('generation'),0,(1<<64)-1) and
             all(type(row.get(k)) is bool for k in BOOL_FIELDS), 'invalid actor row')
        need(row['facing']<360 and row['target_facing']<360,'invalid actor direction')
        out+=encode(index,2)+encode(row['sound'],2)+bytes((row['talk_color'],row['speaking'],row['anim_repeat']&255))
        for k in ('x','y'):out+=encode(row[k],2,signed=True)
        out+=encode(row['facing'],2)+encode(row['target_facing'],2)
        out+=bytes((row['room'],row['moving'],row['costume'],row['visible'],row['ignore_turns'],row['need_redraw']))
        out+=encode(row['generation'],8)+bytes((row['walkbox'],row['walk_dest_box'],row['walk_current_box']))
        for k in ('walk_dest_x','walk_dest_y','walk_dest_dir','walk_point3_x'):out+=encode(row[k],2,signed=True)
    need(len(out)==12+40*count,'actor encoding size mismatch')
    return bytes(out)

def compose_full_actors(*,code,catalog_bytes,state,actors,bank=None):
    """Consume a stopped getter at the same checkpoint as full state."""
    catalog=json.loads(catalog_bytes)
    if bank is None: bank=load_full_view(code,catalog_bytes,state)
    else:
        need(bank.get('scheduler') is True and bank.get('catalog_sha256')==sha256(catalog_bytes).hexdigest() and
             state.get('catalog_sha256')==bank['catalog_sha256'] and ('view',state.get('view_id')) in bank['sources'],
             'actor scheduler source mismatch')
    context=catalog.get('actor_context')
    need(type(context) is dict and integer(context.get('actor_count'),1,256) and
         context.get('game') in ('maniac','zak','other') and type(context.get('maniac_v2_demo')) is bool,
         'invalid admitted actor context')
    need(type(actors) is dict and actors.get('schema')=='fdisbull-scumm-full-actors-1' and
         actors.get('catalog_sha256')==state.get('catalog_sha256')==bank['catalog_sha256'] and
         actors.get('version')==state.get('version')==bank['version'] and
         actors.get('dialect')==state.get('dialect')==bank['dialect'] and
         all(type(actors.get(k)) is int and actors[k]==state.get(k)
             for k in ('epoch','control_generation','retired','pc','view_id')) and
         type(actors.get('actors')) is list and len(actors['actors'])==context['actor_count'],
         'actor snapshot checkpoint mismatch')
    if 'ego_var' in context:
        index=context['ego_var'];variables=state.get('vars')
        need(integer(index,0,bank['variable_count']-1) and type(variables) is list and
             len(variables)==bank['variable_count'] and integer(variables[index],-(1<<31),(1<<31)-1) and
             type(actors.get('ego_var')) is int and actors['ego_var']==index and
             type(actors.get('ego_var_value')) is int and actors['ego_var_value']==variables[index] and
             actors.get('ego_known') is True and actors.get('ego_actor')==
                 (variables[index] if 0<=variables[index]<context['actor_count'] else 65535),
             'actor ego variable binding mismatch')
        binding={'mode':'variable','index':index,'value':variables[index]}
    else:
        binding={'mode':'injected_fixed_context'}
    encoded=actor_bytes(actors);digest=sha256(encoded).hexdigest()
    need(state.get('actor_state_sha256')==actors.get('actor_state_sha256')==digest,
         'actor snapshot digest mismatch')
    return {'schema':'fdisbull-scumm-full-actor-snapshot-1','source':{'catalog_sha256':bank['catalog_sha256'],
            'view_id':state['view_id'],'active_code_sha256':sha256(bank['sources'][('view',state['view_id'])]['code']).hexdigest()},
            'checkpoint':{k:state[k] for k in ('epoch','control_generation','retired','pc','status')},
            'actors':deepcopy(actors['actors']),'context':{k:deepcopy(actors[k]) for k in
            ('room_known','current_room','ego_known','ego_actor','default_talk_color','ego_positioned')},
            'qualification':{'state':'current_native_snapshot','history_complete':False,'rendered':False,
                             'ego_binding':binding}}
