import copy
import hashlib
import json
import pytest
from actor_show_scale_composition import compose_actor_show_scale, show_scale_bytes
from events3_composition import SceneInputError

def test_snapshot_and_rejections():
    catalog = json.dumps({'actor_context': {'actor_count': 2, 'costume_state': [{}, {}], 'show_scale': [{'id': 0, 'scale_x': 0, 'scale_y': 255}, {'id': 1, 'scale_x': 255, 'scale_y': 0}]}}).encode()
    ch = hashlib.sha256(catalog).hexdigest()
    snap = {'schema': 'fdisbull-scumm-full-actor-show-scale-1', 'catalog_sha256': ch, 'actors': [{'id': 0, 'scale_x': 255, 'scale_y': 0}, {'id': 1, 'scale_x': 0, 'scale_y': 255}], 'epoch': 1, 'control_generation': 2, 'retired': 3, 'pc': 4, 'view_id': 1}
    digest = hashlib.sha256(show_scale_bytes(snap)).hexdigest()
    snap['actor_show_scale_sha256'] = digest
    state = {k: snap[k] for k in ('catalog_sha256', 'epoch', 'control_generation', 'retired', 'pc', 'view_id', 'actor_show_scale_sha256')}
    bank = {'catalog_sha256': ch, 'resource_context': {}}
    assert compose_actor_show_scale(catalog_bytes=catalog, state=state, show_scale=snap, bank=bank)['actors'] == snap['actors']
    for change in ('flag', 'id', 'checkpoint', 'digest'):
        bad = copy.deepcopy(snap)
        if change == 'flag': bad['actors'][0]['scale_x'] = 1
        if change == 'id': bad['actors'][1]['id'] = True
        if change == 'checkpoint': bad['epoch'] = True
        if change == 'digest': bad['actor_show_scale_sha256'] = '0' * 64
        with pytest.raises(SceneInputError): compose_actor_show_scale(catalog_bytes=catalog, state=state, show_scale=bad, bank=bank)
