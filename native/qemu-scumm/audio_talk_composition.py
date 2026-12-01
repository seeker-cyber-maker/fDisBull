"""Validate current speech logical state; no playback-history claim."""
from copy import deepcopy
from hashlib import sha256
import json
import struct
from events3_composition import SceneInputError,integer

def need(ok):
    if not ok:raise SceneInputError('invalid audio talk snapshot')

def audio_talk_snapshot_bytes(speech):
    need(type(speech) is dict and all(integer(speech.get(k),0,(1<<64)-1) for k in ('audio_talk_epoch','audio_talk_generation')) and integer(speech.get('digi_mode'),0,255) and integer(speech.get('handle_state'),0,2))
    return struct.pack('<BQQBB',1,speech['audio_talk_epoch'],speech['audio_talk_generation'],speech['digi_mode'],speech['handle_state'])

def compose_audio_talk(*,catalog_bytes,state,speech):
    need(type(catalog_bytes) is bytes and type(state) is dict and type(speech) is dict)
    catalog=json.loads(catalog_bytes);h=sha256(catalog_bytes).hexdigest()
    need(type(catalog.get('version')) is int and catalog['version'] in (0,1,2) and catalog.get('dialect')=='classic' and type(state.get('version')) is int and state['version']==catalog['version'] and state.get('dialect')=='classic' and speech.get('schema')=='fdisbull-scumm-full-audio-talk-1' and speech.get('catalog_sha256')==state.get('catalog_sha256')==h)
    need(all(type(state.get(k)) is int and type(speech.get(k)) is int and state[k]==speech[k] for k in ('epoch','control_generation','retired','pc','view_id','audio_talk_epoch','audio_talk_generation')) and type(state.get('audio_epoch')) is int and state['audio_epoch']==state['audio_talk_epoch'])
    digest=sha256(audio_talk_snapshot_bytes(speech)).hexdigest();need(state.get('audio_talk_sha256')==speech.get('audio_talk_sha256')==digest)
    return {'speech':deepcopy(speech),'qualification':'current native speech-mode/handle state; no playback or history claim'}
