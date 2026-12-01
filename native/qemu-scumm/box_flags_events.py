"""Typed setBoxFlags event validation after actor/geometry checkpoint binding.

The current flags cannot alone establish historical write order or before-state;
a complete source-bound journal replay provides that separate evidence.
"""
from events3_composition import SceneInputError,integer

def validate_box_flags_change(change,row,bank,geometry,bound):
 def need(value):
  if not value:raise SceneInputError('invalid box flags event')
 need(type(change) is dict and type(row) is dict and type(bank) is dict and type(geometry) is dict and type(bound) is dict and bank.get('full') is True and integer(bank.get('version'),1,2) and bank.get('dialect')=='classic' and geometry.get('schema')=='fdisbull-scumm-full-actor-geometry-1' and bound.get('schema')=='fdisbull-scumm-actor-geometry-snapshot-1' and geometry.get('actor_geometry_sha256')==bound.get('actor_geometry_sha256'))
 need(change.get('domain')=='geometry' and integer(change.get('field'),1,1) and integer(change.get('value_kind'),0,0) and integer(change.get('subject'),0,254) and integer(change.get('before'),0,255) and integer(change.get('after'),0,255) and change['before']!=change['after'] and integer(change.get('source_id'),1,(1<<32)-1) and change['source_id']==geometry.get('resource_view_id') and change.get('source_sha256')==geometry.get('resource_sha256'))
 decoded=row.get('decoded');values=row.get('resolved_signed');need(type(decoded) is dict and integer(decoded.get('handler_id'),71,71) and type(row.get('opcode')) is int and row['opcode'] in (0x30,0xb0) and type(row.get('bytes')) is str and type(values) is list and len(values)==2 and all(integer(x,-(1<<31),(1<<31)-1) for x in values))
 try:code=bytes.fromhex(row['bytes'])
 except ValueError as exc:raise SceneInputError('invalid box flags bytes') from exc
 need(len(code)==3 and code[0]==row['opcode'] and values[1]==code[2] and (code[0]!=0x30 or values[0]==code[1]) and change['after']==code[2])
 count=bound.get('box_count');need(integer(count,0,255) and count==geometry.get('box_count') and values[0]!=255)
 selected=values[0]-1 if count>0 and values[0]==count else values[0]
 need(integer(selected,0,count-1) and change['subject']==selected)
