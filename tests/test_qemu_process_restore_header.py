"""Project-backed admission for DOS entry, full and reconstructed QEMU restores."""
from contextlib import contextmanager
import hashlib
import json
import sqlite3

import pytest

from fdisbull import frame_state_codec, qemu_dos_checkpoint as checkpoint
from fdisbull import qemu_dos_process
from fdisbull.qemu_image import ProducerMismatch
from fdisbull.target_storage import reference
from test_qemu_dos_checkpoint_rpc import owned, ready


_ENTRY = 'fdisbull-qemu-dos-entry-qcow2-v1'
_DATA = b'authored checkpoint' + bytes(4096)


def _sha(data):
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def restore(ready, monkeypatch):
    s = ready.session
    s.vm.inputs = dict(qemu_image=dict(sha256='b' * 64, version='host fixture'))
    s.guest_profile = dict(profile='dos')
    s._checkpoint_source = s.project.path.parent / 'SMALL.COM'
    s._checkpoint_launch = {}
    monkeypatch.setattr(s, '_process_checkpoint_preflight', lambda **kw: None)
    monkeypatch.setattr(checkpoint, '_preflight', lambda _: None)
    monkeypatch.setattr(checkpoint, '_serial_idle', lambda _: None)
    monkeypatch.setattr(checkpoint, '_unarchive', lambda data: pytest.fail('decoder reached'))
    monkeypatch.setattr(qemu_dos_process, 'QemuMachine', lambda **kw: pytest.fail('entry VM reached'))
    yield s
    assert s.vm is ready.vm and not s.closed and not ready.closed
    assert s._deadline is None and s.vm.operation_deadline is None


def _metadata(s, route):
    common = dict(source_sha256=s.metadata['source_sha256'], version_sha256=s.metadata['version_sha256'])
    if route == 'entry':
        return dict(common, format=_ENTRY, run=s.run_id, guest_profile=s.guest_profile,
                    runtime_inputs=s.vm.inputs, machine_configuration=s.vm.machine_configuration,
                    ready_sha256=_sha(s._ready_bytes), helper_sha256=_sha(s._helper),
                    nonce_sha256=_sha(s._nonce), vectors_sha256=_sha(s._vectors_before))
    return dict(common, format=checkpoint.checkpoint_format(s), origin_run=s.run_id)


def _store(s, route, metadata, *, kind=None, run=None):
    data = _DATA
    if route == 'delta':
        delta = frame_state_codec.encode(bytes(len(data)), data, base_point='parent', depth=1)
        data = delta['payload']
        metadata = dict(format=checkpoint.FRAME_STATE_DELTA_REF_FORMAT, history_id='history',
                        node_id='node', full_metadata=metadata,
                        descriptor=frame_state_codec.descriptor(delta))
        kind = kind or 'qemu-frame-state-delta'
    return s.project._debug_artifact(run or s.run_id, 'saved.bin', kind or 'state', data, metadata)


def _load(s, route, item, metadata, *, data=_DATA, expected=None):
    source = item['artifact']
    if route in ('entry', 'full'):
        return s.load_state(source)
    if route == 'rpc':
        return s.call('state.load', dict(session_id=s.session_id, artifact=source,
                                         sha256=expected or item['sha256']))
    if route == 'direct':
        data = metadata = None
    return checkpoint.load_process_state_data(s, data, metadata, source_id=source,
                                              expected_sha256=expected)


@contextmanager
def _deny_disk(s):
    db = s.project.db
    before = db.total_changes

    def authorize(op, table, column, *unused):
        if op == sqlite3.SQLITE_READ and table == 'debug_artifacts' and column == 'data':
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    db.set_authorizer(authorize)
    try:
        yield
    finally:
        db.set_authorizer(None)
    assert db.total_changes == before


