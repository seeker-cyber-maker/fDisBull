"""Strict authored v0 bit-variable snapshot; not native qualification."""
from hashlib import sha256
import json
from events3_composition import SceneInputError,integer

def need(value):
 if not value:raise SceneInputError('invalid v0 bit-variable snapshot')
def vector(value):return type(value) is list and len(value)==512 and all(integer(x,0,255) for x in value)
def snapshot(values,epoch,generation,catalog_hash):
 need(vector(values) and integer(epoch,1,(1<<64)-1) and integer(generation,0,(1<<64)-1) and type(catalog_hash) is str and len(catalog_hash)==64 and all(c in '0123456789abcdef' for c in catalog_hash))
 return b'BTV1\0\0'+epoch.to_bytes(8,'little')+generation.to_bytes(8,'little')+catalog_hash.encode()+bytes(values)
def compose_v0_bits(*,catalog_bytes,state,bits,bank):
 need(type(catalog_bytes) is bytes and type(state) is dict and type(bits) is dict and type(bank) is dict)
 try:catalog=json.loads(catalog_bytes)
 except (ValueError,TypeError) as exc:raise SceneInputError('invalid v0 bit catalog') from exc
 h=sha256(catalog_bytes).hexdigest();ctx=catalog.get('bitvars_context') if type(catalog) is dict else None
 need(type(ctx) is dict and set(ctx)=={'profile','initial'} and ctx['profile']=='classic_int32_shift_1' and vector(ctx['initial']))
 need(catalog.get('schema')=='fdisbull-scumm-full-catalog-1' and type(catalog.get('version')) is int and catalog['version']==0 and catalog.get('dialect')=='classic' and state.get('schema')=='fdisbull-scumm-full-state-1' and bits.get('schema')=='fdisbull-scumm-full-v0-bitvars-1' and type(state.get('version')) is int and state['version']==0 and type(bank.get('version')) is int and bank['version']==0 and type(bits.get('version')) is int and bits['version']==0 and state.get('dialect')==bank.get('dialect')==bits.get('dialect')=='classic' and integer(catalog.get('variable_count'),1,65536) and integer(state.get('variable_count'),1,65536) and integer(bank.get('variable_count'),1,65536) and catalog['variable_count']==state['variable_count']==bank['variable_count'] and integer(state.get('status'),0,7) and bank.get('full') is True and bank.get('scheduler',False) is False and 'scheduler' not in catalog)
 need(state.get('catalog_sha256')==bits.get('catalog_sha256')==bank.get('catalog_sha256')==h and all(integer(state.get(k),0,(1<<64)-1) and type(bits.get(k)) is int and bits[k]==state[k] for k in ('control_generation','retired','pc','view_id')) and integer(state.get('epoch'),1,(1<<64)-1) and type(bits.get('epoch')) is int and bits['epoch']==state['epoch'] and state['view_id']==1)
 root=bank.get('sources',{}).get(('view',1));need(type(root) is dict and type(root.get('code')) is bytes and integer(root.get('resource_kind'),0,0) and integer(root.get('resource_id'),0,0) and integer(root.get('body_offset'),0,0))
 code=root['code'];digest=sha256(code).hexdigest();need(integer(catalog.get('code_size'),1,65536) and len(code)==catalog['code_size']==state.get('size') and type(state.get('size')) is int and digest==catalog.get('code_sha256')==state.get('sha256')==state.get('code_sha256')==root.get('resource_sha256') and state['pc']<=len(code))
 need(integer(bits.get('bitvars_epoch'),1,(1<<64)-1) and integer(bits.get('bitvars_generation'),0,(1<<64)-1) and bits['bitvars_epoch']==state.get('bitvars_epoch') and type(state.get('bitvars_epoch')) is int and bits['bitvars_generation']==state.get('bitvars_generation') and type(state.get('bitvars_generation')) is int and vector(bits.get('values')))
 digest=sha256(snapshot(bits['values'],bits['bitvars_epoch'],bits['bitvars_generation'],h)).hexdigest();need(digest==bits.get('bitvars_sha256')==state.get('bitvars_sha256'))
 return {'schema':'fdisbull-scumm-v0-bitvars-snapshot-1','values':list(bits['values']),'bitvars_sha256':digest,'bitvars_epoch':bits['bitvars_epoch'],'bitvars_generation':bits['bitvars_generation'],'qualification':'authored initial byte vector; Classic defined-int32 shift profile'}
