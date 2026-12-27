"""Isolation and admission of a child DOS progress checkpoint, without a VM."""
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

from fdisbull import cli, qemu_dos_checkpoint as cp, qemu_dos_fork as fork
from fdisbull.dos_views import DOSViewsMixin
from fdisbull.project import Project


EDIT = dict(address='1000:0004', expected_hex='0700', data_hex='0800')
REG = {'eax': dict(expected=7, value='0x12345678')}
INPUTS = dict(backend='qemu-dos', dos_boot_image='dos.img', dos_mcopy='mcopy',
              qemu_firmware='pc-bios', qemu_checkpoint_tool='qemu-img', qemu_transport='pipe')
LOCAL = dict(executable='qemu', game_dir='original', artifact='a' * 32, memory=[EDIT])
PARENT = dict(artifact=LOCAL['artifact'], version=1, sha256='1' * 64, metadata=dict(format=cp.FORMAT))


class _Stopped:
    def __init__(self):
        self.project = DOSViewsMixin()
        extent = dict(runtime_address=0x30000, project_address=0x10000, length=16)
        self._process = dict(state='active', source_mapping=dict(runtime_base=0x30000, static_base=0x10000,
                             live_ranges=[extent], module_size=16, live=True))
        self.state = dict(linear_pc='0x30001', cpu_mode='real',
                          registers={'rax': '0xff00001100000007', 'rbx': '0x8'},
                          address_state=dict(cpu_mode='real', machine_vcpus=1, code_bits=16,
                                             paging=False, register_context_match=True))
        self.data = bytearray.fromhex('00' * 4 + '07000900' + '00' * 8)
        self.writes = []

    def registers(self):
        return deepcopy(self.state)

    def memory(self, address, *, length, space):
        assert space == 'physical' and 0x30000 <= address < address + length <= 0x30010
        start = address - 0x30000
        return dict(hex=self.data[start:start + length].hex())

    def write_memory(self, address, data, *, expected_hex, space):
        length = len(bytes.fromhex(data))
        assert self.memory(address, length=length, space=space)['hex'] == expected_hex
        self.writes.append(('memory', address))
        start = address - 0x30000
        self.data[start:start + length] = bytes.fromhex(data)

    def write_registers(self, changes):
        for name, pair in changes.items():
            assert int(self.state['registers'][name], 16) == pair['expected']
            self.state['registers'][name] = hex(pair['value'])
            self.writes.append(('register', name))


def apply(session, memory=None, regs=None, check=lambda: None):
    plan = fork._plan(session.project, [EDIT] if memory is None else memory, REG if regs is None else regs)
    return fork._apply(session, plan, session.registers(), check)


def test_preserves_upper_half_of_native_register_and_records_both_addresses():
    s = _Stopped()
    result, state = apply(s, [EDIT, dict(EDIT, address=0x10006, expected_hex='0900')])
    assert s.writes == [('memory', 0x30004), ('memory', 0x30006), ('register', 'rax')]
    assert state['registers'] == {'rax': '0xff00001112345678', 'rbx': '0x8'}
    assert result['registers'] == [dict(register='eax', before='0x7', after='0x12345678', verified=True)]
    assert result['memory'][0] == dict(project_address='0x10004', physical_address='0x30004',
                                       before_hex='0700', after_hex='0800', verified=True)


def test_narrow_native_register_bank_and_no_memory_edit():
    s = _Stopped()
    s.state['registers'] = dict(eax='0x00000007')
    result, state = apply(s, [])
    assert not result['memory'] and state['registers']['eax'] == '0x12345678'


