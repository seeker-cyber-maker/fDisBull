import copy
import hashlib
import json
import pytest
from actor_presentation_composition import compose_actor_presentation, presentation_bytes
from events3_composition import SceneInputError

def test_snapshot_and_rejections():
    catalog = json.dumps({'actor_context': {'actor_count': 2, 'costume_state': [{}, {}], 'costume_presentation': [{'id': 0, 'need_bg_reset': False}, {'id': 1, 'need_bg_reset': True}]}}).encode()
    ch = hashlib.sha256(catalog).hexdigest()
    snap = {'schema': 'fdisbull-scumm-full-actor-presentation-1', 'catalog_sha256': ch, 'actors': [{'id': 0, 'need_bg_reset': True}, {'id': 1, 'need_bg_reset': False}], 'epoch': 1, 'control_generation': 2, 'retired': 3, 'pc': 4, 'view_id': 1}
    digest = hashlib.sha256(presentation_bytes(snap)).hexdigest()
    snap['actor_presentation_sha256'] = digest
    state = {k: snap[k] for k in ('catalog_sha256', 'epoch', 'control_generation', 'retired', 'pc', 'view_id', 'actor_presentation_sha256')}
    bank = {'catalog_sha256': ch, 'resource_context': {}}
    assert compose_actor_presentation(catalog_bytes=catalog, state=state, presentation=snap, bank=bank)['actors'] == snap['actors']
    for change in ('flag', 'id', 'checkpoint', 'digest'):
        bad = copy.deepcopy(snap)
        if change == 'flag': bad['actors'][0]['need_bg_reset'] = False
        if change == 'id': bad['actors'][1]['id'] = True
        if change == 'checkpoint': bad['epoch'] = True
        if change == 'digest': bad['actor_presentation_sha256'] = '0' * 64
        with pytest.raises(SceneInputError): compose_actor_presentation(catalog_bytes=catalog, state=state, presentation=bad, bank=bank)
