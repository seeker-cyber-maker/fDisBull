"""Compare QEMU LOOP step-over with explicit DOSBox-X exit and earlier points."""
import os

import pytest

from test_paired_public_call_native import parity_inputs
from test_qemu_dos_loop_native import _authored, _render


@pytest.fixture(scope='module', autouse=True)
def require_serial_run(request):
    if os.environ.get('FDISBULL_REQUIRE_PAIRED_PUBLIC_CALL') != '1':
        pytest.skip('Select the public DOS control comparisons')
    assert os.environ.get('FDISBULL_REQUIRE_QEMU_DOS_OS') == '1'
    assert request.config.getoption('--require-native')
    assert request.config.option.maxfail == 1 and not getattr(request.config.option, 'numprocesses', None)


@pytest.mark.parametrize('early', [False, True])
def test_match_authored_loop_stops(tmp_path, parity_inputs, early, record_property):
    results = [_authored(tmp_path / name, parity_inputs, qemu, initial=3, early=early)
               for name, qemu in [('dosbox', False), ('qemu', True)]]
    assert results[0] == results[1]
    record_property('stop_ip', hex(results[0][0]))
    record_property('stopped_cx', results[0][1])
    record_property('stopped_bx', results[0][2])


def test_match_original_snake_renderer(tmp_path, parity_inputs, record_property):
    expected = _render(tmp_path / 'dosbox', parity_inputs, False)
    actual = _render(tmp_path / 'qemu', parity_inputs, True)
    assert expected == actual and actual.count(2) == 147
    record_property('painted_pixels', actual.count(2))
    record_property('compared_bytes', len(actual))
