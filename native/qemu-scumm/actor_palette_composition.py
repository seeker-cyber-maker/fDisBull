"""Verify a separately checkpointed, source-bound actor palette snapshot."""
from hashlib import sha256
import json
from events3_composition import SceneInputError,integer

def compose_actor_palette(*,catalog_bytes,state,palette):
    catalog=json.loads(catalog_bytes);context=catalog.get('actor_context')
    def need(ok):
        if not ok:raise SceneInputError('invalid actor palette snapshot')
    need(type(context) is dict and integer(context.get('actor_count'),1,256) and
         type(context.get('palette')) is list and len(context['palette'])==context['actor_count']*256)
    need(type(palette) is dict and palette.get('schema')=='fdisbull-scumm-full-actor-palette-1' and
         palette.get('actor_count')==context['actor_count'] and type(palette.get('actor_count')) is int and
         palette.get('catalog_sha256')==state.get('catalog_sha256')==sha256(catalog_bytes).hexdigest() and
         all(type(palette.get(k)) is int and palette[k]==state.get(k)
             for k in ('epoch','control_generation','retired','pc','view_id')))
    values=palette.get('values');need(type(values) is list and len(values)==context['actor_count']*256 and
                                      all(integer(v,0,65535) for v in values))
    raw=context['actor_count'].to_bytes(4,'little')+b''.join(v.to_bytes(2,'little') for v in values)
    digest=sha256(raw).hexdigest()
    need(palette.get('actor_palette_sha256')==state.get('actor_palette_sha256')==digest)
    return {'schema':'fdisbull-scumm-actor-palette-snapshot-1','values':values.copy(),
            'catalog_sha256':palette['catalog_sha256'],'actor_palette_sha256':digest,
            'qualification':'current snapshot; execution history and rendering not established'}
