"""Real project, workspace, shared scene evaluation and INT33 input ledger.

The stopped peer supplies frame samples, native timing and driver observations.
No native execution is implied by these host contract tests.
"""
from copy import deepcopy
from io import BytesIO

from PIL import Image
import pytest

from fdisbull.cli import respond
from fdisbull.debugger import DebugWorkspace
from fdisbull.project import Project
from fdisbull.qemu_frame_contract import FRAME_SOURCE
from fdisbull.qemu_observation_authority import ObservationAuthority
from fdisbull.qemu_session_revision import session_revision
from fdisbull.scenes import SceneError
from test_qemu_dos_source_admission import owned
from test_qemu_runtime_memory import ram
from test_qemu_movement import moving


def definition(reference, mode):
    context = dict(state='authored stopped frame', triggers=['source raster'])
    def pixels(x, rgb):
        return dict(pixels=dict(samples=[dict(x=x, y=1, rgb=rgb)]))
    return dict(format='fdisbull-scene-1', width=320, height=200, mode_id=mode,
        reference=reference, context=context, match=pixels(1, [0, 0, 0]),
        navigation=dict(space='authored-world', width=8, height=8,
            actor=dict(width=2, height=2, anchor=[1, 1]), walkable=dict(rect=[0, 0, 8, 8]),
            colliders=[dict(id='gate', area=dict(rect=[3, 3, 4, 4]), when=pixels(2, [0, 0, 0]))],
            provenance=dict(extraction_rule='authored', source_facts=['fixture'], evidence_status='fixture')),
        objects=[dict(name='door', aliases=['open'], context=context,
            area=dict(rect=[158, 87, 161, 90]), point=[159, 88], visible=pixels(1, [0, 0, 0]),
            ready=dict(constant=True), enabled=dict(constant=True),
            action=dict(kind='click', hold_ms=12), outcome=pixels(3, [255, 255, 255]),
            guest_ms=300, timeout_ms=5000)])


@pytest.fixture
def frame(moving):
    o, s = moving, moving.session
    s._spatial_mode, s._fair_play = 'physical', True
    s.vm.observation_authority = ObservationAuthority(s.vm)
    s.capabilities.update(frame_contract=True, frame_probe=True, scene_navigation=True, scene_click=True)
    s.status = lambda: dict(state='stopped')
    session_id = session_revision(s.vm).session_id
    o.probes, o.frame_id, o.match_at, o.background = [], 1, 4, 0
    o.position = [318, 88]
    o.session_id = session_id
    o.colors = {}
    def probe(points):
        o.probes.append(len(o.runs))
        colors = {1: o.background, 2: 0, 3: 255 if len(o.runs) >= o.match_at else 0, **o.colors}
        identity = dict(stream='stream', runtime_epoch=s._runtime_epoch,
                        checkpoint_epoch=s._checkpoint_epoch, clock_epoch='clock-epoch',
                        owner_lifetime=o.session_id, frame_id=o.frame_id)
        return dict(format='rgb-samples', source=FRAME_SOURCE, width=320, height=200,
            double_width=False, double_height=False, source_bpp=24, frame_identity=identity,
            mode_id=1, frame_id=o.frame_id, session_id=o.session_id, state_revision=len(o.runs),
            samples=[dict(x=x, y=y, rgb=[colors[x]]*3) for x, y in points])
    s.frame_probe = probe
    raw = BytesIO()
    Image.new('RGB', (320, 200), 'black').save(raw, format='PNG')
    capture = o.project._debug_artifact(s.run_id, 'source.png', 'screenshot', raw.getvalue(), probe([]))
    o.doc = definition(capture['artifact'], 1)
    o.saved = o.project.debug_save_scene('room', o.doc)
    o.probes.clear()
    o.args = dict(scene='room', object='open', session_id=session_id, mode_id=1, frame_id=1,
                  delivery='observed-int33', slice_ms=10)
    def cursor(**kwargs):
        edges = {phase: dict(left=dict(count=int(len(o.runs) >= i),
            last_position=o.position if len(o.runs) >= i else [0, 0]))
            for i, phase in ((1, 'press'), (3, 'release'))}
        return dict(run=s.run_id, runtime_epoch=s._runtime_epoch, checkpoint_epoch=s._checkpoint_epoch,
            raster=dict(stream='stream', epoch=1, configuration_generation=1, frame_id=o.frame_id,
                        session_id=o.session_id, mode_id=1),
            position=o.position, clock=s.clock_observe(), buttons=int(0 < len(o.runs) < 3),
            button_edges=edges, minimum=[0, 0], maximum=[639, 199],
            driver='authored stopped peer', authority=dict(owner_lifetime=session_id))
    s.observe_int33_mouse = cursor
    advance = s._clock_advance_with_hooks
    def execution(delta, *, timeout_ms):
        pending = list(s._input_storage()['pending'])
        value = advance(delta, timeout_ms=timeout_ms)
        o.frame_id += 1
        if pending:
            value['input_delivery'] = dict(delivery='qmp_accepted', edge_count=len(pending),
                pending_edges=0, sequences=[r['sequence'] for r in pending])
        return value
    s._clock_advance_with_hooks = execution
    return o


