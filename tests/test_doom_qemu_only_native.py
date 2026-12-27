"""Private QEMU-only portions of the original Doom compatibility campaign."""
from __future__ import annotations

import json
import os
from pathlib import Path
import struct
import subprocess
import sys

import pytest

from support.doom_gameplay import digest, runtime_inputs
from support.doom_le_qemu import CODE_OFFSET, DATA_OFFSET, PINS, runtime_inputs as le_runtime
from test_doom_gameplay_paired_native import _run_backend
from test_doom_le_paired_public_native import phases
from test_doom_leveltime_paired_native import _qemu_measure as measure_leveltime
from test_doom_timing_bda_paired_native import BDA_TICKS_PER_DAY, _qemu_measure as measure_clocks


@pytest.fixture
def native_game(tmp_path, record_property):
    if os.environ.get('FDISBULL_REQUIRE_DOOM_QEMU_ONLY') != '1':
        pytest.skip('Opt in with FDISBULL_REQUIRE_DOOM_QEMU_ONLY=1 and the selected private DOS inputs')
    if tmp_path.resolve().is_relative_to(Path(__file__).resolve().parents[1]):
        pytest.fail('Keep private guest files and their captures outside the source tree')
    runtime = runtime_inputs(paired=False)
    original = runtime['source']
    inputs = le_runtime()
    assert Path(inputs['firmware']).is_dir()
    assert Path(inputs['executable']).resolve() == runtime['qemu']
    assert Path(inputs['boot_image']).resolve() == runtime['boot']
    assert Path(inputs['mcopy']) == runtime['mcopy']
    record_property('source_sha256', PINS['DOOM.EXE'])
    record_property('wad_sha256', PINS['DOOM.WAD'])
    record_property('qemu_sha256', runtime['binary_sha256']['qemu'])
    record_property('boot_sha256', runtime['boot_sha256'])
    record_property('qemu_img_sha256', digest(inputs['checkpoint_tool']))
    yield runtime, inputs
    assert {name: digest(original / name) for name in PINS} == PINS
    assert digest(runtime['boot']) == runtime['boot_sha256']
    assert digest(runtime['qemu']) == runtime['binary_sha256']['qemu']


def test_native_original_doom_hud_and_no_input_control(tmp_path, native_game, record_property):
    runtime, _ = native_game
    result = _run_backend(tmp_path / 'qemu', runtime, 'qemu-dos')
    assert result['source_sha256'] == PINS['DOOM.EXE']
    assert result['emulator_owner_reaped'] and result['emulator_owner_returncode'] == 0
    assert result['control_changed_pixels'] == 0 and result['ammo_region_changed_pixels'] > 0
    counts = result['ammunition']
    assert counts['decoder_wad_sha256'] == PINS['DOOM.WAD']
    values = [counts[key] for key in ('before', 'control', 'after_physical_ctrl')]
    assert values == [50, 50, 49]
    record_property('hud_observations', ','.join(map(str, values)))
    record_property('hud_changed_pixels', result['ammo_region_changed_pixels'])
    record_property('hud_control_changed_pixels', result['control_changed_pixels'])


def test_native_original_doom_protected_capture_after_cold_restore(tmp_path, native_game, record_property):
    runtime, _ = native_game
    raw = (runtime['source'] / 'DOOM.EXE').read_bytes()
    stage = tmp_path / 'qemu'
    hot, cold = phases(stage, 'qemu')
    for key in ('pc', 'target', 'tick', 'cpu'):
        assert hot[key] == cold[key]
    for key in ('epoch', 'binding_id'):
        assert hot[key] != cold[key]
    assert hot['analysis']['artifact'] != cold['analysis']['artifact']
    for row in (hot, cold):
        result = row['analysis']
        assert result['source_sha256'] == PINS['DOOM.EXE'] and not result['execution_proven']
        location = result['source_location']
        assert (location['object_index'], location['object_offset']) == (1, CODE_OFFSET)
        fixup, = result['fixups']
        # Read the actual offset32 record independently of the public decoder.
        fields = struct.unpack_from('<BBhBI', raw, fixup['record_file_offset'])
        assert fields == (7, 0x10, (CODE_OFFSET + 2) % 4096, 3, DATA_OFFSET)
        assert fixup['target_object'] == 3 and fixup['target_offset'] == DATA_OFFSET
        assert int.from_bytes(bytes.fromhex(fixup['runtime_hex']), 'little') == row['target']
        result_bytes = bytes.fromhex(result['canonical_bytes'])
        part, = fixup['source_file_fragments']
        assert part['size'] == 4 and part['word_offset'] == 0
        assert result_bytes[:2] == raw[part['file_offset'] - 2:part['file_offset']]
        assert result['selector']['cs_base'] + int(result['instruction_selector_offset'], 16) == row['pc']
        reply = json.loads(subprocess.check_output(
            [sys.executable, '-B', '-m', 'fdisbull', 'debug-analyze-le-code',
             str(stage / 'doom.fdb'), result['artifact']], timeout=60))
        assert reply['ok'] and reply['result'] == result
    record_property('cold_tick', cold['tick'])
    record_property('independent_analyses', 2)


