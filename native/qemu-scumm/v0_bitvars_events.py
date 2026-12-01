"""Validate v0 bit-variable SCENE changes after checkpoint composition.

Current state proves the bound authority, not the value at an earlier event;
historical continuity requires a complete ordered journal replay.
"""
from events3_composition import SceneInputError,integer

SETTERS=(0x1d,0x3d,0x5d,0x7d,0x9d,0xbd,0xdd,0xfd)
def validate_v0_bits_change(change,row,bank,bits):
 def need(ok):
  if not ok:raise SceneInputError('invalid v0 bit-variable change')
 need(type(change) is dict and type(row) is dict and type(bank) is dict and type(bits) is dict and bank.get('full') is True and type(bank.get('version')) is int and bank['version']==0 and bank.get('dialect')=='classic' and bits.get('schema')=='fdisbull-scumm-v0-bitvars-snapshot-1')
 need(change.get('domain')=='bitvars' and integer(change.get('field'),1,1) and integer(change.get('subject'),0,255) and integer(change.get('value_kind'),0,0) and integer(change.get('source_id'),0,0) and change.get('source_sha256')==bank.get('catalog_sha256') and integer(change.get('before'),0,255) and integer(change.get('after'),0,255) and change['before']!=change['after'])
 decoded=row.get('decoded');values=row.get('resolved_signed')
 need(type(row.get('opcode')) is int and row['opcode'] in SETTERS and type(decoded) is dict and integer(decoded.get('handler_id'),136,136) and type(values) is list and len(values)==3 and all(integer(v,-(1<<31),(1<<31)-1) for v in values) and change['subject']==(values[0]&255))
 blob=row.get('bytes');need(type(blob) is str)
 try:raw=bytes.fromhex(blob)
 except ValueError as exc:raise SceneInputError('invalid v0 bit-variable instruction bytes') from exc
 need(len(raw)==4 and raw.hex()==blob and raw[0]==row['opcode'])
 args=decoded.get('args');need(type(args) is list and len(args)==3 and all(type(a) is list and len(a)==3 and all(type(v) is int for v in a) for a in args))
 for i,select in enumerate((0x80,0x40,0x20)):
  kind=1 if raw[0]&select else 0
  need(args[i]==[kind,raw[i+1],1] and (kind==1 or values[i]==raw[i+1]))
 mask=values[1]&255;mod=values[2]&255;need(mask<8)
 expected=(change['before']|(1<<mask)) if mod else (change['before']&~(1<<mask))
 need(change['after']==expected)
