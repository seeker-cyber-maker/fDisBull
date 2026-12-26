"""Observe authored data at a numeric IP in DOSBox-X and Rust-DOS."""
import os

import pytest

from fdisbull.project import Project
from fdisbull.rust_dos_deterministic import require_same_draw_stop
from fdisbull.z_controller import ZController
from test_z_save_exchange import CASES


# Two relative jumps to a tight loop at 9100h. The intervening A bytes
# are inert data. Check where the loader put them before every read.
LOOP = 0x9100
FILL = b'A' * 64
BODY = (bytes.fromhex('e9 fd 3f') + b'A' * 0x3ffd
        + bytes.fromhex('e9 fd 4f') + b'A' * 0x4ffd + bytes.fromhex('eb fe'))


def sample(owner):
    reply = owner.handle({'verb': 'sample-contexts', 'params': {
        'probes': 2, 'guest_ms': 2, 'timeout_ms': 15000, 'linear_bytes': len(FILL)}})
    assert reply['ok'], reply
    result = reply['result']
    assert result['errors'] == []
    return result


def assert_data(row):
    item = row['linear_ip_probe']
    assert int(row['ip'], 16) == LOOP
    assert item['mapping'].startswith('unqualified numeric-IP-as-linear')
    assert item['status'] == 'observed_bytes' and item['address'] == hex(LOOP)
    assert item['requested_bytes'] == len(FILL)
    assert bytes.fromhex(item['hex']) == FILL


@pytest.mark.parametrize('variable,options', CASES)
def test_numeric_address_differs_from_instruction_stream(tmp_path, variable, options):
    executable = os.environ.get(variable)
    if not executable:
        pytest.skip(f'requires {variable}')
    game = tmp_path / 'game'
    game.mkdir()
    target, actions, db = game / 'HOLD.COM', tmp_path / 'actions.py', tmp_path / 'hold.fdb'
    target.write_bytes(BODY)
    actions.write_text('ACTIONS = {}\n')
    with Project.create(db, target, image='com') as project:
        project.analyze()
    with ZController.open(db, executable, game, actions, debugger_options=options) as owner:
        session = owner.ctx.d
        offset = LOOP - session.runtime_base
        assert offset >= 0 and BODY[offset:offset + len(FILL)] == FILL
        assert BODY[LOOP - 0x100:] == b'\xeb\xfe'
        listing = owner.handle({'verb': 'list'})['result']
        if options['backend'] == 'dosbox':
            session.step()
            session.step()
        elif not options['deterministic'] and not session._native_feature('ordinary_sample_v1'):
            assert 'sample-contexts' in listing['unavailable_builtins']
            before = session.status()
            refused = owner.handle({'verb': 'sample-contexts', 'params': {'linear_bytes': 1}})
            assert not refused['ok']
            require_same_draw_stop(before, session.status(), 'unsupported clock')
            return
        assert listing['builtin_parameters']['sample-contexts']['optional']['linear_bytes'] == 0
        first = sample(owner)
        assert first['status'] == 'sampled' and first['completed_probes'] == 2, first
        entry, middle, last = first['observations']
        assert_data(middle)
        assert_data(last)
        if options['backend'] == 'dosbox':
            assert_data(entry)
            return
        assert first['selector_candidates'] == []
        # Numeric IP 100h is below qualified RAM despite its valid CS:IP.
        assert entry['linear_ip_probe']['status'] == 'unresolved'
        assert entry['linear_ip_probe']['address'] == '0x100'
        assert 'hex' not in entry['linear_ip_probe']
        before = session.status()
        again = sample(owner)
        assert again['status'] == 'stopped' and again['completed_probes'] == 0
        row, = again['observations']
        assert_data(row)
        require_same_draw_stop(before, session.status(), 'existing sample pause')


@pytest.mark.parametrize('variable,options', [
    pytest.param('FDISBULL_DOSBOX', dict(backend='dosbox'), id='dosbox'),
    pytest.param('RUST_DOS_BIN', dict(backend='rust-dos', real_mode=True, deterministic=True),
                 id='standard-deterministic'),
    pytest.param('FDISBULL_NATIVE_RUST_DOS_BIN', dict(backend='rust-dos', real_mode=True,
                 deterministic=False, native_extensions=True), id='fork-ordinary'),
    pytest.param('FDISBULL_NATIVE_RUST_DOS_BIN', dict(backend='rust-dos', real_mode=True,
                 deterministic=True, native_extensions=True), id='fork-deterministic'),
])
def test_shared_protected_mode_observations_stay_unqualified(tmp_path, variable, options):
    from test_rust_dos_protected_binding import PROGRAM

    executable = os.environ.get(variable)
    if not executable:
        pytest.skip(f'requires {variable}')
    game = tmp_path / 'game'
    game.mkdir()
    target, actions, db = game / 'PM32.COM', tmp_path / 'actions.py', tmp_path / 'pm.fdb'
    # Leave one ordinary NOP to step from DOSBox-X startup. Absorb it in
    # the real-mode padding so the protected table offsets stay fixed.
    assert PROGRAM[0x3f] == 0
    image = b'\x90' + PROGRAM[:0x3f] + PROGRAM[0x40:]
    target.write_bytes(image)
    actions.write_text('ACTIONS = {}\n')
    with Project.create(db, target, image='com') as project:
        project.analyze()
    with ZController.open(db, executable, game, actions, debugger_options=options) as owner:
        session = owner.ctx.d
        rust = options['backend'] == 'rust-dos'
        if not rust:
            from native_fixture import prepare_native_fixture
            from test_z_rust_near_live import ok

            # This COM runs forever without installing a protected-mode IDT.
            # Restore the original DOS entry before shutdown can deliver IRQ0.
            prepare_native_fixture(session)
            boot = session.registers()
            startup = ok(owner, "session-save", slot="startup")
        elif not options['deterministic'] and not session._native_feature('ordinary_sample_v1'):
            pytest.skip('fork lacks ordinary_sample_v1')
        try:
            if not rust:
                session.step()
            _observe_protected(owner, session, image)
        finally:
            if not rust:
                reset = ok(owner, "session-restore", slot="startup")
                assert reset["run"] == startup["run"] == session.run_id
                assert reset["sha256"] == startup["sha256"]
                restored = session.registers()
                for field in ("cpu_mode", "instruction_pointer", "general", "segments"):
                    assert restored[field] == boot[field]
    if not rust:
        assert session.rpc.process.returncode == 0
    assert target.read_bytes() == image


def _observe_protected(owner, session, image):
    reply = owner.handle({'verb': 'sample-contexts', 'params': {
        'probes': 2, 'guest_ms': 10, 'timeout_ms': 15000, 'linear_bytes': 4}})
    assert reply['ok'], reply
    result = reply['result']
    assert result['status'] == 'sampled' and not result['errors'], result
    rows = result['observations']
    candidate, = result['selector_candidates']
    assert candidate['selector'] == '0x8' and candidate['qualified'] is False
    assert candidate['observation_indices'] == [1, 2]
    assert candidate['observed_ips'] == list(dict.fromkeys(hex(int(row['ip'], 16)) for row in rows[1:]))
    for row in rows[1:]:
        assert row['cpu_mode'] == 'protected' and int(row['cs'], 16) == 8
        offset = int(row['ip'], 16) - session.runtime_base
        assert 0x40 <= offset <= len(image) - 4
        probe = row['linear_ip_probe']
        assert probe['status'] == 'observed_bytes' and 'unqualified' in probe['mapping']
        assert bytes.fromhex(probe['hex']) == image[offset:offset+4]
