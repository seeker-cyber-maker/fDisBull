"""Public linear-RAM routes across fresh JSON servers on each DOS engine.

Use the same authored STATUS.COM as the direct paired test. Only its scratch
status at DS:0202h, outside the executable image, receives test writes.
"""
from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path

import pytest

from fdisbull.project import Project
from support.dos_process_fixture import BASELINE_CONFIG, digest, prepare_dos_baseline
from test_qemu_dos_workloads_native import workload_runtime
from test_qemu_dosbox_parity_native import _exit_code, _ip, _word
from test_qemu_game_cli_native import _end, _server


SETUP = bytes.fromhex('c70600024142 c606020225')  # DS:0200h = 'AB', 37
STATUS = SETUP + bytes.fromhex('a00202 b44c cd21')  # AL = [0202h], DOS exit
SOURCE = sha256(STATUS).hexdigest()


def _binding(address, name, *, consume=False):
    # The observed byte 25h differs from the expected byte outside the mask.
    # The 25h -> 2Ah edit consumes only the low-nibble witness.
    return dict(name=name, address=address, length=3, space='linear',
                expected_hex='414205' if consume else '414200',
                mask_hex='ffff0f' if consume else 'ffff00',
                provenance=dict(sha256=SOURCE, layout='STATUS.COM DS:0200h'))


def _identity(ok):
    if not ok:
        pytest.fail('Unexpected project, owner or runtime binding identity')


def _check_binding(item, run, address, *, consume=False):
    spec = _binding(address, item['name'], consume=consume)
    assert int(item['address'], 0) == address and item['witness_hex'] == '414225'
    assert all(item[key] == spec[key] for key in ('space', 'length', 'mask_hex', 'expected_hex', 'provenance'))
    identity = item['identity']
    _identity(identity['run'] == run and bool(identity['epoch']))
    assert identity['source_sha256'] == SOURCE
    context = identity['memory_context']
    assert context['space'] == 'linear' and context['paging_enabled'] is False


def _verify_edit(edit, item, value, *, consumed):
    _identity(edit['binding'] == item['id'] and edit['run'] == item['identity']['run'])
    assert edit['address']['space'] == 'linear' and edit['length'] == 1
    assert int(edit['address']['offset'], 0) == int(item['address'], 0) + 2
    assert edit['before_hex'] == '25' and edit['after_hex'] == value
    assert edit['binding_invalidated'] is consumed and edit['verified'] is True
    assert edit['dispatch_outcome'] == 'readback-verified' and edit['state_restore_used'] is False


def _scratch(call):
    regs = call('registers', view='dos')
    assert _ip(regs) == 0x100 + len(SETUP) and _word(regs, 'ds') == _word(regs, 'cs')
    address = _word(regs, 'ds') * 16 + 0x200
    assert len(STATUS) < 0x100 and 0 < address < address + 3 <= 0xa0000
    return address


@contextmanager
def _parked(database, role, options, static, emulator):
    with _server(database, database.parent / (role + '.log'), []) as (invoke, request):
        launched = invoke('debug-launch', **options)
        run = launched['run']

        def call(method, **params):
            return invoke('debug-' + method, run=run, **params)

        def reject(method, message, *, owner=run, **params):
            response = request('debug-' + method, project=str(database), run=owner, **params)
            if response['ok'] or message not in response['error']['message']:
                pytest.fail('Expected ' + method + ' refusal for ' + message)

        try:
            mapping = launched['mapping']
            assert mapping['source_sha256'] == SOURCE
            if options['backend'] == 'qemu-dos':
                assert mapping['runtime_inputs']['qemu_image']['sha256'] == emulator
            else:
                assert mapping['emulator_sha256'] == emulator
            point = call('breakpoint', address=static + len(SETUP), view='static')
            assert call('run', timeout_ms=10000)['outcome'] == 'breakpoint'
            call('delete-breakpoint', breakpoint_id=point['breakpoint_id'])
            yield invoke, call, reject, run, _scratch(call)
        finally:
            _end(invoke, run)


def _save_scripts(invoke, address, qemu):
    # The refusal must stop the script before a second, valid scratch write.
    bad = [dict(op='write-runtime-memory', binding='observer', offset=2,
                data_hex='00', expected_hex=expected) for expected in ('00', '25')]
    good = [
        dict(op='bind-runtime-memory', **_binding(address, 'ticket', consume=True), **{'as': 'ticket'}),
        dict(op='runtime-memory', binding='ticket', offset=2, length=1),
        dict(op='runtime-memory', binding='$ticket.id', offset=2, length=1, **{'as': 'before'}),
        dict(op='write-runtime-memory', binding='$ticket.id', offset=2,
             data_hex='2a', expected_hex='$before.hex'),
    ]
    saved = []
    for name, steps in (('refused.json', bad), ('consume.json', good)):
        script = dict(format='fdisbull-script-1', steps=steps)
        if qemu:
            script['backend'] = 'qemu-dos'
        result = invoke('debug-save-script', name=name, script=script)
        encoded = json.dumps(script, sort_keys=True, separators=(',', ':')).encode()
        assert result['sha256'] == sha256(encoded).hexdigest()
        saved.append(result)
    return saved


