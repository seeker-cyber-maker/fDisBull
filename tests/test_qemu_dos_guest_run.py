"""DOS guest duration is a single explicit native clock budget."""
from types import SimpleNamespace

import pytest

from fdisbull.debug_errors import DebuggerError
from fdisbull.debug_script import validate_script
from fdisbull.qemu_clock import machine_clock_configuration
from fdisbull.qemu_dos import QemuDOSSession
from fdisbull.qemu_machine import MachineContext
from test_qemu_clock_budget import owned


@pytest.fixture
def dos(owned):
    o = owned
    s = QemuDOSSession.__new__(QemuDOSSession)
    MachineContext.__init__(s, o.vm)
    s.registers = o.context.registers
    s.run_id = 'guest-run'
    s.project = SimpleNamespace(db=SimpleNamespace(in_transaction=False))
    s.metadata = {'backend': 'qemu-dos'}
    s.closed = False
    s.events = []
    s._event = lambda op, result: s.events.append((op, result))
    o.vm.context = o.session = s
    return o


def script(**options):
    return dict(format='fdisbull-script-1', backend='qemu-dos',
                steps=[dict(op='run', timeout_ms=20), dict(op='run', **options)])


@pytest.mark.parametrize('ms', [1, 31, 60000])
def test_expiry_is_one_timer_and_one_continue_with_measured_time(dos, ms):
    s = dos.session
    result = s.run(guest_ms=ms, timeout_ms=300)
    assert result['outcome'] == 'guest_time' and result['native_outcome'] == 'stopped'
    assert not result['timed_out'] and result['deadline_reached']
    assert result['clock_domain'] == 'QEMU_CLOCK_VIRTUAL'
    assert result['session']['stop_reason']['native_reply'] == 'T02thread:1;'
    assert result['requested_guest_ms'] == ms and result['guest_elapsed_ns'] == ms * 1_000_000 + 64
    assert result['guest_elapsed_ms'] == result['guest_elapsed_ns'] / 1_000_000
    assert result['clock_budget']['overshoot_ns'] == 64
    assert result['clock_budget']['requested_delta_ns'] == ms * 1_000_000
    assert result['fast_forward'] is False
    assert len(dos.executions) == 1 and dos.executions[0][0] == 'c'
    for operation in ('arm', 'cancel'):
        assert [c[0] for c in dos.wire.calls].count('x-fdisbull-' + operation + '-clock-budget') == 1
    assert dos.vm.operation_deadline is dos.qmp.operation_deadline is dos.remote.operation_deadline is None
    assert not dos.vm.closed and dos.vm._active_clock_budget is None


@pytest.mark.parametrize('values', [
    dict(guest_ms=True), dict(guest_ms=1.5), dict(guest_ms=0), dict(guest_ms=-1), dict(guest_ms=60001),
    dict(guest_ms=1, stop_on_hook=1), dict(guest_ms=1, fast_forward=True),
    dict(guest_ms=1, fast_forward=0), dict(guest_ms=1, timeout_ms=0),
    dict(guest_ms=1, timeout_ms=True), dict(guest_ms=1, timeout_ms=600001),
])
def test_invalid_durations_and_options_refuse_before_script_prefix(dos, values):
    with pytest.raises(ValueError):
        validate_script(script(**values))
    with pytest.raises(ValueError):
        validate_script(script(**values), session=dos.session)
    with pytest.raises(ValueError):
        dos.session.run(**values)
    assert not dos.wire.calls and not dos.executions and not dos.session.events


@pytest.mark.parametrize('conflict', [
    'standard', 'instruction', 'two-cpus', 'commands', 'clock', 'transaction', 'closed',
    'exit', 'armed', 'hook', 'pending-hook', 'save-stop', 'sync',
])
def test_owner_conflicts_precede_native_io_and_script_effects(dos, conflict):
    s, vm = dos.session, dos.vm
    if conflict in ('standard', 'instruction'):
        vm.machine_configuration['clock_profile'] = machine_clock_configuration(conflict, 1)
    elif conflict == 'two-cpus':
        vm.machine_configuration['cpus'] = 2
    elif conflict == 'commands':
        vm.qmp_commands = vm.qmp_commands - {'x-fdisbull-cancel-clock-budget'}
    elif conflict == 'clock':
        s.capabilities['virtual_clock_budget'] = False
    elif conflict == 'transaction':
        s.project.db.in_transaction = True
    elif conflict == 'closed':
        s.closed = True
    elif conflict == 'exit':
        s._process = dict(state='exited')
    elif conflict == 'armed':
        vm._active_clock_budget = {'status': 'armed'}
    elif conflict == 'hook':
        s._qemu_hooks = {'operator': {}}
    elif conflict == 'pending-hook':
        s._qemu_hook_pending = 'operator'
    elif conflict == 'save-stop':
        s._dos_save_witness = {'safe_stop': True}
    elif conflict == 'sync':
        vm._clock_sync = dict(state='running')
    with pytest.raises(ValueError):
        validate_script(script(guest_ms=5), session=s)
    with pytest.raises(ValueError):
        s.run(guest_ms=5)
    assert not dos.wire.calls and not dos.executions and not s.events


