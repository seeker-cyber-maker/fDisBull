"""One SCORE.COM request per guest, with independent sessions and cold restores."""
from hashlib import sha256
import struct
from types import SimpleNamespace

import pytest

from fdisbull.dos_block_services import MAGIC, REPLY, REQUEST, SIZE
from fdisbull.project import Project
from support.dos_block_fixture import choices, score_package
from support.dos_process_fixture import digest
from test_qemu_dos_block_services_native import _guest
from test_qemu_dos_le_checkpoint_native import _checkpoint_tool
from test_qemu_dos_process_native import launch_options, process_disk, process_runtime
from test_qemu_game_cli_native import _end, _server


TEXT = 'Café 35'.encode('cp437')
WAITING = bytes(REPLY.size)
COMMITTED = REPLY.pack(2, 35, len(TEXT), TEXT)
CANCELLED = REPLY.pack(3, 0, 0, b'')


@pytest.fixture
def score(tmp_path, process_runtime, process_disk, record_property):
    binary, code, labels = _guest(tmp_path, process_runtime)
    database = tmp_path / 'score.fdb'
    with Project.create(database, binary, image='com') as project:
        revision = project.store_uil_package('score', score_package(('Café ', '35')))['id']
    options = launch_options(process_runtime, process_disk, executable=str(process_runtime['executable']),
                             game_dir=str(tmp_path))
    record_property('source_sha256', digest(binary))
    record_property('package_sha256', revision.removeprefix('uil:'))
    record_property('boot_sha256', process_disk['prepared_sha256'])
    record_property('qemu_sha256', digest(process_runtime['executable']))
    yield SimpleNamespace(database=database, labels=labels, revision=revision, options=options)
    assert binary.read_bytes() == code
    assert digest(process_disk['image']) == process_disk['prepared_sha256']
    assert digest(process_runtime['boot_image']) == process_disk['source_sha256']


