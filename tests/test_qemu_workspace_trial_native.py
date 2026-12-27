"""Verify full experiment recovery from a staged generation of the same workspace."""
from hashlib import sha256
import json
import os
from pathlib import Path
import sys

import pytest

from fdisbull.project import Project
from support.dos_guest_receiver import receive
from support.dos_process_fixture import digest
from support.dos_workspace_fixture import workspace_probe
from test_qemu_dos_workspace_native import _inputs, _launch, _mz, _open, _runtime_base, _word
from test_qemu_workspace_history_native import _bytes, _exit, _park


def _initial(debug, addresses):
    opened, = [h for h in _open(debug)['handles'] if h['dos_name'] == 'EXIST.BIN']
    assert opened['position'] == 2 and opened['size'] == 4
    assert _bytes(debug, addresses['first_read'], 2) == b'AB'
    assert _bytes(debug, addresses['second_read'], 2) == bytes(2)
    assert debug.workspace_read('EXIST.BIN')['data'] == b'ABCD'
    assert debug.workspace_read('GONE.BIN')['data'] == b'original'
    assert 'RENAMED.DAT' not in {r['dos_path'] for r in debug.workspace_files()['entries']}


def _cold(control):
    runtime = _inputs()
    directory = Path(control['directory'])
    assert not directory.exists()
    experiment = control['experiment']
    addresses = control['addresses']
    with Project(control['database']) as project:
        with _launch(project, runtime, directory, generation=control['generation']) as debug:
            assert debug.workspace_read('EXIST.BIN')['data'] == b'WXYZ'
            before = debug.vm.process
            epoch = debug.dos_process_info()['capture_epoch']
            restored = debug.restore_experiment(experiment)
            assert restored['source_binding_restored'] and before.poll() == 0
            assert debug.dos_process_info()['capture_epoch'] != epoch
            _initial(debug, addresses)
            # A no-change control must see the same original guest file in
            # either arm even though the new launch used different bytes.
            trial = debug.compare_experiment(experiment, layers=[], timeout_ms=60000)
            assert trial['ok'] and trial['comparison']['complete'] and trial['baseline_restored'], trial['error']
            assert trial['comparison']['observed_difference'] is False
            for arm in ('baseline', 'layer'):
                assert trial[arm]['memory'][0]['hex'] == b'CD'.hex()
                assert trial[arm]['memory'][1]['hex'] == 'efbe'
            _initial(debug, addresses)
            assert debug.workspace_read('EXIST.BIN', control['generation'])['data'] == b'WXYZ'
            stopped = debug.run(timeout_ms=15000)
            assert stopped['outcome'] == 'breakpoint'
            assert int(debug.registers()['linear_pc'], 0) == addresses['done']
            assert _word(debug, addresses['status']) == 0xbeef
            assert _bytes(debug, addresses['second_read'], 2) == b'CD'
            point, = stopped['session']['stop_reason']['breakpoint_ids']
            debug.delete_breakpoint(point)
            debug.workspace_seal(timeout_ms=60000)
            written = debug.workspace_read('RENAMED.DAT')['data']
            assert written == bytes.fromhex('1000ff41')
            assert not {'NEW.DAT', 'GONE.BIN'} & {r['dos_path'] for r in debug.workspace_files()['entries']}
            owner = debug.vm.process
            _exit(debug)
        assert owner.poll() == 0
    assert not directory.exists()
    return dict(pid=os.getpid(), comparison=trial['artifact'],
                changed=trial['comparison']['observed_difference'],
                file_sha256=sha256(written).hexdigest())


