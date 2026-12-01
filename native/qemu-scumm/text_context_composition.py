"""Validate a private-charset print snapshot without exporting guest text."""
from copy import deepcopy
from hashlib import sha256
import json
import struct
from events3_composition import SceneInputError,integer

def need(ok):
    if not ok:raise SceneInputError('invalid text snapshot')
def hexhash(value):return type(value) is str and len(value)==64 and all(x in '0123456789abcdef' for x in value)

def text_snapshot_bytes(text):
    need(type(text) is dict and all(integer(text.get(k),0,(1<<64)-1) for k in ('text_epoch','text_generation')) and
         integer(text.get('actor_to_print'),0,255) and all(integer(text.get(k),-32768,32767) for k in ('xpos','ypos','right')) and
         all(type(text.get(k)) is bool for k in ('center','overhead','has_source')) and hexhash(text.get('charset_sha256')))
    raw=bytearray(struct.pack('<BQQBhhhBBB',1,text['text_epoch'],text['text_generation'],text['actor_to_print'],
                              text['xpos'],text['ypos'],text['right'],text['center'],text['overhead'],text['has_source']))
    raw+=bytes.fromhex(text['charset_sha256']);source=text.get('source')
    if not text['has_source']:
        need(source is None and all(type(text.get(k)) is int and text[k]==0 for k in ('instruction_pc','text_start','text_size','source_slot','source_slot_generation')))
        raw+=bytes(172)
    else:
        need(type(source) is dict and type(source.get('kind')) is int and source['kind']==3 and
             integer(source.get('resource_kind'),0,255) and all(integer(source.get(k),0,(1<<32)-1) for k in ('view_id','resource_id','entry_id','body_offset','body_size')) and
             integer(source['view_id'],1,(1<<29)-1) and hexhash(source.get('resource_sha256')) and hexhash(source.get('code_sha256')) and
             all(integer(text.get(k),0,(1<<32)-1) for k in ('instruction_pc','text_start','text_size')) and
             integer(text.get('source_slot'),0,65535) and integer(text.get('source_slot_generation'),0,(1<<64)-1) and
             text['instruction_pc']<text['text_start']<source['body_size'] and text['text_size']>0 and
             text['text_size']<=source['body_size']-text['text_start'])
        raw+=bytes((3,source['resource_kind']))
        raw+=struct.pack('<IIIII',source['view_id'],source['resource_id'],source['entry_id'],source['body_offset'],source['body_size'])
        raw+=source['code_sha256'].encode('ascii')+source['resource_sha256'].encode('ascii')
        raw+=struct.pack('<IIIHQ',text['instruction_pc'],text['text_start'],text['text_size'],text['source_slot'],text['source_slot_generation'])
    need(len(raw)==231);return bytes(raw)

def compose_text(*,catalog_bytes,state,text,bank):
    need(type(catalog_bytes) is bytes and all(type(v) is dict for v in (state,text,bank)))
    catalog=json.loads(catalog_bytes);ctx=catalog.get('text_context');catalog_hash=sha256(catalog_bytes).hexdigest()
    need(type(catalog.get('version')) is int and catalog['version'] in (0,1,2) and catalog.get('dialect')=='classic' and
         type(state.get('version')) is int and state['version']==catalog['version'] and state.get('dialect')=='classic' and
         bank.get('version')==catalog['version'] and type(bank.get('version')) is int and bank.get('dialect')=='classic' and
         type(ctx) is dict and set(ctx)=={'plain_conversion_profile','enhancements_disabled','translation_disabled','screen_width','charset_initial','actor_to_print','xpos','ypos','right','center','overhead'} and
         all(ctx.get(k) is True for k in ('plain_conversion_profile','enhancements_disabled','translation_disabled')) and
         integer(ctx.get('actor_to_print'),0,255) and all(integer(ctx.get(k),-32768,32767) for k in ('xpos','ypos','right')) and
         all(type(ctx.get(k)) is bool for k in ('center','overhead')) and integer(state.get('status'),0,7) and
         ('status' not in text or (type(text['status']) is int and text['status']==state['status'])) and
         ctx.get('charset_initial')=='zero' and integer(ctx.get('screen_width'),1,32768) and
         text.get('schema')=='fdisbull-scumm-full-text-1' and bank.get('full') is True and
         text.get('catalog_sha256')==state.get('catalog_sha256')==bank.get('catalog_sha256')==catalog_hash and
         all(type(state.get(k)) is int and type(text.get(k)) is int and state[k]==text[k]
             for k in ('epoch','control_generation','retired','pc','view_id','text_epoch','text_generation')))
    raw=text_snapshot_bytes(text);digest=sha256(raw).hexdigest();need(text.get('text_sha256')==state.get('text_sha256')==digest)
    if text['has_source']:
        source=text['source'];item=bank.get('sources',{}).get(('view',source['view_id']));need(type(item) is dict and type(item.get('code')) is bytes)
        code=item['code'];need(source['code_sha256']==sha256(code).hexdigest() and source['resource_sha256']==item.get('resource_sha256') and
             source['resource_kind']==item.get('resource_kind',0) and source['resource_id']==item.get('resource_id',0) and
             source['body_offset']==item.get('body_offset',0) and source['body_size']==len(code) and source['entry_id']==item.get('entry_id',0) and
             code[text['text_start']+text['text_size']-1]==0)
    return {'schema':'fdisbull-scumm-text-snapshot-1','text':deepcopy(text),'text_sha256':digest,
            'qualification':'source-bound private charset digest and slot state; recorded slot generation is not independently authenticated as past execution; no display, speech or reachability claim'}
