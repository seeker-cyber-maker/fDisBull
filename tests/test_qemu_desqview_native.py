"""Real DESQview 2.8 switching and checkpoint identity on an explicit private disk."""
import json
import os
import sys
from pathlib import Path

import pytest

from fdisbull.project import Project
from support.dos_guest_receiver import receive
from support.dos_process_fixture import digest
from support.desqview_guest import MEMBER_SHA256, events, keys, machine, observe, program, run, screen, seek


@pytest.fixture
def desqview_disk(record_property):
    names = ('FDISBULL_DESQVIEW_IMAGE', 'FDISBULL_DESQVIEW_IMAGE_SHA256',
             'FDISBULL_QEMU_DOS', 'FDISBULL_QEMU_DOS_FIRMWARE', 'FDISBULL_QEMU_IMG')
    missing = [k for k in names if not os.environ.get(k)]
    if missing:
        if os.environ.get('FDISBULL_REQUIRE_DESQVIEW_NATIVE') == '1':
            pytest.fail('Missing DESQview campaign inputs ' + ', '.join(missing))
        pytest.skip('Supply the private DESQview 2.8 task fixture')
    image = Path(os.environ[names[0]]).resolve(strict=True)
    pin = os.environ[names[1]]
    assert digest(image) == pin
    record_property('image_sha256', pin)
    record_property('program_sha256', MEMBER_SHA256)
    record_property('qemu_sha256', digest(os.environ[names[2]]))
    record_property('qemu_img_sha256', digest(os.environ[names[4]]))
    yield image
    assert digest(image) == pin


def retired(project, task):
    assert project.runtime_mappings(task)['task']['ended'] is not None
    assert not project.runtime_mappings(task)['bindings']


def assert_recovered(project, prior, fresh):
    assert prior['window'] == fresh['window'] and prior['handle'] == fresh['handle']
    assert all(prior[k] != fresh[k] for k in ('task', 'epoch', 'episode'))
    assert fresh['generation'] == fresh['process_generation'] == 0
    assert not fresh['created'] and not fresh['process_created']
    reject_prior_evidence(project, prior, fresh)


def reject_prior_evidence(project, prior, fresh):
    retired(project, prior['task'])
    for field in ('snapshot', 'id'):
        assert {b[field] for b in prior['bindings']}.isdisjoint(b[field] for b in fresh['bindings'])
    old = prior['bindings'][0]
    journal = project.runtime_mapping_events(fresh['task'])
    with pytest.raises(ValueError, match='predates this task incarnation'):
        project.runtime_map_snapshot(fresh['task'], old['snapshot'], old['object_id'],
                                     old['object_offset'], old['length'])
    evidence = old['physical_qualification']['evidence']
    artifact = evidence['reference'].split(':')[-1]
    raw, = project.db.execute('SELECT data FROM debug_artifacts WHERE id=?', (artifact,)).fetchone()
    receipt = dict(certificate=json.loads(raw)['document'], evidence=evidence)
    new = fresh['bindings'][0]
    with pytest.raises(ValueError, match='physical readback certificate'):
        project.runtime_map_snapshot(fresh['task'], new['snapshot'], new['object_id'],
                                     new['object_offset'], new['length'], physical_readback=receipt)
    assert project.runtime_mapping_events(fresh['task']) == journal


def _receiver(control):
    image = Path(os.environ['FDISBULL_DESQVIEW_IMAGE']).resolve(strict=True)
    assert digest(image) == os.environ['FDISBULL_DESQVIEW_IMAGE_SHA256']
    member = program(image)
    prior = control['first']
    prior['window'] = bytes.fromhex(prior['window'])
    database = Path(control['database'])
    with Project(database) as project, machine(project, image) as debug:
        owner = debug.vm.process
        assert debug.run_id != control['run']
        restored = debug.load_state(control['artifact'])
        assert owner.poll() is not None
        assert restored['sha256'] == control['checkpoint'] and restored['checkpoint_epoch'] == 1
        assert not restored['source_binding_restored']
        assert restored['registers'] == debug.registers() == control['cpu']
        fresh = observe(project, debug, member, prior['base'])
        assert_recovered(project, prior, fresh)
        assert fresh['epoch'] != control['hot_epoch']
        screen(debug, 'Common Memory', 'Expanded Memory')
        keys(debug, 'alt', 'c')
        screen(debug, 'Close Window', 'Yes')
        keys(debug, 'y')
        run(debug, 900)
        screen(debug, 'Quit DESQview')
        retired(project, fresh['task'])
        assert events(project, debug.run_id) == [('end', fresh['handle'], fresh['process']),
                                                 ('process-end', fresh['handle'], fresh['process'])]
        last = debug.vm.process
    assert last.poll() is not None
    return dict(pid=os.getpid(), task=fresh['task'], epoch=fresh['epoch'], run=debug.run_id)


