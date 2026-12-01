"""Authored START inputs and source oracle; native observation lives in the test.

This fixture contains no game bytes and does not invent continuation packets or
device acknowledgements.
"""
from hashlib import sha256
import json
from pathlib import Path

from test_room_exec_views_native import make_catalog as room_catalog
from events3_composition import load_full_scheduler_views
from room_owned_rmo2 import compose_room_owned_rmo2
from dialog_composition import compose_dialog
from audio_talk_composition import compose_audio_talk
from text_context_composition import compose_text

def build(base: Path, mode='direct'):
    if mode not in ('direct','variable'):raise ValueError('unsupported authored operand mode')
    path,_=room_catalog(base,'both');catalog=json.loads(path.read_bytes())
    code=bytes.fromhex('720200') if mode=='direct' else bytes.fromhex('1a280200f22800')
    catalog.update(code_size=len(code),code_sha256=sha256(code).hexdigest())
    catalog['room_context'].update(do_effect=1,screen_effect_flag=1,new_effect=7,switch_effect=9)
    queue=[dict(sound=0,offset=0,channel=0,flags=0,freq=0,pan=0,volume=0) for _ in range(10)]
    catalog['audio_context']=dict(queue_pos=0,last_sound=0,cd_sound=0,music_timer=0,replacement_start=0,external_uncertain=False,queue=queue)
    catalog['text_context']=dict(plain_conversion_profile=True,enhancements_disabled=True,translation_disabled=True,screen_width=32,charset_initial='zero',actor_to_print=0,xpos=7,ypos=8,right=30,center=False,overhead=False)
    message=dict(generation=0,have_msg=17,talk_delay=23,msg_count=0,buffer_pos=0,v1_talking_actor=255,renderer_start_left=0,renderer_charset_id=0,keep_text=False,have_actor_speech_msg=False,charset_color=0,renderer_color=0,string_slot_color=3,default_text_speed=6,charset_disable_offsets_x=False,renderer_center=False,force_2byte_height=False)
    ui=dict(generation=0,has_mask=False,post_gui_mask=False,first_char=False,focus_active=True,text_screen=0,left=0,top=0,right=31,next_left=4,next_top=5,text_rect=[0,0,0,0],focus=[0,0,0,0])
    catalog['dialog_context']=dict(schema_version=1,maniac=1,demo=0,old256=0,color16=0,platform_profile=2,plain_ltr=1,plain_conversion=1,enhancements_disabled=1,translation_disabled=1,screen_width=32,screen_top=10,screen_id=2,strip_count=4,screen_topline=0,screen_height=40,initial_message=message,initial_ui=ui,initial_top=[40]*4,initial_bottom=[0]*4)
    path.write_text(json.dumps(catalog,sort_keys=True)+'\n');return path,code

def capture(q,raw,code):
    state=json.loads(q.get('scumm-full-state-json'));resources=json.loads(q.get('scumm-full-resources-json'))
    bank=load_full_scheduler_views(root_code=code,catalog_bytes=raw,state=state,resources=resources,root_view_id=1,script_bytes={})
    actors=json.loads(q.get('scumm-full-actors-json'));room=json.loads(q.get('scumm-full-room-owned-json'))
    dialog=json.loads(q.get('scumm-full-dialog-json'));speech=json.loads(q.get('scumm-full-audio-talk-json'));text=json.loads(q.get('scumm-full-text-json'))
    room_scene=compose_room_owned_rmo2(code=code,catalog_bytes=raw,state=state,actors=actors,room=room,bank=bank)
    compose_dialog(catalog_bytes=raw,state=state,dialog=dialog);compose_audio_talk(catalog_bytes=raw,state=state,speech=speech)
    compose_text(catalog_bytes=raw,state=state,text=text,bank=bank)
    return dict(state=state,resources=resources,actors=actors,room=room,dialog=dialog,speech=speech,text=text,room_scene=room_scene)

def logical_oracle(initial):
    """Semantic fields only: not a fabricated native packet or digest."""
    return {'have_msg':0,'talk_delay':0,'keep_text':False,
            'next_left':initial['text']['xpos'],
            'next_top':initial['text']['ypos']+initial['dialog']['profile']['screen_top'],
            'do_effect':0,'screen_effect_flag':0,
            'new_effect':initial['room']['state']['switch_effect'],
            'speech_mode':initial['speech']['digi_mode'],
            'speech_handle':initial['speech']['handle_state']}
