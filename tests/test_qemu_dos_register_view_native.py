"""DOS-shaped registers and verified source addresses through all public consumers."""
import base64
import hashlib
import json
import os

import pytest

from fdisbull.cli import respond
from fdisbull.debugger import DebugWorkspace
from fdisbull.project import Project
from support.dos_process_fixture import digest, mz_exit
from test_qemu_dos_process_native import launch_options, process_disk, process_runtime
from test_qemu_dosbox_parity_native import _exit_code, _memory_bytes, _owned_process, _word


def observe_mz(directory, executable, options, *, qemu, high_load=False, restore=False):
    data, expected = mz_exit(high_load=high_load)
    game = directory / 'game'
    game.mkdir(parents=True)
    binary = game / 'VIEW.EXE'
    binary.write_bytes(data)
    db = directory / 'view.fdb'
    with Project.create(db, binary, image='mz') as project:
        project.analyze(max_instructions=32)
        region = project.regions(1)[0]
    workspace = DebugWorkspace()

    def request(method, **params):
        query = dict(method=method, params=dict(project=str(db), **params))
        reply = json.loads(json.dumps(respond(query, debugger=workspace), allow_nan=False))
        assert reply['ok'], reply.get('error')
        return reply['result']

    def launch():
        row = request('debug-launch', executable=str(executable), game_dir=str(game), **options)
        return workspace.sessions[row['run']]

    store = region.start + expected['written_offset']
    operand = region.start + 0x21
    program = dict(format='fdisbull-script-1', steps=[
        dict(op='registers', view='dos'),
        dict(op='memory', view='static', address=store, length=2),
        dict(op='memory', view='static', address=operand, length=3)])
    if qemu:
        program['backend'] = 'qemu-dos'
    saved = request('debug-save-script', name='inspect.json', script=program)
    owner = None

    def observe(ip, size):
        # Copy through JSON so the same comparison checks the CLI and persisted script.
        direct = debug.registers(view='dos')
        public = request('debug-registers', run=debug.run_id, view='dos')
        script = request('debug-script', run=debug.run_id, script_id=saved['script_id'])
        assert script['ok'] and script['script_sha256'] == saved['sha256'] and script['completed_steps'] == 3
        recorded = script['steps'][0]['result']
        fields = ('general', 'segments', 'cs', 'ip', 'instruction_pointer', 'flags', 'cpu_mode',
                  'code_bits', 'stack_bits', 'address_context', 'project_address')
        for key in fields:
            assert direct[key] == public[key] == recorded[key], key
        assert direct['session_id'] == public['session_id'] == recorded['session_id'] == debug.session_id
        assert direct['ip'] == direct['instruction_pointer'] == f'0x{ip:08X}'
        assert direct['cs'] == direct['segments']['cs']
        assert direct['cpu_mode'] == 'real' and direct['stack_bits'] == direct['code_bits'] == 16
        offset = expected['relative_cs'] * 16 + ip
        assert int(direct['project_address'], 16) == region.start + offset
        segment = _word(direct, 'cs') - expected['relative_cs']
        # Relocated code contains the actual DOS load segment. The data
        # word changes when this guest writes through its relocated DS.
        word = b'\xef\xbe' if ip == 12 else b'\0\0'
        mov = b'\xb8' + (segment + 7).to_bytes(2, 'little')
        for index, (address, data) in enumerate(((store, word), (operand, mov)), 1):
            python = debug.memory(address, length=len(data), view='static')
            cli = request('debug-memory', run=debug.run_id, view='static', address=address, length=len(data))
            for read in (python, cli, script['steps'][index]['result']):
                assert read['hex'] == data.hex() and int(read['project_address'], 16) == address
                assert read['byte_count'] == len(data) and read['session_id'] == debug.session_id
                assert base64.b64decode(read['data_base64'], validate=True) == data
                if qemu:
                    assert read['sha256'] == hashlib.sha256(data).hexdigest()
                    assert read['capture_epoch'] == debug.dos_process_info()['capture_epoch']
                    assert read['native_result']['address'] == hex(segment*16 + address - region.start)
                    assert read['native_result']['hex'] == data.hex()
        assert _word(direct, 'ss') - segment == expected['relative_ss']
        assert _word(direct, 'esp') == expected['sp']
        if qemu:
            site = direct['project_mapping']
            assert site == public['project_mapping'] == recorded['project_mapping']
            assert site['qualified'] and site['capture_epoch'] == debug.dos_process_info()['capture_epoch']
            assert site['instruction_size'] == size
            assert site['source_instruction_sha256'] == hashlib.sha256(region.data[offset:offset+size]).hexdigest()
            assert direct['native_result']['linear_pc'] == hex(segment * 16 + offset)
            assert debug.registers()['registers'] == direct['native_result']['registers']
            assert 'project_address' not in debug.call('state.get_registers')
        return direct, segment

    try:
        debug = launch()
        owner = _owned_process(debug, qemu=qemu)
        initial, load = observe(0, 1)
        psp = _word(initial, 'ds')
        assert _word(initial, 'es') == psp and psp + 16 <= load
        base = 16 * load if qemu else debug.static_base
        def reach(ip):
            point = debug.breakpoint(base + 0x20 + ip)['breakpoint_id']
            assert debug.run(timeout_ms=10000)['outcome'] == 'breakpoint'
            debug.delete_breakpoint(point)
        reach(1)
        relocated, same = observe(1, 3)
        assert same == load
        assert int(relocated['project_address'], 16) == region.start + 0x21
        if restore:
            assert qemu
            prior = debug.run_id, debug.session_id, relocated['project_mapping']['capture_epoch']
            artifact = debug.save_state()['artifact']
            assert request('debug-stop', run=debug.run_id)['process_reaped']
            assert owner.poll() == 0
            debug = launch()
            replacement = debug.vm.process
            row = debug.load_state(artifact)
            owner = debug.vm.process
            assert replacement.poll() == 0 and owner is not replacement
            assert row['source_binding_restored'] and row['origin_run'] == prior[0] != debug.run_id
            assert debug.session_id != prior[1] and row['capture_epoch'] != prior[2]
            with pytest.raises(ValueError):
                debug.call('state.get_registers', {'session_id':prior[1]})
            reopened, same = observe(1, 3)
            assert same == load and reopened['project_address'] == relocated['project_address']
            assert reopened['general'] == relocated['general'] and reopened['segments'] == relocated['segments']
        reach(12)
        stored, same = observe(12, 3)
        assert same == load and _word(stored, 'ds') - load == _word(stored, 'eax') - load == 7
        assert _word(stored, 'es') == psp and _word(stored, 'ss') != _word(stored, 'cs')
        assert _memory_bytes(debug, 16*load + expected['written_offset'], 2, qemu=qemu) == b'\xef\xbe'
        code = _exit_code(debug.run(timeout_ms=10000), qemu=qemu)
        assert code == expected['exit_code']
        if qemu:
            with pytest.raises(ValueError, match='stopped active DOS child'):
                debug.registers(view='dos')
        return tuple(int(r['project_address'], 16) - region.start for r in (initial, relocated, stored)), code
    finally:
        workspace.close()
        if owner is not None:
            assert owner.poll() == 0
        assert binary.read_bytes() == data


