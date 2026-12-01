"""Validate hash-only v3 object context and compose a logical scene scaffold."""
from copy import deepcopy
from hashlib import sha256
import json
from events3_composition import SceneInputError,integer

def need(ok):
    if not ok:raise SceneInputError('invalid object context snapshot')

def _hash(s,empty=False):
    need(type(s) is str and ((empty and s=='') or (len(s)==64 and all(c in '0123456789abcdef' for c in s))))
    return bytes(65) if not s else s.encode('ascii')+b'\0'

def object_context_bytes(snapshot,objects):
    need(type(snapshot) is dict and type(objects) is list and len(objects)<=65536 and
         integer(snapshot.get('version'),0,2) and snapshot.get('dialect') in ('classic','nes','c64') and
         type(snapshot.get('old_bundle')) is bool and type(snapshot.get('local_complete')) is bool and type(snapshot.get('inventory_complete')) is bool and
         all(integer(snapshot.get(k),0,(1<<64)-1) for k in ('object_epoch','mutation_generation')) and
         type(snapshot.get('inventory_ids')) is list and len(snapshot['inventory_ids'])<=4096 and
         all(integer(x,0,65535) for x in snapshot['inventory_ids']) and
         type(snapshot.get('rows')) is list and len(snapshot['rows'])<=4096)
    ids=snapshot['inventory_ids'];rows=snapshot['rows'];need(snapshot.get('global_object_count')==len(objects) and
        type(snapshot.get('global_object_count')) is int and type(snapshot.get('inventory_count')) is int and
        snapshot['inventory_count']==sum(x!=0 for x in ids))
    raw=bytearray(b'OCTX')+bytes((3,snapshot['version'],('classic','nes','c64').index(snapshot['dialect']),snapshot['old_bundle'],snapshot['local_complete'],snapshot['inventory_complete']))
    for k in ('object_epoch','mutation_generation'):raw+=snapshot[k].to_bytes(8,'little')
    for x in (len(objects),len(ids),snapshot['inventory_count'],len(rows)):raw+=x.to_bytes(4,'little')
    raw+=_hash(snapshot.get('catalog_sha256'))
    for i,o in enumerate(objects):
        need(type(o) is dict and type(o.get('id')) is int and o['id']==i and integer(o.get('owner'),0,255) and integer(o.get('state'),0,255))
        raw+=bytes((o['owner'],o['state']))
    for x in ids:raw+=x.to_bytes(4,'little')
    previous=(-1,-1)
    for row in rows:
        need(type(row) is dict and integer(row.get('copy_kind'),0,1) and integer(row.get('object_id'),0,65535) and
             integer(row.get('object_kind'),0,2) and integer(row.get('slot'),0,65535) and
             type(row.get('local_present')) is bool and type(row.get('floating')) is bool and type(row.get('bytes_available')) is bool and
             integer(row.get('source_kind'),0,(1<<32)-1) and integer(row.get('source_id'),0,(1<<31)-1) and
             all(integer(row.get(k),0,(1<<64)-1) for k in ('source_view_id','source_generation')) and
             all(integer(row.get(k),0,(1<<32)-1) for k in ('source_offset','source_size')) and
             integer(row.get('source_local_slot'),0,65535) and integer(row.get('source_version'),0,2) and integer(row.get('source_dialect'),0,2) and integer(row.get('source_old_bundle'),0,1) and integer(row.get('class_bits'),0,255) and integer(row.get('preposition_byte'),0,255))
        copy,slot=row['copy_kind'],row['slot'];need((copy,slot)>previous);previous=(copy,slot)
        need((copy==0) or (copy==1 and not row['local_present'] and not row['floating'] and slot<len(ids) and ids[slot]==row['object_id']))
        if snapshot['version']!=0:need(row['object_kind']==0 and row['object_id']>0)
        raw+=bytes((copy,))+row['object_id'].to_bytes(4,'little')+bytes((row['object_kind'],))+slot.to_bytes(2,'little')
        raw+=bytes((row['local_present'],row['floating'],row['bytes_available']))
        for key in ('source_kind','source_id'):raw+=row[key].to_bytes(4,'little')
        for key in ('source_view_id','source_generation'):raw+=row[key].to_bytes(8,'little')
        for key in ('source_offset','source_size'):raw+=row[key].to_bytes(4,'little')
        raw+=row['source_local_slot'].to_bytes(2,'little')+bytes((row['source_version'],row['source_dialect'],row['source_old_bundle']))
        for key in ('source_sha256','span_sha256','copy_sha256'):raw+=_hash(row.get(key),empty=not row['bytes_available'])
        if not row['bytes_available']:
            need(all(row[k]==0 for k in ('source_kind','source_id','source_view_id','source_generation','source_offset','source_size','source_local_slot','source_version','source_dialect','source_old_bundle','class_bits','preposition_byte')) and
                 all(row[k]=='' for k in ('source_sha256','span_sha256','copy_sha256')))
        raw+=bytes((row['class_bits'],row['preposition_byte']))
    need(len(raw)==107+len(objects)*2+len(ids)*4+len(rows)*245)
    return bytes(raw)

