"""Strict authored view-backed verb snapshots; no byte export or rendering claim."""
from copy import deepcopy
from hashlib import sha256
import json
from events3_composition import SceneInputError,integer,load_full_scheduler_views

U16=('id','x','y','saveid','imgindex')
U8=('color','hicolor','dimcolor','type','charset','mode','key','center','prep')
COORD=('cur_right','cur_bottom','old_left','old_top','old_right','old_bottom','orig_left')
PROFILE=('profile','game','game_version','demo','charset','highlight_color','italian_language','italian_text_fix_enabled','name_translation_known','name_translation_enabled','verb_mouse_over','rows','complement')

def need(ok):
    if not ok:raise SceneInputError('invalid verb authority snapshot')
def digest_string(s):return type(s) is str and len(s)==64 and all(c in '0123456789abcdef' for c in s)
def le(value,n):return (value&((1<<(8*n))-1)).to_bytes(n,'little')

def validate_rows(rows,complement,bank,initial=None):
    need(type(rows) is list and len(rows)==100 and type(complement) is list and len(complement)==100)
    for index,(v,c) in enumerate(zip(rows,complement)):
        need(type(v) is dict and set(v)==set(('slot',)+U16+U8+('name_pc','name_size','source')) and type(v['slot']) is int and v['slot']==index and all(integer(v[k],0,65535) for k in U16) and all(integer(v[k],0,255) for k in U8) and integer(v['name_pc'],0,(1<<32)-1) and integer(v['name_size'],0,65535))
        need(type(c) is dict and set(c)==set(('slot',)+COORD+('background_color',)) and type(c['slot']) is int and c['slot']==index and all(integer(c[k],-32768,32767) for k in COORD) and integer(c['background_color'],0,255))
        source=v['source']
        if source is None:need(v['name_pc']==v['name_size']==0);continue
        need(type(source) is dict and integer(source.get('view_id'),1,(1<<29)-1) and integer(source.get('slot_generation'),0,(1<<64)-1) and digest_string(source.get('code_sha256')))
        item=bank.get('sources',{}).get(('view',source['view_id']));need(type(item) is dict and type(item.get('code')) is bytes and integer(item.get('resource_kind'),0,255) and integer(item.get('resource_id'),0,65535) and integer(item.get('body_offset'),0,(1<<32)-1) and digest_string(item.get('resource_sha256')))
        code=item['code'];need(1<=len(code)<=65536 and sha256(code).hexdigest()==source['code_sha256'] and integer(v['name_pc'],0,len(code)-1) and integer(v['name_size'],0,len(code)-v['name_pc']-1))
        # A current source resolves to the original admitted slot source: only
        # delete/mode is admitted in this bounded model; creation is pending.
        if initial is not None:need(initial[index]['source'] is not None and all(source.get(k)==initial[index]['source'].get(k) for k in ('view_id','slot_generation','code_sha256')) and (v['name_pc'],v['name_size'])==(initial[index]['name_pc'],initial[index]['name_size']))
        pos=v['name_pc'];end=pos+v['name_size']+1;terminated=False
        while pos<end:
            ch=code[pos];pos+=1
            if ch==0:terminated=True;break
            if ch==255:
                need(pos<end);ch=code[pos];pos+=1
                if ch not in (1,2,3,8):need(pos+2<=end);pos+=2
        need(terminated and pos==end)
        if initial is not None:
            need(set(source)=={'view_id','slot_generation','code_sha256','resource_kind','resource_id','resource_sha256','body_offset','body_size'} and integer(source['resource_kind'],0,255) and integer(source['resource_id'],0,65535) and integer(source['body_offset'],0,(1<<32)-1) and integer(source['body_size'],1,65536) and digest_string(source.get('resource_sha256')) and source['resource_kind']==item.get('resource_kind') and source['resource_id']==item.get('resource_id') and source['resource_sha256']==item.get('resource_sha256') and source['body_offset']==item.get('body_offset') and source['body_size']==len(code))
        else:need(set(source)=={'view_id','slot_generation','code_sha256'})