@pytest.mark.parametrize('high_load,restore', [(False, False), (True, False), (False, True)])
def test_project_register_view_of_relocated_mz(tmp_path, process_runtime, process_disk, request, record_property,
                                                high_load, restore):
    if os.environ.get('FDISBULL_REQUIRE_QEMU_CONTROL_RPC') != '1':
        pytest.skip('Select DOS register controls')
    assert request.config.option.maxfail == 1 and not getattr(request.config.option, 'numprocesses', None)
    options = launch_options(process_runtime, process_disk, qemu_clock='virtual')
    if restore:
        options['qemu_checkpoint_tool'] = os.environ['FDISBULL_QEMU_IMG']
    result = observe_mz(tmp_path / 'qemu', process_runtime['executable'], options, qemu=True,
                        high_load=high_load, restore=restore)
    assert result == ((0x20, 0x21, 0x2c), 42)
    assert digest(process_disk['image']) == process_disk['prepared_sha256']
    assert digest(process_runtime['boot_image']) == process_disk['source_sha256']
    record_property('high_load', high_load)
    record_property('reopened', restore)
    record_property('project_offsets', '20,21,2c')
    record_property('static_store', '0000,efbe')
    record_property('guest_exit', result[1])
    record_property('source_sha256', digest(tmp_path/'qemu/game/VIEW.EXE'))
    record_property('qemu_sha256', digest(process_runtime['executable']))