def logical_objects(snapshot,objects):
    """Derive source-qualified location/preposition from a validated checkpoint."""
    rows=snapshot['rows'];ids=snapshot['inventory_ids'];version=snapshot['version']
    identities={(r['object_kind'],r['object_id']) for r in rows}
    identities.update((0,o['id']) for o in objects if o['id']>0)
    result=[]
    for kind,ident in sorted(identities):
        encoded=(kind<<8)|ident if version==0 else ident
        if encoded<1:continue
        is_foreground=kind==0
        if (version!=0 or is_foreground) and ident>=len(objects):
            location='not_found';selected=None
        else:
            owned=(version!=0 or is_foreground) and objects[ident]['owner']!=15
            if owned:
                slots=[i for i,value in enumerate(ids) if value==encoded]
                if not snapshot['inventory_complete']:location='unknown';selected=None
                elif not slots:location='not_found';selected=None
                else:
                    slot=slots[0];location='inventory';selected=next((r for r in rows if r['copy_kind']==1 and r['slot']==slot and r['object_id']==ident and r['object_kind']==kind),None)
            else:
                local=[r for r in rows if r['copy_kind']==0 and r['object_id']==ident and r['object_kind']==kind and r['slot']>0 and r['local_present']]
                if not snapshot['local_complete']:location='unknown';selected=None
                elif not local:location='not_found';selected=None
                else:
                    selected=max(local,key=lambda r:r['slot']);location='floating' if selected['floating'] else 'room'
        result.append({'object_id':ident,'object_kind':kind,'encoded_id':encoded,'location':location,
                       'slot':selected['slot'] if selected else None,
                       'class_bits':selected['class_bits'] if selected and selected['bytes_available'] else None,
                       'preposition':selected['preposition_byte']>>5 if version>0 and selected and selected['bytes_available'] else None,
                       'source':{'resource_sha256':selected['source_sha256'],'copy_sha256':selected['copy_sha256'],
                                 'source_local_slot':selected['source_local_slot']} if selected and selected['bytes_available'] else None})
    return result

