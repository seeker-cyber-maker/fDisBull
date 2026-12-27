"""Stopped wire peer to a view-only PNG. No browser, window or VM."""
import io
import json
from http.client import HTTPConnection
from urllib.parse import urlsplit

from PIL import Image
import pytest

from fdisbull import qemu_spectator
from fdisbull.qemu_session_revision import session_revision
from test_qemu_dos_source_admission import owned, artifacts
from test_qemu_runtime_memory import ram
from test_qemu_owned_checkpoint import runtime as checkpoint_runtime
from test_qemu_frame_contract import audio, observation, prepared, video
from test_qemu_scene_interaction import public


@pytest.fixture
def viewer(ram, video):
    prepared(video)
    s = ram.session
    video.vm.process = s.vm.process
    video.vm.machine_configuration.update(memory_mib=16)
    s.vm = s.rpc = video.vm
    s.vm.context = s
    s._history_bind()
    s.capabilities.update(video.session.capabilities)
    ram.wire = video.wire
    try:
        yield ram
    finally:
        s.dot_mode(False)
        video.vm.context = video.session


def request(url, path, method='GET', **headers):
    channel = HTTPConnection('127.0.0.1', url.port, timeout=2)
    try:
        channel.request(method, url.path+path, headers=headers)
        response = channel.getresponse()
        return response.status, response.read(), response.headers
    finally:
        channel.close()


def test_only_explicit_retained_preview_opens_listener(viewer, monkeypatch):
    monkeypatch.setattr(qemu_spectator, '_Preview', lambda: pytest.fail('unexpected listener'))
    calls = list(viewer.wire.calls)
    assert not public(viewer, 'debug-spectator')['result']['enabled']
    assert not public(viewer, 'debug-spectator-frame')['ok']
    for options in [dict(enabled=True), dict(enabled=1, preview='retained-source'),
                    dict(enabled=True, preview='live'), dict(enabled=False, preview='retained-source')]:
        assert not public(viewer, 'debug-spectator', **options)['ok']
    viewer.session.capabilities['frame_contract'] = False
    assert not public(viewer, 'debug-spectator', enabled=True, preview='retained-source')['ok']
    assert viewer.wire.calls == calls


def test_public_loopback_view_only_refresh_and_disable(viewer):
    s = viewer.session
    revision = session_revision(s.vm).snapshot()
    reply = public(viewer, 'debug-spectator', enabled=True, preview='retained-source')
    assert reply['ok'], reply
    state = reply['result']
    url = urlsplit(state.pop('viewer_url'))
    assert url.hostname == '127.0.0.1' and state['mode'] == 'retained-source'
    assert state['enabled'] and state['view_only'] and not state['native_window']
    assert not state['host_mouse_forwarded'] and not state['host_keyboard_forwarded']
    assert state['frame']['frame_id'] == 1 and not state['frame']['atomic']
    assert public(viewer, 'debug-spectator')['result'] == state
    assert s._preview_viewer.session is None
    calls = list(viewer.wire.calls)
    status, page, headers = request(url, '')
    assert status == 200 and b'retained-source preview' in page and b'<script' not in page
    assert headers['Cache-Control'] == 'no-store' and headers['Referrer-Policy'] == 'no-referrer'
    assert request(url, 'input', 'POST')[0] == 405
    assert request(url, 'frame.png', Origin='https://invalid.example')[0] == 403
    assert request(url, 'frame.png', Host='invalid.example')[0] == 403
    assert request(url._replace(path='/wrong/'), 'frame.png')[0] == 404
    assert request(url, '../frame.png')[0] == 404
    assert json.loads(request(url, 'state.json')[1]) == state
    assert url.path.strip('/') not in json.dumps([state, s.metadata])
    assert viewer.wire.video['token'] not in json.dumps(state)
    first = request(url, 'frame.png')[1]
    with Image.open(io.BytesIO(first)) as image:
        assert image.convert('RGB').tobytes() == viewer.wire.rgb
    viewer.wire.rgb = bytes(len(viewer.wire.rgb))
    viewer.wire.publish()
    assert request(url, 'frame.png')[1] == first and viewer.wire.calls == calls
    refresh = public(viewer, 'debug-spectator-frame')
    assert refresh['ok'], refresh
    assert refresh['result']['frame']['frame_id'] == 2
    assert 'viewer_url' not in refresh['result'] and request(url, 'frame.png')[1] != first
    assert artifacts(viewer.project) == 0 and session_revision(s.vm).snapshot() == revision
    assert not public(viewer, 'debug-spectator', enabled=False)['result']['enabled']
    with pytest.raises(ConnectionRefusedError):
        request(url, 'frame.png')


