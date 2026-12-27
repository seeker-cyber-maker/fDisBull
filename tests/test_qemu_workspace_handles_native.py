"""Check aliased and independent file positions across full DOS experiment restores."""
import json
import os
from pathlib import Path
import sys

import pytest

from fdisbull.project import Project
from support.dos_guest_receiver import receive
from support.dos_process_fixture import digest
from support.dos_workspace_slots import LEFT, RIGHT, slots
from test_qemu_dos_workspace_native import _inputs, _launch, _mz, _open, _runtime_base, _word
from test_qemu_workspace_history_native import _bytes, _exit, _park


def _verify_positions(info, handles, epoch):
    assert info['format'] == 'fdisbull-freedos-file-positions-1'
    assert info['capture_epoch'] == epoch and info['system_dirty_buffers'] > 0
    assert info['flush_boundary'] == 'unknown'
    left, duplicate, right = handles
    actual = {row['sft_index']: row for row in info['cursors'] if row['dos_name'] == 'SLOT.DAT'}
    assert set(actual) == {left['sft_index'], right['sft_index']}
    for original, aliases in ((left, [left['handle'], duplicate['handle']]), (right, [right['handle']])):
        cursor = actual[original['sft_index']]
        assert cursor['handles'] == sorted(aliases) and cursor['path'] is None
        for key in ('references', 'position', 'size', 'access', 'drive'):
            assert cursor[key] == original[key]


def _reopen_server(runtime, database, directory, generation, experiment, handles):
    # The command server owns a new process and cannot reopen the moved input.
    from test_qemu_game_cli_native import _end, _server

    with _server(database, database.parent / 'server.log', []) as (call, request):
        run = call('debug-launch', game_dir=str(directory), backend='qemu-dos',
                   executable=runtime['qemu'], qemu_transport='pipe', boot_timeout_ms=60000,
                   freedos_runtime=runtime['FDISBULL_FREEDOS_RUNTIME'],
                   dos_mcopy=runtime['FDISBULL_QEMU_DOS_MCOPY'], dos_generation=generation,
                   qemu_firmware=runtime['FDISBULL_QEMU_DOS_FIRMWARE'],
                   qemu_checkpoint_tool=runtime['FDISBULL_QEMU_IMG'])['run']
        initial = call('debug-dos-process', run=run)
        result = call('debug-restore-experiment', run=run, experiment=experiment)
        assert result['source_binding_restored']
        epoch = call('debug-dos-process', run=run)['capture_epoch']
        assert epoch != initial['capture_epoch']
        plain = call('debug-workspace-status', run=run)
        assert 'guest_files' not in plain
        original = call('debug-registers', run=run)
        invalid = request('debug-workspace-status', project=str(database), run=run, include_guest_files=1)
        assert not invalid['ok'] and 'include_guest_files' in json.dumps(invalid['error'])
        observed = call('debug-workspace-status', run=run, include_guest_files=True)
        info = observed.pop('guest_files')
        assert info['run'] == run and info['linear_pc'] == original['linear_pc']
        assert observed == plain and call('debug-registers', run=run) == original
        _verify_positions(info, handles, epoch)
        stopped = call('debug-run', run=run, timeout_ms=15000)
        assert stopped['outcome'] == 'breakpoint'
        point, = stopped['session']['stop_reason']['breakpoint_ids']
        call('debug-delete-breakpoint', run=run, breakpoint_id=point)
        closed = call('debug-workspace-status', run=run, include_guest_files=True)['guest_files']
        assert not [row for row in closed['cursors'] if row['dos_name'] == 'SLOT.DAT']
        assert closed['flush_boundary'] == 'unknown'
        done = call('debug-run', run=run, timeout_ms=10000)
        assert done['outcome'] == 'guest_exit' and done['process']['termination']['code'] == 42
        _end(call, run)