def vbt_bytes(rows,version,epoch,generation,catalog_sha,ui_revision,user_state):
    data=b'VBT1'+bytes((version,))+le(epoch,8)+le(generation,8)+catalog_sha.encode()+le(ui_revision,8)+bytes((user_state,))
    for v in rows:
        data+=b''.join(le(v[k],2) for k in U16)+bytes(v[k] for k in U8)+le(v['name_pc'],4)+le(v['name_size'],2)
        src=v['source'];data+=(b'\0'+bytes(4+8+64)) if src is None else b'\1'+le(src['view_id'],4)+le(src['slot_generation'],8)+src['code_sha256'].encode()
    need(len(data)==10294);return data

def vcp_bytes(rows,version,epoch,generation,catalog_sha,mouse):
    data=b'VCP1'+bytes((version,))+le(epoch,8)+le(generation,8)+catalog_sha.encode()+le(mouse,2)
    for v in rows:data+=b''.join(le(v[k],2) for k in COORD)+bytes((v['background_color'],))
    need(len(data)==1587);return data

def compose_verbs(*,catalog_bytes,state,verbs,bank):
    need(type(catalog_bytes) is bytes)
    try:catalog=json.loads(catalog_bytes)
    except (ValueError,TypeError) as exc:raise SceneInputError('invalid verb catalog') from exc
    need(type(catalog) is dict and type(state) is dict and type(verbs) is dict and type(bank) is dict)
    ctx=catalog.get('verb_context');version=catalog.get('version');h=sha256(catalog_bytes).hexdigest()
    need(catalog.get('schema')=='fdisbull-scumm-full-catalog-1' and state.get('schema')=='fdisbull-scumm-full-state-1' and bank.get('full') is True and integer(version,1,2) and integer(state.get('version'),1,2) and integer(bank.get('version'),1,2) and state['version']==bank['version']==version and type(bank.get('sources')) is dict and integer(state.get('view_id'),1,(1<<29)-1) and all(integer(state.get(k),0,(1<<64)-1) for k in ('control_generation','retired')) and integer(state.get('epoch'),1,(1<<64)-1) and integer(state.get('status'),0,7) and integer(catalog.get('variable_count'),1,65536) and integer(state.get('variable_count'),1,65536) and integer(bank.get('variable_count'),1,65536) and catalog['variable_count']==state['variable_count']==bank['variable_count'])
    # Only the canonical root may execute; a scheduler bank is revalidated from
    # the catalog, checkpoint, resource inventory and every supplied code view.
    need(state['view_id']==1)
    active=bank['sources'].get(('view',1));need(type(active) is dict and type(active.get('code')) is bytes and 1<=len(active['code'])<=65536 and integer(state.get('pc'),0,len(active['code'])))
    root_hash=catalog.get('code_sha256');root_size=catalog.get('code_size')
    need(digest_string(root_hash) and integer(root_size,1,65536) and state.get('sha256')==state.get('code_sha256')==root_hash and state.get('size')==root_size and type(state.get('size')) is int and integer(active.get('resource_kind'),0,0) and integer(active.get('body_offset'),0,0) and len(active['code'])==root_size and sha256(active['code']).hexdigest()==root_hash and active.get('resource_sha256')==root_hash)
    if bank.get('scheduler') is True:
        need(catalog.get('scheduler')=='v2-global-pass' and version==2 and integer(catalog.get('root_script_id'),1,65535) and type(active.get('resource_id')) is int and active['resource_id']==catalog['root_script_id'] and state.get('active_script_id')==catalog['root_script_id'])
        views=bank.get('script_views');inventory=bank.get('resource_snapshot');rows=catalog.get('resources')
        need(type(views) is dict and type(inventory) is list and type(rows) is list)
        scripts={}
        for row in rows:
            need(type(row) is dict and integer(row.get('id'),1,65535) and integer(views.get(row['id']),1,(1<<29)-1))
            item=bank['sources'].get(('view',views[row['id']]));need(type(item) is dict and type(item.get('code')) is bytes)
            scripts[row['id']]=item['code']
        resources={'schema':'fdisbull-scumm-full-resources-1','catalog_sha256':h,**{k:state[k] for k in ('epoch','control_generation','retired','pc','view_id')},'resources':inventory,'resource_table_sha256':bank.get('resource_table_sha256')}
        rebuilt=load_full_scheduler_views(root_code=active['code'],catalog_bytes=catalog_bytes,state=state,resources=resources,root_view_id=1,script_bytes=scripts)
        need(all(bank.get(k)==rebuilt[k] for k in ('sources','resources','script_views','resource_snapshot','resource_table_sha256')))
    else:
        need(bank.get('scheduler',False) is False and 'scheduler' not in catalog and integer(active.get('resource_id'),0,0))
    need(type(ctx) is dict and set(ctx)==set(PROFILE) and ctx['profile']=='classic_view_backed_1' and ctx['game'] in ('maniac','other') and integer(version,1,2) and type(ctx['game_version']) is int and ctx['game_version']==version and catalog.get('dialect')=='classic' and all(type(ctx[k]) is bool for k in ('demo','italian_language','italian_text_fix_enabled','name_translation_known','name_translation_enabled')) and all(integer(ctx[k],0,255) for k in ('charset','highlight_color')) and integer(ctx['verb_mouse_over'],0,99) and bank.get('catalog_sha256')==state.get('catalog_sha256')==verbs.get('catalog_sha256')==h and bank.get('version')==state.get('version')==version and bank.get('dialect')==state.get('dialect')=='classic')
    actor=catalog.get('actor_context')
    if actor is not None:
        need(type(actor) is dict and type(actor.get('game')) is str and (actor['game']=='maniac')==(ctx['game']=='maniac'))
        if version==2 and ctx['game']=='maniac':need(type(actor.get('maniac_v2_demo')) is bool and actor['maniac_v2_demo']==ctx['demo'])
    validate_rows(ctx['rows'],ctx['complement'],bank)
    need(verbs.get('schema')=='fdisbull-scumm-full-verbs-1' and integer(verbs.get('version'),1,2) and verbs['version']==version and verbs.get('dialect')=='classic' and all(type(verbs.get(k)) is int and type(state.get(k)) is int and verbs[k]==state[k] for k in ('epoch','control_generation','retired','pc','view_id','verb_table_epoch','verb_table_generation','verb_complement_epoch','verb_complement_generation','verb_ui_revision','verb_user_state')) and integer(verbs.get('verb_table_epoch'),1,(1<<64)-1) and integer(verbs.get('verb_complement_epoch'),1,(1<<64)-1) and all(integer(verbs.get(k),0,(1<<64)-1) for k in ('verb_table_generation','verb_complement_generation','verb_ui_revision')) and integer(verbs.get('verb_user_state'),0,255) and integer(verbs.get('verb_mouse_over'),0,99))
    rows=verbs.get('rows');complement=verbs.get('complement');validate_rows(rows,complement,bank,ctx['rows'])
    table=sha256(vbt_bytes(rows,version,verbs['verb_table_epoch'],verbs['verb_table_generation'],h,verbs['verb_ui_revision'],verbs['verb_user_state'])).hexdigest();extra=sha256(vcp_bytes(complement,version,verbs['verb_complement_epoch'],verbs['verb_complement_generation'],h,verbs['verb_mouse_over'])).hexdigest()
    need(table==verbs.get('verb_table_sha256')==state.get('verb_table_sha256') and extra==verbs.get('verb_complement_sha256')==state.get('verb_complement_sha256'))
    return {'schema':'fdisbull-scumm-verb-snapshot-1','rows':deepcopy(rows),'complement':deepcopy(complement),'verb_table_sha256':table,'verb_complement_sha256':extra,'qualification':'authored view-backed logical names; no mutable rtVerb lifecycle or rendering established'}
