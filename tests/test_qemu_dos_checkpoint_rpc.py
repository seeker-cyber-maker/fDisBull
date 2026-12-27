"""Local project-only state calls share the existing checkpoint byte guard."""
from copy import copy, deepcopy
import hashlib
import time
from types import SimpleNamespace

import pytest

from fdisbull import qemu_dos_checkpoint as checkpoint
from fdisbull.dosbox_rpc import DebuggerError
from fdisbull.qemu_session_revision import SessionRevision
from test_qemu_dos_async_resume import owned


@pytest.fixture
def ready(owned):
    owned.vm.qmp_commands = {checkpoint.COMMAND}
    owned.session.capabilities['save_states'] = True
    return owned


def _store(s, *, fmt=checkpoint.FORMAT, kind='state'):
    return s._artifact('one.qcow2', kind, b'host checkpoint fixture', dict(format=fmt))


@pytest.mark.parametrize(('method', 'params'), [
    ('state.save', {'name': '../state'}), ('state.save', {'path': '/tmp/native.sav'}),
    ('state.save', {'name': None}), ('state.save', {'name': []}),
    ('state.save', {'name': 'x\0y'}), ('state.save', {'max_bytes': 0}),
    ('state.save', {'max_bytes': False}), ('state.save', {'max_bytes': checkpoint.MAX_STATE+1}),
    ('state.save', {'timeout_ms': False}), ('state.load', {'path': 'abc.sav'}),
    ('state.load', {'artifact': '1'*32, 'frame_keys': []}),
    ('state.load', {'artifact': '0'*32, 'timeout_ms': 600001}),
    ('state.load', {'artifact': '0'*32, 'sha256': 'A'*64}),
    ('state.load', {'artifact': '0'*32, 'sha256': None}),
    ('state.load', {'artifact': '0'*32, 'sha256': '1'*63}),
    *[('state.load', dict(artifact=a)) for a in ('a', 'A'*32, '1'*33, '../abc', True, None, [])],
])
def test_malformed_checkpoint_call_never_touches_machine(ready, method, params):
    s = ready.session
    with pytest.raises(ValueError):
        s.call(method, dict(params, session_id=s.session_id))
    assert not ready.peer.commands and not ready.peer.requests and not ready.closed


@pytest.mark.parametrize('method', ['state.save', 'state.load'])
@pytest.mark.parametrize('condition', ['missing-id', 'stale-id', 'pending', 'closed', 'expired',
                                       'no-tool', 'no-command', 'v86', 'machine-only', 'transaction'])
def test_unavailable_or_foreign_session_refuses_before_checkpoint(ready, method, condition, monkeypatch):
    s = ready.session
    params = dict(session_id=s.session_id)
    if method == 'state.load':
        params['artifact'] = _store(s)['artifact']
    if condition == 'missing-id':
        del params['session_id']
    elif condition == 'stale-id':
        params['session_id'] = 'old'
    elif condition == 'pending':
        assert s.resume()['state'] == 'running'
    elif condition == 'closed':
        s.closed = True
    elif condition == 'expired':
        s._rpc_deadline = time.monotonic() - 1
    elif condition == 'no-tool':
        s.capabilities['save_states'] = False
    elif condition == 'no-command':
        ready.vm.qmp_commands.clear()
    elif condition == 'v86':
        s._process['v86_context'] = {'mode': 'v86'}
    elif condition == 'machine-only':
        s._owned_machine_restored = True
    elif condition == 'transaction':
        s.project.db.execute('BEGIN')
    if condition in ('no-tool', 'no-command', 'v86', 'machine-only'):
        assert not s.call('agent.capabilities')['checkpoints']['methods']

    def unexpected(*args, **kwargs):
        pytest.fail('No checkpoint may be attempted')

    monkeypatch.setattr(s, 'save_state', unexpected)
    monkeypatch.setattr(checkpoint, 'load_process_state_data', unexpected)
    try:
        with pytest.raises((ValueError, TimeoutError)):
            s.call(method, params)
    finally:
        if condition == 'transaction':
            s.project.db.rollback()
    assert not ready.closed