def _consume_script(call, saved, run, address):
    def execute(script):
        result = call('script', script_id=script['script_id'], timeout_ms=10000)
        _identity(result['run'] == run)
        assert result['script_sha256'] == script['sha256']
        return result

    failed = execute(saved[0])
    assert not failed['ok'] and failed['completed_steps'] == 0 and failed['requested_steps'] == 2
    assert len(failed['steps']) == 1 and failed['error']['op'] == 'write-runtime-memory'
    assert failed['error']['index'] == 0 and 'expected bytes mismatch' in failed['error']['message']
    assert call('runtime-memory', binding='observer', length=3)['hex'] == '414225'
    route = execute(saved[1])
    assert route['ok'] and route['completed_steps'] == route['requested_steps'] == 4
    bound, named, by_id, changed = (step['result'] for step in route['steps'])
    _check_binding(bound, run, address, consume=True)
    _identity(named == by_id and by_id['binding'] == bound['id'])
    assert by_id['hex'] == '25'
    _verify_edit(changed, bound, '2a', consumed=True)
    return bound


def _stale(reject, item, preimage):
    refused = 0
    for key in ('id', 'name'):
        reject('write-runtime-memory', 'invalidated runtime binding', binding=item[key],
               data_hex='00', offset=2, expected_hex=preimage)
        refused += 1
    return refused


def _finish(call, reject, observer, ticket, qemu):
    assert _stale(reject, ticket, '2a') == 2
    view = call('runtime-memory', binding=observer['id'], length=3)
    assert view['hex'] == '41422a'
    result = call('run', timeout_ms=10000, **({} if qemu else dict(guest_ms=1000, fast_forward=True)))
    code = _exit_code(result, qemu=qemu)
    assert code == 42
    return code


