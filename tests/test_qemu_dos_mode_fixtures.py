"""Assemble the common DOS mode fixture and each dependent family without a VM."""
from hashlib import sha256
import os
import shutil

import pytest

from support.qemu_dos_alias_task_fixture import alias_task_fixture
from support.qemu_dos_cascade_fixture import cascade_fixture
from support.qemu_dos_irq_fixture import irq_fixture
from support.qemu_dos_scheduler_fixture import scheduler_fixture
from support.qemu_dos_task_fixture import task_fixture
from test_qemu_dos_modes_checkpoint_native import _fixture


@pytest.fixture
def nasm():
    path = os.environ.get('NASM') or shutil.which('nasm')
    if not path:
        if os.environ.get('FDISBULL_REQUIRE_DOS_MODE_FIXTURES') == '1':
            pytest.fail('Set NASM to assemble the DOS fixture families')
        pytest.skip('Select NASM for DOS mode fixture assembly')
    return path


@pytest.mark.parametrize('builder, marker, options', [
    (irq_fixture, b'FIRQ', dict(fpu=True)),
    (irq_fixture, b'FIRQ', dict(irq=1)),
    (irq_fixture, b'FIRQ', dict(guard='chain-shadow')),
    (scheduler_fixture, b'FSCH', dict(fpu=True, isolate_ring0=True)),
    (scheduler_fixture, b'FSCH', dict(debug_watchpoints=True)),
    (cascade_fixture, b'FCAS', {}),
    (task_fixture, b'FMOD', dict(recreate_a=True)),
    (alias_task_fixture, b'FMOD', {}),
], ids=['irq0-fpu', 'irq1', 'irq0-shadow', 'scheduler-isolated', 'scheduler-watch',
        'cascade', 'task', 'aliased-task'])
def test_shared_mode_template_supports_each_consumer(tmp_path, nasm, builder, marker, options, record_property):
    data, fields = builder(tmp_path, nasm, **options)
    assert 0 < len(data) <= 0xff00 and data.count(marker) == 1
    assert 0 < fields['pm'] < fields['ready'] < len(data)
    assert 0 < fields['hook'] < len(data) and fields['fetch'] != fields['scratch']
    record_property('mode_fixture_sha256', sha256(data).hexdigest())


def test_direct_v86_return_is_local_to_the_diagnostic_build(tmp_path, nasm, record_property):
    ordinary, standard = _fixture(tmp_path, nasm, 'v86')
    diagnostic, special = _fixture(tmp_path, nasm, 'v86', direct_v86_return=True)
    offset = standard['pm']
    # PUSHFD, clear NT in the copy, POPFD. Followed by the ordinary MOVZX.
    clear_nt = bytes.fromhex('9c 81 24 24 ff bf ff ff 9d')
    assert special['pm'] == offset
    assert diagnostic[offset:offset+len(clear_nt)] == clear_nt
    assert diagnostic[offset+len(clear_nt):offset+len(clear_nt)+2] == ordinary[offset:offset+2] == b'\x0f\xb7'
    # Compare the next code label, since alignment later in the binary
    # absorbs some of the extra bytes.
    assert special['ready'] == standard['ready'] + len(clear_nt)
    assert _fixture(tmp_path, nasm, 'v86') == (ordinary, standard)
    record_property('mode_fixture_sha256', sha256(ordinary).hexdigest())
    record_property('direct_v86_sha256', sha256(diagnostic).hexdigest())