def _boundary(debug, addresses):
    assert _word(debug, addresses['status']) == 1
    assert _bytes(debug, addresses['observed'], 12) == bytes(12)
    opened = _open(debug)
    handles = {h['handle']: h for h in opened['handles'] if h['dos_name'] == 'SLOT.DAT'}
    assert len(handles) == 3 and opened['dirty_buffer_count'] > 0
    left, alias, right = (handles[_word(debug, addresses[k])] for k in ('left', 'alias', 'right'))
    assert left['handle'] != alias['handle']
    assert left['sft_index'] == alias['sft_index'] != right['sft_index']
    assert all(h['path'] is None and h['access'] == 'read-write' for h in handles.values())
    assert [(h['references'], h['position'], h['size']) for h in (left, alias, right)] == [
        (2, 2, len(LEFT)), (2, 2, len(LEFT)), (1, 511, len(RIGHT))]
    # An SFT basename does not identify which directory contains the file.
    grouped = [left, alias, right]
    info = debug.workspace_status(include_guest_files=True)['guest_files']
    _verify_positions(info, grouped, debug.dos_process_info()['capture_epoch'])
    return grouped


def _expect(arm, choice):
    assert arm['ok'] and arm['complete']
    left = b'L>' + choice + b'def'
    right = b'R' + choice.upper() + b'!3'
    assert bytes.fromhex(arm['memory'][0]['hex']) == b'd3' + left + right
    assert arm['memory'][1]['hex'] == '0200'


def _cold(control):
    directory = Path(control['directory'])
    assert not directory.exists()
    addresses = control['addresses']
    candidate = control['candidate']
    with Project(control['database']) as project:
        with _launch(project, _inputs(), directory, generation=control['generation']) as debug:
            assert debug.workspace_read(r'LEFT\SLOT.DAT')['data'] == b'------'
            assert debug.workspace_read(r'RIGHT\SLOT.DAT')['data'] == RIGHT
            started = debug.vm.process
            observed = debug.compare_experiment(control['experiment'], layers=[candidate], timeout_ms=60000)
            assert observed['ok'] and observed['baseline_restored'], observed['error']
            assert started.poll() == 0 and observed['comparison']['complete']
            assert observed['comparison']['observed_difference'] is True
            _expect(observed['baseline'], b'a')
            _expect(observed['layer'], b'b')
            assert _boundary(debug, addresses) == control['handles']

            # The second comparison deliberately fails only after the candidate
            # has closed both files and read the resulting bytes back from DOS.
            failed = debug.compare_experiment(control['guard'], layers=[candidate], timeout_ms=60000)
            assert not failed['ok'] and failed['baseline_restored']
            assert failed['error']['type'] == 'ScriptFailure' and failed['error']['trial'] == 'layer'
            assert failed['error']['step'] == failed['layer']['error']
            assert failed['error']['step']['index'] == 2 and failed['error']['step']['op'] == 'assert'
            assert 'restore_error' not in failed
            _expect(failed['baseline'], b'a')
            assert not failed['layer']['ok'] and not failed['comparison']['complete']
            assert _boundary(debug, addresses) == control['handles']

            stopped = debug.run(timeout_ms=15000)
            assert stopped['outcome'] == 'breakpoint'
            assert int(debug.registers()['linear_pc'], 0) == addresses['done']
            assert _word(debug, addresses['status']) == 2
            assert _bytes(debug, addresses['observed'], 12) == b'd3L>adefRA!3'
            assert not [h for h in _open(debug)['handles'] if h['dos_name'] == 'SLOT.DAT']
            point, = stopped['session']['stop_reason']['breakpoint_ids']
            debug.delete_breakpoint(point)
            debug.workspace_seal(timeout_ms=60000)
            assert debug.workspace_read(r'LEFT\SLOT.DAT')['data'] == b'L>adef'
            assert debug.workspace_read(r'RIGHT\SLOT.DAT')['data'] == RIGHT[:510] + b'RA!' + RIGHT[513:]
            assert debug.workspace_read(r'LEFT\SLOT.DAT', control['generation'])['data'] == b'------'
            owner = debug.vm.process
            _exit(debug)
        assert owner.poll() == 0
    assert not directory.exists()
    return dict(pid=os.getpid(), comparison=observed['artifact'], failed=failed['artifact'])


