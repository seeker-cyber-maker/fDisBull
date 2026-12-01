"""Strict full-verb event validation against independently composed authorities.

Current rows cannot prove historical selector/slot selection. This checks the
admitted source identity and typed transitions; complete history needs actual
ordered witnesses and a separately verified initial-to-current replay.
"""
from events3_composition import SceneInputError,integer,identity

def validate_verb_change(change,row,bank,catalog,verbs):
 def need(ok):
  if not ok:raise SceneInputError('invalid full verb change')
 need(type(change) is dict and type(row) is dict and type(bank) is dict and type(catalog) is dict and type(verbs) is dict)
 subject=change.get('subject');field=change.get('field');decoded=row.get('decoded')
 need(bank.get('full') is True and change.get('domain')=='verb' and integer(subject,0,99) and integer(field,1,15) and type(decoded) is dict and type(decoded.get('handler_id')) is int and decoded['handler_id']==65 and type(row.get('opcode')) is int and row['opcode'] in (0x7a,0xfa) and type(row.get('bytes')) is str)
 try:code=bytes.fromhex(row['bytes'])
 except ValueError as exc:raise SceneInputError('invalid verb instruction bytes') from exc
 need(len(code)>=2 and code[0]==row['opcode'] and code[1] in (0,255) and len(code)==(3 if code[1]==0 else 4) and field in ((1,4,11,15) if code[1]==0 else (11,)))
 need(type(catalog.get('verb_context')) is dict and type(catalog['verb_context'].get('rows')) is list and len(catalog['verb_context']['rows'])==100 and type(verbs.get('rows')) is list and len(verbs['rows'])==100)
 if field!=15:
  need(type(change.get('value_kind')) is int and change['value_kind']==0 and change.get('source_id')==0 and type(change.get('source_id')) is int and change.get('source_sha256')==bank.get('catalog_sha256') and integer(change.get('before'),0,65535 if field in (1,4) else 255) and integer(change.get('after'),0,65535 if field in (1,4) else 255) and change['before']!=change['after'])
  if code[1]==0:need(change['after']==0)
  else:need(change['after']==code[3])
  return
 initial=catalog['verb_context']['rows'][subject];src=initial.get('source') if type(initial) is dict else None
 need(type(src) is dict and type(change.get('value_kind')) is int and change['value_kind']==2 and integer(change.get('source_id'),1,(1<<29)-1) and integer(change.get('before_source_id'),1,(1<<29)-1) and change.get('source_id')==change.get('before_source_id')==src.get('view_id') and change.get('source_sha256')==change.get('before_source_sha256')==src.get('code_sha256') and integer(change.get('before_verb_slot_generation'),0,(1<<64)-1) and change['before_verb_slot_generation']==src.get('slot_generation') and change.get('before_span')==initial.get('name_pc') and change.get('before_size')==initial.get('name_size') and integer(change.get('before_span'),0,(1<<32)-1) and integer(change.get('before_size'),0,65535) and change.get('after_source_id')==0 and type(change.get('after_source_id')) is int and change.get('after_source_sha256')=='' and change.get('after_span')==0 and type(change.get('after_span')) is int and change.get('after_size')==0 and type(change.get('after_size')) is int and change.get('after_verb_slot_generation')==0 and type(change.get('after_verb_slot_generation')) is int)
 _,_,code=identity(bank,3,change['before_source_id'],change['before_source_sha256'])
 need(change['before_span']<len(code) and change['before_size']<len(code)-change['before_span'] and code[change['before_span']+change['before_size']]==0)
