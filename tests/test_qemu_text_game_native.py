"""Real-game text projection, cold restore and a paired physical-key reference."""
import hashlib
import os

import pytest

from fdisbull.cli import respond
from fdisbull.debugger import DebugWorkspace
from fdisbull.progressive_scenes import resource_inventory
from fdisbull.project import Project
from fdisbull.scene_bundles import identity
from test_qemu_dos_game_parity_native import (
    _launch_qemu, _number, _play_one_move, _round_state, game_runtime,
)


# The established ATTT workload, restricted to one declared line of play.
MOVES = [('q', 'Top left', 'x        '), ('4', 'Middle left', 'x  o     '),
         ('w', 'Top middle', 'xx o     '), ('5', 'Center', 'xx oo    '),
         ('e', 'Top right', 'xxxoo    ')]


def _author(project, root, source, *, workflow_slice_ms=None):
    def memory(offset, value):
        return dict(runtime_memory=dict(binding='attt', offset=offset, length=len(value), hex=value.hex()))

    context = dict(state='ATTT game board', triggers=['original Player 1 and Player 2 keys'])
    objects = []
    previous = ' ' * 9
    for index, (key, label, board) in enumerate(MOVES):
        available = {'all': [memory(3, previous.encode()), memory(21, bytes([index]))]}
        effect = {'all': [memory(3, board.encode()), memory(21, bytes([index + 1]))]}
        if index == 4:
            effect['all'].extend([memory(17, b'\x01'), memory(19, b'\x01\x00')])
        objects.append(dict(name=f'square-{index}', context=context, visible=available, ready=available,
            enabled={'constant': True}, action=dict(kind='press', key=key, modifiers=[], hold_ms=80, gap_ms=80),
            guest_ms=750, timeout_ms=8000, outcome_phase='state', outcome=effect))
        if workflow_slice_ms is not None:
            objects[-1]['workflow_slice_ms'] = workflow_slice_ms
        previous = board
    scene = project.debug_save_scene('board', dict(format='fdisbull-scene-3',
        observation_profile=dict(kind='runtime-memory', version=1),
        action_profile=dict(kind='qemu-virtual-keyboard', version=1),
        context=context, match=memory(0, source[:3]), objects=objects))
    actions, public = [], []
    for index, obj in enumerate(scene['definition']['objects']):
        name = f'move-{index}'
        actions.append(dict(name=name, kind='scene', scene_revision=scene['id'], object_id=obj['id'],
            dependencies=[dict(name='board-layout', status='resolved', evidence=['ATTT fixture'])],
            evidence=['ATTT documented physical keys and paired round']))
        public.append(dict(id=name, label=MOVES[index][1], aliases=[], description='Available square.',
            inventory=False, scene_object=obj['id'], bindings=[
                dict(verb='play', item=None, action=name, dispatch=dict(kind='scene'))]))
    workflow = project.debug_save_workflow('round', dict(format='fdisbull-progressive-workflow-2',
        source=identity(project, 1), inventory=resource_inventory(root, engine='DOS', profile='ATTT',
        adapter='qemu-dos'), research=[], actions=actions), resource_root=root)
    return project.debug_save_text_projection('board-text', dict(format='fdisbull-text-projection-2',
        workflow_revision=workflow['id'], contexts=[dict(id='board', title='Tic-Tac-Toe',
        description='One line of play.', scene_revision=scene['id'], partial=True, objects=public)]))['id']


def _bind(debug, source):
    base = _number(debug.dos_process_info()['source_mapping']['runtime_base'])
    return debug.bind_runtime_memory('attt', base, length=22, expected_hex=source[:3].hex(),
        space='physical', provenance=dict(sha256=hashlib.sha256(source).hexdigest(), layout='ATTT data'))


def _public(debug, projection, root, request=None):
    params = dict(project=str(debug.project.path), run=debug.run_id, projection=projection, resource_root=str(root))
    if request is not None:
        params['request'] = request
    workspace = DebugWorkspace()
    workspace.sessions[debug.run_id] = debug
    try:
        method = 'debug-text-observe' if request is None else 'debug-text-act'
        reply = respond(dict(method=method, params=params), debugger=workspace)
        assert reply['ok'], reply
        return reply['result']
    finally:
        workspace.sessions.clear()