def public(o, method, **params):
    workspace = DebugWorkspace()
    workspace.sessions[o.session.run_id] = o.session
    try:
        return respond(dict(method=method, params=dict(project=str(o.project.path),
            run=o.session.run_id, **params)), debugger=workspace)
    finally:
        workspace.sessions.clear()


@pytest.mark.parametrize('fault', [
    None, 'scene', 'reference', 'pixel', 'source', 'profile', 'dimensions', 'incomplete', 'epoch',
])
def test_player_authority_requires_an_exact_scene_and_new_owner_frame(frame, monkeypatch, fault):
    from hashlib import sha256
    from types import SimpleNamespace
    from fdisbull import qemu_scene_interaction as actions, qemu_text_host as host

    o, s = frame, frame.session
    # The PNG belongs to a separate author. Deliver an independent stopped
    # source frame from the new player, with a different owner lifetime.
    s.run_id = 'player'
    png = o.project._scene_snapshot
    pixels = sha256(bytes(320 * 200 * 3)).hexdigest()
    def snapshot(artifact, version):
        row, metadata = png(artifact, version)
        metadata.update(completed_source_raster=True, run=row['run'], frame_profile='mode13',
                        pixel_sha256='0' * 64 if fault == 'reference' else pixels)
        return row, metadata
    monkeypatch.setattr(o.project, '_scene_snapshot', snapshot)
    probe = s.frame_probe
    def live(points, **kwargs):
        reply = probe(points)
        reply.update(frame_profile='unknown' if fault == 'profile' else 'mode13',
                     frame={'pixel-sha256': '0' * 64 if fault == 'pixel' else pixels},
                     completed_source_raster=fault != 'incomplete')
        if fault == 'source':
            reply['source'] = 'surface-preview'
        elif fault == 'dimensions':
            reply['height'] = 240
        elif fault == 'epoch':
            s._runtime_epoch = 'new'
        return reply
    s.frame_probe = live
    revision = o.saved['id']
    artifact = o.saved['definition']['reference']
    row, _ = png(artifact, s.version['id'])
    manifest = dict(scenes={revision: '0'*64 if fault == 'scene' else o.saved['sha256']},
                    reference=dict(artifact=artifact, sha256=row['sha256'], pixel_sha256=pixels))
    with pytest.raises(ValueError, match='from this run'):
        actions._pin(s, revision)
    if fault is None:
        binding = host._bind_frame(s, manifest, 5000)
        p = SimpleNamespace(frame=True, reference=binding, session=s, timeout=5000)
        with host._Player._channel(p):
            assert actions._pin(s, revision)[-1] == binding['reference']
            s._runtime_epoch = 'new'
            with pytest.raises(ValueError, match='owner or scene changed'):
                actions._pin(s, revision)
        assert actions._player_reference.get() is None
        with pytest.raises(ValueError, match='from this run'):
            actions._pin(s, revision)
    else:
        with pytest.raises(ValueError):
            host._bind_frame(s, manifest, 5000)
    assert not o.runs and not o.deliveries and not s.input_state()['leases']


def test_public_navigation_rechecks_colliders_and_never_advances(frame):
    o, s = frame, frame.session
    s._qemu_history_live = dict(valid=True, cursor='kept')
    revision = session_revision(s.vm).snapshot()
    reply = public(o, 'debug-scene-navigation', scene='room', point=[4, 4])
    assert reply['ok'], reply
    assert reply['result']['classification'] == 'blocked'
    assert reply['result']['blocked_colliders'] == ['gate']
    assert s.scene_navigation('room', [4, 4], footprint=dict(width=1, height=1, anchor=[0, 0]))['classification'] == 'clear'
    assert s.scene_navigation('room', [0, 0])['outside_walkable']
    o.colors[2] = 255
    assert s.scene_navigation('room', [4, 4])['classification'] == 'clear'
    o.background = 255
    assert s.scene_navigation('room', [4, 4])['classification'] == 'unknown'
    assert not o.runs and not o.deliveries and not o.writes
    assert s._qemu_history_live['valid'] and revision == session_revision(s.vm).snapshot()


