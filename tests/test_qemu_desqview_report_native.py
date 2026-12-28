"""Observe the authored DESQview absence report at its real FreeDOS ready stop."""
import hashlib
import json

from fdisbull.cli import public_addresses, respond
from fdisbull.debugger import DebugWorkspace
from fdisbull.desqview import REPORT_SIZE, probe_bytes
from fdisbull.output_limits import OutputPolicy, output_policy_context
from fdisbull.project import Project
from support.dos_process_fixture import digest
from test_qemu_dos_process_native import (
    assert_completion, com_address, create_project, launch_options, number,
    process_disk, process_record, process_runtime, read_bytes,
)


def _publications(project, run):
    artifacts = project.db.execute(
        "SELECT id FROM debug_artifacts WHERE run=? AND kind='desqview-report' ORDER BY rowid",
        (run,)).fetchall()
    events = project.db.execute(
        "SELECT sequence FROM debug_events WHERE run=? AND operation='desqview-observe' ORDER BY sequence",
        (run,)).fetchall()
    return [row[0] for row in artifacts], [row[0] for row in events]


def test_public_desqview_absence_at_verified_ready_stop(
        tmp_path, process_runtime, process_disk, record_property):
    nonce = 'ab' * 16
    code, asset = probe_bytes(mode='breakpoint', yields=3, nonce=nonce)
    binary, project = create_project(tmp_path, code, filename='FDVAPI.COM')
    database = project.path
    with project, project.debugger(process_runtime['executable'], tmp_path,
                                   **launch_options(process_runtime, process_disk)) as debug:
        owner, run = debug.vm.process, debug.run_id
        info = process_record(debug)
        base = number(info['psp_segment']) * 16
        assert com_address(info, 0x100) == base + 0x100
        ready = base + asset['ready_com_offset']
        address = base + asset['report_com_offset']
        workspace = DebugWorkspace()
        workspace.sessions[run] = debug

        def park(pc):
            point = debug.breakpoint(pc)['breakpoint_id']
            try:
                stop = debug.run(timeout_ms=5000)
                assert stop['outcome'] == 'breakpoint' and not stop['timed_out']
                assert stop['session']['stop_reason']['breakpoint_ids'] == [point]
                assert number(debug.registers()['linear_pc']) == pc
            finally:
                debug.delete_breakpoint(point)

        def observe(expected):
            before = debug.registers()
            raw = read_bytes(debug, address, REPORT_SIZE)
            request = dict(method='debug-desqview-observe', params=dict(
                project=str(database), run=run, context='machine', address=address,
                space='linear', probe_base=base, expected_nonce=expected))
            with output_policy_context(OutputPolicy(max_inline_bytes=1048576)):
                reply = json.loads(json.dumps(respond(request, debugger=workspace), allow_nan=False))
            assert debug.registers() == before
            assert read_bytes(debug, address, REPORT_SIZE) == raw
            assert debug.status()['state'] == 'stopped' and debug.vm.process is owner
            assert owner.poll() is None
            return reply

        try:
            park(ready)
            raw = read_bytes(debug, address, REPORT_SIZE)
            assert len(raw) == 64 and raw[:8] == b'FDVAPI01'
            assert raw[10:12] == b'\x01\x00' and raw[14] == 0xff
            assert raw[30:36] == bytes.fromhex('030000001000')
            assert raw[36:52] == bytes.fromhex(nonce)
            assert _publications(project, run) == ([], [])
            wrong = observe('cd' * 16)
            assert not wrong['ok'] and 'nonce does not match' in wrong['error']['message']
            assert _publications(project, run) == ([], [])

            reply = observe(nonce)
            assert reply['ok'], reply.get('error', {}).get('type')
            report = reply['result']
            parsed, helper = report['parsed'], report['helper']
            assert report['run'] == run and report['context']['capture_epoch'] == info['capture_epoch']
            assert helper['verified_at_ready_stop'] is True and number(helper['ready_pc']) == ready
            assert helper['program_sha256'] == hashlib.sha256(code).hexdigest()
            assert parsed['status'] == 'absent' and parsed['desqview']['present'] is False
            assert parsed['nonce'] == nonce and parsed['cooperation']['requested_yields'] == 3
            assert parsed['cooperation']['returned_yields'] == parsed['cooperation']['critical_balance'] == 0
            assert report['scheduler_qualification'] == 'not_established_by_report'
            assert report['sha256'] == parsed['sha256'] == hashlib.sha256(raw).hexdigest()
            published = _publications(project, run)
            assert published[0] == [report['artifact']] and len(published[1]) == 1

            # The packaged helper validates a six-byte CMP at ready. Stop on
            # its following branch with the very same valid report and nonce.
            park(ready + 6)
            assert read_bytes(debug, address, REPORT_SIZE) == raw
            displaced = observe(nonce)
            assert not displaced['ok'] and 'helper ready point' in displaced['error']['message']
            assert _publications(project, run) == published
            # Allow the loop to test its release flag again and exit normally.
            debug.write_memory(base + asset['release_com_offset'], '01', expected_hex='00')
            end = assert_completion(debug, debug.run(timeout_ms=5000), exit_code=0)
        finally:
            workspace.sessions.clear()

    assert owner.poll() == 0 and binary.read_bytes() == code
    assert digest(process_disk['image']) == process_disk['prepared_sha256']
    with Project(database) as reopened:
        assert _publications(reopened, run) == published
        row = reopened.db.execute('SELECT data,sha256,metadata FROM debug_artifacts WHERE id=?',
                                  (report['artifact'],)).fetchone()
        assert bytes(row['data']) == raw and row['sha256'] == report['sha256']
        stored = json.loads(row['metadata'])
        event, = reopened.db.execute(
            "SELECT evidence FROM debug_events WHERE run=? AND operation='desqview-observe'", (run,))
        assert json.loads(event[0]) == dict(stored, artifact=report['artifact'])
        assert public_addresses(dict(stored, artifact=report['artifact'], sha256=row['sha256'])) == report
    record_property('source_sha256', digest(binary))
    record_property('report_sha256', report['sha256'])
    record_property('desqview_status', parsed['status'])
    record_property('returned_yields', parsed['cooperation']['returned_yields'])
    record_property('critical_balance', parsed['cooperation']['critical_balance'])
    record_property('refused_observations', 2)
    record_property('guest_exit', end['termination']['code'])
