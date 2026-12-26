"""Retained Z actions with an explicitly selected DOS debugger."""
import io
import json
import os
import sys
from hashlib import sha256
from pathlib import Path

import pytest

from fdisbull.cli import main
from fdisbull.project import Project
from test_z_controller import make_controller, SOURCE


def arguments(*options):
    return ['z-controller', 'project.fdb', '--executable', 'emulator',
            '--game-dir', 'game', '--actions', 'actions.py', *options]


@pytest.mark.parametrize('args,expected', [
    (['--backend', 'dosbox'], {'backend': 'dosbox'}),
    (['--backend', 'rust-dos'], {'backend': 'rust-dos'}),
    (['--backend', 'rust-dos', '--deterministic', '--native-extensions', '--real-mode'],
     {'backend': 'rust-dos', 'deterministic': True, 'native_extensions': True, 'real_mode': True}),
])
def test_explicit_backend_options_reach_the_owner(monkeypatch, args, expected):
    calls = []

    def serve(*positional, **kwargs):
        calls.append(kwargs['debugger_options'])
        return 0

    monkeypatch.setattr('fdisbull.z_controller.serve', serve)
    assert main(arguments(*args, '--spatial-mode', 'physical', '--version-id', '12')) == 0
    assert calls == [dict(expected, version=12, spatial_mode='physical')]


@pytest.mark.parametrize('backend', [[], ['--backend', 'dosbox']])
@pytest.mark.parametrize('option', ['--deterministic', '--real-mode', '--native-extensions'])
def test_rust_only_switches_require_explicit_selection(monkeypatch, capsys, backend, option):
    def forbidden(*args, **kwargs):
        pytest.fail('Validation must precede opening a project')

    monkeypatch.setattr('fdisbull.z_controller.serve', forbidden)
    assert main(arguments(*backend, option)) == 1
    result = json.loads(capsys.readouterr().out)
    assert result['ok'] is False and '--backend rust-dos' in result['error']


def test_controller_declines_incompatible_verbs_before_running_a_saved_route(tmp_path):
    controller, _, _, session = make_controller(tmp_path, SOURCE)
    raw = {'verb': 'call', 'params': {'method': 'session.status'}}
    with controller:
        for name, verb in [('old', raw), ('outer', {'verb': 'old'})]:
            result = controller.handle({'verb': 'capture-action', 'params': {
                'name': name, 'steps': [{'verb': 'step'}, verb]}})
            assert result['ok'], result
        saved = controller.recipes_path.read_bytes()
        # The same action directory can be opened with a different backend.
        session.backend_name = 'rust-dos'
        listing = controller.handle({'verb': 'list'})['result']
        disabled = {'call', 'sample-contexts', 'invoke-native', 'native-capture-watch',
                    'capture-native-call', 'invoke-captured-call', 'serializer-candidates',
                    'serializer-discovery'}
        for key in ('builtins', 'builtin_parameters'):
            assert not disabled.intersection(listing[key])
            assert {'run', 'frame', 'expect-frame'}.issubset(listing[key])
        assert disabled == set(listing['unavailable_builtins'])
        assert {'old', 'outer'}.isdisjoint(a['name'] for a in listing['actions'])
        for request in [raw, {'verb': 'outer'}, {'verb': 'capture-action', 'params': {
                'name': 'unsupported', 'steps': [{'verb': 'step'}, raw], 'execute': True}}]:
            rejection = controller.handle(request)
            assert not rejection['ok'] and 'Rust-DOS' in rejection['error']['message']
        assert 'count' not in controller.ctx.state and session.calls == []
        assert controller.recipes_path.read_bytes() == saved
        assert controller.handle({'verb': 'step'})['ok']


@pytest.mark.parametrize('params', [{}, {'id': 'pending'}])
def test_queue_keeps_an_incompatible_task_pending(tmp_path, params):
    controller, _, _, session = make_controller(tmp_path, SOURCE)
    with controller:
        controller.ctx.work_queue('add', id='pending', operation={
            'verb': 'call', 'params': {'method': 'session.status'}})
        task = {'verb': 'run-work', 'params': params}
        record = controller.handle({'verb': 'capture-action', 'params': {
            'name': 'with-queue', 'steps': [{'verb': 'step'}, task]}})
        assert record['ok'], record
        saved = (tmp_path / 'work.z.json').read_bytes()
        session.backend_name = 'rust-dos'
        for request in [{'verb': 'with-queue'}, task]:
            response = controller.handle(request)
            assert not response['ok'] and 'Rust-DOS' in response['error']['message']
            assert (tmp_path / 'work.z.json').read_bytes() == saved
        assert session.calls == [] and 'count' not in controller.ctx.state


def test_repeated_queue_steps_check_each_ready_task_before_effects(tmp_path):
    controller, _, _, session = make_controller(tmp_path, SOURCE)
    with controller:
        controller.ctx.work_queue('add', id='first', operation={'verb': 'step'}, priority=2)
        controller.ctx.work_queue('add', id='second', operation={
            'verb': 'call', 'params': {'method': 'session.status'}})
        saved = controller.handle({'verb': 'capture-action', 'params': {
            'name': 'pair', 'steps': [{'verb': 'run-work'}, {'verb': 'run-work'}]}})
        assert saved['ok']
        before = (tmp_path / 'work.z.json').read_bytes()
        session.backend_name = 'rust-dos'
        assert not controller.handle({'verb': 'pair'})['ok']
        assert (tmp_path / 'work.z.json').read_bytes() == before
        assert 'count' not in controller.ctx.state and session.calls == []
        assert controller.handle({'verb': 'run-work', 'params': {'id': 'first'}})['ok']
        assert controller.ctx.state['count'] == 1


