"""One explicit virtual timer for the DOS form of debug-run."""
import time

from .debug_errors import DebuggerError
from .qemu_clock import (MAX_CLOCK_BUDGET_NS, VIRTUAL_CLOCK_COMMANDS, clock_timer_stop_is_ordinary,
                         require_single_clock_continue)
from .qemu_machine import machine_trace_operation
from .qemu_save_stop import safe_stop_enabled


def validate_run(session=None, *, guest_ms=None, timeout_ms=10000, fast_forward=False,
                 stop_on_hook=False, allow_references=False):
    """Check literals when a script is saved, and ownership again under the timer lock."""
    def reference(value):
        return allow_references and type(value) is str and value.startswith('$')

    if not reference(fast_forward) and fast_forward is not False:
        raise ValueError('QEMU DOS run requires fast_forward=false and an explicit clock profile')
    if not reference(stop_on_hook) and type(stop_on_hook) is not bool:
        raise ValueError('stop_on_hook must be boolean')
    if not reference(timeout_ms) and (type(timeout_ms) is not int or not 1 <= timeout_ms <= 600000):
        raise ValueError('QEMU DOS run timeout_ms must be an integer in 1..600000')
    if guest_ms is None:
        return
    if not reference(guest_ms) and (type(guest_ms) is not int or
                                    not 1 <= guest_ms <= MAX_CLOCK_BUDGET_NS // 1_000_000):
        raise ValueError('QEMU DOS run guest_ms must be an integer in 1..60000')
    if session is None:
        return
    vm = session.vm
    config = vm.machine_configuration
    if (not session.capabilities.get('virtual_clock_budget') or config.get('cpus') != 1
            or config.get('clock_profile', {}).get('profile') != 'virtual'
            or not VIRTUAL_CLOCK_COMMANDS <= getattr(vm, 'qmp_commands', frozenset())):
        raise ValueError('QEMU DOS guest_ms requires the single-CPU virtual clock and timer extension')
    if session.project is None or session.project.db.in_transaction:
        raise ValueError('QEMU DOS guest_ms requires a project outside a caller-owned transaction')
    process = getattr(session, '_process', None)
    if (session.closed or vm.qmp is None or getattr(vm, 'closed', False)
            or process is not None and (process.get('state') != 'active' or process.get('machine_closed'))):
        raise ValueError('QEMU DOS guest_ms requires the live selected machine and active program')
    if (getattr(vm, '_active_clock_budget', None) is not None
            or (getattr(vm, '_clock_sync', None) or {}).get('state', 'stopped') != 'stopped'):
        raise ValueError('Resolve the existing clock owner before a timed DOS run')
    require_single_clock_continue(session)
    if safe_stop_enabled(session):
        raise ValueError('Use a plain run for an armed DOS save boundary')
    if not reference(stop_on_hook) and not stop_on_hook and getattr(session, '_qemu_hooks', None):
        raise ValueError('QEMU DOS guest_ms with hooks requires stop_on_hook=true')


def _run_guest(self, *, guest_ms, timeout_ms, stop_on_hook):
    validate_run(self, guest_ms=guest_ms, timeout_ms=timeout_ms, stop_on_hook=stop_on_hook)
    from .qemu_wait import _current_input_plan
    # One continuous budget, with no polling tail. Avoid a cutoff known
    # to split an armed key, text or button schedule before dispatch.
    vm, run_id = self.vm, self.run_id
    started = time.monotonic()
    plan = _current_input_plan(self, guest_ms=guest_ms, slice_ms=0)
    if self.vm is not vm or self.run_id != run_id:
        raise DebuggerError('QEMU DOS timed run lost its original machine before dispatch')
    native = self._clock_advance(guest_ms * 1_000_000, timeout_ms=timeout_ms, hook_aware=stop_on_hook)
    if self.vm is not vm or self.run_id != run_id:
        error = DebuggerError('QEMU DOS timed run lost its original machine')
        error.result = native
        raise error
    result = _duration_result(native, run_id, guest_ms, plan)
    if result['outcome'] == 'guest_time' and getattr(self, '_process', None) is not None:
        # Keep the historical stop in the same lifetime as session.status.
        # An observer must not guess why an otherwise idle guest paused.
        from .qemu_execution_rpc import remember_stop
        budget = result['clock_budget']
        remember_stop(self, dict(kind='guest_time', clock_epoch=budget['epoch'],
            virtual_ns=budget['stopped_ns'],
            address=dict(space='linear', offset=native['registers']['linear_pc'])))
    result['host_elapsed_ms'] = round((time.monotonic() - started) * 1000, 3)
    return result


def _duration_result(native, run_id, guest_ms, plan):
    budget = native['clock_budget']
    outcome = native['outcome']
    if (clock_timer_stop_is_ordinary(native) and not native.get('breakpoints')
            and not native.get('hook_hits') and not native.get('layer_conflict')
            and not native.get('save_boundary_conflict')):
        delivery = native.get('input_delivery') or {}
        interrupted = (delivery.get('requires_resolution') or delivery.get('delivery') == 'not_dispatched'
                       or delivery.get('state') in ('cancelled', 'failed')
                       or plan is not None and (delivery.get('token') != plan['token']
                                                or delivery.get('state') != 'dispatched'))
        outcome = 'input_interrupted' if interrupted else 'guest_time'
    # Keep the producer's event, stop reason and timer receipt unchanged.
    return dict(native, run=run_id, backend='qemu-dos', native_outcome=native['outcome'], outcome=outcome,
                requested_guest_ms=guest_ms, guest_elapsed_ms=budget['elapsed_ns'] / 1_000_000,
                guest_elapsed_ns=budget['elapsed_ns'], clock_domain=budget['clock_domain'],
                deadline_reached=budget['deadline_reached'], fast_forward=False)


class QemuDOSRunMixin:
    _run_guest = machine_trace_operation(_run_guest, label='Timed QEMU DOS run',
                                         parameter_validator=validate_run, validate_with_session=True)

    def run(self, *, timeout_ms=10000, guest_ms=None, fast_forward=False, stop_on_hook=False):
        """Continue normally, or request one QEMU virtual-clock interval in milliseconds."""
        if fast_forward is not False:
            raise ValueError('QEMU DOS run requires fast_forward=false')
        if guest_ms is None:
            return super().run(timeout_ms=timeout_ms, stop_on_hook=stop_on_hook)
        return self._run_guest(guest_ms=guest_ms, timeout_ms=timeout_ms, stop_on_hook=stop_on_hook)
