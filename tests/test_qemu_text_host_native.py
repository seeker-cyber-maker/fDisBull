"""One original ATTT round through two independent QEMU text hosts and the Player."""
from contextlib import contextmanager
import hashlib
from importlib.util import find_spec
import os
from pathlib import Path
import queue
import socket
import threading

import pytest

from fdisbull import text_host
from fdisbull.project import Project
from support.dos_process_fixture import digest
from test_qemu_dos_game_parity_native import game_runtime, _play_one_move, _round_state
from test_qemu_text_game_native import MOVES, _author, _reset_and_exit


class _ObservedChannel:
    """Forward every request once. Only the host thread reads the stopped guest."""

    def __init__(self, channel, debug, events, owners):
        self.channel = channel
        self.debug = debug
        self.events = events
        self.owners = owners
        self.observe = channel.observe

    def snapshot(self):
        owner = self.debug.vm.process
        if owner is not self.owners[-1]:
            self.owners.append(owner)
        clock = self.debug.clock_observe()
        return dict(board=_round_state(self.debug, qemu=True), epoch=clock['epoch'],
                    ns=clock['virtual_ns'], binding=self.debug._runtime_names['attt'],
                    owner=len(self.owners), fair_play=self.debug._fair_play,
                    mode=self.debug._spatial_mode)

    def call(self, operation, value):
        before = self.snapshot()
        result = getattr(self.channel, operation)(value)
        self.events.append((operation, result['status'], before, self.snapshot()))
        return result

    def act(self, request):
        return self.call('act', request)

    def save(self, slot):
        return self.call('save', slot)

    def load(self, checkpoint):
        return self.call('load', checkpoint)


@contextmanager
def _connected(config, monkeypatch, events, owners, *, observer=_ObservedChannel):
    """The authenticated loopback client never receives the debugger or project."""
    from fdisbull_player.player import JsonLineBackend

    endpoints, finished = queue.Queue(), queue.Queue()
    debugger, serve = Project.debugger, text_host.serve_stream
    sessions = []

    def watch_launch(project, *args, **kwargs):
        session = debugger(project, *args, **kwargs)
        sessions.append(session)
        owners.append(session.vm.process)
        return session

    def watch_stream(channel, reader, writer):
        session, = sessions
        return serve(observer(channel, session, events, owners), reader, writer)

    def run():
        try:
            result = text_host.host(config, on_listen=endpoints.put)
            finished.put(result['status'])
        except BaseException as error:
            finished.put(error)
            endpoints.put(None)

    with monkeypatch.context() as observers:
        observers.setattr(Project, 'debugger', watch_launch)
        observers.setattr(text_host, 'serve_stream', watch_stream)
        thread = threading.Thread(target=run, name='QEMU text host')
        thread.start()
        try:
            endpoint = endpoints.get(timeout=120)
            if endpoint is None:
                raise finished.get_nowait()
            assert endpoint['host'] == '127.0.0.1'
            path = Path(endpoint['password_file'])
            with socket.create_connection((endpoint['host'], endpoint['port']), timeout=90) as sock:
                with sock.makefile('r', encoding='utf-8') as reader, sock.makefile('w', encoding='utf-8') as writer:
                    client = JsonLineBackend(reader, writer)
                    client.authenticate(path.read_text().strip())
                    yield client
        finally:
            thread.join(timeout=120)
            assert not thread.is_alive(), 'Text host did not stop after disconnect'
        status = finished.get_nowait()
        if isinstance(status, BaseException):
            raise status
        assert status == 'disconnected' and not path.exists()
        assert len(sessions) == 1 and sessions[0].closed
        assert all(owner.poll() is not None for owner in owners)


def _turn(live, moves):
    result = live.run_turn(['play ' + label for _, label, _ in moves])
    assert result['status'] == 'complete', result
    assert [item['status'] for item in result['outcomes']] == ['success'] * len(moves)
    saved = result['checkpoint']
    assert saved['complete'] and saved['status'] == 'saved' and saved['slot'] == 'live'
    return saved['checkpoint']


def _options(game_runtime, database, game, projection):
    tool = os.environ.get('FDISBULL_QEMU_IMG')
    firmware = os.environ.get('FDISBULL_QEMU_DOS_FIRMWARE')
    if not tool or not firmware:
        if os.environ.get('FDISBULL_REQUIRE_QEMU_DOS_OS') == '1':
            pytest.fail('The native text host needs pinned QEMU firmware and qemu-img')
        pytest.skip('Select FDISBULL_QEMU_DOS_FIRMWARE and FDISBULL_QEMU_IMG for the native text host')
    original = game_runtime['source_bytes']
    return dict(format='fdisbull-text-host-1', project=str(database), game_dir=str(game),
        backend=str(game_runtime['qemu']), projection=projection,
        qemu_dos=dict(dos_boot_image=str(game_runtime['boot']['image']), dos_mcopy=str(game_runtime['mcopy']),
                      qemu_firmware=firmware, qemu_checkpoint_tool=tool, dos_startup_batch='FDAUTO.BAT'),
        fair_play=True, spatial_mode='physical', prepare_guest_ms=750, timeout_ms=60000,
        bindings=[dict(name='attt', source_offset=0, space='physical', length=22,
                       expected_hex=original[:3].hex(),
                       provenance=dict(sha256=hashlib.sha256(original).hexdigest(), layout='ATTT data'))])