def test_shrunken_com_keeps_verified_register_view_on_reopen(
        tmp_path, process_runtime, process_disk, request, record_property):
    if os.environ.get('FDISBULL_REQUIRE_QEMU_CONTROL_RPC') != '1':
        pytest.skip('Select DOS register controls')
    assert request.config.option.maxfail == 1 and not getattr(request.config.option, 'numprocesses', None)
    # Move the stack inside the kept block, release all but 4 KiB, branch on failure.
    # MOV SP,0FF0 / MOV BX,0100 / MOV AH,4A / INT 21 / JC failure / exit 42
    data = bytes.fromhex('bcf00f bb0001 b44a cd21 7205 b82a4c cd21 b8014c cd21')
    binary = tmp_path / 'RESIZE.COM'
    binary.write_bytes(data)
    db = tmp_path / 'resize.fdb'
    predicate = dict(kind='register', register='ip', equals=0x10f)
    traces = []

    def trace_mov(debug):
        result = debug.trace_until(predicate, name='resized.json', max_steps=2)
        assert result['outcome'] == 'predicate', result.get('error', result['outcome'])
        assert result['exact_stop'] and result['source_window_closed']
        assert result['steps'] == result['attempted_steps'] == 1
        assert result['matched_event']['pc']['project'] == start + 15
        assert result['matched_event']['registers']['rax'] & 0xffff == 0x4c2a
        traces.append(result['trace_artifact'])

    options = launch_options(process_runtime, process_disk, qemu_clock='virtual',
                             qemu_checkpoint_tool=os.environ['FDISBULL_QEMU_IMG'])
    with Project.create(db, binary, image='com') as project:
        project.analyze(max_instructions=32)
        start = project.regions(1)[0].start
        with project.debugger(str(process_runtime['executable']), tmp_path, **options) as debug:
            first = debug.vm.process
            entry = debug.registers(view='dos')
            assert int(entry['project_address'], 16) == start
            base = _word(entry, 'cs') * 16
            assert debug.dos_process_info()['allocation']['paragraphs'] > 0x100
            point = debug.breakpoint(base + 0x10c)['breakpoint_id']
            assert debug.run(timeout_ms=5000)['breakpoints'] == [point]
            debug.delete_breakpoint(point)
            assert _memory_bytes(debug, base-13, 2, qemu=True) == b'\x00\x01'
            resized = debug.registers(view='dos')
            assert _word(resized, 'esp') == 0xff0 and int(resized['project_address'], 16) == start+12
            artifact = debug.save_state()['artifact']
            trace_mov(debug)
            hot = debug.load_state(artifact)
            assert hot['source_binding_restored'] and hot['capture_epoch'] != resized['project_mapping']['capture_epoch']
            assert debug.vm.process is not first and first.poll() == 0
            second = debug.vm.process
            trace_mov(debug)
        assert second.poll() == 0

    with Project(db) as project:
        with project.debugger(str(process_runtime['executable']), tmp_path, **options) as debug:
            initial = debug.vm.process
            recovered = debug.load_state(artifact)
            owner = debug.vm.process
            assert initial.poll() == 0 and initial is not owner and recovered['source_binding_restored']
            observed = debug.registers(view='dos')
            assert observed['project_address'] == resized['project_address']
            assert observed['project_mapping']['capture_epoch'] != resized['project_mapping']['capture_epoch']
            assert observed['general'] == resized['general']
            assert debug.memory(start+12, length=3, view='static')['hex'] == 'b82a4c'
            trace_mov(debug)
            assert _exit_code(debug.run(timeout_ms=5000), qemu=True) == 42
        assert owner.poll() == 0
    assert binary.read_bytes() == data
    assert digest(process_disk['image']) == process_disk['prepared_sha256']
    assert digest(process_runtime['boot_image']) == process_disk['source_sha256']
    assert len(set(traces)) == 3
    with Project(db) as reopened:
        for trace in traces:
            result = reopened.event_trace_query(trace, predicate=predicate)
            assert result['matched_count'] == 1
            assert result['rows'][0]['pc']['project'] == start + 15
    record_property('verified_source_traces', len(traces))
    record_property('kept_paragraphs', 256)
    record_property('reopened', True)
    record_property('guest_exit', 42)


def test_changed_instruction_keeps_its_native_registers_only(
        tmp_path, process_runtime, process_disk, request, record_property):
    if os.environ.get('FDISBULL_REQUIRE_QEMU_CONTROL_RPC') != '1':
        pytest.skip('Select DOS register controls')
    assert request.config.option.maxfail == 1 and not getattr(request.config.option, 'numprocesses', None)
    # Replace one NOP in the disposable COM with XCHG AX,CX before reaching it.
    data = bytes.fromhex('c606070191 eb00 90 b82a4c cd21')
    binary = tmp_path / 'EDIT.COM'
    binary.write_bytes(data)
    options = launch_options(process_runtime, process_disk, qemu_clock='virtual')
    with Project.create(tmp_path/'edited.fdb', binary, image='com') as project:
        project.analyze(max_instructions=32)
        start = project.regions(1)[0].start
        with project.debugger(str(process_runtime['executable']), tmp_path, **options) as debug:
            owner = debug.vm.process
            base = _word(debug.registers(), 'cs') * 16
            first = debug.breakpoint(base+0x107)['breakpoint_id']
            assert debug.run(timeout_ms=5000)['breakpoints'] == [first]
            debug.delete_breakpoint(first)
            assert _memory_bytes(debug, base+0x107, 1, qemu=True) == b'\x91'
            changed = debug.registers(view='dos')
            assert changed['ip'] == '0x00000107' and changed['project_address'] is None
            assert not changed['project_mapping']['qualified'] and changed['project_mapping']['reason']
            assert changed['native_result']['linear_pc'] == hex(base+0x107)
            assert debug.memory(start+7, length=1, view='static')['hex'] == '91'
            assert debug.step(mode='into')['outcome'] == 'step'
            following = debug.registers(view='dos')
            assert following['ip'] == '0x00000108' and int(following['project_address'], 16) == start+8
            assert following['project_mapping']['qualified']
            assert _exit_code(debug.run(timeout_ms=5000), qemu=True) == 42
        assert owner.poll() == 0
    assert binary.read_bytes() == data
    assert digest(process_disk['image']) == process_disk['prepared_sha256']
    assert digest(process_runtime['boot_image']) == process_disk['source_sha256']
    record_property('changed_ip', '0107')
    record_property('mapped_again', '0108')
    record_property('guest_exit', 42)
