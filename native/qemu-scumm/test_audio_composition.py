import copy
import hashlib
import json
import pytest
from audio_composition import audio_bytes,compose_audio
from events3_composition import SceneInputError

def test_checkpoint_and_integrity():
    row={'sound':-1,'offset':-2147483648,'channel':0,'flags':0,'freq':0,'pan':-3,'volume':2}
    ctx={'queue_pos':1,'external_uncertain':False,'last_sound':4294967295,'cd_sound':-1,'music_timer':-4,'replacement_start':9,'queue':[copy.deepcopy(row) for _ in range(10)]}
    catalog=json.dumps({'version':1,'dialect':'classic','game_hooks':'none','variable_count':38,'audio_context':ctx}).encode();ch=hashlib.sha256(catalog).hexdigest()
    audio={'schema':'fdisbull-scumm-full-audio-1','version':1,'dialect':'classic','catalog_sha256':ch,
           'epoch':1,'control_generation':2,'retired':3,'pc':4,'view_id':1,'audio_epoch':9,'audio_generation':8,'last_operation':7,
           'queue_pos':1,'external_uncertain':False,'last_sound':4294967295,'cd_sound':-1,'music_timer':-4,'replacement_start':9,'queue':[copy.deepcopy(row) for _ in range(10)]}
    digest=hashlib.sha256(audio_bytes(audio)).hexdigest();audio['audio_state_sha256']=digest
    state={k:audio[k] for k in ('catalog_sha256','version','dialect','epoch','control_generation','retired','pc','view_id','audio_state_sha256','audio_epoch','audio_generation')};state['audio_last_operation']=7
    bank={'catalog_sha256':ch,'resource_context':{}}
    assert compose_audio(catalog_bytes=catalog,state=state,audio=audio,bank=bank)['audio_state_sha256']==digest
    uncertain=copy.deepcopy(audio);uncertain['external_uncertain']=True
    uncertain_digest=hashlib.sha256(audio_bytes(uncertain)).hexdigest();uncertain['audio_state_sha256']=uncertain_digest
    uncertain_state=dict(state,audio_state_sha256=uncertain_digest)
    assert compose_audio(catalog_bytes=catalog,state=uncertain_state,audio=uncertain,bank=bank)['audio']['external_uncertain'] is True
    small=json.loads(catalog);small['variable_count']=37;small_bytes=json.dumps(small).encode();small_hash=hashlib.sha256(small_bytes).hexdigest()
    with pytest.raises(SceneInputError):
        compose_audio(catalog_bytes=small_bytes,state=dict(state,catalog_sha256=small_hash),
                      audio=dict(audio,catalog_sha256=small_hash),bank=dict(bank,catalog_sha256=small_hash))
    for key,value in [('queue_pos',True),('audio_generation',9),('external_uncertain',True),('audio_state_sha256','0'*64)]:
        bad=copy.deepcopy(audio);bad[key]=value
        with pytest.raises(SceneInputError):compose_audio(catalog_bytes=catalog,state=state,audio=bad,bank=bank)