def test_native_attt_player_saves_reconnects_and_wins(tmp_path, game_runtime, monkeypatch, record_property):
    if find_spec('fdisbull_player') is None:
        monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / 'player'))
    from fdisbull_player.live import LiveSession

    game = tmp_path / 'game'
    game.mkdir()
    source = game / 'ATTT.COM'
    original = game_runtime['source_bytes']
    source.write_bytes(original)
    database = tmp_path / 'text-host.fdb'
    reference = []
    with Project.create(database, source, image='com') as project:
        project.analyze(max_instructions=4096)
        with project.debugger(str(game_runtime['dosbox']), game, backend='dosbox') as debug:
            debug.run(timeout_ms=5000, guest_ms=750, fast_forward=True)
            for key, _, board in MOVES:
                _play_one_move(debug, key, qemu=False)
                observed = _round_state(debug, qemu=False)
                assert observed['board'] == board
                reference.append(observed)
            _reset_and_exit(debug, qemu=False)
            reference_owner = debug.rpc.process
        assert reference_owner.poll() == 0
        projection = _author(project, game, original)

    config = _options(game_runtime, database, game, projection)

    first, owners = [], []
    with _connected(config, monkeypatch, first, owners) as client:
        live = LiveSession(client)
        assert live.start()['status'] == 'missing'
        checkpoint = _turn(live, MOVES[:4])
        view = live.observation()
        square, = view['objects']
        assert square['label'] == MOVES[4][1] and square['verbs'] == ['play']
        stale = dict(verb='play', target=square['id'], context_token=view['context']['token'])
    assert [(op, status) for op, status, _, _ in first] == (
        [('load', 'missing')] + [('act', 'success')] * 4 + [('save', 'saved')])
    assert [after['board'] for _, _, _, after in first[1:5]] == reference[:4]
    assert first[-1][3]['board'] == reference[3] and len(owners) == 1

    second = []
    with _connected(config, monkeypatch, second, owners) as client:
        live = LiveSession(client)
        restored = live.start()
        assert restored['status'] == 'restored' and restored['checkpoint'] == checkpoint
        assert client.act(stale)['status'] == 'rejected'
        assert live.observation()['context']['token'] != stale['context_token']
        winning_checkpoint = _turn(live, MOVES[4:])
        assert winning_checkpoint != checkpoint
        won = client.observe()
        assert won['complete'] and won['objects'] == [] and won['inventory'] == []
        assert won['policy']['fair_play'] and won['policy']['spatial_mode'] == 'physical'
    assert [(op, status) for op, status, _, _ in second] == [
        ('load', 'restored'), ('act', 'rejected'), ('act', 'success'), ('save', 'saved')]
    loaded, rejected, played, saved = second
    assert loaded[3]['board'] == reference[3] and loaded[2]['owner'] != loaded[3]['owner']
    assert loaded[3]['binding'] not in (first[-1][3]['binding'], loaded[2]['binding'])
    assert rejected[2] == rejected[3] == loaded[3]
    assert played[3]['board'] == saved[2]['board'] == saved[3]['board'] == reference[4]
    assert reference[4] == dict(board='xxxoo    ', player=1, winner=1, starts=1, wins=[1, 0], turns=5)
    assert all(snapshot['fair_play'] and snapshot['mode'] == 'physical'
               for _, _, before, after in first + second for snapshot in (before, after))
    assert len(owners) == len(set(owners)) == 3
    with Project(database) as reopened:
        receipts = reopened.debug_workflow_receipts('round')
        assert [r['status'] for r in receipts] == ['started', 'returned'] * 5
        assert all(r['result']['input']['completed'] for r in receipts[1::2])
    assert source.read_bytes() == original
    assert digest(game_runtime['boot_image']) == game_runtime['boot_sha256']
    assert digest(game_runtime['boot']['image']) == game_runtime['boot']['prepared_sha256']
    for name in ('qemu', 'dosbox', 'boot_image', 'source'):
        record_property(name + '_sha256', digest(game_runtime[name]))
    record_property('checkpoint_tool_sha256', digest(config['qemu_dos']['qemu_checkpoint_tool']))
    record_property('qemu_owners_reaped', len(owners))
    record_property('matched_player_moves', len(reference))
