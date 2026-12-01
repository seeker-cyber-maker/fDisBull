from copy import deepcopy
from hashlib import sha256
import json
import pytest
from dialog_composition import compose_dialog,dialog_snapshot_bytes

def fixture():
    profile={'version':2,'dialect':0,'maniac':0,'demo':0,'old256':0,'color16':0,'platform_profile':1,'plain_ltr':1,'plain_conversion':1,'enhancements_disabled':1,'translation_disabled':1,'screen_width':32,'screen_top':0,'screen_id':2,'strip_count':4,'screen_topline':0,'screen_height':40}
    message={'generation':0,'have_msg':0,'talk_delay':0,'msg_count':0,'buffer_pos':0,'v1_talking_actor':255,'renderer_start_left':0,'renderer_charset_id':0,'keep_text':False,'have_actor_speech_msg':False,'charset_color':0,'renderer_color':0,'string_slot_color':0,'default_text_speed':0,'charset_disable_offsets_x':False,'renderer_center':False,'force_2byte_height':False}
    ui={'generation':0,'has_mask':False,'post_gui_mask':False,'first_char':False,'focus_active':True,'text_screen':0,'left':0,'top':0,'right':31,'next_left':0,'next_top':0,'text_rect':[0,0,0,0],'focus':[0,0,0,0]}
    config={k:v for k,v in profile.items() if k not in ('version','dialect')};config.update(schema_version=1,initial_message=deepcopy(message),initial_ui=deepcopy(ui),initial_top=[40]*4,initial_bottom=[0]*4)
    raw=json.dumps({'version':2,'dialect':'classic','resource_context':{'game':'other'},'dialog_context':config},sort_keys=True).encode();h=sha256(raw).hexdigest();profile['catalog_sha256']=h
    d={'schema':'fdisbull-scumm-full-dialog-1','catalog_sha256':h,'epoch':4,'control_generation':1,'retired':2,'pc':4,'view_id':1,'profile':profile,'message':message,'ui':ui,'dialog_epoch':12,'top':[40]*4,'bottom':[0]*4};d['dialog_sha256']=sha256(dialog_snapshot_bytes(d)).hexdigest()
    state={'version':2,'dialect':'classic','catalog_sha256':h,'epoch':4,'control_generation':1,'retired':2,'pc':4,'view_id':1,'dialog_epoch':12,'dialog_sha256':d['dialog_sha256'],'dialog_message_generation':0,'dialog_ui_generation':0}
    return raw,state,d

def test_dialog_checkpoint_and_tamper():
    raw,state,d=fixture();assert compose_dialog(catalog_bytes=raw,state=state,dialog=d)['dialog']==d
    for key,value in [('dialog_epoch',13),('dialog_sha256','0'*64),('pc',True)]:
        bad=deepcopy(d);bad[key]=value
        with pytest.raises(ValueError):compose_dialog(catalog_bytes=raw,state=state,dialog=bad)
    bad=deepcopy(d);bad['top'][0]=2
    with pytest.raises(ValueError):compose_dialog(catalog_bytes=raw,state=state,dialog=bad)
    bad=deepcopy(d);bad['message']['talk_delay']=32768;bad['dialog_sha256']=sha256(dialog_snapshot_bytes(bad)).hexdigest();state['dialog_sha256']=bad['dialog_sha256']
    with pytest.raises(ValueError):compose_dialog(catalog_bytes=raw,state=state,dialog=bad)


def test_authored_amiga_dialog_and_room_profile_pairing():
    raw,state,d=fixture(); catalog=json.loads(raw)
    catalog['dialog_context']['platform_profile']=2;catalog['dialog_context']['maniac']=1
    catalog['resource_context']['game']='maniac'
    catalog['room_context']={'profile':'classic_amiga_v2_small_header_non_he_maniac'}
    raw=json.dumps(catalog,sort_keys=True).encode();digest=sha256(raw).hexdigest()
    d['profile']['platform_profile']=2;d['profile']['maniac']=1;d['profile']['catalog_sha256']=digest
    d['catalog_sha256']=state['catalog_sha256']=digest
    d['dialog_sha256']=state['dialog_sha256']=sha256(dialog_snapshot_bytes(d)).hexdigest()
    assert compose_dialog(catalog_bytes=raw,state=state,dialog=d)['dialog']==d
    catalog['room_context']['profile']='classic_dos_small_header_non_he_maniac_zak'
    raw=json.dumps(catalog,sort_keys=True).encode();digest=sha256(raw).hexdigest()
    d['profile']['catalog_sha256']=d['catalog_sha256']=state['catalog_sha256']=digest
    d['dialog_sha256']=state['dialog_sha256']=sha256(dialog_snapshot_bytes(d)).hexdigest()
    with pytest.raises(ValueError,match='platform profiles conflict'):compose_dialog(catalog_bytes=raw,state=state,dialog=d)
