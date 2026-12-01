from copy import deepcopy
from hashlib import sha256
import json
import pytest
from audio_talk_composition import audio_talk_snapshot_bytes,compose_audio_talk
from events3_composition import SceneInputError

def test_speech_digest_checkpoint_and_stale():
    raw=json.dumps({'version':2,'dialect':'classic'}).encode();h=sha256(raw).hexdigest();state={'version':2,'dialect':'classic','catalog_sha256':h,'epoch':2,'control_generation':3,'retired':1,'pc':4,'view_id':1,'audio_epoch':4,'audio_talk_epoch':4,'audio_talk_generation':3};s={'schema':'fdisbull-scumm-full-audio-talk-1','catalog_sha256':h,'epoch':2,'control_generation':3,'retired':1,'pc':4,'view_id':1,'audio_talk_epoch':4,'audio_talk_generation':3,'digi_mode':0,'handle_state':1};s['audio_talk_sha256']=state['audio_talk_sha256']=sha256(audio_talk_snapshot_bytes(s)).hexdigest();assert audio_talk_snapshot_bytes(s).hex()=='01040000000000000003000000000000000001';assert compose_audio_talk(catalog_bytes=raw,state=state,speech=s)['speech']==s
    for key,value in [('handle_state',2),('audio_talk_epoch',5),('retired',True)]:
        bad=deepcopy(s);bad[key]=value
        with pytest.raises(SceneInputError):compose_audio_talk(catalog_bytes=raw,state=state,speech=bad)
    forged=deepcopy(s);forged['audio_talk_epoch']=5;forged['audio_talk_sha256']=sha256(audio_talk_snapshot_bytes(forged)).hexdigest();changed=deepcopy(state);changed['audio_talk_epoch']=5;changed['audio_talk_sha256']=forged['audio_talk_sha256']
    with pytest.raises(SceneInputError):compose_audio_talk(catalog_bytes=raw,state=changed,speech=forged)