def _exercise(root, options, record_property):
    backend = options['backend']
    qemu = backend == 'qemu-dos'
    database = root / 'status.fdb'
    game = root / 'program'
    game.mkdir(parents=True)
    source = game / 'STATUS.COM'
    source.write_bytes(STATUS)
    options['game_dir'] = str(game)
    emulator = digest(Path(options['executable']))
    with Project.create(database, source, image='com') as project:
        project.analyze(max_instructions=32)
        static = project.regions(1)[0].start
    with _parked(database, 'producer', options, static, emulator) as (invoke, call, reject, first, address):
        observer = call('bind-runtime-memory', **_binding(address, 'observer'))
        _check_binding(observer, first, address)
        spec = _binding(address, 'ticket', consume=True)
        reject('bind-runtime-memory', 'identity witness mismatch', **dict(spec, expected_hex='414206'))
        ticket = call('bind-runtime-memory', **spec)
        _check_binding(ticket, first, address, consume=True)
        named = call('runtime-memory', binding='ticket', offset=2, length=1)
        _identity(named == call('runtime-memory', binding=ticket['id'], offset=2, length=1))
        assert named['hex'] == '25'
        scripts = _save_scripts(invoke, address, qemu)
        state = call('save-state', name='status.qcow2' if qemu else 'status.sav')
        reject('write-runtime-memory', 'expected bytes mismatch', binding='ticket',
               data_hex='00', offset=2, expected_hex='00')
        edit = call('write-runtime-memory', binding='ticket', data_hex='2a', offset=2, expected_hex=named['hex'])
        _verify_edit(edit, ticket, '2a', consumed=True)
        direct = _finish(call, reject, observer, ticket, qemu)

    with _parked(database, 'receiver', options, static, emulator) as (invoke, call, reject, second, current):
        _identity(first != second)
        reject('status', 'Live run not owned', owner=first)
        info = invoke('debug-state-info', artifact=state['artifact'])
        assert info['sha256'] == state['sha256'] and info['metadata']['source_sha256'] == SOURCE
        assert info['metadata']['format'] == ('fdisbull-qemu-dos-process-qcow2-v2' if qemu else 'dosbox-x-native')
        stored = invoke('debug-scripts')['scripts']
        _identity([(x['id'], x['sha256']) for x in stored] ==
                  [(x['script_id'], x['sha256']) for x in scripts])
        receiver = call('bind-runtime-memory', **_binding(current, 'receiver'))
        _check_binding(receiver, second, current)
        # A distinct pre-load value proves the old bytes actually return.
        edit = call('write-runtime-memory', binding='receiver', data_hex='26', offset=2, expected_hex='25')
        _verify_edit(edit, receiver, '26', consumed=False)
        assert call('runtime-memory', binding='receiver', length=3)['hex'] == '414226'
        loaded = call('load-state', artifact=state['artifact'])
        _identity(loaded['artifact'] == state['artifact'])
        assert loaded['sha256'] == info['sha256'] and _scratch(call) == address
        if qemu:
            _identity(loaded['origin_run'] == first)
            assert loaded['source_binding_restored']
        refused = sum(_stale(reject, item, '25') for item in (observer, ticket, receiver))
        fresh = call('bind-runtime-memory', **_binding(address, 'observer'))
        _check_binding(fresh, second, address)
        _identity(fresh['id'] != observer['id'] and fresh['identity']['epoch'] != receiver['identity']['epoch'])
        assert call('runtime-memory', binding='observer', length=3)['hex'] == '414225'
        consumed = _consume_script(call, scripts, second, address)
        _identity(consumed['id'] != ticket['id'])
        restored = _finish(call, reject, fresh, consumed, qemu)

    with Project(database) as project:
        runs = project.debug_runs()['runs']
        _identity(len(runs) == 2 and {row['id'] for row in runs} == {first, second})
        assert all(row['ended'] and row['metadata']['source_sha256'] == SOURCE for row in runs)
        artifacts = project.debug_artifacts(run=second)['artifacts']
        assert [a['sha256'] for a in artifacts if a['kind'] == 'script'] == [s['sha256'] for s in scripts]
        reports = [a['metadata'] for a in artifacts if a['kind'] == 'script-result']
        assert [(r['ok'], r['completed_steps']) for r in reports] == [(False, 0), (True, 4)]
        for run, expected in ((first, ['2a']), (second, ['26', '2a'])):
            events = project.debug_events(run, limit=10000)['events']
            assert len(events) < 10000
            writes = [row for row in events if row['operation'].startswith('runtime-memory-write')]
            assert [row['operation'] for row in writes] == [
                'runtime-memory-write-attempt', 'runtime-memory-write'] * len(expected)
            assert [row['evidence']['after_hex'] for row in writes[1::2]] == expected
    assert source.read_bytes() == STATUS and digest(Path(options['executable'])) == emulator
    record_property(backend + '_executable_sha256', emulator)
    record_property(backend + '_restored_state_sha256', loaded['sha256'])
    record_property(backend + '_refusal_script_sha256', scripts[0]['sha256'])
    record_property(backend + '_consuming_script_sha256', scripts[1]['sha256'])
    record_property(backend + '_stale_writes_refused', refused)
    record_property(backend + '_direct_exit', direct)
    record_property(backend + '_restored_exit', restored)
    return direct, restored, refused


def test_paired_status_json_script_and_reopened_state(tmp_path, workload_runtime, record_property):
    rt = workload_runtime
    tool = os.environ.get('FDISBULL_QEMU_IMG')
    if not tool:
        if os.environ.get('FDISBULL_REQUIRE_QEMU_DOS_OS') == '1':
            pytest.fail('Reopened process checkpoints require FDISBULL_QEMU_IMG')
        pytest.skip('Select FDISBULL_QEMU_IMG for paired checkpoint routes')
    tool = str(Path(tool).expanduser().resolve(strict=True))
    boot = prepare_dos_baseline(rt['boot_image'], tmp_path / 'status.img', rt['mcopy'],
                                config=b'SWITCHES=/F\r\n' + BASELINE_CONFIG)
    record_property('status_com_sha256', SOURCE)
    record_property('boot_image_sha256', rt['boot_sha256'])
    record_property('prepared_boot_sha256', boot['prepared_sha256'])
    record_property('mcopy_sha256', digest(rt['mcopy']))
    record_property('qemu_img_sha256', digest(tool))
    reference = dict(backend='dosbox', executable=str(rt['dosbox']))
    native = dict(backend='qemu-dos', executable=str(rt['qemu']), dos_boot_image=str(boot['image']),
                  dos_startup_batch='FDAUTO.BAT', dos_mcopy=str(rt['mcopy']), qemu_transport='pipe',
                  qemu_firmware=str(rt['firmware']), qemu_clock='virtual', qemu_checkpoint_tool=tool,
                  boot_timeout_ms=60000)
    left = _exercise(tmp_path / 'dosbox', reference, record_property)
    right = _exercise(tmp_path / 'qemu-dos', native, record_property)
    assert left == right == (42, 42, 6)
    assert digest(rt['boot_image']) == rt['boot_sha256']
    assert digest(boot['image']) == boot['prepared_sha256']