@pytest.mark.parametrize(('fmt', 'kind'), [
    ('dosbox-x-native', 'state'), ('fdisbull-qemu-dos-le-checkpoint-1', 'le-source-state'),
    ('fdisbull-qemu-owned-machine-qcow2-v1', 'machine-state'), (checkpoint.WORKSPACE_FORMAT, 'state'),
    (checkpoint.FORMAT, 'screenshot'), ('unknown', 'state'),
])
def test_project_only_refuses_other_checkpoint_classes_before_native_io(ready, fmt, kind):
    s = ready.session
    item = _store(s, fmt=fmt, kind=kind)
    with pytest.raises(ValueError, match='full QEMU'):
        s.call('state.load', dict(session_id=s.session_id, artifact=item['artifact']))
    assert not ready.peer.commands and not ready.closed


@pytest.mark.parametrize('metadata', ['null', '[]', '"wrong"', '14', '{'])
def test_malformed_project_metadata_refuses_before_native_io(ready, metadata):
    s = ready.session
    item = _store(s)
    with s.project.transaction(True):
        s.project.db.execute('UPDATE debug_artifacts SET metadata=? WHERE id=?', (metadata, item['artifact']))
    with pytest.raises(ValueError, match='full QEMU'):
        s.call('state.load', dict(session_id=s.session_id, artifact=item['artifact']))
    assert not ready.peer.commands and not ready.closed


def test_native_receipt_is_detached_from_state_save(ready, monkeypatch):
    s = ready.session
    item = _store(s)
    original = deepcopy(item)
    monkeypatch.setattr(s, 'save_state', lambda: item)
    saved = s.call('state.save', dict(session_id=s.session_id))
    assert saved['native_result'] == item
    saved['native_result']['metadata'].clear()
    assert item == original


@pytest.mark.parametrize('sync', [False, True])
def test_client_reports_selected_disk_read_mode(ready, monkeypatch, sync):
    from fdisbull.qemu_clock import machine_clock_configuration
    s = ready.session
    hint = {'disk_read_profile': 'sync-pio'} if sync else {}
    s.vm.machine_configuration.update(clock_profile=machine_clock_configuration('virtual', 1),
        boot_device='ide', disk='private-standalone-qcow2', firmware='explicit-directory', **hint)
    item = s._artifact('one.qcow2', 'state', b'host fixture', dict(format=checkpoint.FORMAT, **hint))
    monkeypatch.setattr(s, 'save_state', lambda: item)
    caps = s.call('agent.capabilities')['checkpoints']
    saved = s.call('state.save', dict(session_id=s.session_id))
    for source in (caps, saved, saved['native_result']['metadata']):
        assert ('disk_read_profile' in source) == sync
        assert source.get('disk_read_profile') == hint.get('disk_read_profile')


def test_full_checkpoint_is_required_in_the_selected_project_version(ready):
    s = ready.session
    item = _store(s)
    s.version = dict(s.version, id=-1)
    with pytest.raises(ValueError, match='full QEMU'):
        s.call('state.load', dict(session_id=s.session_id, artifact=item['artifact']))
    assert not ready.closed and not ready.peer.commands


def test_loader_rechecks_the_selected_digest_on_the_row_it_consumes(ready, monkeypatch):
    s = ready.session
    first = _store(s)
    replaced = []

    def replace(session):
        assert s is session
        data = b'a different payload with a consistent new stored digest'
        with session.project.transaction(True):
            session.project.db.execute('UPDATE debug_artifacts SET data=?,sha256=? WHERE id=?',
                (data, hashlib.sha256(data).hexdigest(), first['artifact']))
        replaced.append(first['artifact'])

    monkeypatch.setattr(checkpoint, '_preflight', replace)
    monkeypatch.setattr(checkpoint, '_serial_idle', lambda *a, **kw: None)
    monkeypatch.setattr(checkpoint, '_unarchive', lambda _: pytest.fail('Changed data may not be restored'))
    with pytest.raises(ValueError, match='differs from the requested SHA-256'):
        s.call('state.load', dict(session_id=s.session_id, artifact=first['artifact'], sha256=first['sha256']))
    assert replaced == [first['artifact']]
    assert s.vm is ready.vm and not ready.closed and not ready.peer.requests
    assert ready.vm.operation_deadline is None and s._deadline is None and s._rpc_deadline is None


