"""Opt-in real PE delta undo, cached-machine refusal and native recovery."""
import hashlib
import json
from pathlib import Path

import pytest

from fdisbull.project import Project
from test_wine_advanced import native_inputs


def _settle_checkpoint(debug, checkpoint):
    """Consume a possible breakpoint resume flag before recording any deltas."""
    from iced_x86 import Decoder, FlowControl

    before = debug.registers()
    entry = checkpoint + debug.delta
    assert int(before['rip'], 16) == entry
    # Locate the four explicit NOPs at a decoded boundary in checkpoint.
    # Skip the prologue to preserve the original return address for write_only.
    code = bytes.fromhex(debug.memory(checkpoint, length=32)['hex'])
    nop = None
    for instruction in Decoder(64, code, ip=entry):
        if instruction.is_invalid or instruction.flow_control != FlowControl.NEXT:
            break
        if code.startswith(b'\x90' * 4, instruction.ip - entry):
            nop = instruction.ip
            break
    assert nop is not None, 'Expected the authored four NOPs in checkpoint'

    debug.write_registers({'rip': {'expected': before['rip'], 'value': nop}})
    result = debug.step(count=1)
    assert result['completed'] and result['session']['stop_reason']['kind'] == 'step'
    event, = result['events']
    assert int(event['address'], 16) == nop and event['bytes'] == '90'
    after = debug.registers()
    assert int(after['rip'], 16) == nop + 1
    assert result['session']['stop_reason']['thread'] == before['thread']
    assert before['thread'] == event['registers']['thread'] == after['thread']
    assert before['general'] == event['registers']['general'] == after['general']
    # RF must clear on completion. Every other flag must stay identical.
    assert before['rflags'] == event['registers']['rflags']
    assert int(after['rflags'], 16) == (int(before['rflags'], 16) & ~(1 << 16))
    return after


@pytest.mark.parametrize('flags', [0x202, 0x10202])
def test_delta_setup_steps_one_checkpoint_nop_without_writing_flags(flags):
    from types import SimpleNamespace

    # The four bytes inside MOV are an immediate. Only the next four are NOPs.
    calls = []
    before = dict(rip='0x4100', rflags=hex(flags), thread=7, general={'rsp': '0x2000'})
    after = dict(before, rip='0x4106', rflags='0x202')
    snapshots = iter((before, after))
    event = dict(address='0x4105', bytes='90', registers=dict(before, rip='0x4105'))

    def step(*, count):
        calls.append(count)
        return dict(completed=True, session={'stop_reason': {'kind': 'step', 'thread': 7}}, events=[event])

    debug = SimpleNamespace(delta=0x4000, registers=lambda: next(snapshots),
                            memory=lambda address, length: {'hex': 'b89090909090909090c3'},
                            write_registers=calls.append, step=step)
    assert _settle_checkpoint(debug, 0x100) == after
    assert calls == [{'rip': {'expected': '0x4100', 'value': 0x4105}}, 1]


def projection(debug, address):
    registers = debug.registers()
    return ({key: registers[key] for key in ('general', 'rip', 'rflags', 'thread')},
            debug.memory(address, length=4)['hex'])


