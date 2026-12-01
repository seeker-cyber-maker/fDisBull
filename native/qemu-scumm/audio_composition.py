"""Validate checkpoint-bound logical audio state; no playback is inferred."""
from copy import deepcopy
from hashlib import sha256
import json
from events3_composition import SceneInputError, integer

def need(ok):
    if not ok:
        raise SceneInputError('invalid logical audio state')

def audio_bytes(audio):
    need(type(audio) is dict and integer(audio.get('version'),0,2) and audio.get('dialect') in ('classic','nes','c64') and
         integer(audio.get('queue_pos'),0,10) and type(audio.get('external_uncertain')) is bool and
         all(integer(audio.get(k),0,(1<<64)-1) for k in ('audio_epoch','audio_generation','last_operation')) and
         integer(audio.get('last_sound'),0,(1<<32)-1) and integer(audio.get('replacement_start'),0,(1<<32)-1) and
         integer(audio.get('cd_sound'),-(1<<15),(1<<15)-1) and integer(audio.get('music_timer'),-(1<<31),(1<<31)-1) and
         type(audio.get('queue')) is list and len(audio['queue'])==10)
    raw=bytearray((1,audio['version'],('classic','nes','c64').index(audio['dialect']),audio['queue_pos'],audio['external_uncertain']))
    for key in ('audio_epoch','audio_generation','last_operation'):raw+=audio[key].to_bytes(8,'little')
    raw+=audio['last_sound'].to_bytes(4,'little')+audio['cd_sound'].to_bytes(2,'little',signed=True)
    raw+=audio['music_timer'].to_bytes(4,'little',signed=True)+audio['replacement_start'].to_bytes(4,'little')
    for row in audio['queue']:
        need(type(row) is dict and integer(row.get('sound'),-(1<<15),(1<<15)-1) and
             integer(row.get('offset'),-(1<<31),(1<<31)-1) and
             all(integer(row.get(k),-(1<<15),(1<<15)-1) for k in ('channel','flags','freq','pan','volume')))
        raw+=row['sound'].to_bytes(2,'little',signed=True)+row['offset'].to_bytes(4,'little',signed=True)
        for key in ('channel','flags','freq','pan','volume'):raw+=row[key].to_bytes(2,'little',signed=True)
    need(len(raw)==203)
    return bytes(raw)

def compose_audio(*,catalog_bytes,state,audio,bank):
    catalog=json.loads(catalog_bytes);ctx=catalog.get('audio_context');ch=sha256(catalog_bytes).hexdigest()
    need(type(ctx) is dict and catalog.get('game_hooks')=='none' and type(bank.get('resource_context')) is dict and
         bank.get('catalog_sha256')==state.get('catalog_sha256')==ch and
         type(audio) is dict and audio.get('schema')=='fdisbull-scumm-full-audio-1' and audio.get('catalog_sha256')==ch and
         type(catalog.get('version')) is int and catalog['version']==state.get('version')==audio.get('version') and
         type(catalog.get('dialect')) is str and catalog['dialect']==state.get('dialect')==audio.get('dialect') and
         all(type(audio.get(k)) is int and type(state.get(k)) is int and audio[k]==state[k]
             for k in ('epoch','control_generation','retired','pc','view_id')) and
         all(type(state.get(k)) is int and state[k]==audio.get(k)
             for k in ('audio_epoch','audio_generation')) and type(state.get('audio_last_operation')) is int and
         state['audio_last_operation']==audio.get('last_operation'))
    need(integer(catalog.get('variable_count'),1,65536) and
         (catalog['version']==0 or catalog['variable_count'] >= 38) and
         ctx.get('external_uncertain') is False)
    initial=dict(ctx,version=catalog['version'],dialect=catalog['dialect'],audio_epoch=0,audio_generation=0,last_operation=0)
    audio_bytes(initial)
    digest=sha256(audio_bytes(audio)).hexdigest()
    need(audio.get('audio_state_sha256')==state.get('audio_state_sha256')==digest)
    return {'schema':'fdisbull-scumm-audio-snapshot-1','audio':deepcopy(audio),
            'audio_state_sha256':digest,'qualification':'logical queue and driver uncertainty; playback is not established'}