@pytest.mark.parametrize('fault', ['hash', 'channel', 'deadline', 'version'])
def test_persisted_save_receipt_survives_uncertain_publication_without_retry(ready, fault, monkeypatch):
    s = ready.session
    stored = []

    def save(**args):
        item = _store(s)
        stored.append(item['artifact'])
        if fault == 'hash':
            item['sha256'] = '0'*64
        elif fault == 'channel':
            ready.peer.socket = object()
        elif fault == 'version':
            s.version = dict(s.version, id=-1)
        else:
            s._rpc_deadline = time.monotonic() - 1
        return item

    monkeypatch.setattr(s, 'save_state', save)
    with pytest.raises((DebuggerError, TimeoutError)) as issue:
        s.call('state.save', dict(session_id=s.session_id))
    assert [issue.value.result['artifact']] == stored and ready.closed == [True]
    assert s.project.db.execute('SELECT count(*) FROM debug_artifacts').fetchone()[0] == 1


@pytest.mark.parametrize('fault', [
    'version', 'digest', 'controls-epoch', 'process', 'origin', 'foreign-owner',
    'same-owner', 'foreign-lock', 'stale-session', 'stale-epoch', 'unconfirmed-stop',
    'prior-process-live', 'poll-error', 'close-error',
])
def test_uncertain_restore_keeps_the_receipt_and_closes_only_its_own_destination(ready, fault, monkeypatch):
    s = ready.session
    saved = _store(s)
    old = s.vm
    new = copy(old)
    new.process = SimpleNamespace(poll=lambda: None)
    new.session_revision = old.session_revision if fault == 'stale-session' else SessionRevision()
    new._checkpoint_restored_stopped = fault not in ('unconfirmed-stop', 'close-error')
    new.context = object() if fault == 'foreign-owner' else s
    if fault == 'foreign-lock':
        new.lock = object()
    s._checkpoint_epoch = 0
    closed, restored = [], []

    def load(session, *args, **kwargs):
        assert session is s and kwargs['expected_sha256'] == saved['sha256']
        def poll():
            if fault == 'poll-error':
                raise OSError('cannot confirm previous exit')
            return None if fault == 'prior-process-live' else 0

        old.process.poll = poll
        s.vm = s.rpc = old if fault == 'same-owner' else new
        s._checkpoint_epoch += 1
        if fault != 'stale-epoch':
            s._runtime_epoch = s._process['capture_epoch'] = 'restored'
        if fault == 'version':
            s.version = dict(s.version, id=-1)
        result = dict(artifact=saved['artifact'], sha256='0'*64 if fault == 'digest' else saved['sha256'],
                      source_binding_restored=True, host_files_restored=False, capture_epoch='restored',
                      checkpoint_epoch=0 if fault == 'controls-epoch' else 1,
                      origin_run='unknown' if fault == 'origin' else s.run_id,
                      process={} if fault == 'process' else deepcopy(s._process))
        restored.append(result)
        return result

    def close():
        closed.append(s.vm)
        if fault == 'close-error':
            raise OSError('cannot complete cleanup')

    monkeypatch.setattr(s, 'close', close)
    monkeypatch.setattr(checkpoint, 'load_process_state_data', load)
    with pytest.raises(OSError if fault == 'poll-error' else DebuggerError) as failure:
        s.call('state.load', dict(session_id=s.session_id, artifact=saved['artifact']))
    assert restored == [failure.value.result]
    if fault in ('foreign-owner', 'foreign-lock', 'same-owner'):
        assert not closed
    else:
        assert len(closed) == 1 and closed[0] is new
    if fault == 'close-error':
        assert failure.value.machine_cleanup_error == 'OSError'
    assert not s._execution_rpc_busy and s._rpc_deadline is None
