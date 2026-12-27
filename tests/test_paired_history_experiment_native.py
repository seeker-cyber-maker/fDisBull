"""Paired JSON experiments over the existing TRACK.COM MOV BX / INC BX route.

The engines retain their own machine checkpoints and native register schemas.
Only the source-relative stops, original and alternate low words, and exit agree.
"""
from hashlib import sha256
import json
import os
from pathlib import Path

import pytest

from fdisbull.project import Project
from support.dos_process_fixture import BASELINE_CONFIG, digest, prepare_dos_baseline
from test_paired_tracking_lifetime import NEXT_IP, PROGRAM, SAVED_IP, SOURCE_HASH
from test_qemu_dos_workloads_native import workload_runtime
from test_qemu_dosbox_parity_native import _exit_code, _ip, _word
from test_qemu_game_cli_native import _end, _server


def _snapshot(call, static):
    registers = call('registers', view='dos')
    assert registers['cpu_mode'] == 'real'
    assert _word(registers, 'cs') == _word(registers, 'ds')
    assert _word(registers, 'ax', 'eax') == 0x1234
    image = call('memory', address=hex(static), length=len(PROGRAM), view='static')
    assert bytes.fromhex(image['hex']) == PROGRAM
    assert call('layer-stack')['active'] == []
    return _ip(registers), _word(registers, 'bx', 'ebx')


def _report(invoke, directory, identifier):
    output = directory / (identifier + '.json')
    receipt = invoke('debug-export', artifact=identifier, output=str(output))
    assert digest(output) == receipt['sha256']
    return json.loads(output.read_bytes()), receipt['sha256']


def _trial(invoke, directory, trial, expected, *, qemu, guarded, failed):
    report, _ = _report(invoke, directory, trial['script_report'])
    assert trial['ok'] is report['ok'] is (not failed)
    assert report['requested_steps'] == (5 if guarded else 3)
    assert report['completed_steps'] == (3 if failed else report['requested_steps'])
    steps = report['steps']
    assert [step['op'] for step in steps[:3]] == ['registers', 'run', 'registers']
    assert steps[1]['result']['outcome'] == 'breakpoint'
    before, after = (steps[i]['result'] for i in (0, 2))
    if qemu:
        assert trial['complete'] is (not failed)
        assert _word(before, 'rip', 'eip') == SAVED_IP and _word(after, 'rip', 'eip') == NEXT_IP
        value = after['registers']['rbx']
    else:
        assert _ip(before) == SAVED_IP and _ip(after) == NEXT_IP
        value = after['general']['ebx']
    assert _word(before, 'rax', 'eax') == _word(after, 'rax', 'eax') == 0x1234
    assert _word(after, 'rbx', 'ebx') == _word(trial['registers'], 'rbx', 'ebx') == expected
    if failed:
        assert len(steps) == 4 and steps[-1]['op'] == 'assert' and not steps[-1]['ok']
        assert report['error']['index'] == 3 and 'Assertion failed' in report['error']['message']
    elif guarded:
        assert len(steps) == 5 and all(step['result']['matched'] for step in steps[3:])
    return value, _word(before, 'rbx', 'ebx')


