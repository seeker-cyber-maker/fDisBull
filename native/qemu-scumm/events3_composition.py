#!/usr/bin/env python3
"""Validate and qualify partial source-bound events-3 transactions.

The native producer owns control-flow semantics; this consumer validates emitted
instruction/source and transfer identities without deriving next-PC behavior.
"""
from copy import deepcopy
from hashlib import sha256
import json
from processor_scene import SceneInputError

FIELDS={
 'actor':{1:'x',2:'y',3:'room',4:'costume',5:'direction',6:'moving',7:'visible',8:'name_span',9:'palette',10:'bound',11:'sound',12:'talk_color',13:'default_talk_color',14:'target_facing',15:'need_redraw',16:'ego_positioned',17:'anim_repeat',18:'speaking',19:'walk_dest_x',20:'walk_dest_y',21:'walk_dest_box',22:'walk_dest_dir',23:'walk_point3_x',24:'walk_current_box',25:'palette_entry',26:'costume_needs_init',27:'costume_anim_counter',28:'costume_sound_counter',29:'costume_sound_pos',30:'costume_stopped',31:'anim_progress',32:'frame_byte',33:'limb_anim_type',34:'limb_current',35:'limb_start',36:'limb_end',37:'limb_frame',38:'need_bg_reset',39:'scale_x',40:'scale_y',41:'walkbox',42:'v0_command',43:'v0_new_command',44:'v0_repeat_new',45:'v0_flipped',46:'elevation'},
 'object':{1:'owner',2:'state',3:'local_slot',4:'geometry',5:'name_span',6:'x',7:'y',8:'width',9:'height',10:'walk_x',11:'walk_y',12:'parent',13:'parent_state',14:'direction',15:'obim_offset',16:'obcd_offset',17:'obcd_size',18:'preposition_byte',19:'inventory_id',20:'inventory_copy',21:'context_generation'},
 'room':{1:'room_id',2:'phase',3:'setup',4:'palette_entry',5:'full_redraw',6:'do_effect',7:'screen_effect_flag',8:'new_effect'},
 'text':{1:'actor_to_print',2:'xpos',3:'ypos',4:'right',5:'center',6:'overhead',7:'charset',8:'generation',9:'slot_color'},
 'dialog':dict(enumerate(('have_msg','talk_delay','msg_count','buffer_pos','keep_text','speech_message','private_talking_actor','renderer_color','renderer_start_left','renderer_center','disable_offsets','force_2byte','charset_id','generation','variable_write','charset_color'),1)),
 'text_ui':dict(enumerate(('next_x','next_y','left','top','right','first_char','has_mask','text_screen','rect_left','rect_top','rect_right','rect_bottom','focus_active','dirty_top','dirty_bottom','generation'),1)),
 'audio_talk':{1:'mode',2:'handle',3:'generation'},
 'resource':{1:'available',2:'resident',3:'locked',4:'full_script_resident',5:'full_resident',6:'full_locked'},
 'slot':{1:'status',2:'pc',3:'identity',4:'generation',5:'yield',6:'delay'},
 'control':dict(enumerate(('lights','redraw','cursor','camera','user_state','user_put','cutscene','saved_user','saved_room','saved_camera','saved_cursor','override_pc','override_script','sentence_count','ui_revision','var21','var26','var27','var28','var29','var38','yield'),1)),
 'verb':dict(enumerate(('id','x','y','saveid','img','color','hicolor','dimcolor','type','charset','mode','key','center','prep','name_span'),1)),
 'geometry':{1:'box_flags'},
 'bitvars':{1:'byte'},
 'camera':{1:'current_x',2:'destination_x',3:'screen_start_strip',4:'mode',5:'follow_actor',6:'moving_to_actor',7:'generation',8:'minimum_variable',9:'maximum_variable',10:'position_variable'},
 'ui':{1:'mouse_over_box',2:'screen_start_strip',3:'screen_end_strip',4:'generation',5:'object_redraw_count',6:'object_strip_redraw_count',7:'dirty_strip',8:'background_needs_redraw',9:'object_draw_queue_count'},
 'audio':{1:'queue_pos',2:'last_sound',3:'queue_sound',4:'offset',5:'channel',6:'flags',7:'freq',8:'pan',9:'volume',10:'cd_sound',11:'music_timer',12:'replacement_start',13:'music_timer_variable',14:'last_sound_variable'},
 'service':{1:'request',2:'reply',3:'rejection'},
}

def need(ok,msg):
    if not ok: raise SceneInputError(msg)

def integer(x,lo,hi): return type(x) is int and lo<=x<=hi

def object_target_rows(change,bank,*,subject_matches):
    target=change.get('object_target')
    keys=('copy_kind','slot','source_local_slot','source_offset','source_size','source_generation','source_version','source_dialect','source_old_bundle')
    need(type(target) is dict and set(target)==set(keys) and all(type(target[k]) is int and target[k]>=0 for k in keys) and
         target['copy_kind'] in (0,1) and type(bank.get('version')) is int and target['source_version']==bank['version'] and
         bank.get('dialect') in ('classic','nes','c64') and target['source_dialect']==('classic','nes','c64').index(bank['dialect']) and
         type(bank.get('object_context_rows')) is list,'invalid object target')
    matches=[row for row in bank['object_context_rows'] if row.get('bytes_available') is True and
             (not subject_matches or row.get('object_id')==change['subject']) and row.get('copy_kind')==target['copy_kind'] and
             all(row.get(k)==target[k] for k in keys if k!='copy_kind') and
             row.get('source_view_id')==change['source_id'] and row.get('source_sha256')==change.get('source_sha256')]
    need(len(matches)==1,'object target source mismatch')
    return target,matches[0]

