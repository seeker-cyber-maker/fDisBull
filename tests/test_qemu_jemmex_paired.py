"""Compare a DOSBox-X reference with matching FreeDOS application workloads."""
import os

import pytest

from test_qemu_dos_game_parity_native import game_runtime
from test_qemu_dos_process_native import process_runtime
from test_qemu_jemmex_native import jemmex_exec
from test_qemu_qemm_game_parity_native import check_v86_game_parity
from test_qemu_qemm_ledger_native import cold_ledger
from test_qemu_qemm_ledger_reference import reference


def test_jemmex_game_matches_dosbox_and_plain_freedos(tmp_path, game_runtime, jemmex_exec, record_property):
    check_v86_game_parity(tmp_path, game_runtime, jemmex_exec, record_property)


@pytest.mark.parametrize('queued', [False, True], ids=['after-restore', 'pending-at-save'])
def test_jemmex_ledger_matches_dosbox(tmp_path, jemmex_exec, record_property, queued):
    if not os.environ.get('FDISBULL_DOSBOX'):
        if os.environ.get('FDISBULL_REQUIRE_QEMU_MEMORY_SERVICES') == '1':
            pytest.fail('Select a DOSBox-X reference for the JemmEx ledger')
        pytest.skip('Select a DOSBox-X reference for the JemmEx ledger')
    root = tmp_path / 'dosbox'
    root.mkdir()
    expected = reference(root, record_property)
    assert cold_ledger(tmp_path, jemmex_exec, record_property, queued=queued) == expected