@pytest.mark.parametrize('cause', ['epoch', 'machine-close', 'disable-during-read', 'invalid-hash',
                                    'foreign-epoch', 'deadline', 'owner-swap'])
def test_no_publication_across_failure_or_revocation(viewer, monkeypatch, cause):
    from unittest.mock import Mock
    s = viewer.session
    buffer = Mock()
    buffer.state.return_value = {'enabled': True}
    constructor = Mock(return_value=buffer)
    monkeypatch.setattr(qemu_spectator, '_Preview', constructor)
    s.dot_mode(True, preview='retained-source')
    original = s._frame_screenshot
    def intervene(**options):
        data = original(**options)
        if cause == 'disable-during-read':
            s.dot_mode(False)
        if cause == 'invalid-hash':
            data['sha256'] = '0'*64
        if cause == 'foreign-epoch':
            data['frame_identity']['runtime_epoch'] = 'stale'
        return data
    monkeypatch.setattr(s, '_frame_screenshot', intervene)
    if cause == 'epoch':
        s._advance_epoch()
    elif cause == 'machine-close':
        s._on_machine_closed()
    elif cause == 'deadline':
        s._rpc_deadline = 0
    elif cause == 'owner-swap':
        from copy import copy
        s.vm.process = copy(s.vm.process)
    with pytest.raises((ValueError, TimeoutError)):
        s.spectator_frame()
    constructor.assert_called_once_with()
    assert buffer.update.call_count == 1
    buffer.unavailable.assert_called_once_with('revoked')
    buffer.close.assert_called_once_with()
    assert not s.dot_mode()['enabled']


def test_no_listener_before_an_actual_retained_read(viewer, monkeypatch):
    monkeypatch.setattr(qemu_spectator, '_Preview', lambda: pytest.fail('unexpected listener'))
    viewer.session._stopped = lambda: None
    viewer.session.video_frame_stop()
    viewer.session.video_frame_start()
    with pytest.raises(ValueError, match='No completed source raster'):
        viewer.session.dot_mode(True, preview='retained-source')


def test_public_owned_checkpoint_replacement_drops_buffer(checkpoint_runtime):
    from unittest.mock import Mock
    from fdisbull.qemu_owned_checkpoint import save_owned_machine_state, load_owned_machine_state
    s = checkpoint_runtime.session
    buffer = s._preview_viewer = Mock()
    saved = save_owned_machine_state(s)
    buffer.close.assert_not_called()
    assert load_owned_machine_state(s, saved['artifact'])['machine_state_restored']
    buffer.unavailable.assert_called_once_with('revoked')
    buffer.close.assert_called_once_with()
    assert not s.dot_mode()['enabled']


def test_shutdown_revokes_even_if_persistence_fails(viewer, monkeypatch):
    from unittest.mock import Mock
    from fdisbull.qemu_machine import MachineDebugSession
    s = viewer.session
    url = urlsplit(s.dot_mode(True, preview='retained-source').pop('viewer_url'))
    monkeypatch.setattr(s, '_persist_process', Mock(side_effect=OSError('test persistence error')))
    close = Mock()
    monkeypatch.setattr(MachineDebugSession, 'close', close)
    with pytest.raises(OSError, match='test persistence error'):
        s.close()
    close.assert_called_once_with(s)
    assert not s.dot_mode()['enabled']
    with pytest.raises(ConnectionRefusedError):
        request(url, 'frame.png')


