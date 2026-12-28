"""Host contract for the native QEMU DOS IDA endpoint adapter.

The endpoint must admit `qemu-dos` only with explicit DOS boot inputs, refuse
options that belong to another backend, and map the public QEMU machine/DOS
API onto the IDA interface-31 events without reaching into DOSBox RPC names.
"""
import json
import socket
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from fdisbull import ida_wire as w
from fdisbull.ida_dosbox import DOSRemoteDebugger, IOCTL, Endpoint, Session, build_parser


class _FakeProcess:
    pid = 4242
    returncode = None

    def poll(self):
        return None


class _FakeDebug:
    def __init__(self):
        self.vm = SimpleNamespace(process=_FakeProcess())
        self.calls = []
        self.breakpoints = {}
        self.raw = dict(rax='0x1234', rbx='0x0', rcx='0x0', rdx='0x0', rsi='0x0',
                        rdi='0x0', rbp='0x0', rsp='0x0', rip='0x0', cs='0x1000',
                        ds='0x1100', es='0x1100', ss='0x1100', fs='0x0', gs='0x0',
                        eflags='0x46')
        self.stopped = dict(state='stopped', native_state={'running': False},
                            process={'state': 'active'}, process_stop={})

    def _event(self, *args, **kwargs):
        return None

    def dos_process_info(self):
        return dict(source_mapping=dict(runtime_base=0x1100, module_size=0x40,
                                        entry_linear=0x1100))

    def registers(self):
        return dict(cpu_mode='real', instruction_pointer='0x0', flags='0x46',
                    registers=dict(self.raw))

    def memory(self, address, *, length=16, space='physical'):
        return dict(hex='90' * length)

    def write_memory(self, address, data_hex, *, expected_hex, space='physical'):
        self.calls.append(('write_memory', address, data_hex, expected_hex, space))
        return dict(context='machine')

    def write_registers(self, edits):
        self.calls.append(('write_registers', dict(edits)))
        for name, item in edits.items():
            self.raw[name] = hex(item['value'])
        return dict(context='machine')

    def breakpoint(self, address, *, access='x', length=1):
        identifier = f'bp-{len(self.breakpoints) + 1}'
        self.breakpoints[identifier] = dict(address=address, access=access, length=length)
        return dict(breakpoint_id=identifier, address=hex(address))

    def delete_breakpoint(self, breakpoint_id):
        self.calls.append(('delete', breakpoint_id))
        self.breakpoints.pop(breakpoint_id, None)

    def resume(self):
        self.calls.append(('resume',))

    def pause(self):
        self.calls.append(('pause',))

    def step(self, *, mode='into'):
        self.calls.append(('step', mode))
        return dict(outcome='step', timed_out=False,
                    session={'stop_reason': dict(kind='step', native_reply='T05')})

    def run(self, *, timeout_ms=10000):
        return self.stopped


@pytest.fixture
def paths(tmp_path):
    project = tmp_path / 'TARGET.fdb'
    project.write_bytes(b'')
    executable = tmp_path / 'TARGET.COM'
    executable.write_bytes(bytes.fromhex('b8004ccd21'))
    game = tmp_path / 'game'
    game.mkdir()
    boot = tmp_path / 'boot.img'
    boot.write_bytes(b'')
    return project, executable, game, boot


def _session():
    project = SimpleNamespace(meta={'filename': 'TARGET.COM'})
    session = Session(project, 'TARGET.COM', '.', backend='qemu-dos')
    session.debug = _FakeDebug()
    return session


def test_parser_admits_native_dos_backend():
    args = build_parser().parse_args(['p', '--executable', 'e', '--game-dir', 'g',
                                      '--backend', 'qemu-dos', '--dos-boot-image', 'b'])
    assert args.backend == 'qemu-dos' and args.dos_boot_image == 'b'


