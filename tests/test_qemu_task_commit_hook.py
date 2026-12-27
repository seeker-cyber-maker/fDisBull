"""Host checks for a trap between FDBTASK1 publication and private-view commit."""
import pytest

from fdisbull.cli import respond
from fdisbull.debugger import DebugWorkspace
from fdisbull.dosbox_rpc import DebuggerError
from fdisbull.qemu_dos_task_views import COMMANDS, QemuDOSTaskViewMixin
from fdisbull.qemu_dos_tasks import COMMAND, QemuDOSTaskMixin
from test_qemu_dos_task_views import _Qmp, _binding
from test_qemu_dos_tasks import _receipt
from test_qemu_hooks import Harness, _stop


class Monitor(_Qmp):
    def __init__(self):
        super().__init__()
        self.anchor = _binding()
        self.sequence = self.committed = 2
        self.after_status = None

    def call(self, method, arguments=None, **kwargs):
        if method == COMMAND:
            assert arguments == {'anchor-address': self.anchor['anchor_address']}
            receipt = _receipt(sequence=self.sequence, cookie=self.anchor['cookie'],
                               incarnation=self.anchor['incarnation'], generation=self.sequence)
            receipt['anchor-hex'] = (receipt['anchor-hex'][:16] + self.anchor['monitor_uuid']
                                     + receipt['anchor-hex'][48:])
            return receipt
        raw = super().call(method, arguments, **kwargs)
        raw['sequence'] = self.committed
        if self.after_status:
            self.after_status(raw)
        return raw

    def publish(self, binding):
        self.anchor = binding
        self.sequence += 2

    def commit(self):
        self.committed = self.sequence
        self.selected = tuple(self.anchor[k] for k in ('monitor_uuid', 'cookie', 'incarnation'))


class Session(QemuDOSTaskMixin, QemuDOSTaskViewMixin, Harness):
    def __init__(self):
        super().__init__()
        self.vm.qmp = Monitor()
        self.vm.qmp_commands = COMMANDS | {COMMAND}
        self.vm.machine_configuration = {'memory_mib': 16}
        self._dos_task_binding = _binding()
        self._dos_task_monitor = dict(anchor_address=0x5000, monitor_uuid='11' * 16,
                                      process_nonce='22' * 16, native_epoch=1)
        self._dos_task_views = {}
        self.metadata = {'backend': 'qemu-dos'}
        self.a = self.dos_task_register(cookie=1, incarnation=1)
        self.b = self.dos_task_register(cookie=2, incarnation=1)

    def _stopped(self):
        pass

    def trap(self, *, space='linear', access='x', binding=None):
        return self.hook(0x1000, task=(binding or self.a)['task_id'], space=space, access=access,
                         actions=[dict(op='registers', registers={'eax': {'expected': 0, 'value': 9}})])


@pytest.mark.parametrize('space,access', [('linear','x'), ('linear','w'), ('source','x')])
@pytest.mark.parametrize('announce', ['incoming', 'same-lifetime', 'recreated', 'unregistered'])
def test_no_action_or_consumption_until_announcement_committed(space, access, announce):
    s = Session()
    trap = s.trap(space=space, access=access)
    peer = s.vm.qmp
    if announce == 'incoming':
        peer.publish(s.b)
        peer.commit()
        assert s.dos_task_observe()['task_id'] == s.b['task_id']
    incoming = {'recreated': dict(s.a, incarnation=3), 'unregistered': _binding(8)}.get(announce, s.a)
    peer.publish(incoming)
    original = _stop('breakpoint' if access == 'x' else 'watchpoint', trap['breakpoint_id'])
    s.queue = [original]
    stop = s._run_with_hooks(timeout_ms=1000, stop_on_hook=False)
    assert stop['outcome'] == 'task-switch' and stop['hook_hits'] == []
    assert stop['session']['stop_reason']['breakpoint_ids'] == [trap['breakpoint_id']]
    task = stop['task']
    assert task['selection_committed'] is False and task['matches_binding'] is False
    assert task['task_id'] is task['task_identity'] is None
    assert 'cookie' not in task and 'incarnation' not in task
    assert task['native_sequence'] == peer.committed < task['scheduler_generation']
    assert task['native_selected_task_id'] == (s.b if announce == 'incoming' else s.a)['task_id']
    if announce == 'recreated':
        assert task['announced_task_id'] != s.a['task_id']
    assert s.calls == [('execute', 'c')]
    assert s.hooks()['hooks'] == [trap] and not s.closed
    with pytest.raises(ValueError, match='not committed|differs'):
        s.trap()
    assert not any(name == 'hook-hit' for name, _ in s.events)