def test_public_click_checks_destination_and_retains_history(frame):
    o, s = frame, frame.session
    reply = public(o, 'debug-scene-click', **o.args)
    assert reply['ok'], reply
    value = reply['result']
    assert value['complete'] and value['status'] == 'matched'
    assert value['guest_elapsed_ns'] == 122_000_000
    assert [poll['matched'] for poll in value['polls']] == [False, True]
    assert [edge['event']['data']['down'] for edge in o.deliveries] == [True, False]
    assert s._fair_play and s._spatial_mode == 'physical' and not o.writes
    assert not s.input_state()['leases']
    with Project(o.project.path) as reopened:
        stored = reopened.debug_scene_observation(value['observation'])
        assert stored['historical'] and not stored['live_state_verified']
        assert stored['result']['before_observation'] == value['before_observation']
        assert stored['result']['input']['effect'] == 'press_and_release_observed'


@pytest.mark.parametrize('stop', [1, 2, 3, 4])
def test_first_stop_keeps_lease_and_never_probes_again(frame, stop):
    o, s = frame, frame.session
    o.stop_on = stop
    with pytest.raises(SceneError) as error:
        s.scene_click(**o.args)
    result = error.value.result
    assert result['status'] == 'stopped' and not result['complete']
    assert result['stop']['outcome'] == 'breakpoint' and len(o.runs) == stop
    assert max(o.probes) < stop
    assert bool(s.input_state()['leases']) == (stop < 3)
    assert result['next_action'] == ('release_owned_button' if stop < 3 else None)
    assert not o.closed


@pytest.mark.parametrize('options', [dict(delivery=None), dict(frame_id=2), dict(mode_id=2),
    dict(session_id='0'*32), dict(handle_popups=True), dict(slice_ms=True), dict(timeout_ms=0),
    dict(object='missing'), dict(compact='false')])
def test_public_refusals_dispatch_no_input(frame, options):
    reply = public(frame, 'debug-scene-click', **dict(frame.args, **options))
    assert not reply['ok']
    assert not frame.runs and not frame.deliveries and not frame.session.input_state()['leases']


@pytest.mark.parametrize('fault', ['pending', 'queue', 'lease', 'driver', 'safe-stop',
    'old-owner', 'epoch', 'disabled', 'transaction', 'capability', 'profile', 'guest-budget',
    'keyboard', 'middle', 'memory', 'unknown-scene', 'already', 'blocked', 'ambiguous'])
def test_no_input_on_unqualified_scene_or_owner(frame, fault):
    o, s = frame, frame.session
    doc = deepcopy(o.doc)
    item = doc['objects'][0]
    if fault == 'pending':
        s._automatic_internal_pending = dict(reason='fixture stop')
    elif fault == 'queue':
        s.mouse_move_relative(1, 1)
    elif fault == 'lease':
        s.keyboard_key_down('left')
    elif fault == 'driver':
        o.position = [316, 88]
    elif fault == 'safe-stop':
        s._dos_save_witness = {'safe_stop': True}
    elif fault == 'old-owner':
        o.session_id = 'a'*32
    elif fault == 'epoch':
        s._runtime_epoch = s._process['capture_epoch'] = 'different'
    elif fault == 'disabled':
        item['enabled'] = dict(constant=False)
    elif fault == 'capability':
        s.capabilities['scene_click'] = False
    elif fault == 'profile':
        s.vm.machine_configuration['clock_profile']['profile'] = 'standard'
    elif fault == 'guest-budget':
        item['guest_ms'] = 111
    elif fault == 'keyboard':
        item['action'] = dict(kind='press', key='a')
    elif fault == 'middle':
        item['action']['button'] = 'middle'
    elif fault == 'memory':
        item['outcome'] = dict(memory=dict(address='1000:0000', length=1, hex='00'))
    elif fault == 'unknown-scene':
        o.background = 255
    elif fault == 'already':
        o.match_at = 0
    elif fault == 'blocked':
        doc['handlers'] = [dict(name='blocking', when=dict(constant=True),
            action=dict(kind='click'), point=[1, 1], outcome=dict(constant=False))]
    elif fault == 'ambiguous':
        o.project.debug_save_scene('other', doc)
    if doc != o.doc:
        o.project.debug_save_scene('room', doc, parent=o.saved['id'])
    previous = deepcopy(s.input_state())
    if fault == 'transaction':
        with o.project.transaction(True), pytest.raises(ValueError, match='transaction'):
            s.scene_click(**o.args)
    else:
        with pytest.raises(ValueError):
            s.scene_click(**o.args)
    assert s.input_state() == previous
    assert not o.deliveries and not o.writes and not o.runs and not o.closed