@pytest.mark.parametrize('image', ['com', 'mz'])
def test_cold_aliased_handles_and_failed_candidate(tmp_path, image, record_property):
    runtime = _inputs()
    build = tmp_path / 'build'
    build.mkdir()
    code, offsets = slots(build, runtime['NASM'])
    directory = tmp_path / 'input'
    directory.mkdir()
    source = directory / ('SLOTS.COM' if image == 'com' else 'SLOTS.EXE')
    source.write_bytes(code if image == 'com' else _mz(code))
    for sub, data in (('LEFT', LEFT), ('RIGHT', RIGHT)):
        (directory / sub).mkdir()
        (directory / sub / 'SLOT.DAT').write_bytes(data)

    def tree(root):
        return {str(p.relative_to(root)): digest(p) for p in root.rglob('*') if p.is_file()}

    original = tree(directory)
    database = tmp_path / 'slots.fdb'
    with Project.create(database, source, image=image) as project:
        static = project.regions(1)[0].start + (0 if image == 'com' else 0x100)
        with _launch(project, runtime, directory) as debug:
            base = _runtime_base(debug)
            addresses = {key: base + offset for key, offset in offsets.items()}
            _park(debug, addresses['ready'])
            handles = _boundary(debug, addresses)
            candidate = debug.layer_patch('second-slot', static + offsets['selection'] + 1,
                expected_hex='61', data_hex='62', kind='execute', space='source', activate=False)['layer']
            layer_hash = project.debug_layer_info(candidate)['sha256']
            debug.breakpoint(addresses['done'])
            steps = [dict(op='run', timeout_ms=15000, expect='breakpoint'),
                     dict(op='memory', address=hex(addresses['observed']), length=12, space='physical',
                          **{'as': 'result'})]
            check = dict(op='assert', value='$result.hex', equals=b'd3L>adefRA!3'.hex())
            watch = [dict(address=hex(static + offsets[key]), length=size)
                     for key, size in (('observed', 12), ('status', 2))]
            saved = {}
            for name, route in (('experiment', steps), ('guard', steps + [check])):
                script = dict(format='fdisbull-script-1', backend='qemu-dos', steps=route)
                saved[name] = debug.save_experiment(name + '.json', script=script, observations=watch)['artifact']
            current = debug.workspace_status()['generation']['artifact']
            staged = debug.workspace_edit(current, 'write', path=r'LEFT\SLOT.DAT', data=b'------',
                                          expected_sha256=original['LEFT/SLOT.DAT'])
            assert not staged['active'] and _boundary(debug, addresses) == handles
            owner = debug.vm.process
        assert owner.poll() == 0
    prior = tmp_path / 'preserved'
    directory.rename(prior)
    cold = receive(__file__, dict(database=str(database), directory=str(directory),
        generation=staged['generation']['artifact'], addresses=addresses, handles=handles,
        candidate=candidate, **saved))
    with Project(database) as project:
        assert project.debug_layer_info(candidate)['sha256'] == layer_hash
        for key, name in (('comparison', 'experiment'), ('failed', 'guard')):
            export = tmp_path / (key + '.json')
            project.debug_export(cold[key], export)
            report = json.loads(export.read_bytes())
            assert report['experiment'] == saved[name] and report['baseline_restored']
            assert report['ok'] is (key == 'comparison')
            _expect(report['baseline'], b'a')
            if key == 'comparison':
                record_property('baseline_readback', report['baseline']['memory'][0]['hex'])
                record_property('layer_readback', report['layer']['memory'][0]['hex'])
                _expect(report['layer'], b'b')
            else:
                assert report['error']['trial'] == 'layer'
                step = report['error']['step']
                assert step == report['layer']['error'] and step['index'] == 2 and step['op'] == 'assert'
                assert step['type'] == 'ValueError' and 'Assertion failed' in step['message']
                record_property('failed_candidate_step', step['index'])
            record_property(key + '_sha256', digest(export))
    _reopen_server(runtime, database, directory, staged['generation']['artifact'], saved['experiment'], handles)
    record_property('cold_server_positions_verified', 'yes')
    assert tree(prior) == original and not directory.exists()
    record_property('program_sha256', original[source.name])
    record_property('qemu_sha256', digest(runtime['qemu']))
    record_property('layer_sha256', layer_hash)
    record_property('restored_handle_positions', ','.join(str(h['position']) for h in handles))
    record_property('candidate_failure_recovered', 'yes')
    record_property('host_tree_unchanged', 'yes')


if __name__ == '__main__':
    print(json.dumps(_cold(json.load(sys.stdin))))
