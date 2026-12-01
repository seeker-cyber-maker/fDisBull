"""Narrator SCENE requires both independently bound snapshots."""
from copy import deepcopy
from hashlib import sha256
import json
import pytest
from audio_talk_composition import audio_talk_snapshot_bytes
from dialog_composition import dialog_snapshot_bytes
from events3_composition import compose_events3,load_full_view,SceneInputError
from test_dialog_composition import fixture as dialog_fixture
from test_events3_composition import Events3Tests

def test_narrator_requires_valid_dialog_and_speech_checkpoint():
    raw,state,dialog=dialog_fixture();catalog=json.loads(raw);code=b'\x42\x02\x00';code_hash=sha256(code).hexdigest();catalog.update(schema='fdisbull-scumm-full-catalog-1',code_sha256=code_hash,code_size=len(code),variable_count=64);raw=json.dumps(catalog,sort_keys=True).encode();h=sha256(raw).hexdigest()
    state.update(schema='fdisbull-scumm-full-state-1',catalog_sha256=h,sha256=code_hash,size=3,variable_count=64,epoch=1,control_generation=3,retired=1,pc=2,status=3,mask=0,audio_epoch=4,audio_talk_epoch=4,audio_talk_generation=3)
    dialog.update(catalog_sha256=h,epoch=1,control_generation=3,retired=1,pc=2);dialog['profile']['catalog_sha256']=h;dialog['dialog_sha256']=state['dialog_sha256']=sha256(dialog_snapshot_bytes(dialog)).hexdigest()
    speech={'schema':'fdisbull-scumm-full-audio-talk-1','catalog_sha256':h,'epoch':1,'control_generation':3,'retired':1,'pc':2,'view_id':1,'audio_talk_epoch':4,'audio_talk_generation':3,'digi_mode':0,'handle_state':1};speech['audio_talk_sha256']=state['audio_talk_sha256']=sha256(audio_talk_snapshot_bytes(speech)).hexdigest()
    bank=load_full_view(code,raw,state);_,journal,_=Events3Tests().fixture();row=journal['records'][0];row['source'].update(kind=3,id=1,resource_kind=0,resource_id=0,resource_sha256=code_hash,body_offset=0);row['transfer'].update(active_kind=3,active_id=1,active_hash=code_hash,active_pc=2,has_caller=False)
    row.update(channel=1,scene_total=1,scene_staged=1,scene_stored=1,resolved_signed=[],has_destination=False,destination=0,destination_before=0,destination_after=0,writes=[],branch_taken=False,decoded={'op':'x','handler_id':1,'handler':'x','size':2,'next':2,'branch':0,'conditional':0,'subop':0,'payload_pc':0,'payload_size':0,'args':[]})
    row['change']={'domain':'dialog','field':1,'subject':0,'value_kind':0,'before':0,'after':1,'source_id':0,'source_sha256':h,'before_span':0,'before_size':0,'after_span':0,'after_size':0};journal.update(eligible=[0,1],stored=[0,1])
    assert compose_events3(bank=bank,journal=journal,scene=state,catalog_bytes=raw,dialog=dialog,speech=speech)['witnesses'][0]['change']['field']==1
    with pytest.raises(SceneInputError):compose_events3(bank=bank,journal=journal,scene=state)
    with pytest.raises(SceneInputError):compose_events3(bank=bank,journal=journal,scene=state,catalog_bytes=raw,dialog=dialog)
    for packet,key in ((dialog,'message'),(speech,'digi_mode')):
        bad=deepcopy(packet)
        if key=='message':bad['message']['have_msg']=1
        else:bad[key]=1
        with pytest.raises(SceneInputError):compose_events3(bank=bank,journal=journal,scene=state,catalog_bytes=raw,dialog=bad if packet is dialog else dialog,speech=bad if packet is speech else speech)
