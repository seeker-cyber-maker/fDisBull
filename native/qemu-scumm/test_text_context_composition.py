from copy import deepcopy
from hashlib import sha256
import json
import pytest
from events3_composition import load_full_view,SceneInputError
from text_context_composition import compose_text,text_snapshot_bytes

def test_source_bound_snapshot_and_tamper():
 code=b'\x14\x01A\x00';codehash=sha256(code).hexdigest()
 profile={'plain_conversion_profile':True,'enhancements_disabled':True,'translation_disabled':True,'screen_width':320,'charset_initial':'zero','actor_to_print':0,'xpos':1,'ypos':2,'right':319,'center':False,'overhead':True}
 catalog=json.dumps({'schema':'fdisbull-scumm-full-catalog-1','version':2,'dialect':'classic','code_sha256':codehash,'code_size':len(code),'variable_count':64,'text_context':profile}).encode();cataloghash=sha256(catalog).hexdigest()
 state={'schema':'fdisbull-scumm-full-state-1','catalog_sha256':cataloghash,'sha256':codehash,'size':len(code),'version':2,'dialect':'classic','variable_count':64,'view_id':1,'epoch':1,'control_generation':2,'retired':1,'pc':4,'status':3,'mask':0,'text_epoch':4,'text_generation':1}
 text={'schema':'fdisbull-scumm-full-text-1','catalog_sha256':cataloghash,'epoch':1,'control_generation':2,'retired':1,'pc':4,'view_id':1,'text_epoch':4,'text_generation':1,'actor_to_print':1,'xpos':0,'ypos':0,'right':319,'center':False,'overhead':False,'has_source':True,'charset_sha256':sha256(b'A'+bytes(511)).hexdigest(),
       'source':{'kind':3,'view_id':1,'resource_kind':0,'resource_id':0,'entry_id':0,'body_offset':0,'body_size':len(code),'resource_sha256':codehash,'code_sha256':codehash},'instruction_pc':0,'text_start':2,'text_size':2,'source_slot':0,'source_slot_generation':0}
 state['text_sha256']=text['text_sha256']=sha256(text_snapshot_bytes(text)).hexdigest();bank=load_full_view(code,catalog,state)
 assert len(text_snapshot_bytes(text))==231
 assert compose_text(catalog_bytes=catalog,state=state,text=text,bank=bank)['text_sha256']==state['text_sha256']
 for key,value in [('charset_sha256','0'*64),('text_generation',True),('source_slot_generation',1),('text_start',3),('actor_to_print',256)]:
  bad=deepcopy(text);bad[key]=value
  with pytest.raises(SceneInputError):compose_text(catalog_bytes=catalog,state=state,text=bad,bank=bank)
 for key,value in [('actor_to_print',True),('xpos',32768),('ypos',-32769),('right',False),('center',1),('overhead',0),('screen_width',0),('charset_initial','other')]:
  badcat=json.loads(catalog);badcat['text_context'][key]=value;encoded=json.dumps(badcat).encode();h=sha256(encoded).hexdigest()
  with pytest.raises(SceneInputError):compose_text(catalog_bytes=encoded,state=dict(state,catalog_sha256=h),text=dict(text,catalog_sha256=h),bank=dict(bank,catalog_sha256=h))
 badbank=dict(bank,version=1)
 with pytest.raises(SceneInputError):compose_text(catalog_bytes=catalog,state=state,text=text,bank=badbank)
 bad=deepcopy(text);bad['status']=4
 with pytest.raises(SceneInputError):compose_text(catalog_bytes=catalog,state=state,text=bad,bank=bank)
 bad=deepcopy(text);bad['source']['code_sha256']='a'*64;bad['text_sha256']=sha256(text_snapshot_bytes(bad)).hexdigest()
 with pytest.raises(SceneInputError):compose_text(catalog_bytes=catalog,state=dict(state,text_sha256=bad['text_sha256']),text=bad,bank=bank)

def test_cross_language_initial_vector():
 text={'text_epoch':4,'text_generation':0,'actor_to_print':0,'xpos':1,'ypos':2,'right':319,'center':False,'overhead':True,'has_source':False,'charset_sha256':sha256(bytes(512)).hexdigest(),'source':None,'instruction_pc':0,'text_start':0,'text_size':0,'source_slot':0,'source_slot_generation':0}
 assert sha256(text_snapshot_bytes(text)).hexdigest()=='a72dbbdc23ff894273a09c1433b0f7ad6cab84d73c7ac26c2ed97837f54729a4'
 text.update(actor_to_print=1,has_source=True,source={'kind':3,'resource_kind':2,'view_id':7,'resource_id':8,'entry_id':9,'body_offset':4,'body_size':32,'code_sha256':'a'*64,'resource_sha256':'b'*64},instruction_pc=1,text_start=3,text_size=4,source_slot=2,source_slot_generation=9)
 assert sha256(text_snapshot_bytes(text)).hexdigest()=='756849209f2a822744e6e1e4518b9a8aef4d1a7f35b5b03f605e157cfcb9bc64'