def compose_object_context(*,catalog_bytes,state,object_context,bank,object_snapshot):
    catalog=json.loads(catalog_bytes);ctx=catalog.get('object_context');ch=sha256(catalog_bytes).hexdigest()
    need(type(ctx) is dict and ctx.get('schema')=='fdisbull-scumm-object-context-1' and
         type(ctx.get('version')) is int and ctx['version']==bank.get('version') and ctx.get('dialect')==bank.get('dialect') and type(ctx.get('old_bundle')) is bool and
         integer(ctx.get('initial_epoch'),0,(1<<64)-1) and type(bank.get('resource_context')) is dict and bank.get('catalog_sha256')==state.get('catalog_sha256')==ch and
         type(object_snapshot) is dict and object_snapshot.get('source',{}).get('catalog_sha256')==ch and
         type(object_snapshot.get('source',{}).get('view_id')) is int and object_snapshot['source']['view_id']==state.get('view_id') and
         all(type(state.get(k)) is int and type(object_snapshot.get('checkpoint',{}).get(k)) is int and object_snapshot['checkpoint'][k]==state[k] for k in ('epoch','control_generation','retired','pc','status')))
    objects=object_snapshot.get('scaffold',{}).get('objects')
    if objects is None and type(ctx.get('global_object_count')) is int and ctx['global_object_count']==0:objects=[]
    need(type(objects) is list)
    need(type(object_context) is dict and object_context.get('schema')=='fdisbull-scumm-full-object-context-1' and
         object_context.get('snapshot_version')==3 and type(object_context.get('snapshot_version')) is int and
         object_context.get('catalog_sha256')==ch and object_context.get('occupancy_basis')=='authored_initial_model' and
         type(object_context.get('old_bundle')) is bool and object_context['old_bundle']==ctx['old_bundle'] and object_context.get('version')==bank.get('version') and
         type(object_context.get('version')) is int and object_context.get('dialect')==bank.get('dialect') and
         all(type(object_context.get(k)) is int and type(state.get(k)) is int and object_context[k]==state[k] for k in ('epoch','control_generation','retired','pc','view_id')))
    need(object_context.get('object_epoch',-1)>=ctx['initial_epoch'])
    encoded=object_context_bytes(object_context,objects);digest=sha256(encoded).hexdigest()
    need(object_context.get('object_context_sha256')==state.get('object_context_sha256')==digest)
    need(type(ctx.get('rows')) is list and type(ctx.get('inventory_ids')) is list and type(ctx.get('global_object_count')) is int and ctx['global_object_count']==len(objects))
    profiles=ctx.get('room_sources');need(type(profiles) is list);profile_by_id={};previous=-1
    for profile in profiles:
        need(type(profile) is dict and type(profile.get('version')) is int and profile['version']==ctx['version'] and ctx['version'] in (1,2) and
             type(profile.get('dialect')) is int and profile['dialect']==0 and profile.get('old_bundle') is True and profile.get('resource_kind')==1 and type(profile.get('resource_kind')) is int and
             integer(profile.get('resource_id'),1,255) and profile['resource_id']>previous and integer(profile.get('view_id'),1<<29,(1<<64)-1) and
             integer(profile.get('generation'),0,(1<<64)-1) and integer(profile.get('local_slot_count'),2,256) and profile.get('local_slots_complete') is True and
             type(profile.get('local_slot_occupied')) is list and len(profile['local_slot_occupied'])==profile['local_slot_count'] and
             all(integer(bit,0,1) for bit in profile['local_slot_occupied']))
        _hash(profile.get('resource_sha256'));previous=profile['resource_id'];profile_by_id[previous]=profile
    used=set()
    admitted=[r for r in ctx['rows'] if type(r) is dict and r.get('bytes_available') is True]
    for row in object_context['rows']:
        if not row['bytes_available']:continue
        resource=bank['resource_context'].get((1,row['source_id']))
        profile=profile_by_id.get(row['source_id']);need(type(profile) is dict and profile['view_id']==row['source_view_id'] and
            profile['generation']==row['source_generation'] and profile['resource_sha256']==row['source_sha256'] and
            0<row['source_local_slot']<profile['local_slot_count']);used.add(row['source_id'])
        need(row['source_version']==object_context['version'] and row['source_old_bundle']==int(object_context['old_bundle']) and row['source_dialect']==('classic','nes','c64').index(object_context['dialect']) and
             row['source_kind']==1 and type(resource) is dict and resource.get('view_id')==row['source_view_id'] and
             resource.get('view_generation')==row['source_generation'] and resource.get('sha256')==row['source_sha256'] and
             row['source_offset']<=resource.get('size',-1) and row['source_size']<=resource['size']-row['source_offset'] and
             any(type(original.get('object_id')) is int and original['object_id']==row['object_id'] and
                 type(original.get('object_kind')) is int and original['object_kind']==row['object_kind'] and
                 type(original.get('source')) is dict and type(original['source'].get('old_bundle')) is bool and
                 int(original['source']['old_bundle'])==row['source_old_bundle'] and all(original['source'].get(k)==row[target] for k,target in
                 (('version','source_version'),('dialect','source_dialect'),('resource_kind','source_kind'),('resource_id','source_id'),('view_id','source_view_id'),
                  ('generation','source_generation'),('source_local_slot','source_local_slot'),('offset','source_offset'),
                  ('size','source_size'),('resource_sha256','source_sha256'),('span_sha256','span_sha256'))) for original in admitted))
    need(used==set(profile_by_id))
    return {'schema':'fdisbull-scumm-object-context-scaffold-1','objects':deepcopy(objects),
            'inventory_ids':deepcopy(object_context['inventory_ids']),'rows':deepcopy(object_context['rows']),
            'logical_objects':logical_objects(object_context,objects),
            'object_context_sha256':digest,'qualification':'current logical snapshot; source slot mapping is conditional on declared pre-load occupancy; no rendering or complete history inferred'}


def bind_object_context(*,catalog_bytes,state,object_context,bank,object_snapshot):
    """Attach only digest-validated row identities for source-bound event checks."""
    packet=compose_object_context(catalog_bytes=catalog_bytes,state=state,object_context=object_context,bank=bank,object_snapshot=object_snapshot)
    bound=deepcopy(bank);bound['object_context_rows']=deepcopy(packet['rows']);return bound,packet