@pytest.fixture
def desktop(viewer, monkeypatch):
    """Exercise the real public route without creating a desktop window."""
    s = viewer.session
    s.capabilities['native_stopped_window'] = True
    panels = []

    class Panel:
        def __init__(self, deadline, check):
            panels.append(self)
            self.active, self.closed, self.calls = True, False, 0

        def update(self, image, deadline):
            assert image.size == (3, 2)
            self.calls += 1

        def close(self):
            self.active, self.closed = False, True

        def state(self):
            return dict(enabled=self.active, native_window=self.active, mode='native-window')

    def display(check):
        check()
        return Image.new('RGB', (3, 2))
    monkeypatch.setattr(s, '_window_surface', display)
    monkeypatch.setattr(qemu_spectator, 'NativeWindow', Panel)
    return viewer, Panel, panels


def test_window_and_loopback_require_distinct_opt_in(desktop):
    owner, _, panels = desktop
    response = public(owner, 'debug-spectator', enabled=True, preview='native-window')
    assert response['ok'] and response['result']['native_window']
    assert 'viewer_url' not in response['result']
    s = owner.session
    with pytest.raises(ValueError, match='Disable'):
        s.dot_mode(True, preview='retained-source')
    assert public(owner, 'debug-spectator-frame')['ok']
    assert len(panels) == 1 and panels[0].calls == 2
    panels[0].active = False
    # Explicit re-enable replaces an externally closed window.
    assert s.dot_mode(True, preview='native-window')['enabled'] and panels[0].closed
    panels[1].active = False
    with pytest.raises(ValueError, match='Enable'):
        s.spectator_frame()
    assert panels[1].closed and len(panels) == 2
    s.dot_mode(True, preview='retained-source')
    with pytest.raises(ValueError, match='Disable'):
        s.dot_mode(True, preview='native-window')
    assert s.dot_mode()['enabled'] and not s.dot_mode()['native_window']


@pytest.mark.parametrize('during', ['capture', 'build', 'presentation', 'refresh'])
def test_window_revocation_cannot_publish_late(desktop, monkeypatch, during):
    from concurrent.futures import ThreadPoolExecutor
    owner, cls, panels = desktop
    s = owner.session
    if during == 'refresh':
        s.dot_mode(True, preview='native-window')
    target, method = ((s, '_window_surface') if during == 'capture' else
                      (cls, '__init__' if during == 'build' else 'update'))
    original = getattr(target, method)
    with ThreadPoolExecutor(max_workers=1) as pool:
        def interrupt(*args):
            result = original(*args)
            if during == 'build':
                def probe():
                    if not s.vm.lock.acquire(timeout=0.2):
                        return False
                    s.vm.lock.release()
                    return True
                assert pool.submit(probe).result(timeout=1)
            # A competing enable cannot cancel the successful publisher.
            with pytest.raises(ValueError, match='in progress'):
                s.dot_mode(True, preview='native-window')
            assert not pool.submit(s.dot_mode, False).result(timeout=1)['enabled']
            return result
        monkeypatch.setattr(target, method, interrupt)
        with pytest.raises(ValueError, match='revoked'):
            s.dot_mode(True, preview='native-window', timeout_ms=3000)
    assert not s.dot_mode()['enabled']
    assert len(panels) == 1
    assert all(panel.closed for panel in panels)


def test_window_cleanup_error_does_not_retain_old_epoch(desktop, monkeypatch):
    owner, cls, panels = desktop
    s = owner.session
    s.dot_mode(True, preview='native-window')
    old = s._runtime_epoch
    def failed_close(panel):
        raise OSError('synthetic cleanup failure')
    monkeypatch.setattr(cls, 'close', failed_close)
    s._advance_epoch()
    assert s._runtime_epoch != old
    assert not s.dot_mode()['enabled'] and s.dot_mode()['cleanup_error'] == 'OSError'


def test_window_unsupported_never_substitutes_a_web_preview(desktop, monkeypatch):
    owner, _, panels = desktop
    s = owner.session
    s.capabilities['native_stopped_window'] = False
    monkeypatch.setattr(s, '_window_surface', lambda check: pytest.fail('unexpected capture'))
    with pytest.raises(ValueError, match='macOS'):
        s.dot_mode(True, preview='native-window')
    assert not panels and not s.dot_mode()['enabled']