def load_full_view(code,catalog_bytes,state):
    """Bind an immutable full-profile root view to exact catalog and state."""
    need(type(code) is bytes and type(catalog_bytes) is bytes and type(state) is dict,
         'invalid full-view inputs')
    catalog=json.loads(catalog_bytes); digest=sha256(code).hexdigest()
    need(type(catalog) is dict and 'scheduler' not in catalog and catalog.get('schema')=='fdisbull-scumm-full-catalog-1' and
         state.get('schema')=='fdisbull-scumm-full-state-1' and
         integer(catalog.get('version'),0,2) and integer(state.get('version'),0,2) and
         catalog.get('dialect') in ('classic','nes','c64') and
         state.get('dialect') in ('classic','nes','c64') and
         integer(catalog.get('code_size'),1,65536) and integer(state.get('size'),1,65536) and
         integer(catalog.get('variable_count'),1,65536) and integer(state.get('variable_count'),1,65536) and
         state.get('catalog_sha256')==sha256(catalog_bytes).hexdigest() and
         catalog.get('code_sha256')==state.get('sha256')==digest and
         catalog.get('code_size')==state.get('size')==len(code) and
         catalog.get('version')==state.get('version') and catalog.get('dialect')==state.get('dialect') and
         catalog.get('variable_count')==state.get('variable_count') and
         integer(state.get('view_id'),1,(1<<29)-1) and
         all(integer(state.get(k),0,(1<<64)-1) for k in ('epoch','control_generation','retired')) and
         integer(state.get('pc'),0,len(code)) and integer(state.get('status'),0,255),
         'full-view catalog/state mismatch')
    return {'full':True,'version':state['version'],'dialect':state['dialect'],
            'catalog_sha256':state['catalog_sha256'],'variable_count':state['variable_count'],
            'object_table_count':catalog.get('object_table_count',0),
            'actor_count':catalog.get('actor_context',{}).get('actor_count',0) if type(catalog.get('actor_context',{})) is dict else 0,
            'sources':{('view',state['view_id']):{'code':code,'resource_sha256':digest,
                'resource_kind':0,'resource_id':0,'body_offset':0,'entry_pc':0,'object_id':0,'entry_id':0}},'resources':{}}

def load_full_scheduler_views(*,root_code,catalog_bytes,state,resources,root_view_id,script_bytes):
    """Bind exact scheduler views using catalog bytes and stopped native inventory.

    The caller supplies verified private resource bytes; no paths are opened and
    no game bytes are included in the resulting composed output.
    """
    need(type(root_code) is bytes and type(catalog_bytes) is bytes and type(state) is dict and
         type(resources) is dict and type(script_bytes) is dict and integer(root_view_id,1,(1<<29)-1),
         'invalid scheduler view inputs')
    catalog=json.loads(catalog_bytes); root_hash=sha256(root_code).hexdigest(); catalog_hash=sha256(catalog_bytes).hexdigest()
    need(type(catalog) is dict and catalog.get('schema')=='fdisbull-scumm-full-catalog-1' and
         catalog.get('scheduler')=='v2-global-pass' and catalog.get('version')==2 and
         catalog.get('dialect') in ('classic','nes','c64') and
         integer(catalog.get('root_script_id'),1,65535) and
         integer(catalog.get('variable_count'),1,65536) and integer(catalog.get('code_size'),1,65536) and
         catalog.get('code_sha256')==root_hash and catalog.get('code_size')==len(root_code) and
         state.get('schema')=='fdisbull-scumm-full-state-1' and state.get('catalog_sha256')==catalog_hash and
         state.get('version')==2 and state.get('dialect')==catalog['dialect'] and
         state.get('sha256')==root_hash and integer(state.get('size'),1,65536) and state['size']==len(root_code) and
         state.get('variable_count')==catalog['variable_count'] and integer(state.get('view_id'),1,(1<<29)-1) and
         all(integer(state.get(k),0,(1<<64)-1) for k in ('epoch','control_generation','retired')) and
         integer(state.get('pc'),0,65536) and integer(state.get('status'),0,255), 'scheduler source/state mismatch')
    need(resources.get('schema')=='fdisbull-scumm-full-resources-1' and resources.get('catalog_sha256')==catalog_hash and
         all(type(resources.get(k)) is int and resources[k]==state.get(k)
             for k in ('epoch','control_generation','retired','pc','view_id')), 'scheduler resource checkpoint mismatch')
    rows=catalog.get('resources'); inventory=resources.get('resources')
    need(type(rows) is list and type(inventory) is list and len(rows)==len(inventory)==len(script_bytes),
         'scheduler resource inventory mismatch')
    sources={('view',root_view_id):{'code':root_code,'resource_sha256':root_hash,
                                    'resource_kind':0,'resource_id':catalog['root_script_id'],'body_offset':0,
                                    'entry_pc':0,'object_id':0,'entry_id':0}}
    script_views={catalog['root_script_id']:root_view_id}; indexed={}
    for row in inventory:
        need(type(row) is dict and row.get('kind')=='script' and integer(row.get('id'),1,65535) and
             row['id'] not in indexed and type(row.get('resident')) is bool and
             integer(row.get('view_id'),1,(1<<29)-1), 'invalid scheduler inventory row')
        indexed[row['id']]=row
    bound_resources={}; digest_material=bytearray()
    for index,row in enumerate(rows):
        need(type(row) is dict and row.get('type')=='script' and integer(row.get('id'),1,65535), 'invalid scheduler catalog row')
        ident=row['id']; entry=indexed.get(ident); code=script_bytes.get(ident)
        need(inventory[index].get('id')==ident and ident not in script_views and entry is not None and type(code) is bytes and len(code)>0 and
             len(code)==row.get('size')==entry.get('size') and sha256(code).hexdigest()==row.get('sha256')==entry.get('sha256') and
             ('view',entry['view_id']) not in sources, 'scheduler script identity mismatch')
        sources[('view',entry['view_id'])]={'code':code,'resource_sha256':row['sha256'],
                                          'resource_kind':2,'resource_id':ident,'body_offset':0,
                                          'entry_pc':0,'object_id':0,'entry_id':0}
        script_views[ident]=entry['view_id'];bound_resources[('script',ident)]={'sha256':row['sha256'],'size':len(code)}
        digest_material.extend(ident.to_bytes(4,'little')+entry['view_id'].to_bytes(4,'little')+bytes([entry['resident']]))
    resource_digest=sha256(digest_material).hexdigest()
    need(state.get('resource_table_sha256')==resources.get('resource_table_sha256')==resource_digest,
         'scheduler resource residency digest mismatch')
    active_script=state.get('active_script_id')
    need(type(active_script) is int and active_script in script_views and
         state['view_id']==script_views[active_script] and ('view',state['view_id']) in sources and
         state['pc']<=len(sources[('view',state['view_id'])]['code']) and
         state.get('active_code_sha256')==sha256(sources[('view',state['view_id'])]['code']).hexdigest() and
         type(state.get('active_size')) is int and state['active_size']==len(sources[('view',state['view_id'])]['code']),
         'active scheduler view mismatch')
    return {'full':True,'scheduler':True,'version':2,'dialect':catalog['dialect'],'catalog_sha256':catalog_hash,
            'variable_count':catalog['variable_count'],'object_table_count':catalog.get('object_table_count',0),
            'actor_count':catalog.get('actor_context',{}).get('actor_count',0) if type(catalog.get('actor_context',{})) is dict else 0,
            'sources':sources,'resources':bound_resources,'script_views':script_views,
            'resource_table_sha256':resource_digest,'resource_snapshot':deepcopy(resources['resources'])}