@pytest.mark.parametrize('memory,regs', [
    ([], {}), (None, REG), ([EDIT] * 65, {}), ([EDIT], []),
    ([EDIT, dict(EDIT, address='0fff:0015')], {}),
    ([EDIT, dict(EDIT, address='0x10006', expected_hex='0800')], REG),
    ([EDIT, dict(EDIT, address=0xffff)], REG), ([EDIT, dict(EDIT, address=0x1000f)], REG),
    ([dict(EDIT, address=True)], {}), ([dict(EDIT, expected_hex='070')], {}),
    ([dict(EDIT, data_hex='08')], {}), ([dict(EDIT, space='physical')], {}),
    ([EDIT], {'eax': dict(expected=8, value=7)}), ([EDIT], {'ebx': dict(expected=True, value=0)}),
    ([EDIT], {'ecx': dict(expected=3, value=8)}), ([EDIT], {'eax': dict(expected=7, value=2**32)}),
    *[([EDIT], {reg: dict(expected=7, value=8)}) for reg in ('esp', 'ss', 'cs', 'eip', 'flags', 'rax')],
])
def test_entire_edit_batch_preflights_before_any_writes(memory, regs):
    s = _Stopped()
    with pytest.raises(ValueError):
        plan = fork._plan(s.project, memory, regs)
        fork._apply(s, plan, s.registers(), lambda: None)
    assert not s.writes


@pytest.mark.parametrize('context', ['v86', 'protected', 'unknown', 'paging', 'width', 'vcpu',
                                     'mismatch', 'inactive', 'range', 'outside', 'retired'])
def test_unknown_or_unowned_state_cannot_be_forked(context):
    s = _Stopped()
    state = s.state['address_state']
    if context in ('v86', 'protected', 'unknown'):
        state['cpu_mode'] = context
    elif context == 'outside':
        s.state['linear_pc'] = '0x30010'
    elif context == 'inactive':
        s._process['state'] = 'returned'
    elif context == 'range':
        s._process['source_mapping']['live_ranges'][0]['runtime_address'] += 1
    elif context == 'retired':
        s._process['source_mapping']['live'] = False
    else:
        state.update({'paging': dict(paging=True), 'width': dict(code_bits=32),
                      'vcpu': dict(machine_vcpus=2), 'mismatch': dict(register_context_match=False)}[context])
    with pytest.raises(ValueError):
        apply(s)
    assert not s.writes


@pytest.mark.parametrize('fault', ['changed-register', 'unchanged-memory', 'lost-owner', 'bad-register'])
def test_late_readback_or_ownership_loss_stops_the_child(fault, monkeypatch):
    s = _Stopped()
    write = s.write_registers

    def altered(changes):
        if fault == 'bad-register':
            return
        write(changes)
        if fault == 'changed-register':
            s.state['registers']['rbx'] = '0xf'
        if fault == 'unchanged-memory':
            s.data[4] = 7

    def stopped():
        if s.writes and fault == 'lost-owner':
            raise TimeoutError('child stop deadline')

    monkeypatch.setattr(s, 'write_registers', altered)
    with pytest.raises((ValueError, TimeoutError)):
        apply(s, check=stopped)
    assert s.writes.count(('memory', 0x30004)) == 1
    if fault == 'lost-owner':
        assert len(s.writes) == 1


@pytest.fixture
def project(tmp_path):
    binary = tmp_path / 'COUNTER.COM'
    binary.write_bytes(bytes.fromhex('b8074ccd21'))
    with Project.create(tmp_path / 'parent.fdb', binary, image='com') as instance:
        with instance.transaction(True):
            instance.db.execute('INSERT INTO debug_runs VALUES (?,?,?,?,?,?)',
                                ('run', instance.version()['id'], 'authored', None, 'stopped', '{}'))
        yield instance


def archive(proof=None):
    bundle = dict(format=cp.FORMAT)
    if proof is not None:
        bundle['derivation'] = proof
    data = cp._archive(b'host fixture', bundle)
    metadata = dict(bundle, sidecar_sha256=cp._sha(cp._json(bundle)))
    return dict(data=data, metadata=metadata, sha256=cp._sha(data))


def parent_info(project):
    parent = archive()
    record = project._debug_artifact('run', 'parent', 'state', parent['data'], parent['metadata'])
    return project.debug_state_info(record['artifact'])


