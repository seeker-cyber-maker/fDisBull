from copy import deepcopy
import json
from pathlib import Path
import sys
import pytest
here=Path(__file__).resolve().parent
sys.path.insert(0,str(here))
from verb_events_composition import validate_verb_change,SceneInputError
from test_verb_composition import fixture

def test_full_verb_delete_source_and_tampering():
 raw,state,verbs,bank=fixture();catalog=json.loads(raw);src=catalog['verb_context']['rows'][1]['source']
 row={'opcode':0x7a,'bytes':'7a0000','decoded':{'handler_id':65}}
 scalar={'domain':'verb','field':1,'subject':1,'value_kind':0,'source_id':0,'source_sha256':bank['catalog_sha256'],'before':7,'after':0}
 span={'domain':'verb','field':15,'subject':1,'value_kind':2,'source_id':2,'source_sha256':src['code_sha256'],'before_source_id':2,'before_source_sha256':src['code_sha256'],'after_source_id':0,'after_source_sha256':'','before_span':0,'before_size':1,'after_span':0,'after_size':0,'before_verb_slot_generation':3,'after_verb_slot_generation':0}
 validate_verb_change(scalar,row,bank,catalog,verbs);validate_verb_change(span,row,bank,catalog,verbs)
 for key,value in [('subject',True),('before_size',2),('before_source_id',1),('before_verb_slot_generation',4),('after_source_id',2),('after_span',True),('source_sha256','0'*64)]:
  bad=deepcopy(span);bad[key]=value
  with pytest.raises(SceneInputError):validate_verb_change(bad,row,bank,catalog,verbs)
 for key,value in [('subject',100),('value_kind',False),('source_id',True),('before',True),('after',1)]:
  bad=deepcopy(scalar);bad[key]=value
  with pytest.raises(SceneInputError):validate_verb_change(bad,row,bank,catalog,verbs)
 # Present empty resource remains a real source and must be distinguishable.
 c=deepcopy(catalog);c['verb_context']['rows'][1]['name_pc']=1;c['verb_context']['rows'][1]['name_size']=0
 empty=deepcopy(span);empty['before_span']=1;empty['before_size']=0
 validate_verb_change(empty,row,bank,c,verbs)


def test_exact_mode_state_and_instruction_framing():
 raw,state,verbs,bank=fixture();catalog=json.loads(raw)
 change={'domain':'verb','field':11,'subject':1,'value_kind':0,'source_id':0,'source_sha256':bank['catalog_sha256'],'before':1,'after':0}
 row={'opcode':0xfa,'bytes':'faff0700','decoded':{'handler_id':65}}
 validate_verb_change(change,row,bank,catalog,verbs)
 for badrow,badchange in ((dict(row,bytes='faff0701'),change),(dict(row,bytes='faff070000'),change),(dict(row,bytes='fa000000'),change)):
  with pytest.raises(SceneInputError):validate_verb_change(badchange,badrow,bank,catalog,verbs)