def compose_full_snapshot(*,code,catalog_bytes,state,objects,bank=None,resources=None):
    """Validate current full-profile state and independently captured objects.

    The object table is current native state, never reconstructed from the
    initial catalog or from a possibly masked or lossy event stream.
    """
    catalog=json.loads(catalog_bytes)
    if bank is None:
        bank=load_full_view(code,catalog_bytes,state)
        need(resources is None,'unexpected resource snapshot')
    else:
        need(bank.get('scheduler') is True and bank.get('catalog_sha256')==sha256(catalog_bytes).hexdigest() and
             state.get('catalog_sha256')==bank['catalog_sha256'] and state.get('sha256')==sha256(code).hexdigest() and
             ('view',state.get('view_id')) in bank['sources'] and
             type(resources) is dict and resources.get('resource_table_sha256')==bank['resource_table_sha256'] and
             state.get('resource_table_sha256')==bank['resource_table_sha256'] and
             resources.get('resources')==bank['resource_snapshot'] and
             all(type(resources.get(k)) is int and resources[k]==state.get(k)
                 for k in ('epoch','control_generation','retired','pc','view_id')),
             'scheduler resource snapshot mismatch')
    active_code=bank['sources'][('view',state['view_id'])]['code']
    need(all(integer(state.get(k),0,(1<<64)-1) for k in ('epoch','control_generation','retired')) and
         integer(state.get('pc'),0,len(active_code)) and integer(state.get('status'),0,255),
         'invalid full-state checkpoint')
    need(type(state.get('vars')) is list and len(state['vars'])==bank['variable_count'] and
         all(integer(v,-(1<<31),(1<<31)-1) for v in state['vars']), 'invalid full variable snapshot')
    count=bank['object_table_count']; need(integer(count,0,65536),'invalid object count')
    scaffold={'variables':deepcopy(state['vars']), 'objects':None,
              'resources':deepcopy(bank['resource_snapshot']) if bank.get('scheduler') else None}
    if count:
        need(type(objects) is dict and objects.get('schema')=='fdisbull-scumm-full-objects-1' and
             objects.get('catalog_sha256')==bank['catalog_sha256'] and objects.get('count')==count and
             all(type(objects.get(k)) is int and objects.get(k)==state.get(k)
                 for k in ('epoch','control_generation','retired','pc','view_id')),
             'object snapshot checkpoint mismatch')
        rows=objects.get('objects'); initial=catalog.get('objects')
        need(type(rows) is list and type(initial) is list and len(rows)==len(initial)==count,
             'object table length mismatch')
        raw=bytearray()
        for i,(row,original) in enumerate(zip(rows,initial)):
            need(type(row) is dict and type(original) is dict and type(row.get('id')) is int and row['id']==i and
                 row.get('kind')=='foreground' and type(original.get('id')) is int and original['id']==i and
                 type(original.get('table_index')) is int and original['table_index']==i and original.get('kind')=='foreground' and
                 integer(row.get('owner'),0,255) and integer(row.get('state'),0,255),
                 'invalid full object identity or scalar')
            raw.extend((row['owner'],row['state']))
        digest=sha256(raw).hexdigest()
        need(objects.get('object_table_sha256')==state.get('object_table_sha256')==digest,
             'object snapshot digest mismatch')
        scaffold['objects']=deepcopy(rows)
    else:
        need(objects is None and state.get('object_table_sha256')==sha256(b'').hexdigest(),
             'unexpected object table or empty-table digest mismatch')
    return {'schema':'fdisbull-scumm-full-scene-snapshot-1', 'scaffold':scaffold,
            'source':{'version':bank['version'],'dialect':bank['dialect'],
                      'catalog_sha256':bank['catalog_sha256'],'code_sha256':sha256(code).hexdigest(),
                      'root_code_sha256':sha256(code).hexdigest(),
                      'active_code_sha256':sha256(bank['sources'][('view',state['view_id'])]['code']).hexdigest(),
                      'view_id':state['view_id']},
            'checkpoint':{k:state[k] for k in ('epoch','control_generation','retired','pc','status')},
            'qualification':{'objects':'current_native_snapshot' if count else 'not_admitted',
                             'history_complete':False,'rendered':False}}

def identity(bank,kind,ident,code_hash):
    need(type(kind) is int and type(ident) is int and ident>=0,'invalid transaction identity')
    if kind==0: key=('active',0); need(bank.get('raw') and ident==0,'invalid active source')
    elif kind==1: key=('global_script',ident)
    elif kind==2: key=('room_entry',ident-256)
    elif kind==3: key=('view',ident); need(bank.get('full') is True,'full view not admitted')
    else: raise SceneInputError('unsupported transaction source kind')
    need(key in bank['sources'],'unadmitted transaction source')
    item=bank['sources'][key]; code=item['code']
    need(code_hash==sha256(code).hexdigest(),'transaction source hash mismatch')
    return key,item,code