def test_endpoint_forwards_optional_disk_timing_only_for_native_dos(paths, monkeypatch):
    from fdisbull import ida_dosbox

    project, executable, game, boot = paths
    flags = ['--qemu-clock', 'virtual', '--qemu-checkpoint-tool', 'img',
             '--qemu-firmware', 'firmware', '--qemu-disk-read-profile', 'sync-pio']
    argv = ['fdisbull-ida', str(project), '--executable', str(executable), '--game-dir', str(game),
            '--backend', 'qemu-dos', '--dos-boot-image', str(boot), *flags]
    opened = Mock(return_value=nullcontext(SimpleNamespace(
        address=('127.0.0.1', 0), password_file='unused', thread=Mock(), error=None)))
    with monkeypatch.context() as patch:
        patch.setattr(ida_dosbox, 'Endpoint', opened)
        patch.setattr('sys.argv', argv)
        ida_dosbox.main()
    selected = opened.call_args.kwargs
    assert selected['qemu_disk_read_profile'] == 'sync-pio'
    endpoint = Endpoint(project, executable, game, **selected)
    try:
        assert endpoint.debug_options['qemu_disk_read_profile'] == 'sync-pio'
        assert endpoint.debug_options['qemu_clock'] == 'virtual'
    finally:
        endpoint.listener.close()
        endpoint.credential.close()
    for missing in ('qemu_clock', 'qemu_checkpoint_tool', 'qemu_firmware'):
        with pytest.raises(ValueError, match='sync-pio requires'):
            Endpoint(project, executable, game, **dict(selected, **{missing: None}))
    with pytest.raises(ValueError, match='require backend=qemu-dos'):
        Endpoint(project, executable, game, qemu_disk_read_profile='sync-pio')
    with pytest.raises(SystemExit):
        build_parser().parse_args([*argv[1:-1], 'other'])


def test_endpoint_requires_explicit_boot_image(paths):
    project, executable, game, boot = paths
    with pytest.raises(ValueError, match='dos_boot_image'):
        Endpoint(project, executable, game, backend='qemu-dos')


def test_endpoint_refuses_window_for_native_dos(paths):
    project, executable, game, boot = paths
    with pytest.raises(ValueError, match='only by the native DOSBox'):
        Endpoint(project, executable, game, backend='qemu-dos', dos_boot_image=boot, window=True)


def test_endpoint_refuses_linux_kernel_options_for_native_dos(paths):
    project, executable, game, boot = paths
    with pytest.raises(ValueError, match='not kernel'):
        Endpoint(project, executable, game, backend='qemu-dos', dos_boot_image=boot, kernel='k')


def test_endpoint_refuses_native_boot_options_for_dosbox(paths):
    project, executable, game, boot = paths
    with pytest.raises(ValueError, match='require backend=qemu-dos'):
        Endpoint(project, executable, game, backend='dosbox', dos_boot_image=boot)


def test_endpoint_admits_native_dos_options(paths):
    project, executable, game, boot = paths
    endpoint = Endpoint(project, executable, game, backend='qemu-dos',
                        dos_boot_image=boot, dos_mcopy='mcopy', qemu_transport='pipe')
    try:
        options = endpoint.debug_options
        assert options['backend'] == 'qemu-dos'
        assert options['dos_boot_image'] == boot
        assert options['dos_mcopy'] == 'mcopy' and options['qemu_transport'] == 'pipe'
        assert 'kernel' not in options and 'window' not in options
        assert 'qemu_disk_read_profile' not in options
    finally:
        endpoint.listener.close()


def test_module_event_uses_dos_process_mapping():
    session = _session()
    event = session.event(1)
    assert event['pid'] == 4242
    assert event['module'] == dict(name='TARGET.COM', base=0x1100, size=0x40, rebase_to=0x1100)


def test_registers_normalize_native_dos_shape():
    values = _session().regs()
    assert values['eax'] == 0x1234 and values['cs'] == 0x1000
    assert values['eip'] == 0 and values['efl'] == 0x46


def test_poll_maps_native_watchpoint_to_the_byte_that_triggered():
    session = _session()
    session.breakpoints[0x1100] = dict(address=0x1100, ids=['bp-1','bp-2'], type=1)
    session.operation = 'native-run'
    session.debug.stopped = dict(outcome='watchpoint', timed_out=False,
        session={'stop_reason': dict(kind='watchpoint', breakpoint_ids=['bp-2'],
                                     native_reply='T05thread:1;watch:1101;')})
    event = session.poll(10)
    assert event['eid'] == 5 and event['hardware_address'] == 0x1101
    assert session.operation is None


def test_poll_returns_none_while_running_and_maps_guest_exit():
    session = _session()
    session.operation = 'native-run'
    session.debug.stopped = dict(outcome='timeout', timed_out=True,
        session={'stop_reason': dict(kind='timeout')})
    assert session.poll(10) is None
    session.debug.stopped = dict(outcome='guest_exit', timed_out=False,
        session={'stop_reason': dict(kind='guest_exit',
            guest_exit={'code': 37, 'type': 'normal'})})
    event = session.poll(10)
    assert event['eid'] == 2 and event['exit_code'] == 37
    session.dispatch(w.CONTINUE, w.Reader(w.encode_event(event)))
    assert session.operation is None and session.poll(10) is None


