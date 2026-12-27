"""Fresh Python and JSON controller checks without starting an emulator."""
import json
import os

import pytest

import test_qemu_dice_idle_process_native as native
from test_qemu_five_dice_idle import _fixture
from test_qemu_five_dice_idle_native import _idle_observation


@pytest.mark.skipif(os.name != 'posix', reason='Requires the owned POSIX controller')
def test_fresh_client_and_json_server_bind_the_imported_packages_and_exit(tmp_path, monkeypatch):
    monkeypatch.setenv('FDISBULL_DOSBOX', 'unselected')
    monkeypatch.setenv('FDISBULL_QEMU_DOS', 'unselected')
    leaders = set()
    for role in ('producer', 'receiver'):
        reply = native._transfer(tmp_path, role)
        assert reply['result'] == {} and reply['identity'] == native._identity()
        receipt = json.loads((tmp_path/(role + '-owner.json')).read_bytes())
        assert receipt['pid'] == receipt['pgid'] == reply['pid'] != os.getpid()
        assert receipt['passed'] and receipt['group_gone'] and receipt['leader_reaped']
        leaders.add(reply['pid'])
    assert len(leaders) == 2
    assert not (tmp_path/'idle.fdb').exists()


@pytest.mark.parametrize('fault', [None, 'aliased-vector', 'bad-idle-frame'])
def test_json_reader_preserves_the_two_frame_oracle(fault):
    debug, caller, vector = _fixture(fault)

    def invoke(method, *, run, **params):
        assert run == 'receiver'
        if method == 'debug-registers':
            return debug.registers()
        assert method == 'debug-memory'
        return debug.memory(int(params.pop('address'), 16), **params)

    game = native._json_game(invoke, 'receiver')
    if fault:
        with pytest.raises(AssertionError):
            _idle_observation(game, caller, vector)
    else:
        assert _idle_observation(game, caller, vector) == _idle_observation(debug, caller, vector)


@pytest.mark.parametrize('fault', ['stale-owner', 'changed-state', 'wrong-launch', 'receiver-reused',
                                  'lost-binding', 'unchanged-session', 'changed-emulator'])
def test_bad_handoff_cannot_send_commands_to_the_game(tmp_path, fault):
    executable = tmp_path/'identity'
    executable.write_bytes(b'static identity only')
    pin = native.digest(executable)
    options = dict(backend='qemu-dos', executable=str(executable), dos_boot_image=str(executable))
    checkpoint = dict(artifact='state', sha256='a' * 64, metadata=dict(origin_run='first'))
    control = dict(first='first', origin='old-vm', checkpoint=checkpoint, launch=options,
                   emulator=pin, baseline=pin)
    if fault == 'wrong-launch':
        options['backend'] = 'dosbox'
    seen = []

    def request(method, **params):
        assert method == 'debug-status' and params['run'] == 'first'
        return dict(ok=fault == 'stale-owner', error=dict(message='Live run not owned by this server'))

    def invoke(method, **params):
        seen.append(method)
        if method == 'debug-state-info':
            return dict(checkpoint, sha256='b' * 64) if fault == 'changed-state' else checkpoint
        if method == 'debug-load-state':
            return dict(checkpoint, origin_run='first', host_files_restored=False,
                        source_binding_restored=fault != 'lost-binding')
        if method in ('debug-launch', 'debug-status'):
            session = 'initial' if method == 'debug-launch' or fault == 'unchanged-session' else 'restored'
            image = dict(sha256='wrong' if fault == 'changed-emulator' else pin)
            return dict(run='first' if fault == 'receiver-reused' else 'second', session_id=session,
                        state='stopped', mapping=dict(backend='qemu-dos', runtime_inputs=dict(qemu_image=image)))
        pytest.fail(f'Unexpected request {method}')

    with pytest.raises(AssertionError):
        native._receive(tmp_path/'idle.fdb', control, invoke, request)
    if fault in ('stale-owner', 'changed-state', 'wrong-launch'):
        assert 'debug-launch' not in seen
    if fault == 'receiver-reused':
        assert 'debug-load-state' not in seen
