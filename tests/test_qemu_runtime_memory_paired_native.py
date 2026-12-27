"""Paired observations of ordinary DOS RAM on the original COM and MZ workloads.

The games receive keyboard input only. The separate authored COM consumes one
byte of its own scratch RAM as its exit status. No image bytes are patched.
"""
import hashlib
import json
import struct

import pytest

from fdisbull.project import Project
from support.dos_process_fixture import BASELINE_CONFIG, prepare_dos_baseline
from test_qemu_dos_workloads_native import (
    DICE, DICE_SHA, SNAKE, SNAKE_SHA, _advance, _base, _dice_state, _exit,
    _launch, _press, _sha, _snake_state, _tree, workload_runtime,
)
from test_qemu_dosbox_parity_native import _exit_code, _ip, _owned_process


def _bind(debug, qemu, name, offset, length, witness, space, layout):
    # DOSBox source addresses are project-relative. RAM bindings on both
    # backends instead require the actual observed load address.
    base = _base(debug, qemu=True) if qemu else debug.runtime_base
    address = base + offset
    assert 0 <= address < address + length <= 0xa0000
    provenance = dict(sha256=debug.metadata['source_sha256'], layout=layout,
                      runtime_base=base, offset=offset)
    wrong = bytes([witness[0] ^ 1]) + witness[1:]
    with pytest.raises(ValueError, match='identity witness mismatch'):
        debug.bind_runtime_memory(name, address, length=length, expected_hex=wrong.hex(),
                                  space=space, provenance=provenance)
    bound = debug.bind_runtime_memory(name, address, length=length, expected_hex=witness.hex(),
                                      space=space, provenance=provenance)
    assert bound['address'] == address and bound['length'] == length and bound['space'] == space
    assert bound['provenance'] == provenance and bound['name'] == name
    assert bound['expected_hex'] == bound['witness_hex'] == witness.hex()
    identity = bound['identity']
    assert identity['epoch'] and identity['run'] == debug.run_id
    assert identity['source_sha256'] == provenance['sha256']
    assert identity['version'] == debug.version['id']
    assert identity['version_sha256'] == debug.version['sha256']
    assert identity['memory_context']['space'] == space
    if space == 'linear':
        assert identity['memory_context']['paging_enabled'] is False
    with pytest.raises(ValueError, match='exceeds binding'):
        debug.runtime_memory(bound['id'], offset=length - 1, length=2)
    return bound


def _read(debug, bound, offset, length, *, by_name=False):
    view = debug.runtime_memory(bound['name' if by_name else 'id'], offset=offset, length=length)
    assert view['binding'] == bound['id'] and view['identity'] == bound['identity']
    assert view['offset'] == offset and view['length'] == length
    assert view['witness_hex'] == bound['witness_hex']
    data = bytes.fromhex(view['hex'])
    assert len(data) == length
    return data


def _history(project, run):
    events = project.debug_events(run, limit=10000)['events']
    assert len(events) < 10000
    return [(row['operation'], row['evidence']) for row in events
            if row['operation'].startswith('runtime-memory-')]