def test_late_scene_revision_refuses_before_input(frame):
    o, s = frame, frame.session
    probe = s.frame_probe
    def replace(points):
        result = probe(points)
        if len(o.probes) == 2:
            o.project.debug_save_scene('room', o.doc, parent=o.saved['id'])
        return result
    s.frame_probe = replace
    with pytest.raises(ValueError, match='catalog changed'):
        s.scene_click(**o.args)
    assert not o.runs and not o.deliveries


def test_deadline_scope_restored_and_truncated_wait_never_reissues_click(frame):
    import time
    from copy import copy
    o, s = frame, frame.session
    # Native QMP and GDB have distinct transport deadlines.
    s.vm.gdb = copy(o.peer)
    o.match_at = 999
    s.vm.operation_deadline = time.monotonic() + 2
    s._rpc_deadline = time.monotonic() + 1
    previous = s._rpc_deadline, s.vm.operation_deadline, o.peer.operation_deadline
    execute = s._clock_advance_with_hooks
    def bounded(delta, *, timeout_ms):
        assert 0 < timeout_ms <= 1000
        assert s._deadline == s.vm.operation_deadline == o.peer.operation_deadline == s.vm.gdb.operation_deadline <= previous[0]
        return execute(delta, timeout_ms=timeout_ms)
    s._clock_advance_with_hooks = bounded
    with pytest.raises(SceneError) as error:
        s.scene_click(**dict(o.args, slice_ms=100))
    result = error.value.result
    assert result['status'] == 'timeout' and result['guest_elapsed_ns'] == 300_000_000, result.get('error')
    assert len(o.runs) == 5 and len(o.deliveries) == 2
    assert previous == (s._rpc_deadline, s.vm.operation_deadline, o.peer.operation_deadline)
    assert s._deadline is None and s.vm.gdb.operation_deadline == previous[2]


def test_compact_response_persists_full_destination_after_source_disappears(frame):
    o, s = frame, frame.session
    o.match_at = 3
    advance = s._clock_advance_with_hooks
    def transition(*args, **kwargs):
        result = advance(*args, **kwargs)
        if len(o.runs) == 3:
            o.background = 255
        return result
    s._clock_advance_with_hooks = transition
    value = s.scene_click(**o.args, compact=True)
    assert value['status'] == 'matched' and value['polls_count'] == 1
    assert value['after']['scene_matched'] is False
    stored = o.project.debug_scene_observation(value['observation'])['result']
    assert stored['polls'][0]['matched'] is True and stored['after']['frame']['samples']


@pytest.mark.parametrize('fault', ['persistence', 'transport', 'epoch', 'clock', 'expired'])
def test_uncertain_failure_keeps_receipt_and_quarantines_original(frame, monkeypatch, fault):
    from fdisbull.scenes import SceneHandle
    o, s = frame, frame.session
    o.match_at = 3
    execute = s._clock_advance_with_hooks
    def fail(*args, **kwargs):
        run = execute(*args, **kwargs)
        if len(o.runs) == 3:
            if fault == 'epoch':
                s._runtime_epoch = 'changed'
            elif fault == 'transport':
                raise TimeoutError('lost acknowledgement')
            elif fault == 'clock':
                run['clock_budget']['start_ns'] += 1
            elif fault == 'expired':
                from fdisbull import qemu_scene_interaction
                monkeypatch.setattr(qemu_scene_interaction, 'time', type('Clock', (),
                    {'monotonic': staticmethod(lambda: s.vm.operation_deadline + 1)}))
        return run
    s._clock_advance_with_hooks = fail
    original = SceneHandle._store
    def store(handle, result, *args, **kwargs):
        if fault == 'persistence' and result.get('input'):
            raise OSError('injected storage failure')
        return original(handle, result, *args, **kwargs)
    monkeypatch.setattr(SceneHandle, '_store', store)
    with pytest.raises(SceneError) as error:
        s.scene_click(**o.args)
    value = error.value.result
    assert value['status'] == 'unavailable' and not value['complete']
    assert value['input']['lease'] and value['before_observation']
    assert len(o.runs) == 3 and len(o.deliveries) == 2
    assert o.closed and s.vm._fdisbull_control_quarantine and not o.writes


def test_public_interrupted_click_keeps_button_recovery(frame):
    frame.stop_on = 1
    reply = public(frame, 'debug-scene-click', **frame.args)
    assert not reply['ok'] and reply['error']['type'] == 'SceneError'
    result = reply['error']['result']
    assert result['status'] == 'stopped' and len(frame.runs) == 1
    assert result['next_action'] == 'release_owned_button'
    assert frame.session.input_state()['leases']