def _command(debug, projection, root, index):
    view = _public(debug, projection, root)
    assert view['complete'] and view['policy']['fair_play'], view
    assert [obj['label'] for obj in view['objects']] == [MOVES[index][1]], view
    assert view['objects'][0]['verbs'] == ['play']
    return dict(verb='play', target=view['objects'][0]['id'], context_token=view['context']['token'])


def _reset_and_exit(debug, *, qemu):
    # A won round is still inside the game's blocking keyboard path. Verify
    # guest completion instead of relying on the debugger to interrupt it.
    _play_one_move(debug, 'space', qemu=qemu)
    assert _round_state(debug, qemu=qemu) == dict(board=' ' * 9, player=2, winner=0,
                                                starts=2, wins=[1, 0], turns=0)
    debug.keyboard_press('escape', hold_ms=80, gap_ms=80)
    ended = debug.run(timeout_ms=5000) if qemu else debug.run(
        timeout_ms=5000, guest_ms=750, fast_forward=True)
    assert ended['outcome'] == 'guest_exit'
    code = (ended['process']['termination']['code'] if qemu else
            ended['session']['stop_reason']['guest_exit']['requested_exit_code'])
    assert code == 0


def test_tic_tac_toe_text_round_rebind_and_reject_stale_token(tmp_path, game_runtime):
    tool = os.environ.get('FDISBULL_QEMU_IMG')
    if not tool:
        if os.environ.get('FDISBULL_REQUIRE_QEMU_DOS_OS') == '1':
            pytest.fail('A checkpoint tool is required for the paired text round')
        pytest.skip('Set FDISBULL_QEMU_IMG for the paired text round')
    game = tmp_path / 'game'
    game.mkdir()
    source = game / 'ATTT.COM'
    original = game_runtime['source_bytes']
    source.write_bytes(original)
    database = tmp_path / 'text.fdb'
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
        with _launch_qemu(project, game, game_runtime, checkpoint_tool=tool) as debug:
            debug.spatial_policy('physical', fair_play=True)
            assert debug.clock_advance(750_000_000, timeout_ms=5000)['clock_budget']['deadline_reached']
            first_binding = _bind(debug, original)
            for index in range(4):
                command = _command(debug, projection, game, index)
                reply = _public(debug, projection, game, command)
                assert reply['status'] == 'success', reply
                assert _round_state(debug, qemu=True) == reference[index]
            stale = _command(debug, projection, game, 4)
            saved = debug.save_state('attt.state')
            first_owner = debug.vm.process
        assert first_owner.poll() == 0

    with Project(database) as project:
        with _launch_qemu(project, game, game_runtime, checkpoint_tool=tool) as debug:
            debug.spatial_policy('physical', fair_play=True)
            old = debug.vm.process
            assert debug.load_state(saved['artifact'])['source_binding_restored']
            assert old.poll() == 0 and _round_state(debug, qemu=True) == reference[3]
            assert _public(debug, projection, game)['complete'] is False
            assert _bind(debug, original)['id'] != first_binding['id']
            before = debug.clock_observe()['virtual_ns']
            assert _public(debug, projection, game, stale)['status'] == 'rejected'
            assert _round_state(debug, qemu=True) == reference[3]
            assert debug.clock_observe()['virtual_ns'] == before
            command = _command(debug, projection, game, 4)
            assert _public(debug, projection, game, command)['status'] == 'success'
            win = _round_state(debug, qemu=True)
            assert win == reference[-1] == dict(board='xxxoo    ', player=1, winner=1,
                                               starts=1, wins=[1, 0], turns=5)
            view = _public(debug, projection, game)
            assert view['complete'] and view['objects'] == []
            _reset_and_exit(debug, qemu=True)
            restored_owner = debug.vm.process
        assert restored_owner.poll() == 0
        receipts = project.debug_workflow_receipts('round')
        assert [r['status'] for r in receipts] == ['started', 'returned'] * 5
        assert all(r['result']['input']['completed'] for r in receipts[1::2])
    assert source.read_bytes() == original
    assert hashlib.sha256(game_runtime['boot_image'].read_bytes()).hexdigest() == game_runtime['boot_sha256']