@pytest.mark.parametrize('fault', ['changed', 'hash', 'listing', 'deadline-before', 'deadline-after', 'none'])
def test_expiry_or_parent_and_child_identity_drift_roll_back_publication(project, fault):
    parent = parent_info(project)
    child = archive(dict(parent_artifact=parent['artifact'], parent_sha256=parent['sha256'],
                         guest_execution_during_edits=False))
    if fault == 'changed':
        parent['sha256'] = '0' * 64
    if fault == 'hash':
        child['sha256'] = '0' * 64
    if fault == 'listing':
        child['metadata']['derivation']['guest_execution_during_edits'] = 0
    checks = []

    def remaining():
        checks.append(1)
        if len(checks) == {'deadline-before': 2, 'deadline-after': 3}.get(fault):
            raise TimeoutError('expired')

    def publish():
        return fork._publish(project, parent, 'run', 'fork', child, remaining)

    if fault == 'none':
        saved = publish()
        assert saved['sha256'] == child['sha256']
        assert project.debug_state_info(saved['artifact'])['metadata'] == child['metadata']
    else:
        with pytest.raises(TimeoutError if fault.startswith('deadline') else ValueError):
            publish()
    assert project.db.execute('SELECT count(*) FROM debug_artifacts').fetchone()[0] == (2 if fault == 'none' else 1)
    assert not project.db.in_transaction


@pytest.mark.parametrize('fault', ['none', 'extra', 'removed', 'bad-type'])
def test_missing_or_unbound_derivation_refuses_inspection(project, fault):
    child = archive(None if fault == 'extra' else {'parent_artifact': 'one'})
    if fault == 'removed':
        del child['metadata']['derivation']
    if fault == 'extra':
        child['metadata']['derivation'] = {}
    if fault == 'bad-type':
        child['metadata']['derivation'] = []
    result = project._debug_artifact('run', 'test', 'state', child['data'], child['metadata'])
    if fault == 'none':
        assert project.debug_state_info(result['artifact'])['metadata'] == child['metadata']
    else:
        with pytest.raises(ValueError, match='derivation'):
            project.debug_state_info(result['artifact'])


@pytest.mark.parametrize('change', [dict(window=True), dict(kernel='kernel'), dict(initramfs='disk'),
    dict(qemu_firmware=None), dict(dos_mcopy=None), dict(qemu_checkpoint_tool=None),
    dict(qemu_disk_read_profile='sync-pio'), dict(dos_file_mode='live'), dict(dos_directory='folder'),
    dict(dos_boot_image=None), dict(freedos_runtime='other'), dict(boot_timeout_ms=True),
    dict(backend='dosbox'), dict(backend=None)])
def test_wrong_launch_contract_refuses_before_guest(project, monkeypatch, change):
    parent = parent_info(project)
    monkeypatch.setattr(project, 'debugger', lambda *a, **kw: pytest.fail('guest launched'))
    opts = dict(INPUTS, **change)
    with pytest.raises(ValueError):
        project.debug_fork_state(parent['artifact'], 'unused', 'unused', memory=[EDIT], **opts)


def test_cli_preserves_explicit_dos_options_and_versioned_component():
    args = cli.parser().parse_args(['debug-fork-state', 'project', 'state', '--executable', 'qemu',
        '--backend', 'qemu-dos', '--game-dir', 'original', '--qemu-transport', 'pipe', '--qemu-clock', 'virtual',
        '--qemu-firmware', 'firmware', '--qemu-checkpoint-tool', 'img', '--dos-mcopy', 'mcopy',
        '--qemu-disk-read-profile', 'sync-pio', '--dos-file-mode', 'checkpointed', '--freedos-runtime', 'release',
        '--memory', json.dumps([EDIT]), '--registers', json.dumps(REG), '--boot-timeout-ms', '50000'])
    assert args.freedos_runtime == 'release' and args.dos_boot_image is None
    assert args.qemu_disk_read_profile == 'sync-pio' and args.qemu_checkpoint_tool == 'img'
    assert args.memory == [EDIT] and args.registers == REG and args.boot_timeout_ms == 50000
