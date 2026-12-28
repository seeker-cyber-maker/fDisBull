"""Losing the emulator at entry must never publish a DOS return."""
import json

from fdisbull.project import Project
from support.dos_process_fixture import com_exit, digest
from test_qemu_dos_process_lifecycle import assert_invalidated
from test_qemu_dos_process_native import (
    create_project, launch_options, process_disk, process_record, process_runtime,
)


def test_stopped_emulator_loss_retires_the_process_without_a_dos_exit(
        tmp_path, process_runtime, process_disk, record_property):
    code = com_exit(37)
    binary, project = create_project(tmp_path, code)
    database = project.path
    with project, project.debugger(
            process_runtime['executable'], tmp_path,
            **launch_options(process_runtime, process_disk)) as debug:
        active = process_record(debug)
        run, owner = debug.run_id, debug.vm.process
        assert active['source_mapping']['live_ranges'] and active['termination'] is None
        assert owner.poll() is None
        # Stop only this fixture's QEMU at the selected program's entry point.
        # No request to continue the guest or close the session has been made.
        owner.terminate()
        owner.wait(timeout=10)
        failed = assert_invalidated(project, debug, active)
        assert failed['source_mapping']['status'] == 'invalidated-on-machine-close'
        assert debug.dos_process_info() == failed

    with Project(database) as reopened:
        row = reopened.db.execute('SELECT metadata FROM debug_runs WHERE id=?', (run,)).fetchone()
        assert json.loads(row['metadata'])['process'] == failed
        for op, evidence in reopened.db.execute(
                'SELECT operation, evidence FROM debug_events WHERE run=?', (run,)):
            assert op != 'dos-process-return'
            assert json.loads(evidence).get('outcome') not in ('guest_exit', 'guest_tsr')
    assert binary.read_bytes() == code and digest(process_disk['image']) == process_disk['prepared_sha256']
    record_property('client_sha256', digest(binary))
    record_property('owner_loss', failed['state'])
    record_property('live_ranges', len(failed['source_mapping']['live_ranges']))
    record_property('reported_termination', failed['termination'] is not None)
