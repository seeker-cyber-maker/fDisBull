"""Contract tests only; native execution is a separately admitted qualification."""
import importlib.util
from pathlib import Path

import pytest
from offline_windows_oracles import win16_profile
from test_offline_windows_oracles import sample_ne

SPEC = importlib.util.spec_from_file_location('offline_extended_verify', Path(__file__).parents[1] / 'scripts/verify_chat_offline_kit.py')
verify = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(verify)


def test_profile_and_roles_fail_closed(tmp_path):
    fixture = tmp_path / 'oracle.exe'; fixture.write_bytes(sample_ne())
    profile = win16_profile(sample_ne())
    assert verify.validate_win16_profile(fixture, profile)['counter'] == 'ne:2:0x25'
    forged = dict(profile, counter='ne:2:0x26')
    with pytest.raises(ValueError, match='differs'):
        verify.validate_win16_profile(fixture, forged)
    fixture.write_bytes(sample_ne() + b'x')
    with pytest.raises(ValueError, match='identity'):
        verify.validate_win16_profile(fixture, profile)
    roles = {name: [tmp_path / name] for name in ('pe32_fixture', 'win16_fixture', 'win16_profile')}
    assert verify.extended_windows_roles({'profile': 'shared', 'windows_acceptance': 'pe64-pe32-win16'}, roles)
    with pytest.raises(ValueError, match='without acceptance'):
        verify.extended_windows_roles({'profile': 'shared'}, roles)
    with pytest.raises(ValueError, match='Exactly one'):
        verify.extended_windows_roles({'profile': 'shared', 'windows_acceptance': 'pe64-pe32-win16'}, {**roles, 'win16_profile': []})
    with pytest.raises(ValueError, match='incompatible'):
        verify.extended_windows_roles({'profile': 'prebuilt', 'windows_acceptance': 'pe64-pe32-win16'}, roles)


def test_public_api_sequence_restores_then_rebinds(monkeypatch, tmp_path):
    """Analyze a real NE project and script only the guest boundary."""
    from fdisbull.ne import parse_address
    from fdisbull.project import Project
    calls = []
    class Debug:
        def __init__(self, project, restored):
            self.project = project
            self.value = 7; self.key = False
            self.metadata = {'original_entry_verified': True}
            calls.append(('launch', restored))
        def __enter__(self): return self
        def __exit__(self, *args): calls.append(('close',))
        def breakpoint(self, address):
            instructions = self.project.disassembly(address=address, lines=1)['instructions']
            assert instructions and parse_address(instructions[0]['address']) == parse_address(address)
            assert instructions[0]['mnemonic'] == 'mov'
            calls.append(('breakpoint', address))
            return {'bytes_verified': True}
        def run(self, **kwargs):
            if self.key: self.value = 8; self.key = False
            return {'outcome': 'breakpoint'}
        def memory(self, address, **kwargs): return {'hex': f'{self.value:02x}'}
        def screenshot(self, name, **kwargs): return {'sha256': 'a'*64, 'metadata': {'width': 320, 'height': 200}}
        def frame_probe(self, points): return {'samples': [{'rgb': [224,160,32] if self.value == 7 else [32,192,96]}]}
        def trace(self, *args, **kwargs): return {'metadata': {'complete': True, 'event_count': 1}}
        def save_state(self, *args): calls.append(('save',)); return {'artifact': 'saved'}
        def write_memory(self, address, value, **kwargs):
            assert kwargs['expected_hex'] == f'{self.value:02x}'
            self.value = int(value, 16); calls.append(('edit', self.value))
        def load_state(self, artifact):
            assert artifact == 'saved'; self.value = 7; calls.append(('restore',)); return {'state': 'stopped'}
        def keyboard_press(self, key, **kwargs): assert key == 'right'; self.key = True; calls.append(('input',)); return {'queued': 2}
    def debugger(project, *args, **kwargs):
        return Debug(project, kwargs.get('state'))
    monkeypatch.setattr(Project, 'debugger', debugger)
    # The entry returns before the checkpoint, so normal entry analysis cannot reach it.
    data = bytearray(sample_ne())
    data[0x100] = 0xC3
    fixture = tmp_path / 'ORACLE.EXE'
    fixture.write_bytes(data)
    result = verify.verify_win16_authored(tmp_path / 'private.fdb', fixture, 'qemu', 'kernel', 'initramfs', win16_profile(bytes(data)))
    assert result['status'] == 'passed'
    assert calls == [('launch', None), ('breakpoint', 'ne:1:0x10'), ('save',), ('edit', 8), ('restore',), ('input',), ('close',), ('launch', 'saved'), ('input',), ('close',)]


