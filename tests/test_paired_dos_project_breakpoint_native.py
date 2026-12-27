"""Stop at the same project sites in both DOS consumers."""
import os

import pytest

from support.dos_process_fixture import digest
from test_qemu_dos_project_breakpoint_native import observe_relocated, watch_range
from test_qemu_dosbox_parity_native import _qemu_launch_options, parity_inputs


@pytest.fixture
def targets(tmp_path, parity_inputs, request, record_property):
    if os.environ.get('FDISBULL_REQUIRE_QEMU_CONTROL_RPC') != '1':
        pytest.skip('Select paired DOS controls')
    assert os.environ.get('FDISBULL_REQUIRE_QEMU_DOS_OS') == '1'
    assert request.config.getoption('--require-native') and request.config.option.maxfail == 1
    assert not getattr(request.config.option, 'numprocesses', None)
    def compare(function, **kwargs):
        legacy = function(tmp_path/'dosbox', parity_inputs['dosbox'], dict(backend='dosbox'), qemu=False, **kwargs)
        actual = function(tmp_path/'qemu', parity_inputs['qemu'],
                          dict(_qemu_launch_options(parity_inputs), qemu_clock='virtual'), qemu=True, **kwargs)
        assert actual == legacy
        return actual
    yield compare
    assert digest(parity_inputs['boot_image']) == parity_inputs['boot_sha256']
    assert digest(parity_inputs['boot']['image']) == parity_inputs['boot']['prepared_sha256']
    for name in ('dosbox', 'qemu'):
        record_property(name + '_sha256', digest(parity_inputs[name]))


@pytest.mark.parametrize('high_load', [False, True])
def test_original_relocation_and_after_store(targets, high_load, record_property):
    targets(observe_relocated, high_load=high_load)
    record_property('high_load', high_load)
    record_property('project_offsets', '21,2c')
    record_property('guest_exit', 42)


@pytest.mark.parametrize('access', ['w', 'r', 'rw'])
def test_data_range_observes_same_interior_bytes(targets, record_property, access):
    result = targets(watch_range, access=access)
    record_property('access', access)
    record_property('samples', ','.join(data.hex() for _, data in result))
    record_property('guest_exit', 37)


def test_original_tic_tac_toe_static_board(targets, record_property):
    from test_qemu_dos_project_breakpoint_native import original_board
    result = targets(original_board)
    record_property('board', result['board'])
    record_property('turns', result['turns'])
    record_property('next_player', result['player'])