@pytest.mark.parametrize('image', ['com', 'mz'])
def test_reopen_file_experiment_on_staged_generation(tmp_path, image, record_property):
    runtime = _inputs()
    build = tmp_path / 'build'
    build.mkdir()
    code, offsets = workspace_probe(build, runtime['NASM'])
    folder = tmp_path / 'input'
    folder.mkdir()
    source = folder / ('PROBE.COM' if image == 'com' else 'PROBE.EXE')
    source.write_bytes(code if image == 'com' else _mz(code))
    (folder / 'EXIST.BIN').write_bytes(b'ABCD')
    (folder / 'GONE.BIN').write_bytes(b'original')
    original = {p.name: digest(p) for p in folder.iterdir()}
    database = tmp_path / 'trials.fdb'
    with Project.create(database, source, image=image) as project:
        static = project.regions(1)[0].start + (0 if image == 'com' else 0x100)
        with _launch(project, runtime, folder) as debug:
            base = _runtime_base(debug)
            addresses = {key: base + offset for key, offset in offsets.items()}
            _park(debug, addresses['open_ready'])
            _initial(debug, addresses)
            debug.breakpoint(addresses['done'])
            script = dict(format='fdisbull-script-1', backend='qemu-dos', steps=[
                dict(op='run', timeout_ms=15000, expect='breakpoint'), dict(op='registers')])
            watched = [dict(address=hex(static + offsets[k]), length=2) for k in ('second_read', 'status')]
            saved = debug.save_experiment('read-and-rename.json', script=script, observations=watched)
            current = debug.workspace_status()['generation']['artifact']
            next_file = debug.workspace_edit(current, 'write', path='EXIST.BIN', data=b'WXYZ',
                                              expected_sha256=sha256(b'ABCD').hexdigest())
            assert not next_file['active']
            staged = next_file['generation']['artifact']
            _initial(debug, addresses)
            owner = debug.vm.process
        assert owner.poll() == 0
    prior = tmp_path / 'preserved'
    folder.rename(prior)
    other = tmp_path / 'separate'
    other.mkdir()
    (other / source.name).write_bytes((prior / source.name).read_bytes())
    (other / 'EXIST.BIN').write_bytes(b'WXYZ')
    (other / 'GONE.BIN').write_bytes(b'original')
    with Project(database) as project:
        with _launch(project, runtime, other) as debug:
            # This launch presents the same bytes as the staged branch but
            # lacks its parent. No arm may run before the mismatch is known.
            owner = debug.vm.process
            cpu = debug.registers()
            for action in (debug.restore_experiment,
                           lambda artifact: debug.compare_experiment(artifact, layers=[])):
                with pytest.raises(ValueError, match='experiment source/runtime identity differs'):
                    action(saved['artifact'])
                assert debug.vm.process is owner and owner.poll() is None
                assert debug.registers() == cpu
                assert debug.workspace_read('EXIST.BIN')['data'] == b'WXYZ'
        assert owner.poll() == 0
    assert (other / 'EXIST.BIN').read_bytes() == b'WXYZ'
    cold = receive(__file__, dict(database=str(database), directory=str(folder),
                                  generation=staged, experiment=saved['artifact'], addresses=addresses))
    with Project(database) as project:
        assert project.debug_experiment_info(saved['artifact'])
        export = tmp_path / 'comparison.json'
        project.debug_export(cold['comparison'], export)
        report = json.loads(export.read_bytes())
        assert report['experiment'] == saved['artifact'] and report['baseline_restored']
        assert report['comparison']['observed_difference'] is cold['changed']
    assert {p.name: digest(p) for p in prior.iterdir()} == original and not folder.exists()
    record_property('trial_checkpoint_sha256', saved['checkpoint']['sha256'])
    record_property('trial_comparison_sha256', digest(export))
    record_property('trial_input_sha256', original[source.name])
    record_property('trial_qemu_sha256', digest(runtime['qemu']))
    record_property('trial_other_workspace_refusals', 2)
    record_property('trial_arms_read', 'CD,CD')
    record_property('trial_baseline_restored', 'yes')
    record_property('trial_observed_difference', str(cold['changed']).lower())
    record_property('trial_renamed_sha256', cold['file_sha256'])


if __name__ == '__main__':
    print(json.dumps(_cold(json.load(sys.stdin))))
