"""Interrupt a saved held-key route inside the authored MOVE.COM IRQ handler."""
from hashlib import sha256
import json

from fdisbull.project import Project
from support.dos_process_fixture import digest
from test_qemu_clock_budget_native import clock_disk, clock_runtime
from test_qemu_movement_native import launch, state


def _check_stop(debug, report, point, pc, static, qemu):
    assert not report['ok'] and report['completed_steps'] == 0 and report['requested_steps'] == 2
    step, = report['steps']
    assert step['op'] == 'move' and not step['ok'] and step['index'] == 0
    assert step['error'] == report['error'] and step['error']['message'] == 'Semantic input did not complete'
    assert report['input_cleanup'] is None  # The movement already retired its owner.
    move = step['result']
    assert move['outcome'] == 'stopped' and not move['ok'] and not move['complete']
    assert move['polls'] == [move['initial_observation']]
    initial = move['initial_observation']['values']
    assert initial['position'] == initial['held'] == initial['makes'] == initial['breaks'] == 0
    assert initial['settled'] == 1
    cleanup = move['cleanup']
    assert cleanup['attempted'] and not cleanup['settled'] and not cleanup.get('runs')
    assert 'macro' not in cleanup and move['cleanup_guest_elapsed_ms'] == 0
    assert 'no cleanup guest execution' in cleanup['reason']
    stop = move['stop_result']
    assert move['runs'] == [stop] and stop['outcome'] == 'breakpoint' and not stop['timed_out']
    reason = stop['session']['stop_reason']
    assert reason['kind'] == 'breakpoint'
    start = move['start_result']
    assert start['ok'] and not start['cleanup'] and start['name'] == 'start'
    down, = start['execution']['steps']
    assert down['ok'] and down['op'] == 'keyboard.key-down'
    lease = start['outputs']['held']
    assert lease and down['result']['lease'] == lease
    pending = start['input_after']
    assert pending['available']
    if qemu:
        assert reason['breakpoint_ids'] == [point] and int(stop['registers']['linear_pc'], 16) == pc
        assert cleanup['stop'] == stop and move['clock_progress_complete']
        physical = pending['physical']
        assert physical['pending_edges'] == len(physical['leases']) == 1
        assert physical['pending'][0]['lease'] == lease
        assert physical['leases'][lease]['key'] == 'a' and physical['leases'][lease]['release'] is None
        arm, delivered = move['start_input_schedule'], stop['input_delivery']
        assert arm['state'] == 'armed' and delivered['state'] == 'dispatched'
        assert delivered['token'] == arm['token'] and arm['edge_count'] == delivered['edge_count'] == 1
        assert delivered['sequences'] == arm['sequences'] == [down['result']['sequence']]
        retired = debug.input_state()
        assert not retired['valid'] and not retired['leases'] and not retired['pending_edges']
        assert retired['invalidated_leases'] == 1 and retired['invalidated_edges'] == 0
    else:
        assert reason['breakpoint_id'] == point and int(reason['project_address'], 16) == static
        location = reason['address']
        assert int(location['segment'], 16) * 16 + int(location['offset'], 16) == pc
        # The DOSBox bridge holds the lease before it dispatches the make.
        # Native device reset belongs to shutdown.
        assert pending['host_owned_keys'] == ['a'] and pending['keyboard']['pending_events'] == 1
        assert debug.close_receipt['closed'] and debug.close_receipt['process_reaped']
    return move


def _reopened(database, run, after, report, move, qemu):
    with Project(database) as project:
        row, = project.debug_runs()['runs']
        assert row['id'] == run and row['ended']
        events = project.debug_events(run, after=after)['events']
        assert len(events) < 1000
        operations = [item['operation'] for item in events]
        assert operations.count('machine-run' if qemu else 'run') == 1
        assert operations.count('machine-clock-advance') == int(qemu)
        assert operations.count('macro') == 1
        assert operations.count('keyboard.key_down' if qemu else 'keyboard.down') == 1
        assert not {'keyboard.up', 'keyboard.key_up', 'machine-step', 'step'}.intersection(operations)
        saved, = [e['evidence'] for e in events if e['operation'] == 'movement']
        artifacts = {item['id']: item for item in project.debug_artifacts(run=run)['artifacts']}
        assert artifacts[report['script_artifact']]['sha256'] == report['script_sha256']
        assert sha256(json.dumps(saved, indent=2).encode()).hexdigest() == artifacts[move['artifact']]['sha256']
        for result, kind in ((move, 'movement-result'), (report, 'script-result')):
            item = artifacts[result['artifact']]
            body = {k: v for k, v in result.items() if k != 'artifact'}
            assert item['kind'] == kind and item['sha256'] == sha256(json.dumps(body, indent=2).encode()).hexdigest()
        return row['metadata']['source_sha256']


def test_paired_script_move_preserves_first_irq_stop(tmp_path, clock_runtime, clock_disk, record_property):
    sources = []
    for backend in ('dosbox', 'qemu'):
        qemu = backend == 'qemu'
        root = tmp_path / backend
        root.mkdir()
        with launch(root, clock_runtime, clock_disk, backend) as (project, debug, symbols, address, bound, selected):
            owner = debug.vm.process if qemu else debug.rpc.process
            run, database = debug.run_id, project.path
            assert state(debug, bound)['count'] == 0
            pc = address('irq_fence')
            static = project.regions(1)[0].start + symbols['irq_fence'] - 0x100
            if not qemu:
                project.analyze(start=hex(static), max_instructions=1)
            point = debug.breakpoint(pc if qemu else hex(static))['breakpoint_id']
            script = dict(format='fdisbull-script-1', steps=[
                dict(op='move', **selected), dict(op='run', guest_ms=1, timeout_ms=1000)])
            if qemu:
                script['backend'] = 'qemu-dos'
            stored = project.debug_save_script('irq-stop.json', script)
            after = project.debug_events(run)['events'][-1]['sequence']
            report = debug.script(script_id=stored['script_id'], timeout_ms=20000)
            assert report['script_sha256'] == stored['sha256']
            assert debug.closed and owner.poll() == 0
            move = _check_stop(debug, report, point, pc, static, qemu)
            executable = (debug.metadata['runtime_inputs']['qemu_image']['sha256'] if qemu
                          else debug.metadata['emulator_sha256'])
            record_property(backend + '_executable_sha256', executable)
            record_property(backend + '_stop_offset', symbols['irq_fence'])
            record_property(backend + '_movement_runs', len(move['runs']))
            record_property(backend + '_cleanup_guest_ms', move['cleanup_guest_elapsed_ms'])
        sources.append(_reopened(database, run, after, report, move, qemu))
        assert sources[-1] == digest(root / 'MOVE.COM')
    assert sources[0] == sources[1]
    assert digest(clock_disk['image']) == clock_disk['prepared_sha256']
    record_property('source_sha256', sources[0])
