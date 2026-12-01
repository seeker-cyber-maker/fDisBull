"""Validate current walkbox flags bound to admitted room and actor checkpoint."""
from hashlib import sha256
import json
from events3_composition import SceneInputError,integer

def need(ok):
    if not ok:raise SceneInputError('invalid actor geometry snapshot')

def compose_actor_geometry(*,catalog_bytes,state,geometry,bank,actor_snapshot):
    catalog=json.loads(catalog_bytes);ctx=catalog.get('actor_context');digest=sha256(catalog_bytes).hexdigest()
    need(type(ctx) is dict and type(ctx.get('geometry')) is dict and type(geometry) is dict and
         geometry.get('schema')=='fdisbull-scumm-full-actor-geometry-1' and
         geometry.get('catalog_sha256')==state.get('catalog_sha256')==bank.get('catalog_sha256')==digest and
         all(type(geometry.get(k)) is int and geometry[k]==state.get(k)
             for k in ('epoch','control_generation','retired','pc','view_id')))
    c=ctx['geometry'];room=geometry.get('room_id');rid=geometry.get('resource_id');count=geometry.get('box_count')
    need(integer(room,1,127) and integer(rid,1,127) and room==rid and type(c.get('room_id')) is int and c['room_id']==room and
         type(c.get('resource_id')) is int and c['resource_id']==rid and integer(geometry.get('room_generation'),1,(1<<64)-1) and
         type(c.get('room_generation')) is int and c['room_generation']==geometry['room_generation'] and
         integer(geometry.get('resource_view_id'),1,(1<<32)-1) and
         integer(geometry.get('resource_generation'),1,(1<<64)-1) and integer(count,0,255) and
         type(geometry.get('flags')) is list and len(geometry['flags'])==count and
         all(integer(x,0,255) for x in geometry['flags']))
    row=bank.get('resource_context',{}).get((1,rid))
    need(type(row) is dict and row['backing']==0 and row['resident']==1 and
         geometry['resource_view_id']==row['view_id'] and geometry['resource_generation']==row['view_generation'] and
         geometry.get('resource_sha256')==row['sha256'])
    active=bank.get('sources',{}).get(('view',state.get('view_id')))
    need(type(active) is dict and type(active.get('code')) is bytes and type(actor_snapshot) is dict and
         actor_snapshot.get('source',{}).get('catalog_sha256')==digest and
         actor_snapshot.get('source',{}).get('view_id')==state.get('view_id') and
         actor_snapshot.get('source',{}).get('active_code_sha256')==sha256(active['code']).hexdigest() and
         all(type(actor_snapshot.get('checkpoint',{}).get(k)) is int and
             actor_snapshot['checkpoint'][k]==state.get(k) for k in ('epoch','control_generation','retired','pc')) and
         actor_snapshot.get('context',{}).get('room_known') is True and actor_snapshot['context'].get('current_room')==room)
    raw=(bytes((1,room))+rid.to_bytes(2,'little')+geometry['resource_view_id'].to_bytes(4,'little')+
         geometry['room_generation'].to_bytes(8,'little')+geometry['resource_generation'].to_bytes(8,'little')+
         geometry['resource_sha256'].encode('ascii')+count.to_bytes(2,'little')+bytes(geometry['flags']))
    need(len(raw)==90+count);h=sha256(raw).hexdigest()
    need(geometry.get('actor_geometry_sha256')==state.get('actor_geometry_sha256')==h)
    return {'schema':'fdisbull-scumm-actor-geometry-snapshot-1','room_id':room,'box_count':count,
            'flags':geometry['flags'].copy(),'actor_geometry_sha256':h,
            'qualification':'current source-bound box flags; movement ticks not established'}
