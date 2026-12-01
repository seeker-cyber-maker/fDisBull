"""Bind native resource snapshot and events to admitted catalog identities."""
from copy import deepcopy
from hashlib import sha256
import json
from events3_composition import SceneInputError,integer

VIEW_MAX=(1<<29)-1
TYPES=(('costume',0,3),('room',1,1),('script',2,2),('sound',3,4))
def need(ok):
    if not ok:raise SceneInputError('invalid full resource context')

def bind_resource_context(*,catalog_bytes,state,wrapper,bank):
    catalog=json.loads(catalog_bytes);ctx=catalog.get('resource_context');digest=sha256(catalog_bytes).hexdigest()
    need(type(ctx) is dict and ctx.get('schema')=='fdisbull-scumm-full-resources-1' and
         ctx.get('game') in ('maniac','other') and type(ctx.get('tables')) is dict and
         type(wrapper) is dict and wrapper.get('schema')=='fdisbull-scumm-full-resource-context-1' and
         wrapper.get('catalog_sha256')==state.get('catalog_sha256')==bank.get('catalog_sha256')==digest and
         all(type(wrapper.get(k)) is int and wrapper[k]==state.get(k)
             for k in ('epoch','control_generation','retired','pc','view_id')))
    canonical=wrapper.get('canonical_state_json');nested=wrapper.get('state')
    need(type(canonical) is str and type(nested) is dict)
    try:decoded=json.loads(canonical)
    except (ValueError,TypeError) as exc:raise SceneInputError('invalid canonical resource JSON') from exc
    need(decoded==nested and sha256(canonical.encode()).hexdigest()==wrapper.get('resource_context_sha256')==
         state.get('resource_context_sha256') and nested.get('schema')=='fdisbull-scumm-full-resource-state-1' and
         nested.get('catalog_sha256')==nested.get('manifest_sha256')==digest and
         type(nested.get('version')) is int and type(nested.get('dialect')) is int and
         nested.get('version')==state.get('version') and nested.get('dialect')=={'classic':0,'nes':1,'c64':2}.get(state.get('dialect')) and
         integer(nested.get('reset_epoch'),1,(1<<64)-1))
    tables=ctx['tables'];native_tables=nested.get('index_tables');actual=nested.get('resources')
    need(type(native_tables) is list and len(native_tables)==4 and type(actual) is list and len(actual)<=1024)
    expected={};catalog_rows={};ordinal=0
    for name,scumm,kind in TYPES:
        table=tables.get(name);need(type(table) is dict and integer(table.get('count'),0,65536) and
            type(table.get('bounds_known')) is bool and type(table.get('entries_complete')) is bool and
            type(table.get('rows')) is list and (not table['entries_complete'] or table['bounds_known']) and
            (table['bounds_known'] or table['count']==0))
        nt=native_tables[kind-1]
        need(type(nt) is dict and nt=={'kind':kind,'count':table['count'],
            'bounds_known':int(table['bounds_known']),'entries_complete':int(table['entries_complete'])} and
            all(type(nt.get(k)) is int for k in ('kind','count','bounds_known','entries_complete')))
        for row in table['rows']:
            need(type(row) is dict and integer(row.get('id'),0,65535) and integer(row.get('size'),0,64*1024*1024) and
                 row.get('backing') in ('available','no_offset','unavailable') and
                 type(row.get('initial_resident')) is bool and type(row.get('initial_locked')) is bool)
            ident=(scumm,row['id']);need(ident not in expected and
                (not table['bounds_known'] or row['id']<table['count']))
            b={'available':0,'no_offset':1,'unavailable':2}[row['backing']]
            need((b==1 and row['size']==0 and 'sha256' not in row and 'path' not in row) or
                 (b==2 and row['size']>0 and 'path' not in row) or
                 (b==0 and row['size']>0 and type(row.get('path')) is str and bool(row['path'])))
            h='0'*64 if b==1 else row.get('sha256');need(type(h) is str and len(h)==64 and all(c in '0123456789abcdef' for c in h))
            expected[ident]={'kind':kind,'scumm_type':scumm,'id':row['id'],'size':row['size'],'backing':b,
                             'sha256':h,'view_id':VIEW_MAX+1+ordinal if b==0 else 0,'view_generation':1 if b==0 else 0}
            catalog_rows[ident]=row
            ordinal+=1
        if table['entries_complete']:
            need(sum(k[0]==scumm for k in expected)==table['count'])
    need(len(actual)==len(expected) and len(actual)==ordinal)
    previous=(-1,-1);resource_rows={}
    for row in actual:
        need(type(row) is dict and integer(row.get('kind'),1,4) and integer(row.get('id'),0,65535) and
             integer(row.get('resident'),0,1) and integer(row.get('locked'),0,1))
        key=(row.get('scumm_type'),row['id']);base=expected.get(key)
        need(base is not None and all(type(row.get(k)) is type(v) and row[k]==v for k,v in base.items()) and
             (row['kind'],row['id'])>previous)
        previous=(row['kind'],row['id']);resource_rows[key]=deepcopy(row)
    aliases=ctx.get('script_aliases');need(type(aliases) is list and (bank.get('scheduler') is True or not aliases))
    seen=set();script_views=bank.get('script_views',{});source_views=bank.get('sources',{})
    for alias in aliases:
        need(type(alias) is dict and integer(alias.get('script_id'),1,65535) and
             type(alias.get('resource_id')) is int and alias['resource_id']==alias['script_id'] and
             alias['script_id'] not in seen and alias['script_id'] in script_views)
        ident=alias['script_id'];seen.add(ident);row=catalog_rows.get((2,ident));snapshot=resource_rows.get((2,ident))
        source=source_views.get(('view',script_views[ident]));need(type(row) is dict and type(snapshot) is dict and
             row.get('backing')=='available' and type(source) is dict and type(source.get('code')) is bytes)
        code=source['code'];need(integer(row.get('body_offset'),0,row['size']) and
             integer(row.get('body_size'),1,row['size']-row['body_offset']) and
             row['body_size']==len(code) and row.get('body_sha256')==sha256(code).hexdigest())
    if bank.get('scheduler'):
        for ident in script_views:
            if (2,ident) in catalog_rows:need(ident in seen)
        inventory=bank.get('resource_snapshot');need(type(inventory) is list)
        for row in inventory:
            need(type(row) is dict and integer(row.get('id'),1,65535) and type(row.get('resident')) is bool)
            if row['id'] in seen:
                need(resource_rows[(2,row['id'])]['resident']==int(row['resident']))
    bound=deepcopy(bank);bound['resource_context']=resource_rows
    return bound,{'schema':'fdisbull-scumm-resource-snapshot-1','resources':deepcopy(actual),
                  'resource_context_sha256':wrapper['resource_context_sha256'],
                  'qualification':'current native snapshot; prior history not established'}