def test_stopped_surface_without_stream_or_desktop(viewer, monkeypatch, tmp_path):
    import hashlib
    from types import SimpleNamespace

    s = viewer.session
    s.capabilities.update(stopped_surface_preview=True, frame_contract=False, native_stopped_window=False)
    monkeypatch.setattr(s, '_frame_screenshot', lambda **kw: pytest.fail('unexpected source read'))
    monkeypatch.setattr(s.vm, 'temporary', SimpleNamespace(name=str(tmp_path)), raising=False)
    monkeypatch.setattr(s.vm, 'qmp_commands', {'screendump'})
    monkeypatch.setattr(s, '_stopped', lambda: None)
    monkeypatch.setattr(s, 'registers', lambda: dict(ip=0x100))
    monkeypatch.setattr(s, '_clock_snapshot', lambda: dict(epoch='standard', counter={'state':'unsupported'}))
    reads = []
    def dump(command, params):
        assert command == 'screendump'
        reads.append(command)
        Image.new('RGB', (5, 4), (len(reads), 33, 65)).save(params['filename'], format='PPM')
    monkeypatch.setattr(s.vm.qmp, 'call', dump)
    reply = public(viewer, 'debug-spectator', enabled=True, preview='stopped-surface')
    assert reply['ok'], reply
    state = reply['result']
    url = urlsplit(state.pop('viewer_url'))
    assert url.hostname == '127.0.0.1' and state['mode'] == 'stopped-surface'
    assert state['view_only'] and state['refresh'] == 'explicit-stopped'
    assert state['source'] == 'qemu_display_surface'
    assert not any(state[k] for k in ('native_window', 'host_keyboard_forwarded',
                                      'host_mouse_forwarded', 'host_input_capture'))
    assert s._preview_viewer.session is None
    first = request(url, 'frame.png')[1]
    assert state['frame'] == dict(width=5, height=4, sha256=hashlib.sha256(first).hexdigest(),
                                  completed_guest_frame=None)
    with Image.open(io.BytesIO(first)) as image:
        assert image.getpixel((3, 1)) == (1, 33, 65)
    assert json.loads(request(url, 'state.json')[1]) == state == s.dot_mode()
    assert b'stopped-surface preview' in request(url, '')[1]
    assert request(url, 'input', 'POST')[0] == 405
    for mode in ('native-window', 'retained-source'):
        with pytest.raises(ValueError, match='Disable'):
            s.dot_mode(True, preview=mode)
    assert reads == ['screendump']
    refresh = public(viewer, 'debug-spectator-frame')
    assert refresh['ok'] and 'viewer_url' not in refresh['result']
    assert request(url, 'frame.png')[1] != first and reads == ['screendump'] * 2
    assert not list(tmp_path.glob('surface-*.ppm')) and artifacts(viewer.project) == 0
    s._advance_epoch()
    assert not s.dot_mode()['enabled']
    with pytest.raises(ConnectionRefusedError):
        request(url, 'frame.png')


@pytest.mark.parametrize('cause', ['unsupported', 'running', 'revoked', 'owner-change'])
def test_stopped_surface_never_falls_back_or_publishes_late(viewer, monkeypatch, cause):
    from copy import copy
    s = viewer.session
    s.capabilities['stopped_surface_preview'] = cause != 'unsupported'
    monkeypatch.setattr(s, '_frame_screenshot', lambda **kw: pytest.fail('unexpected source fallback'))
    def display(check):
        if cause == 'unsupported':
            pytest.fail('unsupported surface read')
        if cause == 'running':
            raise ValueError('Pause the machine')
        if cause == 'revoked':
            s.dot_mode(False)
        if cause == 'owner-change':
            s.vm.process = copy(s.vm.process)
        return Image.new('RGB', (3, 2))
    monkeypatch.setattr(s, '_window_surface', display)
    monkeypatch.setattr(qemu_spectator._SurfacePreview, '__init__',
                        lambda self: pytest.fail('unexpected listener'))
    with pytest.raises(ValueError, match='screendump|Pause|revoked|owner changed'):
        s.dot_mode(True, preview='stopped-surface')
    assert not s.dot_mode()['enabled']