def test_desqview_switch_restore_and_reopen(tmp_path, desqview_disk, record_property):
    image = desqview_disk
    member = program(image)
    database = tmp_path / 'tasks.fdb'
    with Project.create(database, image, arch='x86', bits=32, base=0, entry=0) as project, \
            machine(project, image) as debug:
        run(debug, 5200)
        screen(debug, 'Quit DESQview', 'Open Window')
        keys(debug, 'enter')
        screen(debug, 'Native Target', 'Native Anchor')
        keys(debug, 'n', 't')
        run(debug, 1800)
        screen(debug, 'Common Memory', 'Expanded Memory')
        first = observe(project, debug, member, seek(debug, member))
        cpu = debug.registers()
        owner = debug.vm.process
        saved = debug.save_state()
        assert saved['metadata']['runtime_tracking_controls_serialized'] is False
        assert observe(project, debug, member, first['base']) == first
        keys(debug, 'alt', 'o', 'n', 'a')
        run(debug, 1300)
        screen(debug, '┌1──Native─Target', '╔2══Native═Anchor')
        second = observe(project, debug, member, seek(debug, member, exclude=first['base']))
        assert all(first[k] != second[k] for k in ('task', 'handle', 'episode'))
        keys(debug, 'alt', 's')
        screen(debug, 'Switch Windows', 'Native Target', 'Native Anchor')
        keys(debug, '1')
        run(debug, 1500)
        screen(debug, '╔1══Native═Target', '┌2──Native─Anchor')
        back = observe(project, debug, member, seek(debug, member, expected_base=first['base']))
        assert all(first[k] == back[k] for k in ('task', 'handle', 'episode', 'epoch', 'base'))
        changed = sum(a != b for a, b in zip(first['window'], back['window'], strict=True))
        assert changed > 0
        record_property('window_bytes_changed', changed)
        restored = debug.load_state(saved['artifact'])
        assert owner.poll() is not None and restored['registers'] == cpu == debug.registers()
        fresh = observe(project, debug, member, first['base'])
        assert_recovered(project, first, fresh)
        retired(project, second['task'])
        seen = {fresh['handle']: fresh}
        current = fresh
        for attempt in range(1, 6):
            index = len(events(project, debug.run_id))
            keys(debug, 'alt', 'c')
            screen(debug, 'Close Window', 'Yes')
            keys(debug, 'y')
            run(debug, 900)
            screen(debug, 'Quit DESQview')
            retired(project, current['task'])
            keys(debug, 'alt', 'o', 'n', 't')
            run(debug, 1200)
            again = observe(project, debug, member, seek(debug, member))
            assert current['task'] != again['task'] and current['episode'] != again['episode']
            assert again['created'] and again['process_created']
            history = events(project, debug.run_id)[index:]
            assert history == [('end', current['handle'], current['process']),
                               ('process-end', current['handle'], current['process']),
                               ('process-create', again['handle'], again['process']),
                               ('create', again['handle'], again['process'])]
            prior = seen.get(again['handle'])
            if prior is not None:
                assert prior['epoch'] == again['epoch']
                assert prior['task'] != again['task'] and prior['episode'] != again['episode']
                assert prior['generation'] < again['generation']
                if prior['process'] == again['process']:
                    assert prior['process_generation'] < again['process_generation']
                reject_prior_evidence(project, prior, again)
                record_property('handle_reused_after_reopens', attempt)
                record_property('handle_generations', [prior['generation'], again['generation']])
                record_property('process_key_reused', prior['process'] == again['process'])
                break
            current = seen[again['handle']] = again
        else:
            pytest.fail('No in-epoch DESQview handle reuse observed')
        record_property('observation_gaps', debug.tracking_status()['errors']['count'])
        record_property('restored_window_bytes', len(fresh['window']))
        record_property('checkpoint_sha256', saved['sha256'])
        control = dict(database=str(database), run=debug.run_id, cpu=cpu, hot_epoch=fresh['epoch'],
                       artifact=saved['artifact'], checkpoint=saved['sha256'],
                       first=dict(first, window=first['window'].hex()))
        final_owner = debug.vm.process
    assert final_owner.poll() is not None
    cold = receive(__file__, control)
    assert cold['run'] != control['run']
    assert cold['epoch'] not in (first['epoch'], fresh['epoch'])
    record_property('cold_recovery', 'new interpreter, run, VM and task epoch')
    with Project(database) as project:
        retired(project, cold['task'])
        for endpoint in (first, second, fresh, again):
            retired(project, endpoint['task'])


if __name__ == '__main__':
    print(json.dumps(_receiver(json.load(sys.stdin))))
