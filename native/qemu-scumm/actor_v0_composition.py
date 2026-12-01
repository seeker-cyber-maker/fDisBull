"""Validate v0 logical costume/walk snapshot; no movement completion is inferred."""
from copy import deepcopy
from hashlib import sha256
import json
from events3_composition import SceneInputError,integer

def need(ok):
    if not ok:raise SceneInputError('invalid v0 actor state')

def v0_bytes(snapshot):
    need(type(snapshot) is dict and type(snapshot.get('actors')) is list and 1<=len(snapshot['actors'])<=256)
    rows=snapshot['actors'];raw=bytearray(len(rows).to_bytes(4,'little'))
    for index,row in enumerate(rows):
        need(type(row) is dict and type(row.get('id')) is int and row['id']==index)
        c=row.get('costume');w=row.get('walk');need(type(c) is dict and type(w) is dict and type(c.get('needs_init')) is bool)
        raw.append(c['needs_init'])
        def vector(key,count,lo,hi):
            v=c.get(key);need(type(v) is list and len(v)==count and all(integer(x,lo,hi) for x in v));return v
        raw+=bytes(vector('anim_type',16,0,255))
        for key,size in (('anim_counter',2),('sound_counter',1),('sound_pos',1),('stopped',2)):
            need(integer(c.get(key),0,(1<<(size*8))-1));raw+=c[key].to_bytes(size,'little')
        for key in ('current','start','end','frame'):
            for value in vector(key,16,0,65535):raw+=value.to_bytes(2,'little')
        for key in ('command','new_command'):
            need(integer(c.get(key),0,255));raw.append(c[key])
        raw+=bytes(x&255 for x in vector('repeat_new',8,-128,127))
        flips=c.get('flipped');need(type(flips) is list and len(flips)==8 and all(type(x) is bool for x in flips));raw+=bytes(flips)
        queue=w.get('queue');history=w.get('history');need(type(queue) is list and len(queue)==16 and all(integer(x,0,255) for x in queue) and
             integer(w.get('index'),0,16) and type(history) is list and len(history)<=255 and all(integer(x,0,255) for x in history) and
             type(w.get('new_box_entered')) is bool)
        raw+=bytes(queue)+bytes((w['index'],))+bytes(history)+bytes(255-len(history))+bytes((len(history),w['new_box_entered']))
    need(len(raw)==4+443*len(rows));return bytes(raw)

def compose_actor_v0(*,catalog_bytes,state,v0,bank,actor_snapshot):
    catalog=json.loads(catalog_bytes);ctx=catalog.get('actor_context');ch=sha256(catalog_bytes).hexdigest()
    need(type(ctx) is dict and catalog.get('version')==0 and type(catalog.get('version')) is int and catalog.get('dialect')=='classic' and
         integer(ctx.get('actor_count'),1,256) and type(ctx.get('v0_state')) is list and len(ctx['v0_state'])==ctx['actor_count'] and
         (catalog.get('resource_context') is None or type(bank.get('resource_context')) is dict) and bank.get('catalog_sha256')==state.get('catalog_sha256')==ch and
         type(actor_snapshot) is dict and actor_snapshot.get('source',{}).get('catalog_sha256')==ch and
         type(actor_snapshot.get('actors')) is list and len(actor_snapshot['actors'])==ctx['actor_count'] and
         actor_snapshot.get('source',{}).get('view_id')==state.get('view_id') and
         all(actor_snapshot.get('checkpoint',{}).get(k)==state.get(k) and type(state.get(k)) is int
             for k in ('epoch','control_generation','retired','pc','status')) and
         all(type(a) is dict and type(a.get('id')) is int and a['id']==i and integer(a.get('anim_repeat'),-128,127)
             for i,a in enumerate(actor_snapshot['actors'])))
    v0_bytes({'actors':ctx['v0_state']})
    need(type(v0) is dict and v0.get('schema')=='fdisbull-scumm-full-actor-v0-1' and v0.get('catalog_sha256')==ch and
         type(v0.get('actors')) is list and len(v0['actors'])==ctx['actor_count'] and
         all(type(v0.get(k)) is int and type(state.get(k)) is int and v0[k]==state[k] for k in ('epoch','control_generation','retired','pc','view_id')))
    digest=sha256(v0_bytes(v0)).hexdigest();need(v0.get('actor_v0_sha256')==state.get('actor_v0_sha256')==digest)
    return {'schema':'fdisbull-scumm-actor-v0-snapshot-1','actors':deepcopy(v0['actors']),'anim_repeat':[a['anim_repeat'] for a in actor_snapshot['actors']],'actor_v0_sha256':digest,
            'qualification':'logical v0 actor state; animation playback and movement completion are not established'}