@pytest.mark.parametrize('route,fault', [
    ('entry', 'format'), ('entry', 'source_sha256'), ('entry', 'version_sha256'),
    ('entry', 'local_source'), ('entry', 'invalid_sha'), ('entry', 'malformed_metadata'),
    ('entry', 'kind'), ('entry', 'project'), ('entry', 'run'), ('entry', 'nonce_sha256'),
    ('full', 'source_sha256'), ('full', 'version_sha256'), ('full', 'kind'),
    ('full', 'project'), ('full', 'workspace'), ('full', 'format'),
    ('full', 'invalid_sha'), ('full', 'malformed_metadata'), ('full', 'invalid_format'),
    ('direct', 'digest'), ('direct', 'format'), ('rpc', 'digest'), ('rpc', 'source_sha256'),
    ('prepared', 'different_data'), ('prepared', 'different_metadata'),
    ('delta', 'kind'), ('delta', 'format'), ('delta', 'different_metadata'),
    ('delta', 'different_data'), ('delta', 'source_sha256'), ('delta', 'digest'),
    ('delta', 'payload_sha256'),
])
def test_unrelated_checkpoint_never_selects_the_disk(restore, route, fault):
    s = restore
    metadata = _metadata(s, route)
    kind = 'machine-state' if fault == 'kind' else None
    run = None
    kwargs = {}
    if fault == 'format':
        metadata['format'] = 'fdisbull-qemu-raw-qcow2-v1'
    elif fault == 'invalid_format':
        metadata['format'] = []
    elif fault == 'local_source':
        s._checkpoint_source = s.project.path.parent / 'CHANGED.COM'
        s._checkpoint_source.write_bytes(b'changed')
    elif fault == 'workspace':
        metadata['format'] = checkpoint.WORKSPACE_FORMAT
    elif fault in ('source_sha256', 'version_sha256', 'nonce_sha256'):
        metadata[fault] = '0' * 64
    elif fault == 'run':
        run = metadata['run'] = 'other'
        with s.project.transaction(True):
            s.project.db.execute('INSERT INTO debug_runs VALUES (?,?,?,?,?,?)',
                                 (run, s.version['id'], 'authored', None, 'stopped', '{}'))
    elif fault == 'digest':
        kwargs['expected'] = '0' * 64
    elif fault == 'different_data':
        kwargs['data'] = b'changed bytes'
    item = _store(s, route, metadata, kind=kind, run=run)
    if fault in ('invalid_sha', 'malformed_metadata', 'payload_sha256'):
        digest = 'invalid' if fault == 'invalid_sha' else item['sha256']
        if fault == 'payload_sha256':
            item['metadata']['descriptor']['payload_sha256'] = '0' * 64
        raw = '[]' if fault == 'malformed_metadata' else json.dumps(item['metadata'])
        with s.project.transaction(True):
            s.project.db.execute('UPDATE debug_artifacts SET sha256=?, metadata=? WHERE id=?',
                                 (digest, raw, item['artifact']))
    if fault == 'project':
        s.version = dict(s.version, id=-1)
    elif fault == 'different_metadata':
        metadata = dict(metadata, altered=True)
    message = {
        'digest': 'requested SHA-256', 'malformed_metadata': 'Invalid process checkpoint source metadata',
        'invalid_sha': 'hash mismatch', 'local_source': 'source identity changed',
        'payload_sha256': 'delta payload or descriptor hash mismatch',
        'project': 'version', 'run': 'this live session',
        'different_data': 'payload differs|bytes differ',
        'different_metadata': 'payload differs|wrapper differs',
        'kind': 'this live session|full state',
    }.get(fault, 'identity')
    with _deny_disk(s), pytest.raises(ValueError, match=message):
        _load(s, route, item, metadata, **kwargs)


@pytest.mark.parametrize('route', ['entry', 'full', 'rpc', 'prepared', 'delta'])
def test_damaged_stored_bytes_never_reach_restore(restore, route):
    s = restore
    metadata = _metadata(s, route)
    item = _store(s, route, metadata)
    with s.project.transaction(True):
        s.project.db.execute('UPDATE debug_artifacts SET data=? WHERE id=?',
                             (b'changed on disk', item['artifact']))
    with pytest.raises(ValueError, match='hash mismatch'):
        _load(s, route, item, metadata)


@contextmanager
def _disk_trace(s, monkeypatch):
    db = s.project.db
    get = db.store.get
    reads, sql = [], []

    def observe(value):
        ref = reference(value)
        if ref and ref['encoding'] == 'bytes':
            reads.append(ref['sha256'])
        return get(value)

    monkeypatch.setattr(db.store, 'get', observe)
    db.set_trace_callback(sql.append)
    try:
        yield reads, sql
    finally:
        db.set_trace_callback(None)