def _exercise(root, options, record_property):
    backend = options['backend']
    qemu = backend == 'qemu-dos'
    emulator = digest(options['executable'])
    directory = root / 'game'
    directory.mkdir(parents=True)
    source = directory / 'TRACK.COM'
    source.write_bytes(PROGRAM)
    database = root / 'trials.fdb'
    with Project.create(database, source, image='com') as project:
        project.analyze(max_instructions=64)
        static = project.regions(1)[0].start
    start = static + SAVED_IP - 0x100
    assert PROGRAM[start-static:start-static+4] == bytes.fromhex('bb785643')
    receipts = []
    with _server(database, root / 'server.log', []) as (invoke, request):
        launched = invoke('debug-launch', game_dir=str(directory), **options)
        run = launched['run']

        def call(method, **params):
            return invoke('debug-' + method, run=run, **params)

        try:
            mapping = launched['mapping']
            actual = mapping['runtime_inputs']['qemu_image']['sha256'] if qemu else mapping['emulator_sha256']
            assert actual == emulator and mapping['source_sha256'] == SOURCE_HASH
            if not qemu:
                assert mapping['capabilities']['code_layers'], 'Select the layers-capable FDISBULL_DOSBOX'
            point = call('breakpoint', address=start, view='static')['breakpoint_id']
            assert call('run', timeout_ms=10000)['outcome'] == 'breakpoint'
            call('delete-breakpoint', breakpoint_id=point)
            before = _snapshot(call, static)
            assert before[0] == SAVED_IP
            layer = call('layer-patch', name='alternate BX', address=hex(start + 1), kind='execute',
                         expected_hex='7856', data_hex='bc9a', activate=False,
                         **({'space': 'source'} if qemu else {}))['layer']
            layer_hash = invoke('debug-layer-info', layer=layer)['sha256']
            call('breakpoint', address=static + NEXT_IP - 0x100, view='static')
            assert _snapshot(call, static) == before
            baseline_value = None
            for guarded in (False, True):
                steps = [dict(op='registers'), dict(op='run', expect='breakpoint', timeout_ms=10000),
                         {'op': 'registers', 'as': 'post'}]
                if guarded:
                    # Use the exact representation retained by this engine's
                    # successful baseline, independently checked as BX=5679h.
                    field = '$post.registers.rbx' if qemu else '$post.general.ebx'
                    steps.extend([dict(op='assert', value=field, equals=baseline_value),
                                  dict(op='assert', value='suffix', equals='suffix')])
                script = dict(format='fdisbull-script-1', steps=steps)
                if qemu:
                    script['backend'] = backend
                label = 'mismatch' if guarded else 'changed'
                saved = call('save-experiment', name=label + '.json', script=script)
                key = saved['artifact']
                assert _snapshot(call, static) == before
                result = call('compare-experiment', experiment=key, layers=[layer], timeout_ms=60000)
                assert result['experiment'] == key and result['baseline_restored']
                assert result['checkpoint']['artifact'] == saved['metadata']['checkpoint']
                assert result['script_sha256'] == saved['metadata']['script_sha256']
                assert _snapshot(call, static) == before
                comparison = result['comparison']
                if guarded:
                    assert not result['ok'] and not comparison['complete']
                    assert comparison['observed_difference'] is None
                    assert result['error']['type'] == 'ScriptFailure' and result['error']['trial'] == 'layer'
                    assert result['error']['step']['index'] == 3 and result['error']['step']['op'] == 'assert'
                else:
                    assert result['ok'] and comparison['complete'] and comparison['observed_difference'] is True
                for arm, expected in (('baseline', 0x5679), ('layer', 0x9abd)):
                    value, entry_bx = _trial(invoke, root, result[arm], expected, qemu=qemu,
                                             guarded=guarded, failed=guarded and arm == 'layer')
                    assert entry_bx == before[1]
                    if arm == 'baseline':
                        if guarded:
                            assert baseline_value == value
                        baseline_value = value
                document, pin = _report(invoke, root, result['artifact'])
                assert document['experiment'] == key and document['baseline_restored']
                assert document['ok'] is result['ok'] and document['checkpoint'] == result['checkpoint']
                receipts.append((key, saved['sha256'], result['checkpoint'], result['artifact'], pin))
                record_property(backend + '_' + label + '_comparison_sha256', pin)
                record_property(backend + '_' + label + '_checkpoint_sha256', result['checkpoint']['sha256'])

            # Leave the baseline deliberately, then require explicit recovery
            # and the restored logical breakpoint's live identity.
            assert call('run', timeout_ms=10000)['outcome'] == 'breakpoint'
            assert _snapshot(call, static) == (NEXT_IP, 0x5679)
            restored = call('restore-experiment', experiment=key)
            assert restored['experiment'] == key and restored['active_layers'] == []
            if qemu:
                assert restored['source_binding_restored']
            else:
                assert restored['hit_counts_restored']
            assert _snapshot(call, static) == before
            rebound, = restored['controls']['breakpoints'].values()
            call('delete-breakpoint', breakpoint_id=rebound['breakpoint_id'])
            code = _exit_code(call('run', timeout_ms=10000), qemu=qemu)
            assert code == 37
        finally:
            _end(invoke, run)

    with Project(database) as reopened:
        assert reopened.debug_layer_info(layer)['sha256'] == layer_hash
        rows = {row['id']: row for row in reopened.debug_artifacts(run=run)['artifacts']}
        for key, saved_hash, checkpoint, report, pin in receipts:
            assert rows[key]['sha256'] == saved_hash and rows[report]['sha256'] == pin
            assert reopened.debug_experiment_info(key)['checkpoint'] == checkpoint
            assert reopened.debug_state_info(checkpoint['artifact'])['sha256'] == checkpoint['sha256']
    assert digest(source) == SOURCE_HASH and digest(options['executable']) == emulator
    record_property(backend + '_executable_sha256', emulator)
    record_property(backend + '_layer_sha256', layer_hash)
    return tuple(_word(document[arm]['registers'], 'rbx', 'ebx') for arm in ('baseline', 'layer')), code


def test_paired_json_experiment_effect_failure_and_baseline(tmp_path, workload_runtime, monkeypatch, record_property):
    rt = workload_runtime
    required = ('FDISBULL_QEMU_LAYERS', 'FDISBULL_QEMU_IMG')
    if not all(os.environ.get(k) for k in required):
        if os.environ.get('FDISBULL_REQUIRE_QEMU_LAYERS') == '1':
            pytest.fail('Paired experiment requires the QEMU layers executable and checkpoint tool')
        pytest.skip('Select FDISBULL_QEMU_LAYERS and FDISBULL_QEMU_IMG')
    native, tool = (Path(os.environ[k]).resolve(strict=True) for k in required)
    assert native == rt['qemu'], 'Select the same layer-capable QEMU for both QEMU selectors'
    monkeypatch.setenv('FDISBULL_TARGET_STORE', str(tmp_path / 'objects'))
    disk = prepare_dos_baseline(rt['boot_image'], tmp_path / 'experiment.img', rt['mcopy'],
                                config=b'SWITCHES=/F\r\n' + BASELINE_CONFIG)
    legacy = dict(backend='dosbox', executable=str(rt['dosbox']))
    candidate = dict(backend='qemu-dos', executable=str(native), dos_boot_image=str(disk['image']),
                     dos_startup_batch='FDAUTO.BAT', dos_mcopy=str(rt['mcopy']), qemu_transport='pipe',
                     qemu_firmware=str(rt['firmware']), qemu_clock='virtual', qemu_checkpoint_tool=str(tool),
                     boot_timeout_ms=60000)
    left = _exercise(tmp_path / 'reference', legacy, record_property)
    right = _exercise(tmp_path / 'native', candidate, record_property)
    assert left == right == ((0x5679, 0x9abd), 37)
    assert digest(disk['image']) == disk['prepared_sha256'] and digest(rt['boot_image']) == rt['boot_sha256']
    record_property('program_sha256', SOURCE_HASH)
    record_property('boot_sha256', rt['boot_sha256'])
    record_property('prepared_sha256', disk['prepared_sha256'])
    record_property('observations_sha256', sha256(json.dumps(left).encode()).hexdigest())