def _pair(tmp_path, runtime, filename, original, digest, observe, record_property, *, repeat=False):
    assert hashlib.sha256(original).hexdigest() == digest
    com = filename.endswith('.COM')
    if com:
        runtime['boot'] = prepare_dos_baseline(runtime['boot_image'], tmp_path / 'baseline.img',
            runtime['mcopy'], config=b'SWITCHES=/F\r\n' + BASELINE_CONFIG)
    outcomes = []
    for qemu in (False, True):
        backend = 'qemu-dos' if qemu else 'dosbox'
        root = tmp_path / backend
        directory = root if com else root / 'GAMES/SNAKE'
        directory.mkdir(parents=True)
        source = directory / filename
        source.write_bytes(original)
        before = _tree(root)
        database = tmp_path / (backend + '.fdb')
        with Project.create(database, source, **({'image': 'com'} if com else {})) as project:
            project.analyze(max_instructions=6000)
        results = []
        previous = None
        for _ in range(2 if repeat else 1):
            with Project(database) as project:
                with _launch(project, directory, runtime, qemu=qemu,
                             workspace_root=None if com else root) as debug:
                    owner = _owned_process(debug, qemu=qemu)
                    run = debug.run_id
                    assert debug.metadata['source_sha256'] == digest
                    results.append(observe(debug, qemu, previous))
                    history = _history(project, run)
                assert owner.poll() is not None
            with Project(database) as reopened:
                row = next(row for row in reopened.debug_runs()['runs'] if row['id'] == run)
                assert row['ended'] is not None and row['metadata']['source_sha256'] == digest
                stored = _history(reopened, run)
                assert stored == history and stored[0][0] == 'runtime-memory-bind'
                assert any(op == 'runtime-memory-read' for op, _ in stored)
                writes = [op for op, _ in stored if op.startswith('runtime-memory-write')]
                assert writes == (['runtime-memory-write-attempt', 'runtime-memory-write']
                                  if repeat and previous is None else [])
                previous = stored[0][1]
            assert _tree(root) == before and source.read_bytes() == original
        outcomes.append(results)
    assert outcomes[0] == outcomes[1]
    record_property('application_sha256', digest)
    record_property('qemu_sha256', _sha(runtime['qemu']))
    record_property('dosbox_sha256', _sha(runtime['dosbox']))
    record_property('boot_sha256', runtime['boot_sha256'])
    if com:
        record_property('prepared_sha256', runtime['boot']['prepared_sha256'])
    # Only the declared guest observations cross this boundary. Owner IDs,
    # memory addresses, physical placement and host paths stay local.
    for backend, observed in zip(('dosbox', 'qemu'), outcomes, strict=True):
        record_property(backend + '_observations', json.dumps(observed, default=bytes.hex, sort_keys=True))
    assert _sha(runtime['boot_image']) == runtime['boot_sha256']
    if com:
        assert _sha(runtime['boot']['image']) == runtime['boot']['prepared_sha256']


def test_paired_five_dice_physical_scorecard(tmp_path, workload_runtime, record_property):
    """Read all 18 scorecard bytes through one witnessed binding for the full game."""
    original = DICE.read_bytes()
    assert len(original) == 0x2c9 + 18 and original[2:8] == bytes.fromhex('c706c9033930')

    def play(debug, qemu, previous):
        _advance(debug, qemu=qemu, milliseconds=300)
        bound = _bind(debug, qemu, 'dice', 0, len(original), original[:8], 'physical',
                      'Five Dice COM entry and scorecard at image + 02C9h')
        frames = []
        for index, key in enumerate((None, '1', 'r', 'r', 'r', 's', 's', 's')):
            point = debug.breakpoint(_base(debug, qemu=qemu) + 0x13b) if index == 7 else None
            if key:
                _press(debug, key, qemu=qemu, terminal=point is not None)
            raw = _read(debug, bound, 0x2c9, 18, by_name=index % 2 == 0)
            state = _dice_state(debug, qemu=qemu)
            assert raw == struct.pack('<5H8B', state['seed'], state['total'], *state['scores'],
                                      state['turn'], state['rolls'], state['holds'], *state['dice'])
            assert (state['turn'], state['total']) == (
                (0, 0), (0, 0), (0, 0), (0, 0), (0, 0), (1, 25), (2, 37), (3, 37))[index]
            frames.append(raw)
        assert state['scores'] == [25, 12, 0] and state['seed'] == 51464
        return frames, _exit(debug, point, qemu=qemu)['exit_code']

    _pair(tmp_path, workload_runtime, 'DICE.COM', original, DICE_SHA, play, record_property)
    assert _sha(DICE) == DICE_SHA


