"""Compare the same cooperative DOS program on DOSBox-X and EDR-DOS/QEMM."""
import os

import pytest

from test_qemu_qemm_ledger_native import cold_ledger
from test_qemu_qemm_ledger_reference import reference
from test_qemu_qemm_native import qemm_disk, qemm_exec


@pytest.mark.parametrize('queued', [False, True], ids=['after-restore', 'pending-at-save'])
def test_both_engines_reconstruct_the_same_guest_record_and_pixels(tmp_path, qemm_exec, record_property, queued):
    if not os.environ.get('FDISBULL_DOSBOX'):
        if os.environ.get('FDISBULL_REQUIRE_QEMM_NATIVE') == '1':
            pytest.fail('The paired ledger requires FDISBULL_DOSBOX')
        pytest.skip('Select a DOSBox-X reference for the QEMM ledger')
    root = tmp_path / 'dosbox'
    root.mkdir()
    expected = reference(root, record_property)
    assert cold_ledger(tmp_path, qemm_exec, record_property, queued=queued) == expected
