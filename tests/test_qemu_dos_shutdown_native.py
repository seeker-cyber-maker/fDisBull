"""Compare explicit DOS debugger close at entry, after normal exit and after TSR."""
import json
import os
from pathlib import Path

import pytest

from fdisbull.project import Project
from support.dos_process_fixture import com_exit, digest, resident_com
from test_qemu_dosbox_parity_native import (
    _launch_qemu, _owned_process, _qemu_launch_options, parity_inputs,
)


def _stop(debug):
    args = dict(session_id=debug.session_id, scope='owned-machine')
    op = debug.call('session.stop', args)
    assert op['session_id'] == args['session_id'] and op['scope'] == 'owned-machine'
    params = dict(session_id=args['session_id'], operation_id=op['operation_id'], timeout_ms=0)
    receipt = debug.call('execution.wait', params)
    assert debug.call('session.stop', args) == op
    assert debug.call('execution.wait', params) == receipt
    assert receipt['operation_id'] == op['operation_id'] and receipt['machine_state'] == 'closed'
    assert not receipt['running'] and receipt['session_terminal'] and debug.closed
    return receipt


@pytest.mark.parametrize('scenario', ['entry', 'normal', 'resident'])
def test_terminal_receipt_distinguishes_early_close_from_verified_return(
        tmp_path, parity_inputs, scenario, record_property):
    code = resident_com()[0] if scenario == 'resident' else com_exit(37)
    source = tmp_path / 'STOP.COM'
    source.write_bytes(code)
    record_property('source_sha256', digest(source))
    db = tmp_path / 'stop.fdb'
    with Project.create(db, source, image='com') as project:
        for qemu in (False, True):
            with (_launch_qemu(project, parity_inputs, tmp_path) if qemu else
                  project.debugger(str(parity_inputs['dosbox']), tmp_path, backend='dosbox')) as debug:
                owner = _owned_process(debug, qemu=qemu)
                if scenario != 'entry':
                    observed = debug.run(timeout_ms=10000, **({} if qemu else {'fast_forward': True}))
                    assert observed['outcome'] == ('guest_tsr' if scenario == 'resident' else 'guest_exit')
                if qemu:
                    run = debug.run_id
                    directory = Path(debug._staging.name)
                    assert directory.is_dir()
                    with pytest.raises(ValueError, match='scope'):
                        debug.call('session.stop', dict(session_id=debug.session_id))
                    assert owner.poll() is None and not debug.closed
                    receipt = _stop(debug)
                    assert not directory.exists()
                    assert receipt['guest_stop_complete'] is (scenario != 'entry')
                    assert receipt['dos_process_state'] == {
                        'entry': 'session_closed', 'normal': 'exited', 'resident': 'resident'}[scenario]
                    actual = receipt
                else:
                    receipt = debug.close()
                assert receipt['state'] == 'exited' and receipt['session_terminal']
                assert receipt['process_reaped'] and receipt['process_returncode'] == 0
                reason = receipt['stop_reason']
                if scenario == 'entry':
                    assert reason['kind'] == ('session_closed' if qemu else 'program_exit')
                    assert 'guest_exit' not in reason
                else:
                    assert reason['kind'] == observed['outcome']
                    term = reason['guest_exit']
                    assert term['resident'] is (scenario == 'resident')
                    assert term['code' if qemu else 'requested_exit_code'] == 37
                record_property(('qemu' if qemu else 'dosbox') + '_close_reason', reason['kind'])
            assert owner.poll() == 0 and source.read_bytes() == code
    with Project(db) as reopened:
        row, = reopened.db.execute('SELECT evidence FROM debug_events WHERE run=? AND operation=?',
                                   (run, 'dos-session-stop')).fetchall()
        assert json.loads(row[0]) == actual
        state, metadata = reopened.db.execute('SELECT state, metadata FROM debug_runs WHERE id=?', (run,)).fetchone()
        assert state == 'exited'
        process = json.loads(metadata)['process']
        assert process['state'] == actual['dos_process_state'] and process['machine_closed']
        assert (process['termination'] is None) is (scenario == 'entry')


@pytest.mark.parametrize('finish', [True, False], ids=['after-return', 'immediate'])
def test_old_id_cannot_close_source_rebound_after_restore(tmp_path, parity_inputs, finish, record_property):
    tool = os.environ.get('FDISBULL_QEMU_IMG')
    if not tool:
        if os.environ.get('FDISBULL_REQUIRE_QEMU_DOS_OS') == '1':
            pytest.fail('DOS stop restore requires FDISBULL_QEMU_IMG')
        pytest.skip('Select FDISBULL_QEMU_IMG for the DOS stop restore check')
    source = tmp_path / 'STOP.COM'
    source.write_bytes(com_exit(37))
    options = dict(_qemu_launch_options(parity_inputs), qemu_checkpoint_tool=tool)
    with Project.create(tmp_path / 'old.fdb', source, image='com') as project, \
            project.debugger(str(parity_inputs['qemu']), tmp_path, **options) as debug:
        first, old = debug.vm.process, debug.session_id
        saved = debug.save_state()
        assert debug.load_state(saved['artifact'])['source_binding_restored']
        assert debug.session_id != old and first.poll() == 0
        receiver = debug.vm.process
        with pytest.raises(ValueError, match='session'):
            debug.call('session.stop', dict(session_id=old, scope='owned-machine'))
        assert receiver.poll() is None and not debug.closed
        if finish:
            assert debug.run(timeout_ms=10000)['process']['termination']['code'] == 37
        else:
            record_property('restored_machine_status', debug.status()['native_state']['status'])
        assert _stop(debug)['stop_reason']['kind'] == ('guest_exit' if finish else 'session_closed')
    assert receiver.poll() == 0
