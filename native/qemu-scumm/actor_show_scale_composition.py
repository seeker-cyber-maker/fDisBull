"""Validate a checkpoint-bound actor show_scale snapshot."""
from copy import deepcopy
from hashlib import sha256
import json
from events3_composition import SceneInputError, integer

def need(ok):
    if not ok:
        raise SceneInputError('invalid actor show_scale state')

def show_scale_bytes(snapshot):
    need(type(snapshot) is dict and type(snapshot.get('actors')) is list and 1 <= len(snapshot['actors']) <= 256)
    rows = snapshot['actors']
    raw = bytearray(len(rows).to_bytes(4, 'little'))
    for i, row in enumerate(rows):
        need(type(row) is dict and type(row.get('id')) is int and row['id'] == i and integer(row.get('scale_x'), 0, 255) and integer(row.get('scale_y'), 0, 255))
        raw.extend((row['scale_x'], row['scale_y']))
    return bytes(raw)

def compose_actor_show_scale(*, catalog_bytes, state, show_scale, bank):
    catalog = json.loads(catalog_bytes)
    ctx = catalog.get('actor_context')
    digest_catalog = sha256(catalog_bytes).hexdigest()
    need(type(ctx) is dict and integer(ctx.get('actor_count'), 1, 256) and
         type(ctx.get('costume_state')) is list and len(ctx['costume_state']) == ctx['actor_count'] and
         type(ctx.get('show_scale')) is list and len(ctx['show_scale']) == ctx['actor_count'] and
         type(bank.get('resource_context')) is dict and bank.get('catalog_sha256') == state.get('catalog_sha256') == digest_catalog)
    for i, row in enumerate(ctx['show_scale']):
        need(type(row) is dict and type(row.get('id')) is int and row['id'] == i and integer(row.get('scale_x'), 0, 255) and integer(row.get('scale_y'), 0, 255))
    need(type(show_scale) is dict and show_scale.get('schema') == 'fdisbull-scumm-full-actor-show-scale-1' and
         show_scale.get('catalog_sha256') == digest_catalog and type(show_scale.get('actors')) is list and
         len(show_scale['actors']) == ctx['actor_count'] and
         all(type(show_scale.get(k)) is int and type(state.get(k)) is int and show_scale[k] == state[k]
             for k in ('epoch', 'control_generation', 'retired', 'pc', 'view_id')))
    digest = sha256(show_scale_bytes(show_scale)).hexdigest()
    need(show_scale.get('actor_show_scale_sha256') == state.get('actor_show_scale_sha256') == digest)
    return {'schema': 'fdisbull-scumm-actor-show-scale-snapshot-1', 'actors': deepcopy(show_scale['actors']),
            'actor_show_scale_sha256': digest,
            'qualification': 'current actor scale fields; rendering is not established'}