def test_trusted_actions_get_the_same_backend_guard(tmp_path):
    controller, _, _, session = make_controller(tmp_path, SOURCE)
    session.backend_name = 'rust-dos'
    with controller:
        for name in controller.handle({'verb': 'list'})['result']['unavailable_builtins']:
            method = getattr(controller.ctx, name.replace('-', '_'))
            args = {'call': ('session.status',), 'capture-native-call': ('unused', 0, 0)}.get(name, ())
            with pytest.raises(ValueError, match='Rust-DOS'):
                method(*args)
        assert session.calls == []


@pytest.mark.parametrize('real,native', [(False, False), (True, True)])
def test_live_rust_dos_controller_cli(tmp_path, monkeypatch, capsys, real, native):
    executable = os.environ.get('FDISBULL_NATIVE_RUST_DOS_BIN' if native else 'RUST_DOS_BIN')
    if not executable:
        pytest.skip('requires the selected Rust-DOS executable')
    game = tmp_path / 'game'
    game.mkdir()
    program = game / 'BLUE.COM'
    # BIOS mode 13h, one blue dot at the top left, then wait in the program.
    program.write_bytes(bytes.fromhex('b81300 cd10 b800a0 8ec0 26c606000001 ebfe'))
    project = tmp_path / 'live.fdb'
    with Project.create(project, program, image='com') as p:
        p.analyze()
    actions = tmp_path / 'actions.py'
    actions.write_text("""
def dot(ctx):
    sample = ctx.d.frame_probe([[0, 0]], cell_grid=[320, 200], mode13h=True)
    return dict(run=ctx.d.run_id, index=sample['samples'][0]['vram_byte'])
ACTIONS = {'dot': {'handler': dot}}
""")
    requests = [
        {'verb': 'list'}, {'verb': 'call', 'params': {'method': 'session.status'}},
        {'verb': 'call', 'params': {'method': 'agent.capabilities'}},
        {'verb': 'call', 'params': {'method': 'input.keyboard.state'}},
        {'verb': 'run', 'params': {'guest_ms': 175, 'fast_forward': False}},
        {'verb': 'dot'}, {'verb': 'frame', 'params': {'output': 'blue.png'}},
        {'verb': 'expect-frame', 'params': {'reference': 'blue.png', 'box': [0, 0, 320, 200],
                                           'comparison': 'mode13h-rgb6'}},
        {'verb': 'dot'}, {'verb': 'close'}]
    monkeypatch.setattr('sys.stdin', io.StringIO(''.join(json.dumps(q) + '\n' for q in requests)))
    args = ['z-controller', str(project), '--actions', str(actions), '--executable', executable,
            '--backend', 'rust-dos', '--deterministic', '--game-dir', str(game)]
    if real:
        args.append('--real-mode')
    if native:
        args.append('--native-extensions')
    assert main(args) == 0
    ready, *responses = map(json.loads, capsys.readouterr().out.splitlines())
    assert ready['event'] == 'ready'
    actual = ready['debugger']
    assert actual['backend'] == 'rust-dos' and actual['real_mode'] is real
    assert actual['native_extensions'] is native and actual['deterministic'] is True
    assert actual['runtime_profile'] == 'rust-dos-deterministic-v1' + ('-real' if real else '')
    assert actual['emulator_sha256'] == sha256(Path(executable).read_bytes()).hexdigest()
    if (sys.platform == 'linux' and not any(os.environ.get(k) for k in ('DISPLAY', 'WAYLAND_DISPLAY', 'WAYLAND_SOCKET'))
            and os.environ.get('XDG_SESSION_TYPE') != 'wayland'):
        assert actual['requested_sdl_video_driver'] == 'dummy'
    else:
        assert 'requested_sdl_video_driver' not in actual
    assert bool(actual['native_features']) is native
    assert all(r['ok'] for r in responses), [r.get('error') for r in responses]
    assert 'call' in responses[0]['result']['builtins']
    assert responses[0]['result']['builtin_parameters']['call']['read_only'] is True
    assert responses[1]['result']['run'] == actual['run']
    assert responses[1]['result']['state'] == 'paused'
    caps, keyboard = responses[2]['result'], responses[3]['result']
    assert caps == responses[1]['result']['capabilities']
    assert caps['native_extensions'] is native and caps['backend'] == 'rust-dos'
    assert keyboard['run'] == actual['run']
    assert keyboard['keyboard']['pending_events'] == keyboard['keyboard']['owned_keys'] == 0
    run = responses[4]['result']
    assert run['outcome'] == 'guest_time'
    assert run['fast_forward_requested'] is False and run['fast_forward_effective'] is False
    assert run['guest_stop_ns'] - run['guest_boundary_delta_ns'] == (run['guest_start_ns'] // 1_000_000 + 175) * 1_000_000
    assert responses[5]['result'] == responses[8]['result'] == {'run': actual['run'], 'index': 1}
    assert responses[7]['result']['compared_pixels'] == 64000
    assert responses[-1]['result']['closed']
    with Project(project) as p:
        record, = p.debug_runs()['runs']
        assert record['id'] == actual['run'] and record['ended']