def test_continue_uses_public_resume_and_step_queues_event():
    session = _session()
    session.pending = session.event(13)
    code, _ = session.dispatch(w.CONTINUE, w.Reader(w.encode_event(session.pending)))
    assert code == w.OK and ('resume',) not in session.debug.calls
    assert session.operation == 'native-run'
    stepped = _session()
    stepped.pending = stepped.event(13)
    stepped.dispatch(w.RESUME_MODE, w.Reader(w.dd(1) + w.dd(1)))
    stepped.pending = stepped.event(13)
    stepped.dispatch(w.CONTINUE, w.Reader(w.encode_event(stepped.pending)))
    assert ('step', 'into') in stepped.debug.calls
    assert stepped.queued['eid'] == 6


def test_write_register_uses_guarded_native_edit():
    session = _session()
    session.pending = session.event(13)
    index = 0  # eax
    code, _ = session.dispatch(w.WRITE_REG,
        w.Reader(w.dd(1) + w.dd(index) + w.integer_register(0x99)))
    assert code == w.OK
    edits = dict(session.debug.calls[-1][1])
    assert edits['rax'] == dict(expected=0x1234, value=0x99)


def test_run_extension_refuses_dosbox_guest_time_on_native_dos():
    session = _session()
    session.pending = session.event(13)
    request = json.dumps(dict(op='run', params=dict(guest_ms=20))).encode()
    frame = w.dd(0x01004644) + w.dd(len(request)) + request
    with pytest.raises(ValueError, match='timeout_ms only'):
        session.dispatch(IOCTL, w.Reader(frame))


def test_breakpoint_uses_public_machine_route():
    session = _session()
    session.pending = session.event(13)
    frame = (w.dd(1) + w.dd(0) + w.ea(0x1100) + w.dd(1) + w.dd(2) + w.dd(0) + w.dd(0))
    code, payload = session.dispatch(w.BREAKPOINTS, w.Reader(frame))
    assert code == w.OK
    record = session.breakpoints[0x1100]
    assert record['ids'] == ['bp-1'] and record['type'] == 2
    assert session.debug.breakpoints['bp-1'] == dict(address=0x1100, access='r', length=1)
    assert payload == w.dd(1) + w.dd(1) + b'\0'


@pytest.mark.parametrize('backend', ['dosbox','dosbox-qemu','qemu-dos'])
def test_process_list_uses_the_backend_owner(backend):
    session = _session()
    session.backend = backend
    if backend != 'qemu-dos':
        session.debug = SimpleNamespace(rpc=SimpleNamespace(process=_FakeProcess()))
    code, payload = session.dispatch(w.PROCESSES, w.Reader(b''))
    assert code == w.OK
    reader = w.Reader(payload)
    assert (reader.dd(),reader.dd(),reader.dd(),reader.string()) == (1,1,4242,'TARGET.COM')
    reader.finish()


@pytest.mark.parametrize('backend', ['dosbox','qemu-dos'])
def test_close_terminates_stuck_backend_owner(paths, backend):
    project, executable, game, boot = paths
    endpoint = Endpoint(project,executable,game,backend=backend,
                        dos_boot_image=boot if backend=='qemu-dos' else None)
    process = Mock()
    process.poll.return_value = None
    owner = SimpleNamespace(process=process)
    endpoint.debug = SimpleNamespace(**{'vm' if backend=='qemu-dos' else 'rpc':owner})
    endpoint.thread = Mock()
    endpoint.thread.is_alive.side_effect = [True,False]
    endpoint.close()
    process.terminate.assert_called_once_with()


def test_pause_after_timeout_slice_allows_read_and_does_not_resume_on_poll():
    session = _session()
    session.operation = 'native-run'
    session.debug.run = Mock(return_value={
        'outcome':'timeout', 'timed_out':True, 'session':{'stop_reason':{'kind':'timeout'}}})
    assert session.poll(50) is None
    session.dispatch(w.PAUSE, w.Reader(b''))
    assert session.poll(50)['eid'] == 13
    assert session.dispatch(w.READ,w.Reader(w.ea(0x1000)+w.dd(1))) == (w.OK,w.dd(1)+b'\x90')
    assert session.poll(50) is None
    session.debug.run.assert_called_once_with(timeout_ms=50)


@pytest.mark.parametrize('address,length', [(0x100000,1),(0xfffff,2),(0,65537)])
def test_read_stays_within_real_mode_before_backend_access(address,length):
    session = _session()
    session.pending = session.event(13)
    session.debug.memory = Mock()
    with pytest.raises(ValueError,match='unwrapped real-mode memory'):
        session.dispatch(w.READ,w.Reader(w.ea(address)+w.dd(length)))
    session.debug.memory.assert_not_called()


