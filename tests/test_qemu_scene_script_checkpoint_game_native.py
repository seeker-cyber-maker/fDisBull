"""Two ATTT runs and one native replacement. Compare state after every key."""
import hashlib
import os

import pytest

from fdisbull.cli import public_addresses
from fdisbull.project import Project
from fdisbull.qemu_clock import clock_timer_stop_is_ordinary
from test_qemu_dos_game_parity_native import _launch_qemu, _round_state, _text_screen, qemu_game_runtime
from test_qemu_scene_act_native import Observer, artifact, invoke_json, stable_clock, stored_script
from test_qemu_scene_script_game_native import _states
from test_qemu_text_game_native import _author, _bind, _public, _reset_and_exit


def _save(project, name, steps):
    doc = dict(format='fdisbull-script-1', backend='qemu-dos', steps=steps)
    return project.debug_save_script(name + '.json', doc), doc


def _dispatch(debug, directory, name, route, reports):
    saved, doc = route
    with Observer(debug, directory) as observed:
        reply, _ = invoke_json(debug, debug.project, observed, directory, request_id=name,
            method='debug-script', parameters=dict(script_id=saved['script_id'], timeout_ms=45000),
            export_name=name + '-export.json', require_export=False)
        assert reply['ok'], reply
        records = observed.records
        assert len(records['scripts']) == 1
        report = records['scripts'][0]['result']
        assert reply['result'] == public_addresses(report)
        stored_script(debug.project, saved, doc, report)
        reports.append((saved, doc, report))
        assert not records['cancels'] and not records['releases']
        return report, records


def _restore_route(project, source, checkpoint, observe, play):
    # Use the restored process's verified address. Neither the old run's RAM
    # binding nor a guessed fixed COM load address can authorize this read.
    rebind = dict(op='bind-runtime-memory', name='attt', length=22, space='physical',
        address='$loaded.process.source_mapping.runtime_base', expected_hex=source[:3].hex(),
        provenance=dict(sha256=hashlib.sha256(source).hexdigest(), layout='ATTT data'))
    return _save(project, 'restore', [
        observe, {'op': 'load-state', 'artifact': checkpoint, 'timeout_ms': 30000, 'as': 'loaded'},
        dict(op='assert', value='$loaded.source_binding_restored', equals=True),
        rebind, dict(observe, **{'as': 'fresh'}), dict(op='clock-observe'),
        play, observe, play])


