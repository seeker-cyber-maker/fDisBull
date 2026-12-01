"""Validate a checkpoint-bound actor presentation snapshot."""
from copy import deepcopy
from hashlib import sha256
import json
from events3_composition import SceneInputError, integer

def need(ok):
    if not ok:
        raise SceneInputError('invalid actor presentation state')

def presentation_bytes(snapshot):
    need(type(snapshot) is dict and type(snapshot.get('actors')) is list and 1 <= len(snapshot['actors']) <= 256)
    rows = snapshot['actors']
    raw = bytearray(len(rows).to_bytes(4, 'little'))
    for i, row in enumerate(rows):
        need(type(row) is dict and type(row.get('id')) is int and row['id'] == i and type(row.get('need_bg_reset')) is bool)
        raw.append(row['need_bg_reset'])
    return bytes(raw)

def compose_actor_presentation(*, catalog_bytes, state, presentation, bank):
    catalog = json.loads(catalog_bytes)
    ctx = catalog.get('actor_context')
    digest_catalog = sha256(catalog_bytes).hexdigest()
    need(type(ctx) is dict and integer(ctx.get('actor_count'), 1, 256) and
         type(ctx.get('costume_state')) is list and len(ctx['costume_state']) == ctx['actor_count'] and
         type(ctx.get('costume_presentation')) is list and len(ctx['costume_presentation']) == ctx['actor_count'] and
         type(bank.get('resource_context')) is dict and bank.get('catalog_sha256') == state.get('catalog_sha256') == digest_catalog)
    for i, row in enumerate(ctx['costume_presentation']):
        need(type(row) is dict and type(row.get('id')) is int and row['id'] == i and type(row.get('need_bg_reset')) is bool)
    need(type(presentation) is dict and presentation.get('schema') == 'fdisbull-scumm-full-actor-presentation-1' and
         presentation.get('catalog_sha256') == digest_catalog and type(presentation.get('actors')) is list and
         len(presentation['actors']) == ctx['actor_count'] and
         all(type(presentation.get(k)) is int and type(state.get(k)) is int and presentation[k] == state[k]
             for k in ('epoch', 'control_generation', 'retired', 'pc', 'view_id')))
    digest = sha256(presentation_bytes(presentation)).hexdigest()
    need(presentation.get('actor_presentation_sha256') == state.get('actor_presentation_sha256') == digest)
    return {'schema': 'fdisbull-scumm-actor-presentation-snapshot-1', 'actors': deepcopy(presentation['actors']),
            'actor_presentation_sha256': digest,
            'qualification': 'current presentation flags; rendering is not established'}