@pytest.mark.parametrize('cause', ['deadline', 'capture-error', 'disable-during-encode'])
def test_stopped_surface_refresh_failure_retires_viewer(desktop, monkeypatch, cause):
    owner, _, panels = desktop
    s = owner.session
    s.capabilities['stopped_surface_preview'] = True
    url = urlsplit(s.dot_mode(True, preview='stopped-surface')['viewer_url'])
    viewer = s._preview_viewer
    assert request(url, 'frame.png')[0] == 200
    if cause == 'deadline':
        s._rpc_deadline = 0
    elif cause == 'capture-error':
        def refuse(check):
            raise ValueError('surface capture failed')
        monkeypatch.setattr(s, '_window_surface', refuse)
    else:
        original = qemu_spectator._surface_png
        def revoke(image):
            result = original(image)
            s.dot_mode(False)
            return result
        monkeypatch.setattr(qemu_spectator, '_surface_png', revoke)
    with pytest.raises((ValueError, TimeoutError), match='deadline|capture failed|revoked'):
        s.spectator_frame()
    assert not panels and not s.dot_mode()['enabled']
    assert viewer.closed and viewer.png is None and viewer.frame is None
    with pytest.raises(ConnectionRefusedError):
        request(url, 'frame.png')


@pytest.mark.parametrize('field', [
    '_qemu_history_live', '_qemu_le_history_live', '_qemu_cpu_delta_history',
])
@pytest.mark.parametrize('mode', ['stopped-surface', 'native-window'])
@pytest.mark.parametrize('refresh', [False, True])
def test_display_refuses_before_invalidating_history(desktop, monkeypatch, field, mode, refresh):
    from copy import deepcopy
    owner, _, panels = desktop
    s = owner.session
    s.capabilities['stopped_surface_preview'] = True
    if refresh:
        s.dot_mode(True, preview=mode)
    prior = dict(id='authored-history', valid=True, cursor='keep', frozen=False)
    setattr(s, field, deepcopy(prior))
    calls = list(owner.wire.calls)
    monkeypatch.setattr(s, '_window_surface', lambda check: pytest.fail('attempted screendump'))
    with pytest.raises(ValueError, match='active rewind'):
        if refresh:
            assert s.dot_mode()['enabled']
            s.spectator_frame()
        else:
            s.dot_mode(True, preview=mode)
    assert getattr(s, field) == prior and owner.wire.calls == calls
    assert not s.dot_mode()['enabled']
    assert len(panels) == int(refresh and mode == 'native-window')
    assert all(panel.closed for panel in panels)


def test_display_rechecks_history_after_unlocked_window_startup(desktop, monkeypatch):
    owner, cls, panels = desktop
    s = owner.session
    start = cls.__init__
    def activate(panel, *args):
        start(panel, *args)
        s._qemu_cpu_delta_history = dict(valid=False, frozen=True, cursor='partial')
    monkeypatch.setattr(cls, '__init__', activate)
    with pytest.raises(ValueError, match='CPU delta'):
        s.dot_mode(True, preview='native-window')
    assert s._qemu_cpu_delta_history == dict(valid=False, frozen=True, cursor='partial')
    assert len(panels) == 1 and panels[0].closed and panels[0].calls == 0


def test_retained_source_preserves_live_history_and_invalid_history_allows_display(desktop):
    owner, _, panels = desktop
    s = owner.session
    s._qemu_history_live = dict(valid=True, cursor='keep')
    assert s.dot_mode(True, preview='retained-source')['enabled']
    assert s.spectator_frame()['enabled']
    s.dot_mode(False)
    assert s._qemu_history_live == dict(valid=True, cursor='keep')
    s._qemu_history_live = dict(valid=False, cursor=None)
    assert s.dot_mode(True, preview='native-window')['enabled']
    assert panels[0].calls == 1