class ScoreRun:
    """Use the public JSON operations for one run of the same project."""

    def __init__(self, server, score, *, restore=None):
        self.invoke, self.request = server
        self.database, labels, self.revision = score.database, score.labels, score.revision
        self.run = self.invoke('debug-launch', **score.options)['run']
        first = self.service('status')['session_id']
        if restore is None:
            base = self.pc() - 0x100
            self.park(base + labels[0])
        else:
            old_run, old_sid, saved = restore
            assert self.run != old_run
            foreign = self.request('debug-block-service', project=str(self.database),
                                   run=old_run, action='status')
            assert not foreign['ok'] and 'Live run not owned' in foreign['error']['message']
            loaded = self.call('load-state', artifact=saved['artifact'])
            assert loaded['source_binding_restored'] and loaded['origin_run'] == old_run
            assert loaded['artifact'] == saved['artifact'] and loaded['sha256'] == saved['sha256']
            assert loaded['process']['capture_epoch'] == loaded['capture_epoch']
            base = int(self.call('registers')['registers']['cs'], 16) * 16
        self.ready, self.applied, self.data = [base + offset for offset in labels]
        self.header = REQUEST.pack(MAGIC, labels[0], 7, 1, 7, 5)
        status = self.service('status')
        self.sid = status['session_id']
        if restore is not None:
            assert self.sid not in (first, old_sid)
        assert status['state'] == 'unconfigured' and status['epoch'] is None
        assert status['last_sequence'] == 0 and status['last'] is None
        assert 'ticket' not in status and self.pc() == self.ready
        self.epoch = self.service('configure', session_id=self.sid, epoch=None,
                                  entries=choices(self.revision), mask=3)['epoch']

    def call(self, operation, **params):
        return self.invoke('debug-' + operation, run=self.run, **params)

    def service(self, action, **params):
        return self.call('block-service', action=action, **params)

    def reject(self, action, reason, **params):
        reply = self.request('debug-block-service', project=str(self.database), run=self.run,
                             action=action, **params)
        assert not reply['ok'] and reason in reply['error']['message'], reply

    def pc(self):
        return int(self.call('registers')['linear_pc'], 0)

    def memory(self, address, size):
        return bytes.fromhex(self.call('memory', address=hex(address), length=size, space='physical')['hex'])

    def park(self, address):
        point = self.call('breakpoint', address=hex(address))['breakpoint_id']
        result = self.call('run', timeout_ms=10000)
        assert result['outcome'] == 'breakpoint' and not result['timed_out']
        assert result['session']['stop_reason']['breakpoint_ids'] == [point]
        self.call('delete-breakpoint', breakpoint_id=point)
        assert self.pc() == address

    def stopped(self, reply):
        # The host may fill the reply. Only guest execution can apply it.
        assert self.pc() == self.ready
        assert self.memory(self.data - SIZE, SIZE) == self.header + reply
        assert self.memory(self.data, 10) == bytes(10)
        assert self.memory(0xb8000, 2 * len(TEXT))[::2] == b' ' * len(TEXT)

    def begin(self):
        row = self.service('begin', session_id=self.sid, epoch=self.epoch)
        assert row['state'] == 'pending_host' and row['prepared'] == []
        assert row['request']['sequence'] == 1 and row['request']['inputs'] == [7, 5]
        assert row['selected']['package'] == self.revision
        ids = row['remaining']
        assert len(ids) == len(set(ids)) == 2
        self.stopped(WAITING)
        return dict(session_id=self.sid, epoch=self.epoch, ticket=row['ticket']), ids

    def prepare_one(self, proof, event_id):
        notified = self.service('notify', event_id=event_id, **proof)
        assert not notified['duplicate'] and notified['notification'] == event_id
        joined = self.service('join', event_ids=[event_id], **proof)
        assert joined['joined'] and joined['missing'] == []
        return joined['remaining']

    def respond(self, proof, *, commit):
        reply = COMMITTED if commit else CANCELLED
        result = self.service('commit' if commit else 'cancel', **proof)
        assert result['state'] == ('committed' if commit else 'cancelled')
        assert result['score'] == (35 if commit else None)
        assert result['effect_owner'] == 'guest' and result['guest_consumed'] is None
        assert result['delivery'] == 'readback-verified' and result['ticket'] == proof['ticket']
        assert result['request']['sequence'] == 1 and result['epoch'] == self.epoch
        assert result['response_sha256'] == sha256(reply).hexdigest()
        self.stopped(reply)

    def save_and_close(self, name):
        saved = self.call('save-state', name=name)
        info = self.invoke('debug-state-info', artifact=saved['artifact'])
        assert info['sha256'] == saved['sha256']
        assert info['metadata']['format'] == 'fdisbull-qemu-dos-process-qcow2-v2'
        _end(self.invoke, self.run)
        return self.run, self.sid, saved

    def finish(self, *, committed):
        # The first reply is already in guest RAM. No second commit or input.
        for sequence in (1, 2, 3):
            if sequence > 1:
                self.park(self.ready)
                row = self.service('begin', session_id=self.sid, epoch=self.epoch)
                assert row['request']['sequence'] == sequence
                cancellation = self.service('cancel', session_id=self.sid, epoch=self.epoch,
                                            ticket=row['ticket'])
                assert cancellation['state'] == 'cancelled'
            self.park(self.applied)
            expected = (0, 1, sequence - 1, 35, len(TEXT)) if committed else (0, 0, sequence, 0, 0)
            assert struct.unpack('<5H', self.memory(self.data, 10)) == expected
            assert self.memory(0xb8000, 2 * len(TEXT))[::2] == (TEXT if committed else b' ' * len(TEXT))
        result = self.call('run', timeout_ms=10000)
        assert result['outcome'] == 'guest_exit' and result['process']['termination']['code'] == 37
        _end(self.invoke, self.run)


