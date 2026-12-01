from copy import deepcopy
import pytest
from v0_bitvars_events import validate_v0_bits_change,SceneInputError

def test_event_checks_narrowing_bit_and_provenance():
 bank={'full':True,'version':0,'dialect':'classic','catalog_sha256':'a'*64};bits={'schema':'fdisbull-scumm-v0-bitvars-snapshot-1'}
 row={'opcode':0xfd,'bytes':'fd28292a','decoded':{'handler_id':136,'args':[[1,40,1],[1,41,1],[1,42,1]]},'resolved_signed':[257,263,257]}
 change={'domain':'bitvars','field':1,'subject':1,'value_kind':0,'source_id':0,'source_sha256':'a'*64,'before':2,'after':130}
 validate_v0_bits_change(change,row,bank,bits)
 for key,value in [('subject',True),('subject',2),('source_id',False),('source_sha256','b'*64),('value_kind',False),('before',True),('after',129)]:
  bad=deepcopy(change);bad[key]=value
  with pytest.raises(SceneInputError):validate_v0_bits_change(bad,row,bank,bits)
 for vals in ([257,264,257],[257,287,257],[257,263,256],[257,True,257]):
  bad=deepcopy(row);bad['resolved_signed']=vals
  with pytest.raises(SceneInputError):validate_v0_bits_change(change,bad,bank,bits)
 bad=deepcopy(bank);bad['version']=False
 with pytest.raises(SceneInputError):validate_v0_bits_change(change,row,bad,bits)


def test_exact_direct_and_variable_operand_provenance():
 bank={'full':True,'version':0,'dialect':'classic','catalog_sha256':'a'*64};bits={'schema':'fdisbull-scumm-v0-bitvars-snapshot-1'}
 change={'domain':'bitvars','field':1,'subject':1,'value_kind':0,'source_id':0,'source_sha256':'a'*64,'before':0,'after':128}
 row={'opcode':0x1d,'bytes':'1d010701','decoded':{'handler_id':136,'args':[[0,1,1],[0,7,1],[0,1,1]]},'resolved_signed':[1,7,1]}
 validate_v0_bits_change(change,row,bank,bits)
 for mutation in ('resolved_flag','resolved_mask','resolved_mod','kind','encoded','width','boolarg','long','short','case','opcode'):
  bad=deepcopy(row)
  if mutation=='resolved_flag':bad['resolved_signed'][0]=257
  elif mutation=='resolved_mask':bad['resolved_signed'][1]=263
  elif mutation=='resolved_mod':bad['resolved_signed'][2]=2
  elif mutation=='kind':bad['decoded']['args'][0][0]=1
  elif mutation=='encoded':bad['decoded']['args'][0][1]=2
  elif mutation=='width':bad['decoded']['args'][0][2]=2
  elif mutation=='boolarg':bad['decoded']['args'][0][0]=False
  elif mutation=='long':bad['bytes']+='00'
  elif mutation=='short':bad['bytes']='1d0107'
  elif mutation=='case':bad['bytes']='1D010701'
  else:bad['opcode']=0x3d
  with pytest.raises(SceneInputError):validate_v0_bits_change(change,bad,bank,bits)