def test_public_task_observe_withholds_identity_until_native_commit(tmp_path):
    s = Session()
    s.project.path = tmp_path / 'fixture.fdb'
    workspace = DebugWorkspace()
    workspace.sessions[s.run_id] = s

    def observe():
        result = respond(dict(method='debug-dos-task-observe', params={'run':s.run_id}),
                         default_project=str(s.project.path), debugger=workspace)
        assert result['ok'], result
        return result['result']

    try:
        assert observe()['selection_committed']
        s.vm.qmp.publish(s.b)
        current = observe()
        assert current['task_id'] is None and current['announced_task_id'] == s.b['task_id']
        assert current['native_selected_task_id'] == s.a['task_id']
        s.vm.qmp.commit()
        committed = observe()
        assert committed['task_id'] == s.b['task_id'] and committed['selection_committed']
        assert not committed['matches_binding'] and s._dos_task_binding == s.a
    finally:
        workspace.sessions.clear()


def test_resume_steps_once_then_dispatches_only_the_committed_sibling():
    s = Session()
    a = s.trap()
    peer = s.vm.qmp
    peer.publish(s.b)
    peer.commit()
    b = s.trap(binding=s.b)
    peer.publish(s.a)
    assert a['breakpoint_id'] == b['breakpoint_id']
    s.queue = [_stop('breakpoint', a['breakpoint_id'])]
    stop = s._run_with_hooks(timeout_ms=1000, stop_on_hook=True)
    assert stop['outcome'] == 'task-switch' and not stop['hook_hits']
    assert len(s.hooks()['hooks']) == 2

    execute = s._execute
    def step(command, timeout):
        if command == 's':
            peer.commit()
        return execute(command, timeout)
    s._execute = step
    s.queue = [_stop('step'), _stop('breakpoint', 'bp-2')]
    result = s._run_with_hooks(timeout_ms=1000, stop_on_hook=True)
    assert result['outcome'] == 'hook' and len(result['hook_hits']) == 1
    evidence = result['hook_hits'][0]
    assert evidence['hook'] == a['hook'] and evidence['hit'] == 1
    assert evidence['task']['selection_committed'] and evidence['task']['task_id'] == s.a['task_id']
    assert [op for op in s.calls if op[0] == 'execute'] == [('execute','c'), ('execute','s'), ('execute','c')]
    assert len([op for op in s.calls if op[0] == 'registers']) == 1
    assert [(row['hook'], row['hits']) for row in s.hooks()['hooks']] == [(b['hook'], 0)]


@pytest.mark.parametrize('fault', ['epoch','retired','changed-anchor','bool-identity','uncommitted'])
def test_untrusted_native_selection_closes_before_hook_action(fault):
    s = Session()
    trap = s.trap()
    def change(raw):
        if fault == 'epoch':
            raw['epoch'] += 1
        elif fault == 'retired':
            raw['tasks'][0]['retired'] = True
        elif fault == 'changed-anchor':
            s.vm.qmp.publish(s.b)
        elif fault == 'bool-identity':
            raw['cookie'] = True
        else:
            raw['pending'] = True
    s.vm.qmp.after_status = change
    result = _stop('breakpoint', trap['breakpoint_id'])
    with pytest.raises(DebuggerError) as error:
        s._dispatch_qemu_hook(result)
    assert error.value.result is result and s.closed and not s.calls
    assert not any(name == 'hook-hit' for name, _ in s.events)