@pytest.mark.parametrize('fresh_counter,ip_delta,click_ok', [(7, 0, True), (8, 0, True), (7, 1, True), (7, 0, False)])
def test_pe32_fresh_restore_requires_rebinding_and_new_click(monkeypatch, tmp_path, fresh_counter, ip_delta, click_ok):
    """Scripted debugger boundary only; not native execution evidence."""
    seen = []
    saved = {}
    checkpoint = 0x401000
    class Debug:
        def __init__(self, fresh):
            self.value = fresh_counter if fresh else 7
            self.fresh = fresh
            self.ip = saved['ip'] + ip_delta if fresh else checkpoint
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def breakpoint(self, address): return {'bytes_verified': True}
        def run(self, **kwargs): return {'outcome': 'breakpoint'}
        def memory(self, address, *, length): return {'hex': self.value.to_bytes(4, 'little').hex()}
        def trace(self, name, *, count, timeout_ms):
            # The authored PE32 prologue advances five bytes in four instructions.
            assert count == 4
            self.ip += 5
            seen.append('trace')
            return {'metadata': {'complete': True}}
        def save_state(self, name):
            saved['ip'] = self.ip
            return {'artifact': 'saved'}
        def click(self, *args, **kwargs):
            seen.append('fresh-click' if self.fresh else 'first-click')
            if not self.fresh or click_ok: self.value = 8
        def load_state(self, artifact):
            self.value = 7
            self.ip = saved['ip']
        def registers(self): return {'project_address': hex(self.ip)}
    def launch(*args, **kwargs):
        seen.append(kwargs.get('state'))
        return Debug(kwargs.get('state') is not None)
    monkeypatch.setattr(verify, 'windows_debugger', launch)
    monkeypatch.setattr(verify, 'wait_for_pe_frame', lambda debug: {'metadata': {'mode_id': 1}, 'sha256': 'a'*64})
    def run():
        return verify.verify_pe_oracle(None, tmp_path, tmp_path, 'kernel', 'runtime', checkpoint, 0x402000,
                                       full_windows=True, fresh_restore=True)
    if (fresh_counter, ip_delta, click_ok) == (7, 0, True):
        assert run()['sha256'] == 'a'*64
        assert saved['ip'] == checkpoint
        assert seen == [None, 'trace', 'first-click', 'saved', 'fresh-click']
    else:
        with pytest.raises(ValueError, match='fresh-session'):
            run()


@pytest.mark.parametrize('case', [
    'dos-version', 'different-build', 'different-site', 'wrong-code', 'second-chance',
    'other-thread', 'different-register-ip', 'different-function', 'different-opcode',
    'repeated', 'timeout', 'late',
])
def test_win16_startup_yields_only_one_known_watcom_dos_query(monkeypatch, case):
    """A normal breakpoint requires no exception handling. Unknown stops remain errors."""
    digest = 'c85cd37321544033cd1fa03fc1f0d2c96d173b21f163e730de29f73d5b4881c0'
    stop = dict(kind='exception', first_chance=1, exception_code=0xc0000005,
                project_address='ne:1:0x03c1', thread=424)
    if case == 'different-build': digest = '0' * 64
    if case == 'different-site': stop['project_address'] = 'ne:1:0x0404'
    if case == 'wrong-code': stop['exception_code'] = 0x80000003
    if case == 'second-chance': stop['first_chance'] = 0
    if case == 'other-thread': stop['thread'] = 428
    times = iter([0., 61. if case == 'late' else .75])
    monkeypatch.setattr(verify, 'time', type('Clock', (), {'monotonic': lambda: next(times)}))
    calls = []
    class Debug:
        def run(self, *, timeout_ms):
            calls.append(timeout_ms)
            if case == 'timeout': return {'outcome': 'timeout'}
            if len(calls) == 1 or case == 'repeated':
                return {'outcome': 'exception', 'session': {'stop_reason': stop}}
            return {'outcome': 'breakpoint'}
        def registers(self):
            return dict(cpu_mode='protected16', thread=424,
                        project_address='ne:1:0x0314' if case == 'different-register-ip' else 'ne:1:0x03c1',
                        general={'eax': '0x4cff' if case == 'different-function' else '0x30ff'})
        def memory(self, address, *, length):
            assert address == 'ne:1:0x03bf' and length == 4
            return {'hex': 'b44ccd21' if case == 'different-opcode' else 'b430cd21'}
    if case == 'dos-version':
        assert verify._win16_startup(Debug(), digest) == ['ne:1:0x03c1']
    else:
        with pytest.raises(ValueError, match='Win16'):
            verify._win16_startup(Debug(), digest)
    assert calls == ([60000, 59250] if case in ('dos-version', 'repeated') else [60000])
