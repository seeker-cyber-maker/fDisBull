"""Observe physical relocation in a private 32 MiB DESQview application guest."""
from hashlib import sha256
import time

from fdisbull.project import Project
from support.desqview_guest import MEMBER, tap, events, keys, machine, observe, program, run, screen, seek
from test_qemu_desqview_native import assert_recovered, desqview_disk, retired


def _type_commands(debug):
    # The standard-clock guest uses owned key edges, with no input replay.
    # Reserve expanded memory only in the private 32 MiB guest. The budget
    # window releases the allocation when closed through DESQview's menu.
    for text in (r'c:\qemm\ems create dvlocal all-768k', r'c:\qemm\ems dir'):
        for char in text + '\n':
            chord = {':': ('shift', ';'), ' ': ('space',), '\n': ('enter',)}.get(char, (char,))
            tap(debug, *chord)
        run(debug, 1200)
    screen(debug, 'dvlocal', '48 of the 1963 pages are available')


def _seek_task(project, debug, member, first):
    # Other windows run the same program. Never infer identity from their
    # captions or the first program whose file bytes happen to be visible.
    base = first['base']
    point = debug.breakpoint(base + 90)['breakpoint_id']
    deadline = time.monotonic() + 60
    try:
        for _ in range(64):
            left = int((deadline - time.monotonic()) * 1000)
            if left < 1:
                break
            result = debug.run(timeout_ms=min(2500, left))
            status = debug.tracking_status()
            assert not status['fenced']
            if result['outcome'] in ('tracking-budget', 'timeout'):
                continue
            assert result['outcome'] == 'breakpoint'
            assert point in result['session']['stop_reason']['breakpoint_ids']
            if any(row['task'] == first['task'] and row['source']['path'] == MEMBER
                   for row in status['sources']):
                return observe(project, debug, member, base)
        raise TimeoutError('Target did not regain its original task identity')
    finally:
        debug.delete_breakpoint(point)


def _mapping(observation):
    return {(b['linear_start'], b['length'], b['object_offset']): b['physical_start']
            for b in observation['bindings']}


def test_desqview_relocates_same_target_under_guest_ems_pressure(tmp_path, desqview_disk, record_property):
    image = desqview_disk
    member = program(image)
    database = tmp_path / 'move.fdb'
    with Project.create(database, image, arch='x86', bits=32, base=0, entry=0) as project, \
            machine(project, image) as debug:
        run(debug, 5200)
        screen(debug, 'Open Window', 'Quit DESQview')
        keys(debug, 'enter')
        screen(debug, 'Native Target', 'Native Anchor')
        keys(debug, 'n', 'd')
        run(debug, 1600)
        screen(debug, 'BudgetDOS', r'C:\COMMAND.COM /E:2048')
        _type_commands(debug)
        keys(debug, 'alt', 'o', 'n', 't')
        screen(debug, 'Native═Target', 'Expanded Memory')
        first = observe(project, debug, member, seek(debug, member))
        prior = _mapping(first)
        boundary = len(events(project, debug.run_id))
        keys(debug, 'alt', 'r', 'p')
        keys(debug, 'alt', 'o', 'n', 'a')
        screen(debug, 'Native═Anchor', 'Expanded Memory')
        keys(debug, 'alt', 'o', 'n', 'o')
        screen(debug, 'Native═Occupier', 'Expanded Memory')
        keys(debug, 'alt', 's')
        screen(debug, 'Switch Windows', 'BudgetDOS')
        keys(debug, '1')
        screen(debug, 'BudgetDOS', 'dvlocal')
        keys(debug, 'alt', 'c')
        screen(debug, 'Close Window', 'Yes')
        keys(debug, 'y')
        run(debug, 1600)
        keys(debug, 'alt', 's')
        screen(debug, 'Switch Windows', 'Native Target')
        keys(debug, '2')
        run(debug, 900)
        screen(debug, 'Native═Target', 'Expanded Memory')
        second = _seek_task(project, debug, member, first)
        for key in ('task', 'episode', 'process', 'handle', 'generation', 'process_generation', 'epoch', 'base'):
            assert first[key] == second[key], key
        after = _mapping(second)
        assert prior.keys() == after.keys() and len(prior) == 3
        assert sum(k[1] for k in prior) == 364
        assert all((prior[k] >> 12) != (after[k] >> 12) for k in prior)
        assert all((prior[k] & 4095) == (after[k] & 4095) for k in prior)
        history = events(project, debug.run_id)[boundary:]
        assert not any(handle == first['handle'] and process == first['process']
                       for _, handle, process in history)
        assert not debug.input_state()['pending_edges'] and not debug.input_state()['leases']
        cpu = debug.registers()
        owner = debug.vm.process
        saved = debug.save_state()
        recovered = debug.load_state(saved['artifact'])
        assert owner.poll() == 0 and debug.vm.process is not owner
        assert recovered['registers'] == cpu == debug.registers()
        fresh = observe(project, debug, member, second['base'])
        assert_recovered(project, second, fresh)
        assert _mapping(fresh) == after
        final = debug.vm.process
        record_property('pressure_available_ems_pages', 48)
        record_property('pressure_total_ems_pages', 1963)
        record_property('changed_physical_extents', len(after))
        record_property('source_bytes_per_observation', sum(k[1] for k in prior))
        record_property('relocated_window_sha256', sha256(second['window']).hexdigest())
        record_property('checkpoint_sha256', saved['sha256'])
        record_property('same_task_and_process', 'yes')
    assert final.poll() == 0
    with Project(database) as reopened:
        retired(reopened, first['task'])
        retired(reopened, fresh['task'])