def test_matching_sequence_does_not_authorize_a_different_selected_task():
    s = Session()
    trap = s.trap()
    peer = s.vm.qmp
    peer.publish(s.b)
    peer.commit()
    peer.publish(s.a)
    peer.committed = peer.sequence
    stop = s._dispatch_qemu_hook(_stop('breakpoint', trap['breakpoint_id']))
    task = stop['task']
    assert stop['task_switch'] and task['selection_committed'] is False
    assert task['native_sequence'] == task['scheduler_generation']
    assert task['announced_task_id'] == s.a['task_id']
    assert task['native_selected_task_id'] == s.b['task_id']
    assert s.hooks()['hooks'] == [trap] and not s.calls


@pytest.mark.parametrize('b_first', [False, True])
@pytest.mark.parametrize('bound_to_b', [False, True])
@pytest.mark.parametrize('access', ['x', 'w'])
def test_shared_hit_matches_session_binding_and_persisted_stop(b_first, bound_to_b, access):
    from copy import deepcopy
    s = Session()
    events = []
    s._event = lambda operation, payload: events.append((operation, deepcopy(payload)))
    for binding in ((s.b, s.a) if b_first else (s.a, s.b)):
        s.vm.qmp.publish(binding)
        s.vm.qmp.commit()
        trap = s.trap(binding=binding, access=access)
        if binding == s.b:
            b = trap
    s.vm.qmp.publish(s.b)
    s.vm.qmp.commit()
    s._dos_task_binding = s.b if bound_to_b else s.a
    before = s.dos_task_observe()
    assert before['matches_binding'] is bound_to_b
    outcome = 'breakpoint' if access == 'x' else 'watchpoint'
    s.queue = [_stop(outcome, b['breakpoint_id'])]
    result = s._run_with_hooks(timeout_ms=1000, stop_on_hook=True)
    assert result['outcome'] == 'hook'
    hit, = result['hook_hits']
    assert hit['hook'] == b['hook'] and hit['task'] == before
    assert hit['breakpoint_id'] == b['breakpoint_id']
    assert hit['task']['selection_committed'] and hit['task']['task_id'] == s.b['task_id']
    assert s.dos_task_observe() == before
    assert [payload for name, payload in events if name == 'hook-hit'] == [hit]


def test_failed_hook_also_persists_the_pre_action_selection():
    from copy import deepcopy
    s = Session()
    trap = s.trap()
    before = s.dos_task_observe()
    events = []
    s._event = lambda operation, payload: events.append((operation, deepcopy(payload)))
    def refuse(_):
        raise ValueError('register guard refused')
    s.write_registers = refuse
    with pytest.raises(ValueError, match='register guard refused'):
        s._dispatch_qemu_hook(_stop('breakpoint', trap['breakpoint_id']))
    assert s.closed
    (name, payload), = events
    assert name == 'hook-failed' and payload['task'] == before
    assert payload['breakpoint_id'] == trap['breakpoint_id']
    assert payload['actions'] == []


def test_observation_uses_scheduler_adoption_before_action_binding(monkeypatch):
    s = Session()
    s.trap()
    s.vm.qmp.publish(s.b)
    s.vm.qmp.commit()
    b = s.trap(binding=s.b)
    s._dos_scheduler = {'enabled':True}
    def adopt_b(session, *, adopt):
        assert adopt and session._dos_task_binding == s.a
        session._dos_task_binding = s.b
    monkeypatch.setattr('fdisbull.qemu_dos_scheduler._status', adopt_b)
    hit = s._dispatch_qemu_hook(_stop('breakpoint', b['breakpoint_id']))
    assert hit['task']['matches_binding'] and hit['task'] == s.dos_task_observe()
    assert s._dos_task_binding == s.b


def test_dormant_hook_cannot_supply_a_missing_session_binding():
    s = Session()
    trap = s.trap()
    s._dos_task_binding = None
    with pytest.raises(ValueError, match='lacks a live DOS task binding'):
        s._dispatch_qemu_hook(_stop('breakpoint', trap['breakpoint_id']))
    assert s.closed and not s.calls
