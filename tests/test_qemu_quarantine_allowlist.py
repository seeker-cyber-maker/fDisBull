"""The quarantine allowlist exposes the retained receipt, never control.

After a failed execution publication the owner is closed and quarantined. The
read-only ``input_state`` diagnostic must stay readable because ``qemu_input``
records the uncertain dispatch there; execution, input mutation and checkpoint
control must keep refusing through the same public guard.
"""
import threading
from types import SimpleNamespace

import pytest

from fdisbull import qemu_machine as q
from fdisbull.dosbox_rpc import DebuggerError


def _machine():
    return SimpleNamespace(
        _fdisbull_control_quarantine='authored failed execution publication',
        lock=threading.RLock(),
        machine_stopped=True,
    )


def test_retained_input_state_receipt_is_readable_after_quarantine():
    q._machine_operation_guard(_machine(), 'input_state')


@pytest.mark.parametrize('name', [
    'run', 'step', 'resume', 'pause', 'trace', 'execute_step_over',
    'input_schedule', 'input_cancel_pending', 'keyboard_key_down',
    'mouse_button_down', 'breakpoint', 'save_state', 'load_state', 'status',
])
def test_execution_and_mutation_stay_quarantined(name):
    with pytest.raises(DebuggerError, match='quarantined'):
        q._machine_operation_guard(_machine(), name)
