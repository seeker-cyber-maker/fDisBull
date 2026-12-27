"""Observe the authored DOS loop without sending input past a user stop."""
from contextlib import contextmanager
import hashlib

import pytest

from fdisbull.project import Project
from fdisbull.z_controller import ZController
from support.qemu_clock_fixture import busy_clock
from test_qemu_dos_process_native import com_address
from test_qemu_z_controller_native import runtime
from test_z_session_exchange import op


@contextmanager
def controller(path, runtime, image):
    root = path / 'game'
    root.mkdir()
    source = root / 'SAMPLE.COM'
    source.write_bytes(image)
    actions = path / 'actions.py'
    actions.write_text('ACTIONS = {}\n')
    db = path / 'sample.fdb'
    with Project.create(db, source, image='com') as project:
        project.analyze()
    options = dict(backend='qemu-dos', dos_boot_image=str(runtime['boot']['image']),
                   dos_mcopy=str(runtime['mcopy']), qemu_firmware=runtime['firmware'],
                   qemu_transport='pipe', qemu_clock='virtual', boot_timeout_ms=30000)
    with ZController.open(db, str(runtime['qemu']), root, actions, debugger_options=options) as ctl:
        owner = ctl.ctx.d.vm.process
        yield ctl
    assert owner.poll() == 0 and source.read_bytes() == image


def request(ctl, verb='sample-contexts', **params):
    reply = ctl.handle(op(verb, **params))
    assert reply['ok'], reply.get('error')
    return reply['result']


def test_qemu_samples_stopped_timer_and_unchanged_guest_registers(tmp_path, runtime, record_property):
    import os
    code, offsets = busy_clock(tmp_path, os.environ['NASM'])
    with controller(tmp_path, runtime, code) as ctl:
        debug = ctl.ctx.d
        listing = request(ctl, 'list')
        assert 'sample-contexts' in listing['builtins']
        assert listing['builtin_parameters']['sample-contexts']['optional'] == dict(
            probes=12, guest_ms=1, timeout_ms=5000, linear_bytes=0)
        before = debug.clock_observe()
        samples = request(ctl, probes=3, guest_ms=2, linear_bytes=4)
        assert samples['status'] == 'sampled' and samples['completed_probes'] == 3, samples
        rows = samples['observations']
        assert len(rows) == 4 and samples['initial_stop']['kind'] == 'startup'
        assert samples['selector_candidates'] == [] and not samples['errors']
        assert rows[0]['guest_ns'] == before['virtual_ns'] and int(rows[0]['ip'], 16) == 0x100
        assert rows[-1]['guest_ns'] == debug.clock_observe()['virtual_ns']
        assert rows[-1]['ip'] == debug.call('state.get_registers')['instruction_pointer']
        assert all(row['cpu_mode'] == 'real' and row['cs'] == rows[0]['cs'] for row in rows)
        for prior, current in zip(rows, rows[1:]):
            assert current['guest_ns'] - prior['guest_ns'] >= 2_000_000
            assert current['observed_guest_ns'] == current['guest_ns'] - prior['guest_ns']
            assert current['stop']['trigger'] == 'guest_time'
        for row in rows:
            probe = row['linear_ip_probe']
            assert int(probe['address'], 16) == int(row['ip'], 16) and 'unqualified' in probe['mapping']
            assert probe['status'] == 'observed_bytes' and len(bytes.fromhex(probe['hex'])) == 4
        guest = debug.dos_process_info()
        address = com_address(guest, offsets['loop_count_ip'])
        counter = int.from_bytes(bytes.fromhex(debug.memory(address, length=4)['hex']), 'little')
        assert counter > 0
        assert request(ctl, 'session-status')['stop_reason'] == 'guest_time'
        second = request(ctl, probes=1, guest_ms=1)
        assert second['status'] == 'sampled' and second['observations'][0]['guest_ns'] == rows[-1]['guest_ns']
        request(ctl, 'session-press', key='q')
        frozen = debug.clock_observe()['virtual_ns']
        stopped = request(ctl, probes=2)
        assert stopped['status'] == 'input_pending' and stopped['completed_probes'] == 0
        assert debug.clock_observe()['virtual_ns'] == frozen and debug.input_state()['pending_edges']
        debug.input_cancel_pending()
        record_property('program_sha256', hashlib.sha256(code).hexdigest())
        record_property('loop_count', counter)