def _play_checkpoint_round(tmp_path, qemu_game_runtime, *, workflow_slice_ms=None):
    tool = os.environ.get('FDISBULL_QEMU_IMG')
    if not tool:
        if os.environ.get('FDISBULL_REQUIRE_QEMU_DOS_OS') == '1':
            pytest.fail('ATTT checkpoint continuity requires qemu-img')
        pytest.skip('Set FDISBULL_QEMU_IMG for ATTT checkpoint continuity')
    game = tmp_path / 'game'
    game.mkdir()
    source = game / 'ATTT.COM'
    original = qemu_game_runtime['source_bytes']
    source.write_bytes(original)
    database = tmp_path / 'continuity.fdb'
    with Project.create(database, source, image='com') as project:
        project.analyze(max_instructions=4096)
        projection = _author(project, game, original, workflow_slice_ms=workflow_slice_ms)
        locator = dict(projection=projection, resource_root=str(game))
        observe = {'op': 'text-observe', 'as': 'view', **locator}
        play = dict(op='text-act', **locator, request=dict(verb='play', item=None,
            target='$view.objects.0.id', context_token='$view.context.token'))
        move = [observe, dict(op='assert', value='$view.policy.fair_play', equals=True), play,
                dict(op='runtime-memory', binding='attt', offset=3, length=9)]
        ordinary = _save(project, 'move', move)
        fork = _save(project, 'fork', move + [observe, dict(op='save-state', name='after-two.qcow2')])
        win = _save(project, 'win', move + [
            dict(op='clock-advance', delta_ns=750_000_000, timeout_ms=5000),
            observe, dict(op='assert', value='$view.objects', equals=[])])

    expected = list(_states())
    reports, branches, epochs = [], [], []
    for branch in ('uninterrupted', 'restored'):
        states = []
        with Project(database) as project:
            with _launch_qemu(project, game, qemu_game_runtime, checkpoint_tool=tool) as debug:
                debug.spatial_policy('physical', fair_play=True)
                assert clock_timer_stop_is_ordinary(debug.clock_advance(750_000_000, timeout_ms=5000))
                binding = _bind(debug, original)
                for turn, key in enumerate('q4w5e', 1):
                    route = win if turn == 5 else fork if turn == 2 and branch == 'uninterrupted' else ordinary
                    result, records = _dispatch(debug, tmp_path, f'{branch}-{turn}', route, reports)
                    assert result['ok'], result['error']
                    assert len(records['actions']) == len(records['presses']) == 1
                    action = records['actions'][0]['result']
                    assert action['plan']['press']['key'] == key
                    assert action['before']['observation_context']['capture_epoch'] == binding['identity']['epoch']
                    epochs.append((debug.run_id, binding['identity']['epoch']))
                    board = result['steps'][3]['result']
                    assert board['binding'] == binding['id']
                    state = _round_state(debug, qemu=True)
                    assert state == expected[turn - 1]
                    assert bytes.fromhex(board['hex']).decode('ascii') == state['board']
                    states.append(state)
                    if turn != 2:
                        continue
                    if branch == 'uninterrupted':
                        checkpoint = result['steps'][-1]['result']['artifact']
                        fork_clock = debug.clock_observe()['virtual_ns']
                        fork_binding = binding['id']
                        restore = _restore_route(project, original, checkpoint, observe, play)
                        continue

                    prior = debug.vm.process
                    stale_binding = binding['id']
                    refused, trace = _dispatch(debug, tmp_path, 'restore', restore, reports)
                    assert not refused['ok'] and refused['completed_steps'] == 6, refused['error']
                    assert len(refused['steps']) == 7
                    old, loaded, _, binding, fresh, clock, refusal = [s['result'] for s in refused['steps']]
                    assert prior.poll() == 0 and debug.vm.process is not prior
                    assert loaded['origin_run'] == epochs[0][0] != debug.run_id
                    assert loaded['artifact'] == checkpoint and not loaded['host_files_restored']
                    assert loaded['capture_epoch'] == binding['identity']['epoch'] != epochs[-1][1]
                    assert len({fork_binding, stale_binding, binding['id']}) == 3
                    assert old['objects'][0]['label'] == fresh['objects'][0]['label'] == 'Top middle'
                    assert old['context']['token'] != fresh['context']['token']
                    assert old['objects'][0]['id'] != fresh['objects'][0]['id']
                    assert refusal['status'] == 'rejected'
                    assert not any(trace[k] for k in ('runs', 'actions', 'presses'))
                    assert clock['virtual_ns'] == fork_clock
                    with pytest.raises(ValueError, match='invalidated'):
                        debug.runtime_memory(stale_binding, length=1)
                    with Observer(debug, tmp_path) as seen:
                        mixed = dict(verb='play', target=old['objects'][0]['id'],
                                     context_token=fresh['context']['token'])
                        assert _public(debug, projection, game, mixed)['status'] == 'incomplete'
                        assert not any(seen.records[k] for k in ('runs', 'actions', 'presses', 'executions'))
                    assert stable_clock(debug.clock_observe()) == stable_clock(clock)
                    assert _round_state(debug, qemu=True) == state
                    assert len(project.debug_workflow_receipts('round')) == 14

                assert clock_timer_stop_is_ordinary(result['steps'][4]['result'])
                screen = _text_screen(debug, qemu=True, diagnostic_dir=tmp_path, label=branch)
                assert 'WINS' in screen
                branches.append((states, screen))
                _reset_and_exit(debug, qemu=True)
                owner = debug.vm.process
            assert owner.poll() == 0
    assert branches[0] == branches[1]
    with Project(database) as project:
        for saved, doc, report in reports:
            stored_script(project, saved, doc, report)
        snapshot = artifact(project, checkpoint)
        assert snapshot['kind'] == 'state' and snapshot['sha256'] == loaded['sha256']
        assert snapshot['run'] == loaded['origin_run']
        receipts = project.debug_workflow_receipts('round')
        assert [r['status'] for r in receipts] == ['started', 'returned'] * 10
        assert len({r['attempt'] for r in receipts}) == 10
        polls = []
        for row, (run, epoch) in zip(receipts[1::2], epochs, strict=True):
            action = row['result']
            assert action['run'] == run and action['before']['observation_context']['capture_epoch'] == epoch
            assert action['input']['completed'] and action['effect']['matched']
            assert project.debug_scene_observation(action['observation'])['result'] == action
            wait = action['action_wait']
            assert wait['input_plan']['requested_slice_ns'] == (workflow_slice_ms or 10) * 1_000_000
            assert action['plan']['timeout_ms'] == 8000 and action['plan']['guest_ms'] == 750
            assert wait['guest_budget_overshoot_ms'] == 0
            assert len(wait['runs']) == len(wait['polls']) > 0
            polls.append(len(wait['polls']))
    assert source.read_bytes() == original
    assert hashlib.sha256(qemu_game_runtime['boot_image'].read_bytes()).hexdigest() == qemu_game_runtime['boot_sha256']
    return branches[0], polls


def test_attt_script_checkpoint_continuity(tmp_path, qemu_game_runtime):
    _play_checkpoint_round(tmp_path, qemu_game_runtime)


def test_attt_script_explicit_stable_board_interval(tmp_path, qemu_game_runtime, record_property):
    # ATTT retains each board until the next key. Recheck the full original
    # and restored route at a different point on the guest clock.
    (states, screen), polls = _play_checkpoint_round(tmp_path, qemu_game_runtime, workflow_slice_ms=100)
    assert states == list(_states()) and 'WINS' in screen
    assert len(polls) == 10 and all(1 <= count <= 7 for count in polls)
    assert polls[2:5] == polls[7:10]
    record_property('attt_workflow_slice_ms', 100)
    record_property('attt_workflow_polls', ','.join(str(value) for value in polls))
    record_property('attt_workflow_source_sha256', hashlib.sha256(qemu_game_runtime['source_bytes']).hexdigest())