def test_real_pe_delta_undo_freezes_both_contexts_and_recovers_full_anchor(tmp_path):
    import lief
    from PIL import Image
    qemu, kernel, runtime, fixture = native_inputs()
    source = Path(fixture)
    original_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    binary = lief.PE.parse(str(source))
    base = binary.optional_header.imagebase
    exports = {item.name: base + item.address for item in binary.get_export().entries}
    path = tmp_path / 'deltas.fdb'
    with Project.create(path, source) as project:
        project.analyze(start=exports['checkpoint'], max_instructions=64)
        project.analyze(start=exports['write_only'], max_instructions=16)
        original_code = project.disassembly(address=exports['write_only'], version=1)['instructions']
        child = project.patch(exports['write_only'], '90')['version']
        with project.debugger(qemu, source.parent, kernel=kernel, initramfs=runtime,
                              files=[source.name], version=1) as debug:
            bp = debug.breakpoint(exports['checkpoint'])
            assert debug.run(timeout_ms=60000)['outcome'] == 'breakpoint'
            debug.delete_breakpoint(bp['breakpoint_id'])
            # Declared diagnostic setup, using the authored native oracle only.
            assert debug.memory(exports['counter'], length=4)['hex'] == '07000000'
            before = _settle_checkpoint(debug, exports['checkpoint'])
            debug.write_registers({'rip': {'expected': before['rip'],
                'value': debug.runtime_base + exports['write_only'] - base}})
            initial = projection(debug, exports['counter'])
            assert initial[0]['thread'] == before['thread']
            assert initial[0]['general'] == before['general']
            assert initial[0]['rflags'] == before['rflags']
            assert int(initial[0]['rip'], 16) == exports['write_only'] + debug.delta
            assert initial[1] == '07000000'
            frame = debug.screenshot('before-delta.png')
            machine = debug.machine  # Retain the handle before partial rewind.
            started = debug.cpu_delta_start([{'address': exports['counter'], 'length': 4}], max_steps=3)
            info = project.debug_anchor_stone_info(started['anchor']['artifact'])
            assert started['anchor_bytes_used'] == info['size'] + info['native_size']
            states = []
            for _ in range(3):
                states.append(projection(debug, exports['counter']))
                debug.cpu_delta_record()
            assert projection(debug, exports['counter'])[1] == '11000000'
            history = debug.cpu_delta_status()
            assert debug.capture_code(exports['write_only'], length=8)['artifact']
            assert debug.cpu_delta_status() == history
            result = debug.cpu_delta_rewind()
            assert result['partial_restored'] and not result['full_machine_restored']
            assert projection(debug, exports['counter']) == states[2]
            frozen = projection(debug, exports['counter'])
            for operation in (
                lambda: debug.run(guest_ms=None), lambda: debug.trace(count=1),
                lambda: debug.screenshot(), lambda: debug.save_anchor_stone(),
                lambda: debug.capture_code(exports['write_only'], length=8),
                lambda: debug.layers([]),
                lambda: debug.write_registers({'rax': {'expected': frozen[0]['general']['rax'], 'value': 42}}),
                lambda: debug.cpu_delta_record(), lambda: machine.resume(),
                lambda: machine.step(), lambda: machine.write_memory(0, '01', expected_hex='00')):
                with pytest.raises(ValueError, match='frozen'):
                    operation()
                assert projection(debug, exports['counter']) == frozen
            debug.cpu_delta_rewind(count=2)
            assert projection(debug, exports['counter']) == initial
            old_process = debug.rpc.process
            debug.cpu_delta_recover()
            assert not debug.cpu_delta_status()['frozen']
            assert projection(debug, exports['counter']) == initial
            assert old_process.poll() is not None and debug.rpc.process.pid != old_process.pid
            assert debug.capture_code(exports['write_only'], length=8)['artifact']
            scripted = debug.script({'format': 'fdisbull-script-1', 'steps': [
                {'op': 'delta-start', 'ranges': [{'address': exports['counter'], 'length': 4}]},
                {'op': 'delta-record'},
                # The authored counter is a stand-in for an agent-declared RNG group.
                {'op': 'delta-rewind', 'policy': {'name': 'preserve-counter',
                    'preserve_memory': [{'address': exports['counter'], 'length': 4}],
                    'allow_partial_resume': True}},
                {'op': 'memory', 'address': exports['counter'], 'length': 4},
                {'op': 'delta-status'},
                {'op': 'save-anchor-stone', 'as': 'derived'},
                {'op': 'capture-code', 'address': exports['write_only'], 'length': 8},
                {'op': 'trace', 'count': 1},
                {'op': 'load-anchor-stone', 'artifact': '$derived.artifact'},
                {'op': 'delta-status'},
                {'op': 'delta-recover'}]}, timeout_ms=240000)
            assert scripted['ok'], scripted
            assert scripted['steps'][3]['result']['hex'] == '11000000'
            branch = scripted['steps'][4]['result']
            assert branch['execution_allowed'] and not branch['resume_safe'] and not branch['valid']
            derived = scripted['steps'][5]['result']
            captured = scripted['steps'][6]['result']
            doc = json.loads(bytes(project.db.execute('SELECT data FROM debug_artifacts WHERE id=?',
                (captured['artifact'],)).fetchone()['data']))
            assert doc['identity']['delta_experiment']['policy']['name'] == 'preserve-counter'
            assert scripted['steps'][9]['result']['experiment'] == branch['experiment']
            assert debug.cpu_delta_status()['experiment'] is None
            assert projection(debug, exports['counter']) == initial
            debug.trace(count=1)
            assert projection(debug, exports['counter'])[1] == '11000000'
        assert project.disassembly(address=exports['write_only'], version=1)['instructions'] == original_code
        def code_byte(version):
            region = next(r for r in project.regions(version)
                          if r.start <= exports['write_only'] < r.start + len(r.data))
            return region.data[exports['write_only'] - region.start]
        assert code_byte(1) == 0xc7 and code_byte(child) == 0x90
    with Project(path) as reopened:
        assert reopened.debug_anchor_stone_info(started['anchor']['artifact'])['sha256'] == started['anchor']['sha256']
        exported = reopened.debug_export(frame['artifact'], tmp_path / 'stored-before.png')
        with Image.open(exported['output']) as image:
            assert image.size == (320, 200)
            image.verify()
        assert reopened.debug_anchor_stone_info(derived['artifact'])['metadata']['delta_experiment'] == branch['experiment']
        with reopened.debugger(qemu, source.parent, kernel=kernel, initramfs=runtime,
                               files=[source.name], version=1, state=derived['artifact']) as restored:
            status = restored.cpu_delta_status()
            assert status['experiment'] == branch['experiment']
            assert status['execution_allowed'] and not status['resume_safe']
            assert projection(restored, exports['counter'])[1] == '11000000'
            restored.trace(count=1)
    assert hashlib.sha256(source.read_bytes()).hexdigest() == original_hash