def compose_events3(*,bank,journal,scene,catalog_bytes=None,dialog=None,speech=None,actors=None,elevation=None,room=None,verbs=None,bitvars=None,geometry=None):
    """Return source-checked typed witnesses, preserving loss and partial scope.

    ``scene`` is an independently validated composed scene at the same stopped
    checkpoint. Returned witnesses are not a complete state replay or display ACK.
    """
    narrator_bound=None
    if any(v is not None for v in (dialog,speech)):
        need(all(v is not None for v in (catalog_bytes,dialog,speech)), 'incomplete narrator checkpoint')
        from dialog_composition import compose_dialog
        from audio_talk_composition import compose_audio_talk
        try:
            compose_dialog(catalog_bytes=catalog_bytes,state=scene,dialog=dialog)
            compose_audio_talk(catalog_bytes=catalog_bytes,state=scene,speech=speech)
        except (ValueError,KeyError,TypeError) as exc:
            raise SceneInputError('invalid narrator checkpoint') from exc
        narrator_bound=(dialog,speech)
    elevation_bound=None
    if elevation is not None:
        need(all(v is not None for v in (catalog_bytes,actors,elevation)),'incomplete elevation checkpoint')
        from actor_elevation_composition import compose_actor_elevation
        candidates=[item['code'] for item in bank.get('sources',{}).values() if type(item.get('code')) is bytes and sha256(item['code']).hexdigest()==scene.get('sha256')]
        need(bool(candidates),'missing elevation root source')
        try:
            elevation_bound=compose_actor_elevation(code=candidates[0],catalog_bytes=catalog_bytes,state=scene,actors=actors,elevation=elevation,bank=bank if bank.get('scheduler') else None)
        except (ValueError,KeyError,TypeError) as exc:
            raise SceneInputError('invalid elevation checkpoint') from exc
    room_bound=None
    if room is not None:
        need(all(v is not None for v in (catalog_bytes,actors,room)),'incomplete room checkpoint')
        from room_owned_composition import compose_room_owned
        from room_owned_rmo2 import compose_room_owned_rmo2
        candidates=[item['code'] for item in bank.get('sources',{}).values() if type(item.get('code')) is bytes and sha256(item['code']).hexdigest()==scene.get('sha256')]
        need(bool(candidates),'missing room root source')
        try:
            composer=compose_room_owned_rmo2 if room.get('schema')=='fdisbull-scumm-full-room-owned-2' else compose_room_owned
            room_bound=composer(code=candidates[0],catalog_bytes=catalog_bytes,state=scene,actors=actors,room=room,bank=bank if bank.get('scheduler') else None)
        except (ValueError,KeyError,TypeError) as exc:
            raise SceneInputError('invalid room checkpoint') from exc
    geometry_bound=None
    if geometry is not None:
        need(all(v is not None for v in (catalog_bytes,actors,geometry)),'incomplete geometry checkpoint')
        from full_actor_composition import compose_full_actors
        from actor_snapshot_v2_composition import compose_full_actors_v2
        from actor_geometry_composition import compose_actor_geometry
        candidates=[item['code'] for item in bank.get('sources',{}).values() if type(item.get('code')) is bytes and sha256(item['code']).hexdigest()==scene.get('sha256')]
        need(bool(candidates),'missing geometry root source')
        try:
            fn=compose_full_actors_v2 if actors.get('schema')=='fdisbull-scumm-full-actors-2' else compose_full_actors
            bound_actor=fn(code=candidates[0],catalog_bytes=catalog_bytes,state=scene,actors=actors,bank=bank if bank.get('scheduler') else None)
            bound_geometry=compose_actor_geometry(catalog_bytes=catalog_bytes,state=scene,geometry=geometry,bank=bank,actor_snapshot=bound_actor)
        except (ValueError,KeyError,TypeError,AttributeError) as exc:
            raise SceneInputError('invalid geometry checkpoint') from exc
        geometry_bound=(geometry,bound_geometry)
    bits_bound=None
    if bitvars is not None:
        need(catalog_bytes is not None,'incomplete v0 bitvars checkpoint')
        from v0_bitvars_composition import compose_v0_bits
        try:
            bits_bound=compose_v0_bits(catalog_bytes=catalog_bytes,state=scene,bits=bitvars,bank=bank)
        except (ValueError,KeyError,TypeError) as exc:
            raise SceneInputError('invalid v0 bitvars checkpoint') from exc
    verb_bound=None
    if verbs is not None:
        need(catalog_bytes is not None,'incomplete verb checkpoint')
        from verb_composition import compose_verbs
        try:
            catalog=json.loads(catalog_bytes)
            compose_verbs(catalog_bytes=catalog_bytes,state=scene,verbs=verbs,bank=bank)
        except (ValueError,KeyError,TypeError) as exc:
            raise SceneInputError('invalid verb checkpoint') from exc
        verb_bound=(catalog,verbs)
    if actors is not None and elevation is None and room is None and geometry is None:need(False,'actor checkpoint has no bound dependent context')
    need(type(journal) is dict and journal.get('schema')=='fdisbull-scumm-events-3' and
         journal.get('enabled') is True and journal.get('coverage')=='partial','unsupported events-3 envelope')
    if bank.get('full'):
        need(scene.get('schema')=='fdisbull-scumm-full-state-1' and
             scene.get('catalog_sha256')==bank['catalog_sha256'] and
             scene.get('version')==bank['version'] and scene.get('dialect')==bank['dialect'],
             'full-view checkpoint identity mismatch')
        cp={'trace_epoch':scene.get('epoch'),'control_generation':scene.get('control_generation'),
            'retired':scene.get('retired')}; obs={'mask':scene.get('mask')}
    else:
        cp=scene.get('checkpoint',{}); obs=scene.get('observation',{})
    need(journal.get('epoch')==cp.get('trace_epoch') and journal.get('control_generation')==cp.get('control_generation')
         and journal.get('mask')==obs.get('mask'),'events-3 checkpoint mismatch')
    u64=(1<<64)-1
    for k in ('epoch','control_generation','sequence'):
        need(integer(journal.get(k),0,u64),'invalid journal '+k)
    need(integer(journal.get('mask'),0,3) and integer(journal.get('capacity'),0,4096) and
         integer(journal.get('count'),0,journal['capacity']) and type(journal.get('exhausted')) is bool,
         'invalid journal accounting')
    for k in ('eligible','stored','dropped'):
        need(type(journal.get(k)) is list and len(journal[k])==2 and all(integer(x,0,u64) for x in journal[k]),'invalid channel accounting')
    need(journal['sequence']==sum(journal['eligible']) and journal['count']==sum(journal['stored']) and
         all(journal['eligible'][i]==journal['stored'][i]+journal['dropped'][i] for i in (0,1)), 'journal accounting mismatch')
    rows=journal.get('records'); need(type(rows) is list and len(rows)==journal['count'],'invalid records')
    last_seq=last_generation=last_retired=0; previous=None; stored=[0,0]; witnesses=[]
    for row in rows:
        need(type(row) is dict and integer(row.get('sequence'),last_seq+1,journal['sequence']) and
             integer(row.get('generation'),last_generation,journal['control_generation']) and
             integer(row.get('retired'),last_retired,cp['retired']) and row.get('channel') in (0,1) and
             type(row.get('channel')) is int and row.get('phase') in (0,1,2,3,4,5) and type(row.get('phase')) is int and
             integer(row.get('operation_id'),0 if row.get('phase') in (4,5) else 1,u64),'invalid transaction order')
        need(row['channel']!=0 or row['phase'] in (0,2), 'nonretired phase cannot be a retirement')
        need(integer(row.get('selected_mask'),0,3) and row['selected_mask'] & (1<<row['channel']) and
             all(integer(row.get(k),0,u64) for k in ('scene_total','scene_staged','scene_stored','scene_ordinal')) and
             row['scene_stored']<=row['scene_staged']<=row['scene_total'] and
             type(row.get('scene_truncated')) is bool and
             row['scene_truncated']==(row['scene_stored']<row['scene_total']) and
             (row['channel']==0 or row['scene_ordinal']<row['scene_staged']), 'invalid transaction group accounting')
        source=row.get('source'); need(type(source) is dict and type(source.get('version')) is int and source.get('version')==bank.get('version',2) and
                 source.get('dialect')==bank.get('dialect','classic'),'unsupported transaction version/dialect')
        key,item,code=identity(bank,source.get('kind'),source.get('id'),source.get('code_sha256'))
        expected_offset=0 if key[0] in ('active','view') else item.get('body_offset',4)
        resource_kind=item.get('resource_kind',0) if key[0]=='view' else 1 if key[0]=='room_entry' else 2
        resource_id=item.get('resource_id',0) if key[0]=='view' else key[1] if key[0]!='active' else 0
        need(source.get('body_offset')==expected_offset and source.get('body_size')==len(code) and
             source.get('resource_kind')==resource_kind and source.get('resource_id')==resource_id and
             source.get('resource_sha256')==item['resource_sha256'],'transaction resource mismatch')
        pc=row.get('pc');clock=row['phase']==4;frame=row['phase']==5
        if frame:
            inp=row.get('camera_frame')
            need(bank.get('full') is True and row['channel']==1 and row['operation_id']==0 and
                 type(inp) is dict and set(inp)=={'epoch','id'} and integer(inp['epoch'],0,u64) and
                 integer(inp['id'],1,u64) and row.get('tick')==inp['id'] and
                 integer(scene.get('camera_epoch'),0,u64) and inp['epoch']==scene['camera_epoch'] and
                 integer(scene.get('last_camera_frame_id'),1,u64) and inp['id']<=scene['last_camera_frame_id'] and
                 integer(pc,0,len(code)) and row.get('next_pc')==pc and
                 all(k not in row for k in ('opcode','bytes','decoded','resolved_signed','has_destination','writes','implicit_writes')),
                 'invalid nonretiring camera frame')
            raw=b''
        elif clock:
            inp=row.get('clock_input')
            need(bank.get('scheduler') is True and row['channel']==1 and row['operation_id']==0 and
                 type(inp) is dict and integer(inp.get('epoch'),0,u64) and integer(inp.get('id'),1,u64) and
                 integer(inp.get('delta'),0,15) and row.get('tick')==inp['id'] and
                 integer(scene.get('clock_epoch'),0,u64) and inp['epoch']==scene['clock_epoch'] and
                 integer(scene.get('last_clock_id'),1,u64) and inp['id']<=scene['last_clock_id'] and
                 integer(pc,0,len(code)) and row.get('next_pc')==pc and
                 all(k not in row for k in ('opcode','bytes','decoded','resolved_signed','has_destination','writes')),
                 'invalid nonretiring clock input')
            raw=b''
        else:
            blob=row.get('bytes')
            inline_limit=len(code) if bank.get('full') else 514
            need(integer(pc,0,len(code)-1) and type(blob) is str and len(blob)%2==0 and 0<len(blob)<=2*inline_limit,
                 'invalid transaction bytes')
            try: raw=bytes.fromhex(blob)
            except ValueError as exc: raise SceneInputError('invalid transaction hex') from exc
            need(raw.hex()==blob and code[pc:pc+len(raw)]==raw and row.get('opcode')==raw[0] and
                 integer(row.get('next_pc'),0,len(code)),'transaction instruction mismatch')
        need(integer(row.get('slot'),0,65535) and integer(row.get('slot_generation'),0,u64),
             'invalid transaction slot')
        if clock:
            need(row['slot'] > 0 and row['slot_generation'] > 0, 'invalid clock slot identity')
        transfer=row.get('transfer'); need(type(transfer) is dict,'missing transfer')
        if bank.get('full') and not clock and not frame:
            need(type(row.get('resolved_signed')) is list and
                 all(integer(v,-(1<<31),(1<<31)-1) for v in row['resolved_signed']) and
                 type(row.get('has_destination')) is bool and type(row.get('branch_taken')) is bool and
                 integer(row.get('destination'),0,bank['variable_count']-1) and
                 all(integer(row.get(k),-(1<<31),(1<<31)-1) for k in ('destination_before','destination_after')),
                 'invalid signed transaction witness')
            decoded=row.get('decoded'); need(type(decoded) is dict and type(decoded.get('op')) is str and
                 type(decoded.get('handler')) is str and integer(decoded.get('handler_id'),1,65535) and
                 decoded.get('size')==len(raw) and decoded.get('next')==pc+len(raw) and
                 integer(decoded.get('conditional'),0,1) and integer(decoded.get('branch'),-(1<<31),(1<<31)-1) and
                 integer(decoded.get('subop'),0,255) and type(decoded.get('args')) is list and
                 len(decoded['args'])==len(row['resolved_signed'])<=8, 'invalid runtime-selected decode')
            for arg in decoded['args']:
                need(type(arg) is list and len(arg)==3 and integer(arg[0],0,2) and
                     arg[2] in (1,2,4) and type(arg[2]) is int and integer(arg[1],0,(1<<(8*arg[2]))-1),
                     'invalid encoded operand')
            payload_pc=decoded.get('payload_pc'); payload_size=decoded.get('payload_size')
            need(integer(payload_pc,0,len(code)) and integer(payload_size,0,len(raw)) and
                 (payload_size==0 or pc<payload_pc and payload_pc+payload_size<=pc+len(raw)),
                 'invalid decoded payload extent')
            writes=row.get('writes')
            need(type(writes) is list and len(writes)<=256 and all(type(w) is dict and
                 integer(w.get('index'),0,bank['variable_count']-1) and
                 all(integer(w.get(k),-(1<<31),(1<<31)-1) for k in ('before','after')) for w in writes),
                 'invalid ordered write witness')
            implicit=row.get('implicit_writes',[])
            need(type(implicit) is list and len(implicit)<=64 and all(type(w) is dict and
                 set(w)=={'index','before','after'} and integer(w['index'],0,bank['variable_count']-1) and
                 all(integer(w[k],-(1<<31),(1<<31)-1) for k in ('before','after')) for w in implicit),
                 'invalid implicit write witness')
            if writes:
                need(row['has_destination'] and
                     (writes[0]['index'],writes[0]['before'],writes[0]['after'])==
                     (row['destination'],row['destination_before'],row['destination_after']),
                     'destination and first write disagree')
        transition=row.get('transition')
        if transition is not None:
            need(bank.get('scheduler') is True and bank.get('version')==2 and bank.get('dialect')=='classic' and
                 row['channel']==1 and row['phase']==3 and source.get('kind')==3 and
                 type(transition) is dict and set(transition)=={'epoch','id','phase'} and
                 integer(transition['epoch'],1,u64) and integer(transition['id'],1,u64) and
                 transition['phase']=='start' and row['operation_id']==transition['id'] and
                 row.get('decoded',{}).get('handler_id')==94 and row.get('opcode') in (0x72,0xf2) and
                 len(raw)==2 and row.get('retired')==scene.get('retired'),
                 'invalid room START transition identity')
        if previous and row['sequence']==last_seq+1 and row['operation_id']==previous['operation_id'] and \
           row['phase']==previous['phase'] and (not frame or row.get('camera_frame')==previous.get('camera_frame')) and (not clock or
           (row['slot']==previous['slot'] and row['slot_generation']==previous['slot_generation'] and
            row.get('clock_input')==previous.get('clock_input'))):
            shared=('generation','phase','retired','source','slot','slot_generation','pc','next_pc','opcode','bytes','transfer',
                    'selected_mask','scene_total','scene_staged','scene_stored','scene_truncated','transition')
            need(all(row.get(k)==previous.get(k) for k in shared), 'same-operation witnesses disagree')
        need(integer(transfer.get('active_cpu_status'),0,7) and type(transfer.get('active_has_slot')) is bool and
             integer(transfer.get('active_slot_status'),0,255) and type(transfer.get('active_runnable')) is bool,
             'invalid transfer execution status')
        for name in ('active','caller'):
            present=transfer.get('has_'+name); need(type(present) is bool,'invalid transfer flag')
            if present:
                _,_,target=identity(bank,transfer.get(name+'_kind'),transfer.get(name+'_id'),transfer.get(name+'_hash'))
                need(integer(transfer.get(name+'_pc'),0,len(target)) and integer(transfer.get(name+'_slot'),0,65535) and
                     integer(transfer.get(name+'_generation'),0,u64),'invalid transfer position')
        witness=deepcopy(row)
        if row['channel']==1:
            change=row.get('change'); need(type(change) is dict,'missing typed change')
            domain,field=change.get('domain'),change.get('field')
            need(domain in FIELDS and type(field) is int and field in FIELDS[domain] and
                 all(integer(change.get(k),0,u64) for k in ('subject','source_id','before_span','before_size','after_span','after_size')),
                 'unsupported typed change')
            need(type(change.get('value_kind')) is int and change['value_kind'] in (0,1,2), 'invalid typed value kind')
            if frame:
                need((domain=='camera' and field in (1,2,3,4,5,6,7,10)) or (domain=='ui' and field in (2,3,4)), 'invalid camera frame domain')
            if clock:
                need(domain=='slot' and field in (1,6) and change['subject']==row['slot'] and
                     change['value_kind']==(1 if field==6 else 0), 'invalid clock slot change')
            low,high=(-(1<<63),(1<<63)-1) if change['value_kind']==1 else (0,u64)
            need(all(integer(change.get(k),low,high) for k in ('before','after')), 'invalid typed change value')
            if clock and field == 1:
                need((change['before'], change['after']) == (2, 1), 'invalid clock wake transition')
            if domain=='geometry':
                need(geometry_bound is not None,'geometry checkpoint required')
                from box_flags_events import validate_box_flags_change
                validate_box_flags_change(change,row,bank,*geometry_bound)
            elif domain=='bitvars':
                need(bits_bound is not None,'v0 bitvars checkpoint required')
                from v0_bitvars_events import validate_v0_bits_change
                validate_v0_bits_change(change,row,bank,bits_bound)
            elif domain=='verb' and bank.get('full'):
                need(verb_bound is not None,'verb checkpoint required')
                from verb_events_composition import validate_verb_change
                validate_verb_change(change,row,bank,*verb_bound)
            elif domain=='text' and field==7:
                need(bank.get('full') and change['value_kind']==2 and change['subject']==0 and
                     all(type(change.get(k)) is str and len(change[k])==64 and all(c in '0123456789abcdef' for c in change[k])
                         for k in ('before_content_sha256','after_content_sha256')) and
                     all(integer(change.get(k),0,65535) for k in ('before_text_slot','after_text_slot')) and
                     all(integer(change.get(k),0,u64) for k in ('before_text_slot_generation','after_text_slot_generation')),
                     'invalid text charset change')
                need(change['source_id']==change.get('after_source_id') and change.get('source_sha256')==change.get('after_source_sha256') and
                     change['after_text_slot']==row['slot'] and change['after_text_slot_generation']==row['slot_generation'],
                     'text after source mismatch')
                _,_,after_code=identity(bank,3,change['after_source_id'],change['after_source_sha256'])
                need(change['after_size']>0 and change['after_span']<=len(after_code) and change['after_size']<=len(after_code)-change['after_span'] and
                     after_code[change['after_span']+change['after_size']-1]==0,'invalid text after span')
                if change.get('before_source_id')==0:
                    need(change.get('before_source_sha256')=='' and change['before_span']==0 and change['before_size']==0 and
                         change['before_text_slot']==0 and change['before_text_slot_generation']==0 and
                         change['before_content_sha256']==sha256(bytes(512)).hexdigest(),'invalid initial text source')
                else:
                    _,_,before_code=identity(bank,3,change.get('before_source_id'),change.get('before_source_sha256'))
                    need(change['before_size']>0 and change['before_span']<=len(before_code) and change['before_size']<=len(before_code)-change['before_span'] and
                         before_code[change['before_span']+change['before_size']-1]==0,'invalid prior text span')
            elif (domain,field) in (('actor',8),('verb',15)):
                need(change['value_kind']==2, 'name change lacks span type')
                name_kind=3 if bank.get('full') else 1 if not bank.get('raw') else 0
                identity(bank,name_kind,change['source_id'],change.get('source_sha256'))
                for prefix in ('before','after'):
                    start=change[prefix+'_span']; size=change[prefix+'_size']
                    if bank.get('full') and size==0:
                        need(start==0 and change.get(prefix+'_source_id')==0 and
                             change.get(prefix+'_source_sha256')=='','invalid empty name source')
                        continue
                    _,_,name_code=identity(bank,name_kind,change.get(prefix+'_source_id'),
                                           change.get(prefix+'_source_sha256'))
                    need(start<=len(name_code) and size<=len(name_code)-start,'invalid source-bound name span')
                if bank.get('full'):
                    need(change['after_size']>0 and change['source_id']==change.get('after_source_id') and
                         change.get('source_sha256')==change.get('after_source_sha256'),
                         'assigned name source mismatch')
            else:
                need(change['value_kind'] in (0,1), 'unrecognized span field')
                if domain in ('dialog','text_ui','audio_talk') or (domain=='text' and field==9):
                    need(narrator_bound is not None,'narrator checkpoint required')
                    from narrator_events_composition import validate_narrator_change
                    validate_narrator_change(change,bank,*narrator_bound)
                elif domain=='text':
                    signed=field in (2,3,4);lo=-32768 if signed else 0
                    hi=32767 if signed else 255 if field==1 else 1 if field in (5,6) else u64
                    need(bank.get('full') and field in (1,2,3,4,5,6,8) and change['subject']==0 and
                         change['source_id']==0 and change.get('source_sha256')==bank['catalog_sha256'] and
                         change['value_kind']==int(signed) and all(integer(change[k],lo,hi) for k in ('before','after')) and
                         (field!=8 or change['after']==change['before']+1),'invalid text state change')
                elif domain=='camera':
                    signed=field in (1,2,3,8,9,10)
                    hi=32767 if field in (1,2) else 2147483647 if signed else 3 if field==4 else 255 if field==5 else 1 if field==6 else u64
                    lo=-32768 if field in (1,2) else -2147483648 if signed else 0
                    need(bank.get('full') and change['source_id']==0 and change.get('source_sha256')==bank['catalog_sha256'] and
                         (change['subject']==(23 if field==8 else 24) if field in (8,9) else change['subject']==2 if field==10 else change['subject']==0) and
                         (field not in (8,9) or bank.get('version') in (1,2)) and change['value_kind']==int(signed) and
                         all(integer(change[k],lo,hi) for k in ('before','after')), 'invalid camera change')
                elif domain=='room' and field in (6,7,8):
                    need(room_bound is not None and room.get('schema')=='fdisbull-scumm-full-room-owned-2' and
                         transition is not None and change['subject']==0 and change['source_id']==0 and
                         change.get('source_sha256')==bank['catalog_sha256'] and change['value_kind']==0 and
                         all(integer(change[k],0,255 if field==8 else 1) for k in ('before','after')) and
                         change['before']!=change['after'], 'invalid room START change')
                elif domain=='room' and field==5 and decoded.get('handler_id')==94:
                    need(room_bound is not None and bank.get('full') and bank.get('version') in (1,2) and bank.get('dialect')=='classic' and row['channel']==1 and row['phase']==0 and
                         row.get('opcode') in (0x72,0xf2) and len(raw)==2 and decoded.get('args')==[[int(bool(raw[0]&128)),raw[1],1]] and
                         len(row['resolved_signed'])==1 and integer(row['resolved_signed'][0],0,255) and
                         (bool(raw[0]&128) or row['resolved_signed']==[raw[1]]) and
                         change.get('source_id')==0 and change.get('source_sha256')==bank['catalog_sha256'] and change['value_kind']==0 and
                         change['subject']==0 and type(change['subject']) is int and change['before']==0 and type(change['before']) is int and change['after']==1 and type(change['after']) is int,
                         'invalid same-room load redraw change')
                elif domain=='room' and field in (4,5):
                    need(room_bound is not None and bank.get('full') and bank.get('version') in (1,2) and bank.get('dialect')=='classic' and row['channel']==1 and row['phase']==0 and
                         decoded.get('handler_id')==46 and row.get('opcode') in (0x33,0x73,0xb3,0xf3) and len(raw)==4 and raw[3]&31==2 and decoded.get('subop')==2 and
                         decoded.get('args')==[[int(bool(raw[0]&128)),raw[1],1],[int(bool(raw[0]&64)),raw[2],1],[0,raw[3],1]] and row['resolved_signed'][2]==raw[3] and
                         all(row['resolved_signed'][i]==raw[i+1] for i in (0,1) if not (raw[0]&(128>>i))) and
                         change.get('source_id')==0 and change.get('source_sha256')==bank['catalog_sha256'] and change['value_kind']==0 and
                         integer(change['subject'],0,255) and all(integer(change[k],0,255 if field==4 else 1) for k in ('before','after')) and change['before']!=change['after'], 'invalid room color change')
                    a,b=row['resolved_signed'][:2]
                    if field==5:need(change['subject']==0 and change['after']==1,'invalid room redraw change')
                    elif bank['version']==1:need(change['subject'] in (0,1,2) and change['after']==(255 if change['subject']==0 else (a if change['subject']==1 else b)&255),'invalid v1 room palette change')
                    else:need(0<=b<=255 and change['subject']==b and change['after']==(a&255),'invalid v2 room palette change')
                elif domain=='ui':
                    signed=field==1;lo=-128 if signed else 0
                    hi=127 if signed else 65535 if field in (2,3) else (1<<32)-1 if field in (5,6,9) else 1 if field in (7,8) else u64
                    need(bank.get('full') and change['value_kind']==int(signed) and
                         (integer(change['subject'],0,4095) if field==7 else change['subject']==0) and
                         all(integer(change[k],lo,hi) for k in ('before','after')), 'invalid UI change')
                    if field in (5,6,7,8):
                        intrinsic_counter=(field==5 and type(row.get('decoded')) is dict and
                            type(row['decoded'].get('handler_id')) is int and bank.get('version') in (1,2) and
                            ((row['decoded']['handler_id']==52 and row.get('opcode') in (0x47,0xc7)) or
                             (row['decoded']['handler_id']==53 and row.get('opcode') in (0x07,0x87))) and
                            change.get('source_id')==0 and change.get('source_sha256')==bank['catalog_sha256'] and
                            'object_target' not in change and change['after']==((change['before']+1)&0xffffffff))
                        if not intrinsic_counter:
                            target,_=object_target_rows(change,bank,subject_matches=False)
                            need(target['copy_kind']==0,'UI geometry source must be local')
                    else:
                        need(change['source_id']==0 and change.get('source_sha256')==bank['catalog_sha256'], 'UI catalog source mismatch')
                elif domain=='audio':
                    signed=field in (3,4,5,6,7,8,9,10,11,13,14)
                    lo=-(1<<31) if field in (4,11,13,14) else -32768 if signed else 0
                    hi=(1<<31)-1 if field in (4,11,13,14) else 32767 if signed else 10 if field==1 else (1<<32)-1
                    need(bank.get('full') and (field not in (13,14) or bank.get('version') in (1,2)) and change['source_id']==0 and
                         change.get('source_sha256')==bank['catalog_sha256'] and
                         change['value_kind']==int(signed) and
                         (integer(change['subject'],0,9) if 3<=field<=9 else change['subject']==17 if field==13 else change['subject']==37 if field==14 else change['subject']==0) and
                         all(integer(change[k],lo,hi) for k in ('before','after')), 'invalid audio change')
                elif domain=='actor' and field==46:
                    need(bank.get('full') and elevation_bound is not None and bank.get('version') in (1,2) and
                         integer(bank.get('actor_count'),1,256) and integer(change['subject'],0,bank['actor_count']-1) and
                         change['value_kind']==1 and all(integer(change[k],-(1<<31),(1<<31)-1) for k in ('before','after')) and
                         change['source_id']==0 and change.get('source_sha256')==bank['catalog_sha256'],
                         'invalid actor elevation change')
                elif domain=='actor' and (field in (38,39,40,41) or (field==7 and bank.get('full') and change['value_kind']==0)):
                    need(bank.get('full') and integer(bank.get('actor_count'),1,256) and
                         integer(change['subject'],0,bank['actor_count']-1) and change['value_kind']==0 and
                         integer(change['before'],0,255 if field in (39,40,41) else 1) and
                         integer(change['after'],0,255 if field in (39,40,41) else 1) and
                         change['source_id']==0 and change.get('source_sha256')==bank['catalog_sha256'],
                         'invalid actor presentation change')
                elif domain=='actor' and field in (42,43,44,45):
                    count=bank.get('actor_count');subject=change['subject'];array=field in (44,45)
                    actor=subject>>8 if array else subject
                    signed=field==44;low=-128 if signed else 0;high=127 if signed else 1 if field==45 else 255
                    need(bank.get('full') and type(bank.get('version')) is int and bank['version']==0 and integer(count,1,256) and actor<count and
                         (not array or (subject&255)<8) and change['value_kind']==(1 if signed else 0) and
                         integer(change['before'],low,high) and integer(change['after'],low,high), 'invalid v0 actor change')
                    if field==43:
                        need(change['source_id']==0 and change.get('source_sha256')==bank['catalog_sha256'], 'v0 command catalog mismatch')
                    else:
                        matches=[v for (kind,_),v in bank.get('resource_context',{}).items()
                                 if kind==0 and v['view_id']==change['source_id'] and v['sha256']==change.get('source_sha256')]
                        need(len(matches)==1,'v0 costume resource mismatch')
                elif domain=='actor' and (26<=field<=37 or (bank.get('full') and field in (4,15,25) and change['value_kind']==0)):
                    count=bank.get('actor_count');subject=change['subject']
                    array_field=field==25 or field>=33
                    actor=subject>>8 if array_field else subject
                    maximum=1 if field in (15,26) else 255 if field in (28,29,31,32,33) else 65535
                    need(bank.get('full') and integer(count,1,256) and actor<count and
                         (not array_field or field==25 or (subject&255)<16) and change['value_kind']==0 and
                         integer(change['before'],0,maximum) and integer(change['after'],0,maximum),
                         'invalid actor costume change')
                    if change['source_id']==0:
                        need(change.get('source_sha256')==bank['catalog_sha256'],'costume catalog source mismatch')
                    else:
                        matches=[v for (kind,_),v in bank.get('resource_context',{}).items()
                                 if kind==0 and v['view_id']==change['source_id'] and
                                 v['sha256']==change.get('source_sha256')]
                        need(len(matches)==1,'costume resource source mismatch')
                elif domain=='resource':
                    if field in (5,6):
                        resource=bank.get('resource_context',{}).get((change['subject']>>16,change['subject']&65535))
                        need(bank.get('full') and resource is not None and change['source_id']==resource['view_id'] and
                             change.get('source_sha256')==resource['sha256'] and change['before'] in (0,1) and
                             change['after'] in (0,1), 'full resource context identity mismatch')
                    elif field==4:
                        need(bank.get('scheduler') and change['subject'] in bank['script_views'] and
                             change['source_id']==bank['script_views'][change['subject']], 'full script residency identity mismatch')
                        resource=bank.get('resources',{}).get(('script',change['subject']))
                        need(resource is not None and change.get('source_sha256')==resource['sha256'] and
                             change['before'] in (0,1) and change['after'] in (0,1), 'full script residency mismatch')
                    else:
                        need(not bank.get('full'), 'legacy resource field in full view')
                        resource_type=change['subject']//256; resource_id=change['subject']%256
                        need(resource_type<4, 'invalid resource identity')
                        resource=bank.get('resources',{}).get((('costume','room','script','sound')[resource_type],resource_id))
                        need(change.get('source_sha256')==(resource['sha256'] if resource else ''), 'resource change hash mismatch')
                elif domain=='object':
                    if bank.get('full') and field in (18,19,20):
                        need(type(bank.get('version')) is int and bank['version'] in (1,2) and bank.get('dialect') in ('classic','c64') and
                             change['value_kind']==0,'invalid object target')
                        target,target_row=object_target_rows(change,bank,subject_matches=True)
                        if field==18:
                            need(all(integer(change[k],0,255) for k in ('before','after')),'invalid preposition change')
                        else:
                            need(target['copy_kind']==1 and change['before']==0 and
                                 (change['after']==change['subject'] if field==19 else change['after']==target['source_size']),
                                 'invalid inventory copy change')
                            if field==20:
                                digest=change.get('after_source_sha256')
                                need(type(digest) is str and len(digest)==64 and all(c in '0123456789abcdef' for c in digest),
                                     'invalid copied OBCD hash')
                    elif bank.get('full') and field==21:
                        need(change['subject']==0 and change['source_id']==0 and change.get('source_sha256')==bank['catalog_sha256'] and
                             change['value_kind']==0 and change['after']==change['before']+1,'invalid object generation change')
                    elif bank.get('full'):
                        need(change['source_id']==0 and
                             integer(change['subject'],0,bank['object_table_count']-1) and
                             change.get('source_sha256')==bank['catalog_sha256'], 'object change catalog mismatch')
                    else:
                        resource=bank.get('resources',{}).get(('room',change['source_id']))
                        need(resource is not None and change.get('source_sha256')==resource['sha256'], 'object change room mismatch')
            witness['change']['field_name']=FIELDS[domain][field]
        else: need('change' not in row,'retirement contains change')
        witnesses.append(witness); stored[row['channel']]+=1
        last_seq=row['sequence']; last_generation=row['generation']; last_retired=row['retired']; previous=row
    need(stored==journal['stored'] and last_seq-len(rows)<=sum(journal['dropped']),'unexplained journal loss')
    return {'schema':'fdisbull-scumm-composed-events-3-1','witnesses':witnesses,
            'observation':{k:deepcopy(journal[k]) for k in ('epoch','control_generation','mask','capacity','eligible','stored','dropped','exhausted')},
            'qualification':{'coverage':'partial','history_complete':False,'rendered':False,
                             'transfer':'native_post_step_facts','dialect':bank.get('dialect','classic')}}