def _responses(project, run):
    events = project.debug_events(run, limit=1000)['events']
    assert len(events) < 1000
    return [(e['evidence']['request']['sequence'], e['evidence']['disposition'])
            for e in events if e['operation'] == 'dos-block-response']


def test_interleaved_score_requests_stay_with_their_own_guest(tmp_path, score, record_property):
    database = score.database
    with _server(database, tmp_path / 'two-guests.log', []) as server:
        a, b = ScoreRun(server, score), ScoreRun(server, score)
        left, x = a.begin()
        right, y = b.begin()
        assert a.run != b.run and all(left[k] != right[k] for k in left)
        assert set(x).isdisjoint(y)
        assert a.prepare_one(left, x[1]) == x[:1]
        assert b.prepare_one(right, y[0]) == y[1:]
        before = [guest.service('status') for guest in (a, b)]
        a.reject('cancel', 'session_id', **right)
        b.reject('cancel', 'selection epoch', **dict(right, epoch=left['epoch']))
        b.reject('commit', 'ticket', **dict(right, ticket=left['ticket']))
        a.reject('notify', 'notification', event_id=y[1], **left)
        b.reject('join', 'ticket', event_ids=[x[0]], **right)
        a.reject('commit', 'Join', **left)
        assert [guest.service('status') for guest in (a, b)] == before
        a.stopped(WAITING)
        b.stopped(WAITING)
        assert a.prepare_one(left, x[0]) == []
        a.respond(left, commit=True)
        assert b.service('status') == before[1]
        b.stopped(WAITING)
        b.respond(right, commit=False)
        a.stopped(COMMITTED)
        a.finish(committed=True)
        b.stopped(CANCELLED)
        b.finish(committed=False)
    with Project(database) as project:
        assert _responses(project, a.run) == [(1, 'uil'), (2, 'cancelled'), (3, 'cancelled')]
        assert _responses(project, b.run) == [(i, 'cancelled') for i in (1, 2, 3)]
    record_property('independent_score_runs', 2)


def test_score_restart_retires_partial_join_and_preserves_answer(tmp_path, score, record_property):
    database = score.database
    tool = _checkpoint_tool()
    score.options['qemu_checkpoint_tool'] = str(tool)
    record_property('qemu_img_sha256', digest(tool))
    with _server(database, tmp_path / 'pending.log', []) as server:
        a = ScoreRun(server, score)
        old, x = a.begin()
        assert a.prepare_one(old, x[0]) == x[1:]
        a.stopped(WAITING)
        pending = a.save_and_close('pending.qcow2')

    with _server(database, tmp_path / 'reissue.log', []) as server:
        b = ScoreRun(server, score, restore=pending)
        fresh, y = b.begin()
        assert all(old[k] != fresh[k] for k in old) and set(x).isdisjoint(y)
        b.reject('cancel', 'session_id', **old)
        b.reject('commit', 'ticket', **dict(fresh, ticket=old['ticket']))
        b.reject('notify', 'notification', event_id=x[0], **fresh)
        assert b.prepare_one(fresh, y[1]) == y[:1]
        b.reject('commit', 'Join', **fresh)
        b.stopped(WAITING)
        assert b.prepare_one(fresh, y[0]) == []
        b.respond(fresh, commit=True)
        answered = b.save_and_close('answered.qcow2')

    with _server(database, tmp_path / 'answered.log', []) as server:
        c = ScoreRun(server, score, restore=answered)
        c.stopped(COMMITTED)
        c.reject('commit', 'session_id', **fresh)
        c.reject('begin', 'no unanswered', session_id=c.sid, epoch=c.epoch)
        c.stopped(COMMITTED)
        c.finish(committed=True)

    with Project(database) as project:
        assert _responses(project, a.run) == []
        assert _responses(project, b.run) == [(1, 'uil')]
        assert _responses(project, c.run) == [(2, 'cancelled'), (3, 'cancelled')]
    record_property('pending_checkpoint_sha256', pending[2]['sha256'])
    record_property('answered_checkpoint_sha256', answered[2]['sha256'])
