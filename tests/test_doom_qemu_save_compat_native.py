"""Consume historical game files with the native backend, without launching their producers."""
from hashlib import sha256
import os
from pathlib import Path

import pytest

from test_doom_crossload_pistol_sfx_native import _load_dosbox_save_in_qemu
from test_doom_pistol_sfx_paired_native import CORRELATION_THRESHOLD, _read_dspistol
from test_doom_qemu_only_native import native_game
from test_doom_save_cross_engine_native import _load_on_engine


# Both fixtures were produced during the November 25 save comparisons.
# Their distinct provenance is recorded under docs/evidence/qemu-doom-*crossload-sfx-2026-11-25.
SAVES = {
    'FDISBULL_DOOM_REFERENCE_SAVE': 'd5a3983da612d9d959801188a9823b104c600bb3bcd868a13aa399c349bca475',
    'FDISBULL_DOOM_NATIVE_SAVE': '54f72060c0dd89b837d45b561a58028dde72b3679a9061111f19b836b34407f7',
}


def _selected(key):
    value = os.environ.get(key)
    if not value:
        raise ValueError('Missing private Doom save selector ' + key)
    path = Path(value).resolve(strict=True)
    if not path.is_file() or path.stat().st_size != 24702:
        raise ValueError('Expected a 24702-byte original game save')
    with path.open('rb') as stream:
        data = stream.read(24703)
    if sha256(data).hexdigest() != SAVES[key]:
        raise ValueError('Original game save differs from its recorded digest')
    return data


@pytest.mark.parametrize('producer', ['reference', 'native'])
def test_read_historical_game_file_in_native_qemu(tmp_path, native_game, producer, record_property):
    if os.environ.get('FDISBULL_REQUIRE_DOOM_QEMU_SAVES') != '1':
        pytest.skip('Set FDISBULL_REQUIRE_DOOM_QEMU_SAVES=1 with both private game saves')
    key = 'FDISBULL_DOOM_' + producer.upper() + '_SAVE'
    data = _selected(key)
    runtime, inputs = native_game
    runtime = dict(runtime, checkpoint_tool=inputs['checkpoint_tool'])
    if producer == 'reference':
        sample, rate = _read_dspistol(runtime['source'] / 'DOOM.WAD')
        loaded = _load_dosbox_save_in_qemu(tmp_path / 'load', runtime, data, sample, rate)
        assert loaded['load']['ammo'] == loaded['shot']['control_ammo'] == 50
        assert loaded['shot']['after_ammo'] == 49
        control = loaded['shot']['control_correlation']['score']
        response = loaded['shot']['shot_correlation']['score']
        assert control < CORRELATION_THRESHOLD <= response
        record_property('no_input_correlation', control)
        record_property('response_correlation', response)
        record_property('sample_sha256', sha256(sample).hexdigest())
    else:
        loaded = _load_on_engine(tmp_path / 'load', runtime, 'qemu-dos', data)
        assert loaded['loaded_ammo'] == 50
    assert loaded['save_sha256'] == SAVES[key] and loaded['save_size'] == len(data)
    assert loaded['owner_cleanup']['returncodes'] and not any(loaded['owner_cleanup']['returncodes'])
    assert _selected(key) == data
    record_property('historical_save_sha256', SAVES[key])
    record_property('historical_save_bytes', len(data))
    record_property('save_origin', producer)
    record_property('game_save_loaded_ammo', 50)
