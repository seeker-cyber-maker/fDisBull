"""Host contract for the native QEMU DOS IDA endpoint adapter.

The endpoint must admit `qemu-dos` only with explicit DOS boot inputs, refuse
options that belong to another backend, and map the public QEMU machine/DOS
API onto the IDA interface-31 events without reaching into DOSBox RPC names.
"""
import json
from types import SimpleNamespace

import pytest

from fdisbull import ida_wire as w
from fdisbull.ida_dosbox import IOCTL, Endpoint, Session, build_parser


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
        return dict(outcome='step')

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


def test_poll_maps_native_breakpoint_to_hardware_event():
    session = _session()
    session.breakpoints[0x1100] = dict(address=0x1100, ids=['bp-1'], type=1)
    session.operation = 'native-run'
    session.debug.stopped = dict(outcome='breakpoint', timed_out=False,
        session={'stop_reason': dict(kind='breakpoint', breakpoint_ids=['bp-1'])})
    event = session.poll(10)
    assert event['eid'] == 5 and event['hardware_address'] == 0x1100
    assert session.operation is None


def test_poll_returns_none_while_running_and_maps_guest_exit():
    session = _session()
    session.operation = 'native-run'
    session.debug.stopped = dict(outcome='timeout', timed_out=True,
        session={'stop_reason': dict(kind='timeout')})
    assert session.poll(10) is None
    session.debug.stopped = dict(outcome='guest_exit', timed_out=False,
        session={'stop_reason': dict(kind='guest_exit',
            guest_exit={'requested_exit_code': 37})})
    event = session.poll(10)
    assert event['eid'] == 2 and event['exit_code'] == 37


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
