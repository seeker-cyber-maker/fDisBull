"""Exercise the real probe transport against a private HTTP/1.1 loopback peer."""
import json
import sys
from concurrent.futures import ThreadPoolExecutor
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import Mock

import pytest

from fdisbull.rust_dos_probe import RustDOSEditConflict, RustDOSProbe, RustDOSProbeError


class _Peer(ThreadingHTTPServer):
    def __init__(self):
        super().__init__(('127.0.0.1', 0), _Handler)
        self.connections = {}
        self.receipts = []
        self.reply = None
        self.limit = None
        self.release = threading.Event()
        self.waiting = threading.Event()

    def get_request(self):
        sock, addr = super().get_request()
        self.connections[sock] = (len(self.connections) + 1, threading.Event())
        return sock, addr

    def shutdown_request(self, sock):
        super().shutdown_request(sock)
        self.connections[sock][1].set()

    def assert_disconnected(self, number):
        _, done = list(self.connections.values())[number - 1]
        assert done.wait(2), f'connection {number} still open'


class _Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    disable_nagle_algorithm = True
    count = 0

    def log_message(self, *args):
        pass

    def do_GET(self):
        peer = self.server
        number, _ = peer.connections[self.connection]
        self.count += 1
        body = self.rfile.read(int(self.headers.get('Content-Length', 0)))
        peer.receipts.append((number, self.command, self.path,
                              self.headers.get('If-State-Seq'), json.loads(body) if body else None))
        reply, peer.reply = peer.reply, None
        if reply == 'lost':
            # The server already received the entire mutation.
            self.close_connection = True
            return
        data = json.dumps({'connection': number, 'request': self.count,
                           'shutting_down': reply != 'bad-ack'}).encode()
        self.send_response(409 if reply == 'conflict' else 200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data)))
        if self.count == peer.limit:
            self.send_header('Connection', 'close')
        self.end_headers()
        if reply == 'wait':
            peer.waiting.set()
            if not peer.release.wait(5):
                self.close_connection = True
                return
        if reply == 'stall':
            self.wfile.write(data[:1])
            if not peer.release.wait(2):
                # Bound even a broken client that retained the earlier 10 s timeout.
                self.wfile.write(data[1:])
            return
        self.wfile.write(data[:-1] if reply == 'truncated' else data)
        if reply in ('truncated', 'idle-close'):
            self.close_connection = True  # No Connection header warned the client.

    do_POST = do_GET


@pytest.fixture
def loopback(tmp_path):
    probes = []
    with _Peer() as peer:
        thread = threading.Thread(target=peer.serve_forever, args=(0.01,))
        thread.start()

        def attach():
            probe = RustDOSProbe(sys.executable, tmp_path)
            # No emulator. Stand in only for the process lifecycle after launch.
            process = Mock(returncode=None)
            process.poll.side_effect = lambda: process.returncode

            def wait(timeout):
                process.returncode = 0
                return 0

            process.wait.side_effect = wait
            probe.process = process
            probe._port = peer.server_port
            probes.append(probe)
            return probe

        try:
            yield peer, attach
        finally:
            peer.release.set()
            try:
                for probe in probes:
                    probe.close(timeout=2)
            finally:
                peer.shutdown()
                thread.join()


def test_mixed_requests_reuse_a_single_connection(loopback):
    peer, attach = loopback
    probe = attach()
    expected, replies = [], []
    for i in range(1, 41):
        replies.append(probe.status()['request'])
        replies.append(probe.step(i, timeout=2, if_state_seq=i)['request'])
        expected.extend([(1, 'GET', '/api/status', None, None),
                         (1, 'POST', '/api/control/step', str(i), {'count': i, 'timeout_ms': 2000})])
    assert len(peer.connections) == 1
    assert replies == list(range(1, 81))
    assert peer.receipts == expected


def test_announced_request_limit_opens_only_the_next_connection(loopback):
    peer, attach = loopback
    peer.limit = 3
    probe = attach()
    seen = [probe.status()['connection'] for _ in range(8)]
    assert seen == [1, 1, 1, 2, 2, 2, 3, 3]
    assert len(peer.receipts) == 8
    assert len(peer.connections) == 3


def test_silent_idle_close_before_a_guarded_post(loopback):
    peer, attach = loopback
    probe = attach()
    peer.reply = 'idle-close'
    assert probe.status()['connection'] == 1
    peer.assert_disconnected(1)
    assert probe.step(timeout=2, if_state_seq=7)['connection'] == 2
    assert peer.receipts == [(1, 'GET', '/api/status', None, None),
                             (2, 'POST', '/api/control/step', '7', {'count': 1, 'timeout_ms': 2000})]


@pytest.mark.parametrize(('reply', 'error', 'message'), [
    ('lost', RustDOSProbeError, 'failed'),
    ('truncated', RustDOSProbeError, 'incomplete body'),
    ('conflict', RustDOSEditConflict, 'precondition'),
    ('stall', RustDOSProbeError, 'timed out'),
])
def test_failed_post_is_discarded_without_replay(loopback, reply, error, message):
    peer, attach = loopback
    probe = attach()
    probe.status()
    mutations = []
    probe.before_mutation = mutations.append
    peer.reply = reply
    try:
        with pytest.raises(error, match=message):
            probe.step(3, timeout=0.25, if_state_seq=9)
    finally:
        peer.release.set()
    assert mutations == ['POST /api/control/step']
    assert len(peer.receipts) == 2
    failed, *receipt = peer.receipts[-1]
    assert receipt == ['POST', '/api/control/step', '9', {'count': 3, 'timeout_ms': 250}]
    peer.assert_disconnected(failed)
    assert probe.status()['connection'] == failed + 1
    assert len(peer.receipts) == 3