@pytest.mark.parametrize('route', ['direct', 'recipe', 'queue'])
def test_qemu_sampler_keeps_arriving_and_existing_breakpoints(tmp_path, runtime, route):
    with controller(tmp_path, runtime, bytes.fromhex('b8254ccd21')) as ctl:
        debug = ctl.ctx.d
        target = int(debug.registers()['linear_pc'], 16) + 3
        point = debug.breakpoint(target)['breakpoint_id']
        command = op('sample-contexts', probes=3, guest_ms=10)
        if route == 'direct':
            sampled = request(ctl, **command['params'])
        else:
            if route == 'queue':
                request(ctl, 'work-queue', op='add', id='one', operation=command)
                command = op('run-work', id='one')
            request(ctl, 'capture-action', name='bounded', steps=[command, op('session-press', key='z')])
            error = ctl.handle(op('bounded'))
            assert not error['ok'] and error['error']['type'] == 'SamplingInterrupted', error.get('error')
            sampled = error['samples']
            if route == 'queue':
                assert ctl.ctx._work_queue().snapshot()['tasks']['one']['status'] == 'failed'
        assert sampled['status'] == 'stopped' and sampled['completed_probes'] == 1, sampled
        assert sampled['stop']['breakpoint_id'] == point
        assert int(sampled['observations'][-1]['ip'], 16) == 0x103
        stopped = debug.clock_observe()['virtual_ns']
        assert not debug.input_state()['pending_edges'] and not debug.input_state()['leases']
        prior = request(ctl, probes=1)
        assert prior['status'] == 'stopped' and prior['completed_probes'] == 0
        assert prior['stop']['breakpoint_id'] == point and debug.clock_observe()['virtual_ns'] == stopped
        debug.delete_breakpoint(point)
        assert request(ctl, 'run', guest_ms=500)['guest_exit']['code'] == 37


def test_qemu_sampler_keeps_write_watchpoint_on_a_second_request(tmp_path, runtime):
    # Store 42h at DS:0109h. The following short jump would loop indefinitely.
    with controller(tmp_path, runtime, bytes.fromhex('c606090142 ebfe 000000')) as ctl:
        debug = ctl.ctx.d
        watched = com_address(debug.dos_process_info(), 0x109)
        point = debug.breakpoint(watched, access='w')['breakpoint_id']
        first = request(ctl, probes=3, guest_ms=5)
        assert first['status'] == 'stopped' and first['completed_probes'] == 1
        assert first['stop']['kind'] == 'watchpoint' and first['stop']['breakpoint_ids'] == [point]
        frozen = debug.clock_observe()['virtual_ns']
        again = request(ctl, probes=1)
        assert again['status'] == 'stopped' and again['completed_probes'] == 0
        assert again['stop']['kind'] == 'watchpoint' and again['stop']['breakpoint_ids'] == [point]
        assert first['stop']['address'] == again['stop']['address']
        assert first['stop']['watched_address'] == again['stop']['watched_address'] == hex(watched)
        assert debug.clock_observe()['virtual_ns'] == frozen and not again['errors']
        debug.delete_breakpoint(point)
        assert request(ctl, probes=1)['status'] == 'stopped'


def test_qemu_sampler_returns_dos_exit_without_sampling_the_parent(tmp_path, runtime):
    with controller(tmp_path, runtime, bytes.fromhex('b8254ccd21')) as ctl:
        result = request(ctl, guest_ms=100, probes=2)
        assert result['status'] == 'stopped' and result['completed_probes'] == 1
        assert result['stop']['guest_exit']['code'] == 37 and len(result['observations']) == 1
        assert request(ctl, 'session-status')['stop_reason'] == 'guest_exit'