def test_paired_snake_linear_growth_and_reset(tmp_path, workload_runtime, record_property):
    """Paused is the witness. The following public words change on manual steps."""
    def play(debug, qemu, previous):
        _advance(debug, qemu=qemu, milliseconds=300)
        bound = _bind(debug, qemu, 'snake', 0x7a0 + 0x4b6, 10, b'\x01\x00', 'linear',
                      'SNAKE.MAP DGROUP 007Ah, paused through tick_count at 04B6h')
        frames = []
        for index, key in enumerate((None, 'n', 'n', 'n', 'n', 'r')):
            if key:
                _press(debug, key, qemu=qemu)
            raw = _read(debug, bound, 0, 10, by_name=index % 2 == 0)
            tick = index if index <= 4 else 0
            grown = tick == 4
            assert raw == struct.pack('<5H', 1, 0, int(grown), 10589 if grown else 4660, tick)
            state = _snake_state(debug, qemu=qemu)
            assert raw == struct.pack('<5H', state['paused'], state['game_status'], state['score'],
                                     state['rng_seed'], state['tick_count'])
            assert state['cells'] == [308 + tick - i for i in range(4 if grown else 3)]
            frames.append((raw, state))
        assert frames[0] == frames[-1]
        point = debug.breakpoint(_base(debug, qemu=qemu) + 0xcd)
        _press(debug, 'escape', qemu=qemu, terminal=True)
        return frames, _exit(debug, point, qemu=qemu)['exit_code']

    _pair(tmp_path, workload_runtime, 'SNAKE.EXE', SNAKE.read_bytes(), SNAKE_SHA, play, record_property)
    assert _sha(SNAKE) == SNAKE_SHA


def test_paired_authored_scratch_preimage_retirement_and_exit(tmp_path, workload_runtime, record_property):
    """Only the original program's data at DS:0202h is writable in this test."""
    setup = bytes.fromhex('c70600024142 c606020225')  # DS:0200h = 'AB', 37
    code = setup + bytes.fromhex('a00202 b44c cd21')  # exit with AL = [0202h]
    assert len(code) < 0x100

    def consume(debug, qemu, previous):
        point = debug.breakpoint(_base(debug, qemu=qemu) + len(setup))
        assert debug.run(timeout_ms=10000)['outcome'] == 'breakpoint'
        assert _ip(debug.registers()) == 0x100 + len(setup)
        debug.delete_breakpoint(point['breakpoint_id'])
        # COM starts at DS:0100h, so +0100h is past the file-backed bytes.
        stable = _bind(debug, qemu, 'scratch', 0x100, 3, b'AB', 'physical', 'COM DS:0200h')
        assert _read(debug, stable, 0, 3) == b'AB\x25'
        if previous is None:
            once = _bind(debug, qemu, 'status', 0x100, 3, b'AB\x25', 'physical', 'COM DS:0200h')
            with pytest.raises(ValueError, match='expected bytes mismatch'):
                debug.write_runtime_memory('status', '2a', offset=2, expected_hex='00')
            assert _read(debug, stable, 2, 1) == b'\x25'
            receipt = debug.write_runtime_memory(once['id'], '2a', offset=2, expected_hex='25')
            assert receipt['binding'] == once['id'] and receipt['run'] == debug.run_id
            assert receipt['verified'] and receipt['binding_invalidated']
            assert receipt['dispatch_outcome'] == 'readback-verified' and not receipt['state_restore_used']
            assert (receipt['before_hex'], receipt['after_hex']) == ('25', '2a')
            for old in (once['id'], once['name']):
                with pytest.raises(ValueError, match='invalidated'):
                    debug.write_runtime_memory(old, '00', offset=2, expected_hex='2a')
            expected = 42
        else:
            # Reopened evidence names an otherwise valid witness and the same
            # application, version, binding name and preimage in a new run.
            assert previous['name'] == stable['name'] and previous['id'] != stable['id']
            assert previous['identity']['run'] != debug.run_id
            with pytest.raises(ValueError, match='invalidated'):
                debug.write_runtime_memory(previous['id'], '2a', offset=2, expected_hex='25')
            expected = 37
        assert _read(debug, stable, 0, 3, by_name=True) == b'AB' + bytes([expected])
        result = debug.run(timeout_ms=10000, **({} if qemu else dict(guest_ms=1000, fast_forward=True)))
        code = _exit_code(result, qemu=qemu)
        assert code == expected
        return code

    _pair(tmp_path, workload_runtime, 'STATUS.COM', code, hashlib.sha256(code).hexdigest(),
          consume, record_property, repeat=True)