@pytest.mark.parametrize('early', [False, True])
def test_first_breakpoint_or_hook_beats_the_requested_duration(dos, early):
    s = dos.session
    if early:
        dos.early = True
        s.breakpoints['operator'] = dict(address=0x7c00, access='x', kind=1, length=1)
    else:
        s._qemu_hooks = {'hook': {}}
        original = s._execute
        def hooked(*, timeout_ms, stop_on_hook):
            assert stop_on_hook is True
            reply = original('c', timeout_ms)
            return dict(reply, outcome='hook', hook_hits=[{'hook': 'hook'}])
        s._run_with_hooks = hooked
    result = s.run(guest_ms=2, timeout_ms=300, stop_on_hook=True)
    assert result['outcome'] == result['native_outcome'] == ('breakpoint' if early else 'hook')
    assert result['deadline_reached'] is not early
    if early:
        assert result['breakpoints'] == ['operator'] and result['guest_elapsed_ns'] == 128
    else:
        assert result['hook_hits'] == [{'hook': 'hook'}]
    assert len(dos.executions) == 1 and not dos.vm.closed


@pytest.mark.parametrize('conflict', ['layer_conflict', 'save_boundary_conflict', 'hook_hits',
                                      'input', 'cancel', 'exit'])
def test_fired_timer_never_conceals_another_stop(dos, conflict):
    s = dos.session
    original = s._execute
    def execute(*args):
        reply = original(*args)
        if conflict == 'input':
            reply['input_delivery'] = dict(delivery='not_dispatched')
        elif conflict == 'cancel':
            reply['input_delivery'] = dict(state='cancelled', requires_resolution=True)
        elif conflict == 'exit':
            reply.update(outcome='guest_exit', process={'state':'exited'})
        else:
            reply[conflict] = [{'type':'observed'}]
        return reply
    s._execute = execute
    result = s.run(guest_ms=1)
    assert result['deadline_reached'] and result['outcome'] != 'guest_time'
    if conflict in ('input', 'cancel'):
        assert result['outcome'] == 'input_interrupted' and result['input_delivery']
    if conflict == 'exit':
        assert result['outcome'] == 'guest_exit' and result['process']['state'] == 'exited'
    assert len(dos.executions) == 1


def test_failed_timer_cleanup_and_outer_deadline_never_replay(dos):
    dos.wire.change_final = lambda r: dict(r, epoch=99)
    with pytest.raises(DebuggerError) as failure:
        dos.session.run(guest_ms=3)
    assert failure.value.result['outcome'] == 'stopped'
    assert dos.vm.closed and len(dos.executions) == 1


def test_script_deadline_owns_the_native_channels(dos):
    dos.session._deadline = dos.clock.now + .04
    dos.execution_latency = .05
    with pytest.raises(TimeoutError):
        dos.session.run(guest_ms=2, timeout_ms=1000)
    assert dos.vm.closed and len(dos.executions) == 1
    assert dos.executions[0][-1] == pytest.approx(100.04)
    assert dos.session._deadline == pytest.approx(100.04)


@pytest.mark.parametrize('conflict', ['pending-hook', 'pending-tracker', 'tracker'])
def test_timer_cannot_be_consumed_by_an_internal_step(dos, conflict):
    s = dos.session
    if conflict == 'pending-hook':
        s._qemu_hook_pending = 'earlier'
        s._qemu_hooks = {'first': dict(hook='earlier')}
    elif conflict == 'pending-tracker':
        s._automatic_internal_pending = {'status':'pending'}
    else:
        s._automatic_runtime_tracker = SimpleNamespace(internal_breakpoints={'owned'})
    with pytest.raises(ValueError, match='internal step'):
        validate_script(script(guest_ms=3, stop_on_hook=True), session=s)
    with pytest.raises(ValueError, match='internal step'):
        s.run(guest_ms=3, stop_on_hook=True)
    with pytest.raises(ValueError, match='internal step'):
        s._clock_advance_with_hooks(3_000_000)
    assert not dos.wire.calls and not dos.executions and not dos.vm.closed


@pytest.mark.parametrize('timeout', [None, 600001, True])
def test_resolved_timeout_is_checked_before_the_script_clamp(dos, timeout):
    from fdisbull.debug_script import execute_script
    s = dos.session
    s._artifact = lambda *args: {'artifact': 'record'}
    steps = [dict(op='run', guest_ms=1, timeout_ms='$timeout')]
    report = execute_script(s, dict(format='fdisbull-script-1', backend='qemu-dos', steps=steps),
                            bindings={'timeout': timeout})
    assert not report['ok'] and not report['completed_steps']
    assert not dos.wire.calls and not dos.executions and not dos.vm.closed


@pytest.mark.parametrize('stage', ['observe', 'arm'])
def test_changed_clock_owner_never_dispatches_on_a_replacement(dos, stage):
    s = dos.session
    replacement = SimpleNamespace(closed=False)
    def replace(receipt):
        s.vm = replacement
        return receipt

    if stage == 'observe':
        observe = s.clock_observe
        s.clock_observe = lambda: replace(observe())
    else:
        dos.wire.change_arm = replace
    s._execute = lambda *args: pytest.fail('continued after ownership changed')
    with pytest.raises(DebuggerError, match='owner'):
        s.run(guest_ms=2)
    commands = [name for name, _ in dos.wire.calls]
    assert commands.count('x-fdisbull-arm-clock-budget') == int(stage == 'arm')
    assert not dos.executions and not replacement.closed
    if stage == 'arm':
        assert dos.vm.closed


def test_machine_contract_is_unchanged_and_none_has_no_timer(dos, monkeypatch):
    with pytest.raises(TypeError):
        dos.context.run(guest_ms=1)
    calls = []
    def ordinary(self, **kw):
        calls.append(kw)
        return 'unbudgeted'
    monkeypatch.setattr(MachineContext, 'run', ordinary)
    assert dos.session.run(guest_ms=None, timeout_ms=40, stop_on_hook=True) == 'unbudgeted'
    assert calls == [dict(timeout_ms=40, stop_on_hook=True)] and not dos.wire.calls