@pytest.mark.parametrize('route', ['entry', 'full', 'rpc', 'prepared', 'delta', 'workspace'])
@pytest.mark.parametrize('external_metadata', [False, True])
def test_valid_header_reads_exactly_one_external_disk(restore, route, external_metadata, monkeypatch):
    s = restore
    if route == 'workspace':
        s._dos_workspace_enabled = True
        route = 'full'
    metadata = _metadata(s, route)
    if external_metadata:
        metadata['guard'] = {'expected_hex': '0001'}
    run = s.run_id
    if route == 'entry':
        # Normalizing the guest's QPI observation must leave the raw header intact.
        manager = dict(configured='qemm', observed='present', report_complete=True)
        metadata['guest_profile'] = dict(memory_manager=manager)
        s.guest_profile = dict(memory_manager=dict(manager, observed='unknown'))
    elif route == 'delta':
        metadata['origin_run'] = 'previous-session'
    elif route in ('full', 'rpc'):
        run = metadata['origin_run'] = 'previous-session'
        with s.project.transaction(True):
            s.project.db.execute('INSERT INTO debug_runs VALUES (?,?,?,?,?,?)',
                                 (run, s.version['id'], 'authored', None, 'stopped', '{}'))
    item = _store(s, route, metadata, run=run)

    def decode(data):
        assert data == _DATA
        raise ProducerMismatch('reached validated bytes')

    def entry(**kwargs):
        decode(kwargs['_checkpoint_image'].read_bytes())

    monkeypatch.setattr(checkpoint, '_unarchive', decode)
    monkeypatch.setattr(qemu_dos_process, 'QemuMachine', entry)
    with _disk_trace(s, monkeypatch) as (reads, statements):
        with pytest.raises(ProducerMismatch, match='reached validated bytes'):
            _load(s, route, item, metadata)
    assert reads == [item['sha256']]
    selected = [sql for sql in statements if 'FROM debug_artifacts' in sql]
    assert len(selected) == (3 if route == 'rpc' else 2)
    assert 'a.data' in selected[-1]
    assert not any('a.data' in sql or 'a.*' in sql for sql in selected[:-1])


@pytest.mark.parametrize('field', ['run', 'version', 'metadata', 'kind', 'sha256'])
def test_header_predicate_refuses_replacement_before_object_resolution(restore, field, monkeypatch):
    s = restore
    db = s.project.db
    metadata = _metadata(s, 'full')
    item = _store(s, 'full', metadata)
    if field == 'version':
        version = s.project.patch(s.project.regions(1)[0].start, '91')['version']
        change = ('UPDATE debug_runs SET version=? WHERE id=?', (version, s.run_id))
    else:
        with s.project.transaction(True):
            db.execute('INSERT INTO debug_runs VALUES (?,?,?,?,?,?)',
                       ('another', s.version['id'], 'authored', None, 'stopped', '{}'))
        # A new serialization of the same metadata also changes the admitted row.
        value = dict(run='another', metadata=json.dumps(metadata, indent=2),
                     kind='machine-state', sha256='0' * 64)[field]
        change = (f'UPDATE debug_artifacts SET {field}=? WHERE id=?', (value, item['artifact']))

    execute = db.execute
    changed = []

    def replace(sql, parameters=()):
        if sql.startswith('SELECT a.data FROM debug_artifacts'):
            with s.project.transaction(True):
                execute(*change)
            changed.append(field)
        return execute(sql, parameters)

    monkeypatch.setattr(db, 'execute', replace)
    with _disk_trace(s, monkeypatch) as (reads, statements):
        with pytest.raises(ValueError, match='checkpoint changed'):
            _load(s, 'full', item, metadata)
    assert changed == [field] and not reads
    assert sum('SELECT a.data FROM debug_artifacts' in sql for sql in statements) == 1


@pytest.mark.parametrize('route', ['entry', 'full', 'rpc'])
def test_original_header_survives_owner_preflight(restore, route, monkeypatch):
    s = restore
    metadata = _metadata(s, route)
    item = _store(s, route, metadata)

    def change(*args, **kwargs):
        with s.project.transaction(True):
            s.project.db.execute('UPDATE debug_artifacts SET metadata=? WHERE id=?',
                                 (json.dumps(dict(metadata, changed=True)), item['artifact']))

    if route == 'entry':
        monkeypatch.setattr(s, '_process_checkpoint_preflight', change)
    else:
        monkeypatch.setattr(checkpoint, '_preflight', change)
    with _disk_trace(s, monkeypatch) as (reads, _):
        with pytest.raises(ValueError, match='checkpoint changed'):
            _load(s, route, item, metadata)
    assert not reads
