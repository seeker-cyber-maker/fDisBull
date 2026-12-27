"""Observe the ledger's two guest-programmed PC speaker notes from decoded WAV data."""
from hashlib import sha256

import pytest

from support.qemu_audio_fixture import PIT_INPUT_HZ
from test_qemu_audio_native import pcm_bytes


def play(debug):
    before = debug.clock_observe()['virtual_ns']
    result = debug.clock_advance(200_000_000, timeout_ms=10000)
    assert result['clock_budget']['deadline_reached']
    assert debug.clock_observe()['virtual_ns'] >= before + 200_000_000


def sample(debug, name, divisor, prefix=None):
    audio = debug.audio_observe()
    assert audio['state'] == 'capturing' and not audio['dropped_frames']
    assert audio['observed_ns'] == debug.clock_observe()['virtual_ns']
    wav = debug.capture_audio(name)
    pcm = pcm_bytes(debug.project, wav)
    assert len(pcm) == audio['frames'] and len(pcm) >= 4800
    if prefix:
        assert len(pcm) >= prefix['frames'] + 4800
        assert sha256(pcm[:prefix['frames']]).hexdigest() == prefix['pcm_sha256']
    # The guest plays each note for at least 200 ms. Count rising edges
    # in a stable central 125 ms window, away from device buffer edges.
    steady = pcm[-4512:-512]
    assert min(steady) < 64 and max(steady) > 192
    edges = sum(a < 128 <= b for a, b in zip(steady, steady[1:]))
    frequency = edges * 32000 / len(steady)
    assert frequency == pytest.approx(PIT_INPUT_HZ / divisor, rel=.03)
    again = debug.audio_observe()
    # Each observation gets its own host time and sequence. Guest time,
    # device metadata and the complete retained sample list must be stable.
    clocks = dict(audio['clock'])
    for key in ('sequence', 'host_monotonic_ns'):
        assert again['clock'][key] > clocks[key]
        clocks[key] = again['clock'][key]
    assert again == dict(audio, clock=clocks)
    return dict(frames=len(pcm), pcm_sha256=sha256(pcm).hexdigest(), observed_ns=audio['observed_ns'],
                divisor=divisor, frequency_hz=frequency), audio['window']
