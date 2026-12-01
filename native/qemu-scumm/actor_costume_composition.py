"""Verify current costume channel snapshot without inferring animation history."""
from copy import deepcopy
from hashlib import sha256
import json
from events3_composition import SceneInputError,integer

def need(ok):
    if not ok:raise SceneInputError('invalid actor costume state')

def actor_costume_bytes(snapshot):
    need(type(snapshot) is dict and type(snapshot.get('actors')) is list and 1<=len(snapshot['actors'])<=256)
    rows=snapshot['actors'];raw=bytearray(len(rows).to_bytes(4,'little'))
    for index,row in enumerate(rows):
        need(type(row) is dict and type(row.get('id')) is int and row['id']==index and type(row.get('needs_init')) is bool and
             all(integer(row.get(k),0,255) for k in ('sound_counter','sound_pos','anim_progress','frame_byte')) and
             all(integer(row.get(k),0,65535) for k in ('anim_counter','stopped')))
        raw+=bytes((row['needs_init'],))
        values=row.get('anim_type');need(type(values) is list and len(values)==16 and all(integer(v,0,255) for v in values))
        raw+=bytes(values)
        raw+=row['anim_counter'].to_bytes(2,'little')+bytes((row['sound_counter'],row['sound_pos']))+row['stopped'].to_bytes(2,'little')
        for key in ('current','start','end','frame'):
            values=row.get(key);need(type(values) is list and len(values)==16 and all(integer(v,0,65535) for v in values))
            raw+=b''.join(v.to_bytes(2,'little') for v in values)
        raw+=bytes((row['anim_progress'],row['frame_byte']))
    need(len(raw)==4+153*len(rows));return bytes(raw)

def compose_actor_costume(*,catalog_bytes,state,costumes,bank):
    catalog=json.loads(catalog_bytes);ctx=catalog.get('actor_context');catalog_hash=sha256(catalog_bytes).hexdigest()
    need(type(ctx) is dict and ctx.get('old_bundle_no_new_costumes') is True and
         type(ctx.get('snapshot_version')) is int and ctx['snapshot_version']==2 and
         type(ctx.get('costume_state')) is list and integer(ctx.get('actor_count'),1,256) and
         len(ctx['costume_state'])==ctx['actor_count'] and type(ctx.get('palette')) is list and
         len(ctx['palette'])==ctx['actor_count']*256 and type(bank.get('resource_context')) is dict and
         bank.get('catalog_sha256')==state.get('catalog_sha256')==catalog_hash)
    need(type(costumes) is dict and costumes.get('schema')=='fdisbull-scumm-full-actor-costume-state-1' and
         type(costumes.get('snapshot_version')) is int and costumes['snapshot_version']==2 and
         costumes.get('catalog_sha256')==catalog_hash and
         all(type(costumes.get(k)) is int and costumes[k]==state.get(k)
             for k in ('epoch','control_generation','retired','pc','view_id')) and
         type(costumes.get('actors')) is list and len(costumes['actors'])==ctx['actor_count'])
    digest=sha256(actor_costume_bytes(costumes)).hexdigest()
    need(costumes.get('actor_costume_state_sha256')==state.get('actor_costume_state_sha256')==digest)
    return {'schema':'fdisbull-scumm-actor-costume-snapshot-1','actors':deepcopy(costumes['actors']),
            'actor_costume_state_sha256':digest,'qualification':'current source-bound state; playback and rendering not established'}
