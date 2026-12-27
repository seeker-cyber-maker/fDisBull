"""One fresh, original ATTT.COM round through cold, public saved-script IDs."""
import hashlib

from fdisbull.cli import public_addresses
from fdisbull.project import Project
from fdisbull.qemu_clock import clock_timer_stop_is_ordinary
from test_qemu_dos_game_parity_native import _launch_qemu, _round_state, _text_screen, qemu_game_runtime
from test_qemu_scene_act_native import Observer, invoke_json, stable_clock, stored_script
from test_qemu_text_game_native import _author, _bind, _public, _reset_and_exit


# Independent of the scene predicates and MOVES. Apply the two players' key
# maps to a blank board and derive the turn and winner from the played cells.
def _states():
    cells = [' '] * 9
    lines = [(0, 1, 2), (3, 4, 5), (6, 7, 8), (0, 3, 6),
             (1, 4, 7), (2, 5, 8), (0, 4, 8), (2, 4, 6)]
    for turn, index in enumerate((0, 3, 1, 4, 2), 1):
        mark = 'xo'[(turn - 1) % 2]
        assert cells[index] == ' '
        cells[index] = mark
        won = any(all(cells[i] == mark for i in line) for line in lines)
        player = 1 if mark == 'x' else 2
        yield dict(board=''.join(cells), turns=turn, winner=player if won else 0,
                   starts=1, player=player if won else 3 - player,
                   wins=[int(won and player == p) for p in (1, 2)])


def _routes(project, game, source):
    projection = _author(project, game, source)
    locator = dict(projection=projection, resource_root=str(game))
    observe = {'op': 'text-observe', 'as': 'view', **locator}
    play = dict(op='text-act', **locator, request=dict(verb='play', item=None,
                target='$view.objects.0.id', context_token='$view.context.token'))
    # Changing the policy without advancing the guest invalidates this token.
    # A valid suffix would play a move if rejection ever fell through.
    stale = [observe, dict(op='spatial-policy', mode='physical', fair_play=True), play, observe, play]
    game_steps = []
    for label, state in zip(('Top left', 'Middle left', 'Top middle', 'Center', 'Top right'),
                            _states(), strict=True):
        game_steps.extend([observe, dict(op='assert', value='$view.objects.0.label', equals=label),
            dict(op='assert', value='$view.policy.fair_play', equals=True), play,
            {'op': 'runtime-memory', 'binding': 'attt', 'offset': 3, 'length': 9, 'as': 'board'},
            dict(op='assert', value='$board.hex', equals=state['board'].encode().hex())])
    # A winning RAM predicate can precede completion of DOS text output.
    # Budget a separate, input-free draw interval and stop on an early return.
    game_steps.extend([
        {'op': 'clock-advance', 'delta_ns': 750_000_000, 'timeout_ms': 5000, 'as': 'draw'},
        dict(op='assert', value='$draw.clock_budget.deadline_reached', equals=True),
        observe, dict(op='assert', value='$view.objects', equals=[])])
    routes = {}
    for name, steps in [('stale', stale), ('game', game_steps)]:
        doc = dict(format='fdisbull-script-1', backend='qemu-dos', steps=steps)
        routes[name] = (project.debug_save_script(name + '.json', doc), doc)
    return projection, routes


def test_native_attt_cold_saved_scripts_reject_stale_then_win_and_exit(tmp_path, qemu_game_runtime):
    game = tmp_path / 'game'
    game.mkdir()
    source = game / 'ATTT.COM'
    original = qemu_game_runtime['source_bytes']
    source.write_bytes(original)
    database = tmp_path / 'attt.fdb'
    with Project.create(database, source, image='com') as project:
        project.analyze(max_instructions=4096)
        projection, routes = _routes(project, game, original)

    reports = {}
    with Project(database) as project:
        assert {s['id'] for s in project.debug_scripts()['scripts']} == {s['script_id'] for s, _ in routes.values()}
        with _launch_qemu(project, game, qemu_game_runtime) as debug:
            process = debug.vm.process
            debug.spatial_policy('physical')
            assert debug.clock_advance(750_000_000, timeout_ms=5000)['clock_budget']['deadline_reached']
            initial = dict(board=' ' * 9, player=1, winner=0, starts=1, wins=[0, 0], turns=0)
            assert _round_state(debug, qemu=True) == initial
            assert not _public(debug, projection, game)['complete']
            binding = _bind(debug, original)
            before = stable_clock(debug.clock_observe())
            with Observer(debug, tmp_path) as observed:
                def dispatch(name):
                    saved, doc = routes[name]
                    count = len(observed.records['scripts'])
                    reply, export = invoke_json(debug, project, observed, tmp_path, request_id=name,
                        method='debug-script', parameters=dict(script_id=saved['script_id'], timeout_ms=30000),
                        export_name=name + '-export.json', require_export=name == 'game')
                    assert reply['ok'], reply
                    assert len(observed.records['scripts']) == count + 1
                    result = observed.records['scripts'][-1]['result']
                    assert reply['result'] == public_addresses(result)
                    stored_script(project, saved, doc, result)
                    reports[name] = result
                    return result

                refused = dispatch('stale')
                assert not refused['ok'] and refused['completed_steps'] == 2
                assert len(refused['steps']) == 3 and refused['steps'][-1]['result']['status'] == 'rejected'
                assert all(not observed.records[key] for key in ('actions', 'presses', 'runs', 'executions'))
                assert not project.debug_workflow_receipts('round')
                assert stable_clock(debug.clock_observe()) == before and _round_state(debug, qemu=True) == initial
                result = dispatch('game')
                assert result['ok'] and result['completed_steps'] == result['requested_steps'] == 34, result['error']
                draw = result['steps'][-4]['result']
                assert clock_timer_stop_is_ordinary(draw) and not draw.get('hook_hits')
                assert not draw.get('input_delivery')
                assert len(observed.records['actions']) == len(observed.records['presses']) == 5
                assert not observed.records['cancels'] and not observed.records['releases']
                assert [row['result']['plan']['press']['key'] for row in observed.records['actions']] == list('q4w5e')
                reads = [row['result'] for row in result['steps'] if row['op'] == 'runtime-memory']
                for read, expected in zip(reads, _states(), strict=True):
                    assert read['binding'] == binding['id'] and bytes.fromhex(read['hex']).decode() == expected['board']
            assert _round_state(debug, qemu=True) == list(_states())[-1]
            assert 'WINS' in _text_screen(debug, qemu=True, diagnostic_dir=tmp_path, label='win')
            _reset_and_exit(debug, qemu=True)
        assert process.poll() == 0

    # Check the original declarations, route artifacts and post-action evidence
    # again without a live controller or replaying any guest inputs.
    with Project(database) as project:
        for name, (saved, doc) in routes.items():
            stored_script(project, saved, doc, reports[name])
        receipts = project.debug_workflow_receipts('round')
        assert [r['status'] for r in receipts] == ['started', 'returned'] * 5
        assert len({r['attempt'] for r in receipts}) == 5
        for row in receipts[1::2]:
            result = row['result']
            assert result['input']['completed'] and result['effect']['matched']
            assert project.debug_scene_observation(result['observation'])['result'] == result
    assert source.read_bytes() == original
    assert hashlib.sha256(qemu_game_runtime['boot_image'].read_bytes()).hexdigest() == qemu_game_runtime['boot_sha256']