def test_closing_one_probe_leaves_the_other_connected(loopback):
    peer, attach = loopback
    first, second = attach(), attach()
    assert first.status()['connection'] == 1
    assert second.status()['connection'] == 2
    first.close()
    peer.assert_disconnected(1)
    first.close()
    assert first.returncode == 0
    with pytest.raises(RustDOSProbeError, match='not available'):
        first.status()
    assert second.status()['connection'] == 2
    second.close()
    peer.assert_disconnected(2)
    assert [(number, path) for number, _, path, *_ in peer.receipts] == [
        (1, '/api/status'), (2, '/api/status'), (1, '/api/control/quit'),
        (2, '/api/status'), (2, '/api/control/quit')]


def test_failed_quit_also_disposes_the_connection(loopback):
    peer, attach = loopback
    probe = attach()
    probe.status()
    peer.reply = 'bad-ack'
    with pytest.raises(RustDOSProbeError, match='did not acknowledge'):
        probe.close()
    peer.assert_disconnected(peer.receipts[-1][0])
    probe.close()
    assert [row[2] for row in peer.receipts] == ['/api/status', '/api/control/quit']


def test_pause_can_interrupt_an_inflight_request(loopback):
    peer, attach = loopback
    probe = attach()
    assert probe.status()['connection'] == 1
    peer.reply = 'wait'
    with ThreadPoolExecutor(max_workers=1) as pool:
        blocked = pool.submit(probe.step, 1, timeout=4)
        try:
            assert peer.waiting.wait(2)
            assert probe.pause(timeout=2)['connection'] == 2
        finally:
            peer.release.set()
        assert blocked.result(timeout=2)['connection'] == 1
    # The first response to finish occupies the only idle slot.
    peer.assert_disconnected(1)
    assert probe.status()['connection'] == 2
    assert len(peer.connections) == 2


def test_cleanup_budget_is_scoped_to_the_calling_thread(loopback):
    peer, attach = loopback
    probe = attach()

    def cleanup():
        with probe.request_budget(None):
            return probe.status()['connection']

    with probe.request_budget(0), ThreadPoolExecutor(max_workers=1) as pool:
        # An unrelated request must not inherit this thread's elapsed budget.
        assert pool.submit(probe.status).result(timeout=3)['connection'] == 1
        assert pool.submit(cleanup).result(timeout=3) == 1
        with pytest.raises(RustDOSProbeError, match='deadline expired before dispatch'):
            probe.step()
        probe.close()
    assert [r[2] for r in peer.receipts] == ['/api/status', '/api/status', '/api/control/quit']


def test_reaping_an_exited_child_releases_its_idle_socket(loopback):
    peer, attach = loopback
    probe = attach()
    assert probe.status()['connection'] == 1
    probe.process.returncode = 1
    with pytest.raises(RustDOSProbeError, match='exited before quit'):
        probe.close()
    peer.assert_disconnected(1)
    assert len(peer.receipts) == 1


def test_shutdown_refuses_further_calls_before_dispatch(loopback):
    peer, attach = loopback
    probe = attach()
    mutations = []
    probe.before_mutation = mutations.append
    assert probe.status()['connection'] == 1
    peer.reply = 'wait'
    with ThreadPoolExecutor(max_workers=1) as pool:
        shutdown = pool.submit(probe.close, timeout=4)
        try:
            assert peer.waiting.wait(2)
            with pytest.raises(RustDOSProbeError, match='shutting down'):
                probe.step()
        finally:
            peer.release.set()
        shutdown.result(timeout=2)
    peer.assert_disconnected(1)
    assert mutations == []
    assert [r[2] for r in peer.receipts] == ['/api/status', '/api/control/quit']


def test_socket_disposed_on_bad_frame_headers_and_oversize_body(loopback):
    peer, attach = loopback
    probe = attach()
    assert probe.status()['connection'] == 1
    with pytest.raises(RustDOSProbeError, match='inconsistent RGB frame headers'):
        probe.frame_rgb(state_seq=1, size=(1, 1))
    peer.assert_disconnected(1)
    assert probe.status()['connection'] == 2
    with pytest.raises(RustDOSProbeError, match='byte budget'):
        probe._request('GET', '/api/status', limit=4)
    peer.assert_disconnected(2)
    assert probe.status()['connection'] == 3


def test_request_retires_socket_timer_before_reuse(loopback, monkeypatch):
    peer, attach = loopback
    probe = attach()
    alarms = []
    timer = threading.Timer

    def arm(delay, callback):
        alarm = timer(delay, callback)
        alarms.append(alarm)
        return alarm

    monkeypatch.setattr(threading, 'Timer', arm)
    for _ in range(4):
        assert probe.status()['connection'] == 1
        assert not alarms[-1].is_alive()
    assert len(alarms) == 4 and len(peer.receipts) == 4