def test_native_original_doom_leveltime_audio_interval(tmp_path, native_game, record_property):
    runtime, inputs = native_game
    row = measure_leveltime(tmp_path, runtime['source'], inputs)
    assert row['owner_reaped'] and row['source_sha256'] == PINS['DOOM.EXE']
    assert row['endpoint_tics'] == [64, 128]
    assert row['elapsed']['end'] > row['elapsed']['start']
    audio = row['audio']
    assert audio['delta_frames'] == audio['end_frames'] - audio['start_frames'] > 0
    assert audio['dropped_frames'] == 0
    record_property('leveltime_tics', '64,128')
    record_property('leveltime_elapsed_ns', row['elapsed']['delta'])
    record_property('leveltime_audio_delta_frames', audio['delta_frames'])
    record_property('leveltime_audio_sha256', audio['captured_artifact_sha256'])


@pytest.mark.parametrize('duration_ms', [300, 900, 1800])
def test_native_original_doom_clock_intervals(tmp_path, native_game, record_property, duration_ms):
    _measure_window(tmp_path, native_game, record_property, 70, duration_ms)


def test_native_original_doom_earlier_clock_window(tmp_path, native_game, record_property):
    # The historical tight-poll runs used two different game positions.
    # Poll cadence belongs to the DOSBox-X half. The native input that
    # changes is the initial game tick, with the same 1800 ms budget.
    _measure_window(tmp_path, native_game, record_property, 65, 1800)


def _measure_window(tmp_path, native_game, record_property, first_tic, duration_ms):
    runtime, inputs = native_game
    row = measure_clocks(tmp_path, runtime['source'], inputs, first_tic, budget_ms=duration_ms)
    assert row['owner_reaped'] and row['start_tic'] == first_tic and row['leveltime_delta'] > 0
    assert row['intermediate_execution_breakpoints'] == 0 and row['uninterrupted_guest_continues'] == 1
    budget = row['guest_time_budget']
    assert budget['requested'] == 1_000_000 * duration_ms
    assert 0 <= budget['overshoot'] <= 20_000_000
    engine = row['engine_clock']
    assert budget['elapsed'] == engine['delta'] == engine['end'] - engine['start']
    counter = row['machine_counter_interval']
    assert counter['virtual_ns_start'] == engine['start'] and counter['virtual_ns_end'] == engine['end']
    assert counter['delta'] == counter['end'] - counter['start'] > 0
    assert row['leveltime_delta'] == row['end_tic'] - row['start_tic']
    bda = row['bda']
    # The BIOS counter is an independent guest observation. Its phase and
    # rate during this game are not a calibration of QEMU virtual time.
    assert 0 <= bda['start'] < BDA_TICKS_PER_DAY and 0 <= bda['end'] < BDA_TICKS_PER_DAY
    assert bda['delta'] == (bda['end'] - bda['start']) % BDA_TICKS_PER_DAY > 0
    record_property('clock_start_tic', row['start_tic'])
    record_property('clock_end_tic', row['end_tic'])
    record_property('clock_instruction_delta', counter['delta'])
    record_property('clock_bios_nominal_difference_ns', bda['delta'] * bda['tick_period_ns'] - budget['elapsed'])
    record_property('clock_requested_ms', duration_ms)
    record_property('clock_elapsed_ns', budget['elapsed'])
    record_property('clock_bios_ticks', bda['delta'])
    record_property('clock_leveltime_delta', row['leveltime_delta'])


def test_native_original_doom_saves_and_loads_in_a_fresh_machine(tmp_path, native_game, record_property):
    from hashlib import sha256
    from test_doom_save_cross_engine_native import _save_on_engine, _load_on_engine

    runtime, inputs = native_game
    runtime = dict(runtime, checkpoint_tool=inputs['checkpoint_tool'])
    created = _save_on_engine(tmp_path / 'save', runtime, 'qemu-dos')
    loaded = _load_on_engine(tmp_path / 'load', runtime, 'qemu-dos', created['data'])
    assert loaded['save_sha256'] == sha256(created['data']).hexdigest()
    assert loaded['save_size'] == len(created['data']) and loaded['loaded_ammo'] == 50
    for result in (created, loaded):
        assert result['owner_cleanup']['returncodes'] and not any(result['owner_cleanup']['returncodes'])
    record_property('new_save_sha256', loaded['save_sha256'])
    record_property('new_save_size', loaded['save_size'])
    record_property('new_save_loaded_ammo', loaded['loaded_ammo'])
