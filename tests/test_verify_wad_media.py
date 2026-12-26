"""Validate independent WAD readback, including optimized Python."""
import json
from pathlib import Path
import subprocess
import sys

import pytest

from fdisbull.wad_media import extract_wad_media
from test_wad_delivery import source

VERIFIER = Path(__file__).resolve().parents[1] / 'scripts' / 'verify_wad_media.py'


@pytest.fixture
def export(tmp_path):
    pytest.importorskip('mido')
    pytest.importorskip('numpy')
    wad = source(tmp_path)
    dest = tmp_path / 'export'
    extract_wad_media(wad, dest, member='all', wad_mode='both')
    return wad, dest


def _run(export, name, optimized=False):
    wad, dest = export
    receipt = dest.parent / name
    command = [sys.executable] + (['-O'] if optimized else [])
    result = subprocess.run(command + [str(VERIFIER), '--source', str(wad),
                            '--extracted', str(dest), '--receipt', str(receipt)],
                            text=True, capture_output=True, timeout=45)
    return result, receipt


@pytest.mark.parametrize('optimized', [False, True])
def test_corrupted_export_cannot_receive_success(export, optimized):
    result, receipt = _run(export, 'verified.json', optimized)
    assert result.returncode == 0, result.stderr
    assert json.loads(receipt.read_text())['reconstructed_source_byte_identical'] is True
    manifest = json.loads((export[1] / 'wad-manifest.json').read_text())
    raw = export[1] / manifest['members'][-1]['raw']['path']
    raw.write_bytes(raw.read_bytes() + b'!')
    result, receipt = _run(export, 'rejected.json', optimized)
    assert result.returncode != 0 and 'VerificationError' in result.stderr
    assert not receipt.exists()


@pytest.mark.parametrize('change', ['omit-marker', 'duplicate', 'reorder', 'offset', 'size', 'index'])
def test_manifest_must_preserve_every_occurrence_in_directory_order(export, change):
    manifest = export[1] / 'wad-manifest.json'
    content = json.loads(manifest.read_text())
    entries = content['members']
    index = next(i for i, entry in enumerate(entries) if entry['size'] == 0)
    if change == 'omit-marker':
        del entries[index]
    elif change == 'duplicate':
        entries.insert(index, entries[index].copy())
    elif change == 'reorder':
        entries[index], entries[index + 1] = entries[index + 1], entries[index]
    else:
        entries[index][change] += 1
    manifest.write_text(json.dumps(content))
    result, receipt = _run(export, 'bad-list.json', optimized=True)
    assert result.returncode != 0 and 'VerificationError' in result.stderr
    assert not receipt.exists()