@pytest.mark.parametrize('reason,event_id', [
    ({'kind':'watchpoint','breakpoint_ids':['bp-1'],'native_reply':'T05watch:1100;'},5),
    ({'kind':'exception','native_reply':'T04thread:1;'},7),
    ({'kind':'guest_tsr','guest_exit':{'code':42,'type':'resident'}},2),
    ({'kind':'exited','native_reply':'W17'},2),
])
@pytest.mark.parametrize('operation', ['step','run-extension'])
def test_step_and_run_extension_preserve_native_stop(reason,event_id,operation):
    session = _session()
    session.breakpoints[0x1100] = dict(address=0x1100,ids=['bp-1'],type=1)
    session.pending = session.event(13)
    result = dict(outcome=reason['kind'],timed_out=False,session={'stop_reason':reason})
    if operation=='step':
        session.debug.step = Mock(return_value=result)
        session.dispatch(w.RESUME_MODE,w.Reader(w.dd(1)+w.dd(1)))
        session.dispatch(w.CONTINUE,w.Reader(w.encode_event(session.pending)))
        event = session.poll(100)
    else:
        session.debug.run = Mock(return_value=result)
        request = json.dumps({'op':'run'}).encode()
        code,payload = session.dispatch(IOCTL,w.Reader(w.dd(0x01004644)+w.dd(len(request))+request))
        assert code == w.OK
        reader = w.Reader(payload)
        assert reader.dd() == 1
        event = json.loads(reader.raw(reader.dd()))['event']
        reader.finish()
    assert event['eid'] == event_id
    assert w.decode_event(w.Reader(w.encode_event(event))) == event
    if event_id == 5:
        assert event['hardware_address'] == 0x1100
    elif event_id == 7:
        assert event['exception_code'] == 4 and event['handled'] is False
    else:
        assert event['exit_code'] == (42 if reason['kind']=='guest_tsr' else 0x17)


def test_wire_client_observes_terminal_run_extension(paths,monkeypatch):
    project_path, executable, game, boot = paths
    debug = _FakeDebug()
    debug.close = Mock()
    debug.stopped = dict(outcome='guest_exit',timed_out=False,
        session={'stop_reason':{'kind':'guest_exit','guest_exit':{'code':37}}})
    project = SimpleNamespace(meta={'filename':executable.name},debugger=lambda *a,**kw:debug)
    monkeypatch.setattr('fdisbull.ida_dosbox.Project',lambda path:nullcontext(project))
    with Endpoint(project_path,executable,game,backend='qemu-dos',dos_boot_image=boot) as endpoint:
        client = DOSRemoteDebugger(socket.create_connection(endpoint.address,timeout=5),
                                   password=Path(endpoint.password_file).read_text().strip())
        try:
            client.start(executable.name,bits=16)
            result = client.extension('run',timeout_ms=50)
            assert result['outcome'] == 'guest_exit'
            assert client.exited and client.last_state['exit_code'] == 37
            with pytest.raises(ValueError,match='stopped target'):
                client.run()
            client.request(w.TERM).finish()
        finally:
            client.close()
    assert endpoint.error is None


@pytest.mark.parametrize('options,expected', [
    ({}, 'dosbox'),
    ({'backend': None}, 'dosbox'),
    ({'backend': 'dosbox'}, 'dosbox'),
    ({'backend': 'dosbox-qemu', 'kernel': 'kernel', 'initramfs': 'ramdisk'}, 'dosbox-qemu'),
    ({'backend': 'qemu-dos', 'dos_boot_image': 'boot.img', 'qemu_transport': 'pipe'}, 'qemu-dos'),
])
def test_direct_session_launch_matches_advertised_backend(options, expected):
    project = Mock(meta={'filename': 'TARGET.COM'})
    session = Session(project, 'engine', 'game', **options)
    session.event = Mock()
    request = (w.string('TARGET.COM') + w.string('') + w.string('') + w.dd(0)
               + w.string('') + w.dd(0) + bytes(1) + w.dd(0))
    code, payload = session.dispatch(w.START, w.Reader(request))
    assert code == w.OK
    reply = w.Reader(payload)
    assert (reply.dd(), reply.dd(), reply.string()) == (1, 2, expected)
    project.debugger.assert_called_once_with('engine', 'game', version=1, **dict(options, backend=expected))
    session.close()


def test_named_dosbox_endpoint_keeps_its_default(paths, monkeypatch):
    from fdisbull import ida_dosbox

    project, executable, game, _ = paths
    args = build_parser().parse_args([str(project), '--executable', str(executable), '--game-dir', str(game)])
    assert args.backend == 'dosbox'
    monkeypatch.setattr(ida_dosbox.socket, 'socket', Mock())
    monkeypatch.setattr(ida_dosbox, 'LocalCredential', Mock())
    endpoint = Endpoint(project, executable, game)
    assert endpoint.debug_options['backend'] == args.backend
